import asyncio
import math
import sys
import time

from pyweb import pydom
from pyscript import when, document
from pyodide.ffi import to_js, create_proxy
from js import (
    CanvasRenderingContext2D as Context2d,
    ImageData,
    Uint8ClampedArray,
    console,
    document,
)


def _set_loading_status(msg):
    """Update the loading dialog status text."""
    try:
        from js import window
        window.emulatorSetStatus(msg)
    except Exception:
        pass


def monkey_patch_micropython():
    class FakeMicropython:
        @staticmethod
        def const(x):
            return x

    sys.modules["micropython"] = FakeMicropython
    sys.implementation.name = "micropython"


def monkey_patch_utime():
    """Alias utime -> time (MicroPython compatibility)."""
    sys.modules["utime"] = time


def monkey_patch_ntptime():
    """Stub ntptime module — NTP sync is a no-op in the browser."""
    from types import ModuleType
    m = ModuleType("ntptime")
    m.settime = lambda: None
    m.time = lambda: int(time.time())
    m.host = "pool.ntp.org"
    sys.modules["ntptime"] = m


def monkey_patch_uos():
    """Alias uos -> os (MicroPython compatibility)."""
    import os
    sys.modules["uos"] = os


def monkey_patch_ubinascii():
    """Provide ubinascii module (MicroPython compat for hexlify/unhexlify)."""
    import binascii
    sys.modules["ubinascii"] = binascii


def monkey_patch_usb_serial():
    """Register usb_serial fake module and upgrade machine.UART."""
    try:
        import usb_serial
        # Replace the stub machine.UART with the bridged FakeUART
        import machine
        machine.UART = usb_serial.FakeUART
    except Exception as e:
        print(f"[usb_serial] Failed to load usb_serial module: {e}")


def monkey_patch_mqtt():
    """Register umqtt.simple and umqtt.robust fake modules.

    The actual implementation lives in umqtt.py (mapped via pyscript.toml).
    Importing it triggers _register_modules() which sets up sys.modules.
    """
    try:
        import umqtt  # noqa: F401 — side effect: registers umqtt.simple/robust
    except Exception as e:
        print(f"[mqtt] Failed to load umqtt module: {e}")


def monkey_patch_espnow():
    """Register aioespnow and espnow fake modules.

    The actual implementation lives in aioespnow.py (mapped via pyscript.toml).
    We just need to make sure sys.modules has both 'espnow' and 'aioespnow'
    pointing to the same module.
    """
    try:
        import aioespnow
        sys.modules["espnow"] = aioespnow
        # Also create a simple 'espnow' alias with ESPNow class
        if not hasattr(aioespnow, "ESPNow"):
            pass  # ESPNow is defined in aioespnow.py
    except Exception as e:
        print(f"[espnow] Failed to load aioespnow module: {e}")
        # Create minimal stub so imports don't crash
        from types import ModuleType
        m = ModuleType("espnow")
        m.ESPNow = type("ESPNow", (), {
            "__init__": lambda self: None,
            "active": lambda self, *a: False,
        })
        sys.modules["espnow"] = m
        sys.modules["aioespnow"] = m


def patch_filesystem():
    import os

    # PyScript may have already created /home/pyodide/apps/ from pyscript.toml file
    # mappings. If so, symlink /apps -> /home/pyodide/apps so the launcher finds them.
    # If not, create /apps and symlink the other direction.
    if os.path.exists("/home/pyodide/apps"):
        try:
            os.symlink("/home/pyodide/apps", "/apps")
        except OSError:
            pass
    else:
        try:
            os.mkdir("/apps")
        except OSError:
            pass
        try:
            os.symlink("/apps", "/home/pyodide/apps")
        except OSError:
            pass

    if os.path.exists("/home/pyodide/backgrounds"):
        try:
            os.symlink("/home/pyodide/backgrounds", "/backgrounds")
        except OSError:
            pass
    else:
        try:
            os.mkdir("/backgrounds")
        except OSError:
            pass
        try:
            os.symlink("/backgrounds", "/home/pyodide/backgrounds")
        except OSError:
            pass


async def monkey_patch_http():
    import micropip

    await micropip.install("pyodide-http")
    await micropip.install("requests")

    import pyodide_http

    pyodide_http.patch_all()

    import requests

    # Local dev proxy (serve.py), then external fallbacks for GitHub Pages
    CORS_PROXIES = [
        lambda url: f"{window.location.origin}/proxy?url=" + url,
        lambda url: "https://api.codetabs.com/v1/proxy?quest=" + url,
        lambda url: "https://corsproxy.io/?" + url,
        lambda url: "https://api.allorigins.win/raw?url=" + url,
    ]

    def get(url, *args, **kwargs):
        # Try direct request first (works for APIs that send CORS headers)
        try:
            return requests.real_get(url, *args, **kwargs)
        except Exception:
            pass

        # Fall back through CORS proxies
        last_exc = None
        for make_proxy_url in CORS_PROXIES:
            try:
                return requests.real_get(make_proxy_url(url), *args, **kwargs)
            except Exception as e:
                last_exc = e

        print("All CORS proxies failed for:", url)
        raise last_exc

    requests.real_get = requests.get
    requests.get = get


def monkey_patch_sys():
    if not hasattr(sys, "print_exception"):

        def print_exception(e, file=None):
            import traceback
            msg = "".join(traceback.format_exception(type(e), e, e.__traceback__))
            if file:
                print(msg, file=file)
            else:
                print(msg)
            _emit_error(msg)

        sys.print_exception = print_exception


def monkey_patch_tildagon_helpers():
    class FakeHelpers:
        @staticmethod
        def esp_wifi_set_max_tx_power(*args, **kwargs):
            pass

        @staticmethod
        def esp_wifi_sta_wpa2_ent_set_identity(*args, **kwargs):
            pass

        @staticmethod
        def esp_wifi_sta_wpa2_ent_set_username(*args, **kwargs):
            pass

        @staticmethod
        def esp_wifi_sta_wpa2_ent_set_password(*args, **kwargs):
            pass

        @staticmethod
        def esp_wifi_sta_wpa2_ent_enable(*args, **kwargs):
            pass

    sys.modules["tildagon_helpers"] = FakeHelpers


def _get_wifi_state():
    """Read wifi state from JS globals (set by UI toggle), with Python-side defaults."""
    from js import window
    try:
        js_wifi = window.tildagonWifi
        if js_wifi:
            return {
                "connected": bool(js_wifi.isConnected()),
                "active": True,
                "ssid": "emulator",
            }
    except Exception:
        pass
    return {"connected": True, "active": True, "ssid": "emulator"}


def monkey_patch_network():
    # Generate a stable MAC for this session (overridden when bridge connects)
    import random as _rand
    _session_mac = bytes([0x02, 0xEF, 0xCA] + [_rand.randint(0, 255) for _ in range(3)])

    class FakeWLAN:
        def __init__(self, interface):
            self.interface = interface
            self._active = True
            self._ssid = "emulator"
            self._ap_ssid = None
            self._ap_auth = 0
            self._mac = _session_mac

        def active(self, is_active=None):
            if is_active is None:
                return self._active
            else:
                self._active = is_active
                if not is_active and self.interface == 1 and self._ap_ssid:
                    # Stop AP on deactivate
                    self._ap_ssid = None
                    try:
                        from js import window
                        window.tildagonBridge.wifiApStop()
                    except Exception:
                        pass

        def connect(self, ssid=None, password=None):
            from js import window
            try:
                window.tildagonWifi.setConnected(True)
            except Exception:
                pass
            if ssid:
                self._ssid = ssid

        def disconnect(self):
            from js import window
            try:
                window.tildagonWifi.setConnected(False)
            except Exception:
                pass

        def isconnected(self):
            return _get_wifi_state()["connected"]

        def status(self):
            if not self._active:
                return 0
            return 1010 if self.isconnected() else 0

        def config(self, *args, **kwargs):
            # Getter mode: config("key")
            if args:
                key = args[0]
                if key == "essid":
                    if self.interface == 1 and self._ap_ssid:
                        return self._ap_ssid
                    return self._ssid
                if key == "mac":
                    # Return bridge MAC if connected, else session MAC
                    try:
                        from js import window
                        bridge_mac = window.tildagonBridge.getMyMac()
                        if bridge_mac:
                            return bytes(int(x, 16) for x in str(bridge_mac).split(":"))
                    except Exception:
                        pass
                    return self._mac
                return None
            # Setter mode: config(essid=..., authmode=..., password=...)
            if "essid" in kwargs:
                if self.interface == 1:
                    self._ap_ssid = kwargs["essid"]
                    self._ap_auth = kwargs.get("authmode", 0)
                    try:
                        from js import window
                        window.tildagonBridge.wifiApStart(self._ap_ssid, self._ap_auth)
                    except Exception:
                        pass
                else:
                    self._ssid = kwargs["essid"]

        def ifconfig(self, newConfig=None):
            if self.interface == 1:
                return ("192.168.4.1", "255.255.255.0", "192.168.4.1", "8.8.8.8")
            return ("192.168.0.100", "255.255.255.0", "192.168.0.1", "8.8.8.8")

        def scan(self):
            """Return nearby networks — includes bridge peers running APs."""
            networks = []
            try:
                from js import window
                if window.tildagonBridge.isConnected():
                    # Ask bridge for networks (synchronous — returns cached result)
                    import json as _json
                    # Trigger scan
                    window.tildagonBridge.send(
                        _json.dumps({"type": "wifi_scan"})
                    )
                    # Check for any cached scan results via polling
                    # (Real scan results arrive async; return what we have)
            except Exception:
                pass
            return networks

    class FakeNetwork:
        STA_IF = 0
        AP_IF = 1
        STAT_IDLE = 0
        STAT_CONNECTING = 1
        STAT_GOT_IP = 1010
        AUTH_OPEN = 0
        AUTH_WEP = 1
        AUTH_WPA_PSK = 2
        AUTH_WPA2_PSK = 3
        AUTH_WPA_WPA2_PSK = 4
        AUTH_WPA2_ENTERPRISE = 5
        AUTH_WPA3_PSK = 6
        AUTH_WPA2_WPA3_PSK = 7
        AUTH_WAPI_PSK = 8

        def __init__(self):
            self._sta = FakeWLAN(0)
            self._ap = FakeWLAN(1)

        def WLAN(self, interface):
            if interface == 1:
                return self._ap
            return self._sta

    sys.modules["network"] = FakeNetwork()


def monkey_patch_time():
    if not hasattr(time, "ticks_us"):
        time.ticks_us = lambda: int(time.time_ns() / 1000)

    if not hasattr(time, "ticks_diff"):
        time.ticks_diff = lambda a, b: a - b

    if not hasattr(time, "ticks_ms"):
        time.ticks_ms = lambda: int(time.time_ns() / 1_000_000)

    if not hasattr(time, "ticks_add"):
        time.ticks_add = lambda a, b: a + b

    if not hasattr(time, "sleep_ms"):
        time.sleep_ms = lambda ms: time.sleep(ms / 1000)

    if not hasattr(time, "sleep_us"):
        time.sleep_us = lambda us: time.sleep(us / 1_000_000)

    # MicroPython's asyncio has sleep_ms; CPython/Pyodide does not
    if not hasattr(asyncio, "sleep_ms"):
        asyncio.sleep_ms = lambda ms: asyncio.sleep(ms / 1000)


def _color_to_css(r, g, b, a=None):
    """Convert ctx color values (0.0-1.0 or 0-255) to CSS color string."""
    if r > 1.0 or g > 1.0 or b > 1.0:
        r /= 255.0
        g /= 255.0
        b /= 255.0
    r = max(0.0, min(1.0, r))
    g = max(0.0, min(1.0, g))
    b = max(0.0, min(1.0, b))
    ri = int(r * 255)
    gi = int(g * 255)
    bi = int(b * 255)
    if a is not None:
        a = max(0.0, min(1.0, a))
        return f"rgba({ri}, {gi}, {bi}, {a})"
    return f"rgb({ri}, {gi}, {bi})"


class FakeCtx:
    CENTER = "center"
    LEFT = "left"
    RIGHT = "right"
    MIDDLE = "middle"
    TOP = "top"
    BOTTOM = "bottom"
    HANGING = "hanging"
    END = "end"
    NONE = "none"
    COPY = "copy"
    BEVEL = "bevel"
    CLEAR = "clear"

    # Map badge font names to CSS font families + weight/style.
    # The badge's ctx library has these built-in fonts:
    #   Arimo (Regular/Bold/Italic/BoldItalic), Camp Font 1 (Beon),
    #   Camp Font 2 (Saira Stencil One), Camp Font 3 (Questrial),
    #   Material Icons, Comic Mono
    _FONT_MAP = {
        "arimo regular":      ("Arimo, sans-serif", "normal", "normal"),
        "arimo bold":         ("Arimo, sans-serif", "bold", "normal"),
        "arimo italic":       ("Arimo, sans-serif", "normal", "italic"),
        "arimo bold italic":  ("Arimo, sans-serif", "bold", "italic"),
        "arimo":              ("Arimo, sans-serif", "normal", "normal"),
        "camp font 1":        ("Beon, sans-serif", "normal", "normal"),
        "camp font 2":        ("'Saira Stencil One', sans-serif", "normal", "normal"),
        "camp font 3":        ("Questrial, sans-serif", "normal", "normal"),
        "roboto regular":     ("Roboto, sans-serif", "normal", "normal"),
        "roboto bold":        ("Roboto, sans-serif", "bold", "normal"),
        "roboto italic":      ("Roboto, sans-serif", "normal", "italic"),
        "roboto bold italic": ("Roboto, sans-serif", "bold", "italic"),
        "roboto":             ("Roboto, sans-serif", "normal", "normal"),
        "tinos regular":      ("Tinos, serif", "normal", "normal"),
        "tinos bold":         ("Tinos, serif", "bold", "normal"),
        "tinos":              ("Tinos, serif", "normal", "normal"),
        "cousine regular":    ("Cousine, monospace", "normal", "normal"),
        "cousine bold":       ("Cousine, monospace", "bold", "normal"),
        "cousine":            ("Cousine, monospace", "normal", "normal"),
        "comic mono":         ("'Comic Neue', cursive", "normal", "normal"),
        "material icons":     ("'Material Icons', sans-serif", "normal", "normal"),
    }

    # Baseline offsets matching ctx's hardcoded multipliers (from ctx.h).
    # ctx always renders at the alphabetic baseline, then shifts y by
    # a fixed fraction of font_size. Canvas2D's textBaseline computes
    # offsets from actual font metrics, which gives different results.
    # To match the badge exactly, we always set Canvas2D to "alphabetic"
    # and apply ctx's offsets manually.
    _BASELINE_OFFSETS = {
        "alphabetic":  0.0,
        "ideographic": 0.0,
        "top":         0.7,
        "hanging":     0.55,
        "middle":      0.25,
        "bottom":     -0.1,
    }

    def __init__(self):
        self.width = 240
        self.height = 240
        self._scale = 1
        self._border = 10

        self._font_size = 20
        self._font_family = "Arimo, sans-serif"
        self._font_weight = "normal"
        self._font_style = "normal"
        self._text_align = "center"
        self._text_baseline = "middle"
        self._line_width = 1.0
        self._compositing_mode = 0  # SOURCE_OVER
        self._color = _color_to_css(0, 1, 0)
        self._gradient = None
        self._save_stack = []

        self._canvas = pydom["#screen canvas"][0]
        self._ctx = self._canvas._js.getContext("2d")

        # Reset canvas to clean state — clears save stack, clips, transforms.
        # This prevents state accumulation across frames (each get_ctx() creates
        # a new FakeCtx but the underlying Canvas2D context is shared).
        self._ctx.reset()

        # Clip to circle
        self._ctx.save()
        self._ctx.beginPath()
        self._ctx.arc(
            (self._scale * self.width + 2 * self._border) / 2,
            (self._scale * self.height + 2 * self._border) / 2,
            (self._scale * self.width) / 2,
            0,
            2 * math.pi,
        )
        self._ctx.closePath()
        self._ctx.clip()

        # Set up base transform: badge coords (-120..120) -> canvas pixels
        self._ctx.translate(
            self._border + self.width // 2 * self._scale,
            self._border + self.height // 2 * self._scale,
        )
        self._ctx.scale(self._scale, self._scale)

    def _snapshot_state(self):
        return (
            self._font_size,
            self._font_family,
            self._font_weight,
            self._font_style,
            self._text_align,
            self._text_baseline,
            self._line_width,
            self._compositing_mode,
            self._color,
            self._gradient,
            self._text_x,
            self._text_y,
        )

    def _restore_state(self, state):
        (
            self._font_size,
            self._font_family,
            self._font_weight,
            self._font_style,
            self._text_align,
            self._text_baseline,
            self._line_width,
            self._compositing_mode,
            self._color,
            self._gradient,
            self._text_x,
            self._text_y,
        ) = state
        canvas_op = FakeCtx._COMPOSITE_MAP.get(self._compositing_mode, "source-over")
        self._ctx.globalCompositeOperation = canvas_op

    # --- Color methods ---

    def rgb(self, r, g, b):
        self._color = _color_to_css(r, g, b)
        self._gradient = None
        return self

    def rgba(self, r, g, b, a):
        self._color = _color_to_css(r, g, b, a)
        self._gradient = None
        return self

    def gray(self, v):
        self._color = _color_to_css(v, v, v)
        self._gradient = None
        return self

    # --- State ---

    def save(self):
        self._save_stack.append(self._snapshot_state())
        self._ctx.save()
        return self

    def restore(self):
        self._ctx.restore()
        if self._save_stack:
            self._restore_state(self._save_stack.pop())
        return self

    # --- Transform ---

    def translate(self, x, y):
        self._ctx.translate(x, y)
        return self

    def rotate(self, radians):
        self._ctx.rotate(radians)
        return self

    def identity(self):
        self._ctx.resetTransform()
        return self

    def apply_transform(self, a, b, c, d, e, f):
        self._ctx.transform(a, b, c, d, e, f)
        return self

    def set_transform(self, a, b, c, d, e, f):
        self._ctx.setTransform(a, b, c, d, e, f)
        return self

    def scale(self, sx, sy):
        self._ctx.scale(sx, sy)
        return self

    # --- Path ---

    def line_to(self, x, y):
        self._ctx.lineTo(x, y)
        return self

    def rel_move_to(self, x, y):
        # Canvas doesn't have relative move, so we'd need tracking. Approximate:
        self._ctx.moveTo(x, y)
        return self

    def rel_line_to(self, x, y):
        self._ctx.lineTo(x, y)
        return self

    def begin_path(self):
        self._ctx.beginPath()
        return self

    def close_path(self):
        self._ctx.closePath()
        return self

    def arc(self, x, y, radius, start_angle, end_angle, direction):
        self._ctx.beginPath()
        self._ctx.arc(
            x, y, radius,
            start_angle, end_angle,
            bool(direction),
        )
        return self

    def curve_to(self, cx1, cy1, cx2, cy2, x, y):
        self._ctx.bezierCurveTo(cx1, cy1, cx2, cy2, x, y)
        return self

    def quad_to(self, cx, cy, x, y):
        self._ctx.quadraticCurveTo(cx, cy, x, y)
        return self

    # --- Shapes ---

    def rectangle(self, x, y, w, h):
        self._apply_style()
        self._ctx.beginPath()
        self._ctx.rect(x, y, w, h)
        return self

    def round_rectangle(self, x, y, w, h, radius):
        self._apply_style()
        self._ctx.beginPath()
        self._ctx.moveTo(x + radius, y)
        self._ctx.lineTo(x + w - radius, y)
        self._ctx.arcTo(x + w, y, x + w, y + radius, radius)
        self._ctx.lineTo(x + w, y + h - radius)
        self._ctx.arcTo(x + w, y + h, x + w - radius, y + h, radius)
        self._ctx.lineTo(x + radius, y + h)
        self._ctx.arcTo(x, y + h, x, y + h - radius, radius)
        self._ctx.lineTo(x, y + radius)
        self._ctx.arcTo(x, y, x + radius, y, radius)
        self._ctx.closePath()
        return self

    # --- Fill / Stroke ---

    def _apply_style(self):
        if self._gradient:
            self._ctx.fillStyle = self._gradient
            self._ctx.strokeStyle = self._gradient
        else:
            self._ctx.fillStyle = self._color
            self._ctx.strokeStyle = self._color
        self._ctx.lineWidth = self._line_width

    def fill(self):
        self._apply_style()
        self._ctx.fill()
        return self

    def stroke(self):
        self._apply_style()
        self._ctx.stroke()
        return self

    def clip(self):
        self._ctx.clip()
        return self

    # --- Gradients ---

    def linear_gradient(self, x0, y0, x1, y1):
        gradient = self._ctx.createLinearGradient(x0, y0, x1, y1)
        self._gradient = gradient
        return self

    def radial_gradient(self, x0, y0, r0, x1, y1, r1):
        gradient = self._ctx.createRadialGradient(x0, y0, r0, x1, y1, r1)
        self._gradient = gradient
        return self

    def add_stop(self, offset, color, alpha):
        if self._gradient:
            r, g, b = color
            css = _color_to_css(r, g, b, alpha)
            self._gradient.addColorStop(offset, css)
        return self

    # --- Text ---

    @property
    def font_size(self):
        return self._font_size

    @font_size.setter
    def font_size(self, v):
        self._font_size = v

    @property
    def text_align(self):
        return self._text_align

    @text_align.setter
    def text_align(self, v):
        self._text_align = v

    @property
    def text_baseline(self):
        return self._text_baseline

    @text_baseline.setter
    def text_baseline(self, v):
        self._text_baseline = v

    @property
    def line_width(self):
        return self._line_width

    @line_width.setter
    def line_width(self, v):
        self._line_width = v

    @property
    def line_cap(self):
        return self._ctx.lineCap

    @line_cap.setter
    def line_cap(self, v):
        self._ctx.lineCap = v

    @property
    def line_join(self):
        return self._ctx.lineJoin

    @line_join.setter
    def line_join(self, v):
        self._ctx.lineJoin = v

    @property
    def line_dash_offset(self):
        return self._ctx.lineDashOffset

    @line_dash_offset.setter
    def line_dash_offset(self, v):
        self._ctx.lineDashOffset = v

    @property
    def miter_limit(self):
        return self._ctx.miterLimit

    @miter_limit.setter
    def miter_limit(self, v):
        self._ctx.miterLimit = v

    def line_dash(self, segments):
        self._ctx.setLineDash(segments)
        return self

    @property
    def global_alpha(self):
        return self._ctx.globalAlpha

    @global_alpha.setter
    def global_alpha(self, v):
        self._ctx.globalAlpha = v

    @property
    def image_smoothing(self):
        return 0

    @image_smoothing.setter
    def image_smoothing(self, v):
        pass

    # --- Shadows ---

    def shadow_rgba(self, r, g, b, a):
        self._ctx.shadowColor = _color_to_css(r, g, b, a)
        return self

    @property
    def shadow_blur(self):
        return self._ctx.shadowBlur

    @shadow_blur.setter
    def shadow_blur(self, v):
        self._ctx.shadowBlur = v

    @property
    def shadow_offset_x(self):
        return self._ctx.shadowOffsetX

    @shadow_offset_x.setter
    def shadow_offset_x(self, v):
        self._ctx.shadowOffsetX = v

    @property
    def shadow_offset_y(self):
        return self._ctx.shadowOffsetY

    @shadow_offset_y.setter
    def shadow_offset_y(self, v):
        self._ctx.shadowOffsetY = v

    # ctx compositing mode constants (from ctx.h CTX_COMPOSITE_*)
    SOURCE_OVER = 0
    SOURCE_COPY = 32
    SOURCE_IN = 64
    SOURCE_OUT = 96
    SOURCE_ATOP = 128
    # CLEAR already defined above as "clear"
    DESTINATION_OVER = 192
    DESTINATION = 224
    DESTINATION_IN = 256
    DESTINATION_OUT = 288
    DESTINATION_ATOP = 320
    XOR = 352

    _COMPOSITE_MAP = {
        0: "source-over",
        32: "copy",
        64: "source-in",
        96: "source-out",
        128: "source-atop",
        160: "clear",         # not a standard Canvas op, approximate with "copy" after clearing
        192: "destination-over",
        224: "destination-over",  # "destination" not in Canvas, closest match
        256: "destination-in",
        288: "destination-out",
        320: "destination-atop",
        352: "xor",
    }

    @property
    def compositing_mode(self):
        return self._compositing_mode

    @compositing_mode.setter
    def compositing_mode(self, v):
        self._compositing_mode = v
        canvas_op = FakeCtx._COMPOSITE_MAP.get(v, "source-over")
        self._ctx.globalCompositeOperation = canvas_op

    @property
    def blend_mode(self):
        return self._compositing_mode

    @blend_mode.setter
    def blend_mode(self, v):
        self.compositing_mode = v

    @property
    def font(self):
        return self._font_family

    @font.setter
    def font(self, v):
        if not v:
            return
        key = v.strip().lower()
        mapping = FakeCtx._FONT_MAP.get(key)
        if mapping:
            self._font_family, self._font_weight, self._font_style = mapping
        else:
            # Unknown font — use as CSS family directly, reset weight/style
            self._font_family = v
            self._font_weight = "normal"
            self._font_style = "normal"

    def _css_font(self):
        return f"{self._font_style} {self._font_weight} {self._font_size}px {self._font_family}"

    def text(self, text):
        self._apply_style()
        self._ctx.font = self._css_font()
        self._ctx.textAlign = self._text_align if self._text_align in ("left", "right", "center", "start", "end") else "center"
        # Use alphabetic baseline and apply ctx's fixed offset manually.
        # This matches the badge's ctx library which uses hardcoded
        # multipliers of font_size rather than actual font metrics.
        self._ctx.textBaseline = "alphabetic"
        baseline_offset = FakeCtx._BASELINE_OFFSETS.get(self._text_baseline, 0.25)
        y = self._text_y + baseline_offset * self._font_size
        self._ctx.fillText(text, self._text_x, y)
        return self

    def move_to(self, x, y):
        self._ctx.moveTo(x, y)
        self._text_x = x
        self._text_y = y
        return self

    def text_width(self, text):
        self._ctx.font = self._css_font()
        return self._ctx.measureText(text).width

    # --- Image ---

    _image_cache = {}  # class-level cache: path -> HTMLImageElement

    def image(self, path, x, y, w, h):
        img = FakeCtx._image_cache.get(path)
        if img is None:
            import base64

            try:
                with open(path, "rb") as f:
                    data = f.read()
            except Exception:
                return self

            if path.endswith(".jpg") or path.endswith(".jpeg"):
                mime = "image/jpeg"
            elif path.endswith(".png"):
                mime = "image/png"
            else:
                return self

            encoded = base64.b64encode(data).decode("utf-8")
            src = f"data:{mime};base64,{encoded}"
            img = document.createElement("img")
            img.src = src
            FakeCtx._image_cache[path] = img

        try:
            self._ctx.drawImage(img, x, y, w, h)
        except Exception:
            pass  # image not yet decoded on first frame
        return self

    # --- Misc ---

    def logo(self, x, y, dim):
        return self

    def scope(self):
        return self

    def get_font_name(self, i):
        names = [
            "Arimo Regular", "Arimo Bold", "Arimo Italic", "Arimo Bold Italic",
            "Camp Font 1", "Camp Font 2", "Camp Font 3",
            "Material Icons", "Comic Mono",
        ]
        if 0 <= i < len(names):
            return names[i]
        return ""

    @property
    def x(self):
        return 0

    @property
    def y(self):
        return 0


# Track text position — initialize on the class
FakeCtx._text_x = 0
FakeCtx._text_y = 0


def monkey_patch_display():
    class FakeDisplay:
        @staticmethod
        def gfx_init():
            pass

        @staticmethod
        def hexagon(ctx, x, y, dim):
            # Draw a hexagon centered at (x, y) with given dimension
            ctx.begin_path()
            for i in range(6):
                angle = math.pi / 3 * i - math.pi / 6
                px = x + dim * math.cos(angle)
                py = y + dim * math.sin(angle)
                if i == 0:
                    ctx.move_to(px, py)
                else:
                    ctx.line_to(px, py)
            ctx.close_path()
            ctx.fill()

        @staticmethod
        def get_ctx():
            return FakeCtx()

        @staticmethod
        def get_fps():
            return 30

        @staticmethod
        def end_frame(ctx):
            pass

    sys.modules["display"] = FakeDisplay

    class FakeGC9A01:
        def __init__(self, spi=None, dc=None, cs=None, reset=None,
                     backlight=None, rotation=0):
            self.width = 240
            self.height = 240

        def fill(self, color):
            pass

        def pixel(self, x, y, color):
            pass

        def text(self, font, text, x, y, color=0xFFFF, background=0):
            pass

        def rotation(self, r):
            pass

    class FakeGC9A01PY:
        BLACK = 0x0000
        BLUE = 0x001F
        RED = 0xF800
        GREEN = 0x07E0
        CYAN = 0x07FF
        MAGENTA = 0xF81F
        YELLOW = 0xFFE0
        WHITE = 0xFFFF
        GC9A01 = FakeGC9A01

        @staticmethod
        def color565(r, g=0, b=0):
            try:
                r, g, b = r
            except TypeError:
                pass
            return (r & 0xF8) << 8 | (g & 0xFC) << 3 | b >> 3

    sys.modules["gc9a01py"] = FakeGC9A01PY


def _get_battery_uv():
    """Read battery voltage from JS globals (set by UI slider)."""
    from js import window
    try:
        js_bat = window.tildagonBattery
        if js_bat:
            return int(js_bat.getVoltage() * 1_000_000)
    except Exception:
        pass
    return 3_800_000  # default 3.8V


def monkey_patch_machine():
    class FakePin:
        IN = 1
        OUT = 2
        PULL_UP = 3
        PULL_DOWN = 4
        IRQ_RISING = 1
        IRQ_FALLING = 2

        def __init__(self, pin=None, mode=None, pull=None, value=None):
            self._pin = pin
            self.mode = mode
            self._value = value or 0

        def init(self, mode=None, pull=None, value=None):
            if mode is not None:
                self.mode = mode
            if value is not None:
                self._value = value

        def value(self, v=None):
            if v is not None:
                self._value = v
            return self._value

        def on(self):
            self._value = 1

        def off(self):
            self._value = 0

        def irq(self, handler=None, trigger=None):
            pass

    class FakeADC:
        ATTN_11DB = 3

        def __init__(self, pin=None, atten=None):
            pass

        def read(self):
            return int(_get_battery_uv() / 1000 * 4095 / 3300)

        def read_uv(self):
            return _get_battery_uv()

    # Use port-aware I2C from hexpansion_emulator for full hexpansion support
    from hexpansion_emulator import PortAwareI2C as FakeI2C

    class FakeSPI:
        def __init__(self, *args, **kwargs):
            pass

        def write(self, data):
            pass

        def read(self, n):
            return bytes(n)

        def readinto(self, buf):
            pass

    class FakePWM:
        def __init__(self, pin=None, freq=None, duty=None, duty_u16=None):
            self._freq = freq or 0
            self._duty = duty or 0

        def freq(self, f=None):
            if f is not None:
                self._freq = f
            return self._freq

        def duty(self, d=None):
            if d is not None:
                self._duty = d
            return self._duty

        def duty_u16(self, d=None):
            return self.duty(d)

        def deinit(self):
            pass

    class FakeTimer:
        PERIODIC = 1
        ONE_SHOT = 0

        def __init__(self, id=-1):
            pass

        def init(self, mode=PERIODIC, period=-1, callback=None):
            pass

        def deinit(self):
            pass

    class FakeWDT:
        def __init__(self, timeout=5000):
            pass

        def feed(self):
            pass

    class FakeRTC:
        def __init__(self):
            pass

        def datetime(self, dt=None):
            import time as _t
            t = _t.localtime()
            return (t.tm_year, t.tm_mon, t.tm_mday, t.tm_wday,
                    t.tm_hour, t.tm_min, t.tm_sec, 0)

    from types import ModuleType

    m = ModuleType("machine")
    m.Pin = FakePin
    m.ADC = FakeADC
    m.I2C = FakeI2C
    m.SoftI2C = FakeI2C
    m.SPI = FakeSPI
    m.SoftSPI = FakeSPI
    m.PWM = FakePWM
    m.Timer = FakeTimer
    m.WDT = FakeWDT
    m.RTC = FakeRTC
    m.UART = type("FakeUART", (), {"__init__": lambda self, *a, **kw: None,
                                    "write": lambda self, d: len(d),
                                    "read": lambda self, n=None: b"",
                                    "any": lambda self: 0})
    m.freq = lambda f=None: 240_000_000
    m.reset = lambda: print("machine.reset() called (no-op in emulator)")
    m.soft_reset = lambda: print("machine.soft_reset() called (no-op in emulator)")
    m.unique_id = lambda: b"\x00" * 6
    m.idle = lambda: None
    m.lightsleep = lambda t=None: None
    m.deepsleep = lambda t=None: None
    m.disable_irq = lambda: 0
    m.enable_irq = lambda state=0: None

    sys.modules[m.__name__] = m
    sys.modules["machine.I2C"] = FakeI2C
    sys.modules["machine.SPI"] = FakeSPI
    sys.modules["machine.Pin"] = FakePin


def monkey_patch_tildagon():
    # tildagon package is now mapped via pyscript.toml (tildagon/__init__.py
    # and tildagon/pins.py). The real pins.py imports from egpio.ePin which
    # is faked by monkey_patch_ePin(). No additional patching needed here,
    # but we keep this function as a no-op for the call in start_tildagon_os.
    pass


def monkey_patch_ePin():
    from types import ModuleType

    class FakeEPin:
        IN = 1
        OUT = 3
        PWM = 8
        IRQ_RISING = 1
        IRQ_FALLING = 2

        def __init__(self, pin, mode=None):
            self.pin = pin

        def init(self, mode):
            pass

        def on(self):
            pass

        def off(self):
            pass

        def duty(self, duty):
            pass

        def value(self, value=None):
            return 1

        def irq(self, handler=None, trigger=None):
            pass

        def __call__(self, *args, **kwargs):
            pass

    m = ModuleType("egpio")
    m.ePin = FakeEPin
    sys.modules["egpio"] = m
    sys.modules["egpio.ePin"] = FakeEPin


def neopixel_rgb_to_canvas_style(values):
    r, g, b = values
    if r > 1:
        r /= 255
    if g > 1:
        g /= 255
    if b > 1:
        b /= 255
    r = min(1.0, max(0.0, r))
    g = min(1.0, max(0.0, g))
    b = min(1.0, max(0.0, b))
    return f"color(srgb {pow(r, 1 / 2.2)} {pow(g, 1 / 2.2)} {pow(b, 1 / 2.2)})"


def monkey_patch_neopixel():
    class FakeNeoPixel:
        def __init__(self, *args, **kwargs):
            self.length = 12
            self.rgb = [(0, 0, 0)] * self.length

        def write(self):
            from js import window
            for led in range(self.length):
                canvas = pydom[f"#led{led} canvas"][0]
                ctx = canvas._js.getContext("2d")
                ctx.fillStyle = neopixel_rgb_to_canvas_style(self.rgb[led])
                ctx.beginPath()
                ctx.arc(10, 10, 10, 0, 2 * math.pi)
                ctx.fill()
                ctx.closePath()
                canvas.style["display"] = "block"
            # Push LED state to JS for the LED Inspector panel
            try:
                import json
                led_data = []
                for led in range(self.length):
                    r, g, b = self.rgb[led]
                    if r <= 1 and g <= 1 and b <= 1:
                        r, g, b = int(r * 255), int(g * 255), int(b * 255)
                    led_data.append([int(r), int(g), int(b)])
                window._ledState = json.dumps(led_data)
            except Exception:
                pass

        def fill(self, color):
            for i in range(self.length):
                self.rgb[i] = color

        def __setitem__(self, item, value):
            if item > self.length:
                pass
            else:
                self.rgb[item - 1] = value

    class FakeNeoPixelModule:
        NeoPixel = FakeNeoPixel

    sys.modules["neopixel"] = FakeNeoPixelModule


# --- Error overlay ---

def _emit_error(msg):
    """Append an error message to the #errors div in the page."""
    try:
        el = document.getElementById("errors")
        if el:
            import time as _t
            ts = _t.strftime("%H:%M:%S", _t.localtime())
            entry = document.createElement("pre")
            entry.textContent = f"[{ts}] {msg}"
            el.appendChild(entry)
            # Keep only last 20 errors
            while el.children.length > 20:
                el.removeChild(el.firstChild)
    except Exception:
        pass


def _install_console_redirect():
    """Redirect print() output to the on-page console panel."""
    import io
    from js import window

    class BrowserWriter(io.TextIOBase):
        def __init__(self, level="log"):
            self._level = level
            self._buffer = ""

        def write(self, text):
            if not text:
                return 0
            self._buffer += text
            while "\n" in self._buffer:
                line, self._buffer = self._buffer.split("\n", 1)
                if line:
                    try:
                        getattr(window.emulatorConsole, self._level)(line)
                    except Exception:
                        pass
            return len(text)

        def flush(self):
            if self._buffer:
                try:
                    getattr(window.emulatorConsole, self._level)(self._buffer)
                except Exception:
                    pass
                self._buffer = ""

    sys.stdout = BrowserWriter("log")
    sys.stderr = BrowserWriter("error")


def _install_error_hooks():
    """Patch Python exception handling to surface errors in the DOM."""
    _orig_excepthook = sys.excepthook if hasattr(sys, "excepthook") else None

    def new_excepthook(exc_type, exc_value, exc_tb):
        import traceback
        msg = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        _emit_error(msg)
        if _orig_excepthook:
            _orig_excepthook(exc_type, exc_value, exc_tb)

    sys.excepthook = new_excepthook


async def badge():
    resolution_x = 240
    resolution_y = 240
    border = 10

    for led in range(6):
        canvas = pydom[f"#led{led} canvas"][0]
        canvas.style["display"] = "block"

    canvas = pydom["#screen canvas"][0]
    ctx = canvas._js.getContext("2d")

    width = 1 * resolution_x + 2 * border
    height = 1 * resolution_y + 2 * border

    canvas.style["width"] = f"{width}px"
    canvas.style["height"] = f"{height}px"
    canvas._js.width = width
    canvas._js.height = height

    # Draw a green circle for the screen border
    ctx.fillStyle = "rgb(0, 100, 0)"
    ctx.beginPath()
    ctx.arc(width / 2, height / 2, width / 2, 0, 2 * math.pi)
    ctx.fill()
    ctx.closePath()

    # Draw a black circle for the screen
    ctx.fillStyle = "rgb(0, 0, 0)"
    ctx.beginPath()
    ctx.arc(width / 2, height / 2, resolution_x / 2, 0, 2 * math.pi)
    ctx.fill()
    ctx.closePath()

    # Show the canvas
    canvas.style["display"] = "block"

    await start_tildagon_os()


async def button_handler(event):
    from system.eventbus import eventbus
    from frontboards.twentyfour import BUTTONS
    from events.input import ButtonDownEvent, ButtonUpEvent

    # Walk up from the click target to find the button element with the ID
    el = event.target
    while el and not el.id:
        el = el.parentElement
    if el and el.id in BUTTONS:
        await eventbus.emit_async(ButtonDownEvent(button=BUTTONS[el.id]))


@create_proxy
async def on_key_down(event):
    from system.eventbus import eventbus
    from frontboards.twentyfour import BUTTONS
    from events.input import ButtonDownEvent, ButtonUpEvent

    key_map = {
        "ArrowUp": "A",
        "ArrowDown": "D",
        "ArrowLeft": "E",
        "ArrowRight": "B",
        "Enter": "C",
        "Escape": "F",
        "a": "A",
        "b": "B",
        "c": "C",
        "d": "D",
        "e": "E",
        "f": "F",
    }
    tag = event.target.tagName.lower() if event.target else ""
    if tag in ("input", "textarea", "select"):
        return
    button_id = key_map.get(event.key)
    if button_id:
        event.preventDefault()
        await eventbus.emit_async(ButtonDownEvent(button=BUTTONS[button_id]))


def monkey_patch_ustruct():
    import struct
    sys.modules["ustruct"] = struct


def monkey_patch_thread():
    from types import ModuleType

    m = ModuleType("_thread")
    m.LockType = type("LockType", (), {
        "acquire": lambda self, *a: True,
        "release": lambda self: None,
        "__enter__": lambda self: self,
        "__exit__": lambda self, *a: None,
    })
    m.allocate_lock = lambda: m.LockType()
    m.start_new_thread = lambda func, args, kwargs=None: None
    m.get_ident = lambda: 1
    sys.modules["_thread"] = m


def monkey_patch_gc():
    import gc
    if not hasattr(gc, "mem_free"):
        gc.mem_free = lambda: 131072
    if not hasattr(gc, "mem_alloc"):
        gc.mem_alloc = lambda: 65536


def _register_js_bridge():
    """Expose Python callables to JS for things that must run in Python context."""
    from js import window

    def _hex_event(port, inserted):
        """Called from JS when hexpansion insert/remove buttons are clicked."""
        try:
            from system.eventbus import eventbus
            if inserted:
                from system.hexpansion.events import HexpansionInsertionEvent
                eventbus.emit(HexpansionInsertionEvent(port=int(port)))
            else:
                from system.hexpansion.events import HexpansionRemovalEvent
                eventbus.emit(HexpansionRemovalEvent(port=int(port)))
        except Exception as e:
            print(f"Hexpansion event error: {e}")

    window._pyHexEvent = create_proxy(_hex_event)

    def _upload_app():
        """Called from JS when user drops/selects app files."""
        import os
        import json as json_mod

        try:
            files = window._uploadedAppFiles
            if not files or files.length == 0:
                return

            app_code = None
            meta_json = None
            for i in range(files.length):
                f = files[i]
                if str(f.name) == "app.py" or str(f.name).endswith(".py"):
                    app_code = app_code or str(f.content)
                if str(f.name) == "metadata.json" or str(f.name).endswith(".json"):
                    meta_json = meta_json or str(f.content)

            if not app_code:
                print("Upload: no Python file found")
                return

            # Parse or generate metadata
            if meta_json:
                meta = json_mod.loads(meta_json)
            else:
                meta = {"name": "Uploaded App", "callable": None, "category": "apps"}

            # Extract the export class name from app code
            if meta.get("callable") is None:
                for line in app_code.split("\n"):
                    if line.strip().startswith("__app_export__"):
                        parts = line.split("=")
                        if len(parts) >= 2:
                            meta["callable"] = parts[1].strip()
                            break
                if meta.get("callable") is None:
                    meta["callable"] = "App"

            app_name = meta.get("name", "uploaded").lower().replace(" ", "_")
            app_dir = f"/apps/{app_name}"

            # Create directory and write files
            os.makedirs(app_dir, exist_ok=True)
            with open(f"{app_dir}/app.py", "w") as f:
                f.write(app_code)
            with open(f"{app_dir}/metadata.json", "w") as f:
                json_mod.dump(meta, f)

            print(f"Uploaded app '{meta['name']}' to {app_dir}")

            # Refresh the launcher menu
            try:
                from system.scheduler import scheduler
                from system.launcher.app import Launcher
                for a in scheduler.apps:
                    if isinstance(a, Launcher):
                        a.update_menu()
                        print(f"Launcher refreshed — '{meta['name']}' should appear in menu")
                        break
            except Exception as e:
                print(f"Could not refresh launcher: {e}")
                print("Press Cancel/Back to return to menu and see the new app")

        except Exception as e:
            print(f"Upload error: {e}")
            import traceback
            traceback.print_exc()

    window._pyUploadApp = create_proxy(_upload_app)

    def _bridge_welcome(mac_str):
        """Called from JS when bridge assigns us a MAC address."""
        print(f"[bridge] Connected — MAC: {mac_str}")

    window._pyBridgeWelcome = create_proxy(_bridge_welcome)

    def _settings_reload():
        """Force the settings module to re-read from localStorage and notify apps."""
        try:
            import settings
            old_pattern = settings.get("pattern", "rainbow")
            old_enabled = settings.get("pattern_generator_enabled", True)

            settings._settings = None
            settings._modified = False
            settings.load()

            new_pattern = settings.get("pattern", "rainbow")
            new_enabled = settings.get("pattern_generator_enabled", True)

            # Emit events if pattern-related settings changed
            from system.eventbus import eventbus
            if new_pattern != old_pattern:
                from system.patterndisplay.events import PatternReload
                eventbus.emit(PatternReload())
                print(f"[settings] Pattern changed: {old_pattern} -> {new_pattern}")
            if new_enabled != old_enabled:
                from system.patterndisplay.events import PatternEnable, PatternDisable
                eventbus.emit(PatternEnable() if new_enabled else PatternDisable())
                print(f"[settings] Pattern {'enabled' if new_enabled else 'disabled'}")
        except Exception as e:
            print(f"Settings reload error: {e}")

    window._pySettingsReload = create_proxy(_settings_reload)

    def _settings_get_all():
        """Return all current settings as JSON string."""
        import json as json_mod
        try:
            import settings
            if settings._settings is None:
                settings.load()
            return json_mod.dumps(settings._settings)
        except Exception:
            return "{}"

    window._pySettingsGetAll = create_proxy(_settings_get_all)


async def start_tildagon_os():
    _install_error_hooks()
    _install_console_redirect()

    _set_loading_status("Patching MicroPython APIs...")

    # Fix up differences between MicroPython and PyScript
    monkey_patch_time()
    monkey_patch_ustruct()
    monkey_patch_thread()
    monkey_patch_gc()
    monkey_patch_utime()
    monkey_patch_ntptime()
    monkey_patch_uos()
    monkey_patch_ubinascii()
    monkey_patch_display()
    monkey_patch_machine()
    monkey_patch_tildagon()
    monkey_patch_neopixel()
    monkey_patch_ePin()
    monkey_patch_sys()
    monkey_patch_network()
    monkey_patch_tildagon_helpers()
    monkey_patch_micropython()

    _set_loading_status("Installing HTTP support...")
    await monkey_patch_http()

    _set_loading_status("Setting up filesystem...")
    patch_filesystem()

    _set_loading_status("Loading network modules...")
    monkey_patch_espnow()
    monkey_patch_mqtt()
    monkey_patch_usb_serial()
    _register_js_bridge()

    # Schedule auto-launch if ?app= query param is present
    _schedule_auto_launch()

    document.addEventListener("keydown", on_key_down)

    _set_loading_status("Setting up hexpansion emulation...")
    from hexpansion_emulator import monkey_patch_hexpansion_manager, register_js_bridge as _hex_register
    monkey_patch_hexpansion_manager()

    _set_loading_status("Starting TildagonOS...")
    import main
    # Everything gets started on the import above

    # Register hexpansion JS bridge (after main so scheduler exists)
    _hex_register()

    # Monkey-patch launcher to save last-launched app to localStorage
    _patch_launcher_for_remember()

    # Close loading dialog
    try:
        from js import window
        window.emulatorReady()
    except Exception:
        pass

    print("Emulator ready")


def _patch_launcher_for_remember():
    """Wrap the launcher's launch() to save the app name to localStorage."""
    from js import window

    try:
        from system.launcher.app import Launcher
        original_launch = Launcher.launch

        def _remembering_launch(self, item):
            try:
                # Only remember user apps (ones with a "folder" key), not core apps
                name = item.get("folder", "")
                if name:
                    window.localStorage.setItem("tildagon_last_app", name.lower())
            except Exception:
                pass
            return original_launch(self, item)

        Launcher.launch = _remembering_launch
    except Exception as e:
        print(f"Failed to patch launcher for auto-remember: {e}")


def _schedule_auto_launch():
    """If ?app=name is in the URL or localStorage has a last app, auto-launch it after boot."""
    from js import window
    params = window.URLSearchParams.new(window.location.search)
    app_name = params.get("app")
    if not app_name:
        # Fall back to last-launched app from localStorage
        try:
            app_name = window.localStorage.getItem("tildagon_last_app")
        except Exception:
            pass
    if not app_name:
        return

    print(f"Auto-launch requested: {app_name}")

    async def _do_auto_launch():
        # Wait for scheduler and launcher to be ready
        await asyncio.sleep(0.5)

        from system.scheduler import scheduler
        from system.launcher.app import Launcher

        # Find the launcher instance
        launcher = None
        for a in scheduler.apps:
            if isinstance(a, Launcher):
                launcher = a
                break

        if launcher is None:
            print("Auto-launch failed: launcher not found")
            return

        # Find matching app in menu items
        for item in launcher.menu_items:
            if item["name"].lower() == app_name.lower() or item.get("folder", "").lower() == app_name.lower():
                print(f"Auto-launching: {item['name']}")
                # Save to localStorage so reloads return to this app
                try:
                    window.localStorage.setItem("tildagon_last_app", app_name.lower())
                except Exception:
                    pass
                launcher.launch(item)
                return

        print(f"Auto-launch failed: no app matching '{app_name}'")
        # Clear stale localStorage entry
        try:
            window.localStorage.removeItem("tildagon_last_app")
        except Exception:
            pass

    asyncio.ensure_future(_do_auto_launch())


async def main():
    _ = await asyncio.gather(badge())


asyncio.ensure_future(main())
