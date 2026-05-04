"""Hexpansion emulation for the web emulator.

Provides:
- VirtualEEPROM: in-memory EEPROM with I2C-compatible interface
- HexpansionPortManager: per-port state (header config, app source, bridge mode)
- monkey_patch_hexpansion_manager(): wraps the firmware's HexpansionManagerApp
  to use virtual hexpansions instead of real I2C hardware

Two modes per port:
1. Virtual (default): configurable header + uploadable app code
2. WebSerial bridge: forward I2C to real hardware via Web Serial API
"""
import os
import sys
import struct


# ---------------------------------------------------------------------------
# Virtual EEPROM
# ---------------------------------------------------------------------------

class VirtualEEPROM:
    """In-memory EEPROM that responds to I2C-style reads and writes.

    Simulates a standard I2C EEPROM (e.g. 24C512) with:
    - Internal address pointer (set via writeto)
    - Sequential reads from current pointer
    - Page writes via writevto
    """

    def __init__(self, size=65536, base_addr=0x50):
        self.size = size
        self.base_addr = base_addr
        self.data = bytearray(size)
        self._addr_ptr = 0  # internal address pointer

    def write_header(self, header_bytes):
        """Write a 32-byte hexpansion header at offset 0."""
        self.data[0:len(header_bytes)] = header_bytes

    def set_addr(self, addr_bytes):
        """Set the internal address pointer from address bytes."""
        if len(addr_bytes) == 2:
            self._addr_ptr = (addr_bytes[0] << 8) | addr_bytes[1]
        elif len(addr_bytes) == 1:
            self._addr_ptr = addr_bytes[0]
        self._addr_ptr = min(self._addr_ptr, self.size - 1)

    def read(self, nbytes):
        """Read nbytes from current address pointer, advancing it."""
        start = self._addr_ptr
        end = min(start + nbytes, self.size)
        result = bytes(self.data[start:end])
        # Pad if we hit the end
        if len(result) < nbytes:
            result += b'\xff' * (nbytes - len(result))
        self._addr_ptr = end % self.size
        return result

    def read_into(self, buf):
        """Read into a buffer from current address pointer.

        buf may be a bytearray or a memoryview slice.
        """
        nbytes = len(buf)
        start = self._addr_ptr
        for i in range(nbytes):
            pos = (start + i) % self.size
            buf[i] = self.data[pos]
        self._addr_ptr = (start + nbytes) % self.size

    def write(self, addr, data):
        """Write data at a specific address."""
        end = min(addr + len(data), self.size)
        self.data[addr:end] = data[:end - addr]


def build_header_bytes(
    friendly_name="VIRTUAL",
    vid=0xCA75,
    pid=0x0001,
    unique_id=0,
    fs_offset=64,
    eeprom_page_size=64,
    eeprom_total_size=65536,
):
    """Build a 32-byte hexpansion header with valid checksum."""
    # Pad friendly_name to 9 bytes (NUL-terminated)
    name_bytes = friendly_name.encode('ascii')[:8]
    name_bytes = name_bytes + b'\x00' * (9 - len(name_bytes))

    header_format = "<4s4sHHIHHH9s"
    b = struct.pack(
        header_format,
        b"THEX",
        b"2024",
        fs_offset,
        eeprom_page_size,
        eeprom_total_size,
        vid,
        pid,
        unique_id,
        name_bytes,
    )
    # XOR checksum over bytes 1..30
    checksum = 0x55
    for byte in b[1:]:
        checksum ^= byte
    return b + bytes([checksum])


# ---------------------------------------------------------------------------
# Port Manager
# ---------------------------------------------------------------------------

# Per-port state: header config, app source, virtual EEPROM, mode
_ports = {}

# Default header config for new virtual hexpansions
_DEFAULT_HEADER = {
    "friendly_name": "VIRTUAL",
    "vid": 0xCA75,
    "pid": 0x0001,
    "unique_id": 0,
    "fs_offset": 64,
    "eeprom_page_size": 64,
    "eeprom_total_size": 65536,
}

# Default hexpansion app source
_DEFAULT_APP = '''import app
import asyncio
from system.hexpansion.events import HexpansionInsertionEvent, HexpansionRemovalEvent
from system.eventbus import eventbus


class HexpansionApp(app.App):
    """Default virtual hexpansion app."""

    def __init__(self, config=None):
        self.config = config
        super().__init__()
        if config:
            print(f"Virtual hexpansion app started on port {config.port}")

    def draw(self, ctx):
        ctx.save()
        ctx.rgb(0, 0, 0).rectangle(-120, -120, 240, 240).fill()
        ctx.rgb(0.4, 1.0, 0.4)
        ctx.font_size = 20
        ctx.text_align = ctx.CENTER
        ctx.text_baseline = ctx.MIDDLE
        port = self.config.port if self.config else "?"
        ctx.move_to(0, -10).text(f"Hexpansion Port {port}")
        ctx.font_size = 14
        ctx.rgb(0.6, 0.6, 0.6)
        ctx.move_to(0, 20).text("Virtual Device")
        ctx.restore()
        self.draw_overlays(ctx)

    def _handle_button(self, event):
        from events.input import BUTTON_TYPES
        if BUTTON_TYPES["CANCEL"] in event.button:
            self.minimise()


__app_export__ = HexpansionApp
'''


def get_port_state(port):
    """Get or create state for a port."""
    if port not in _ports:
        _ports[port] = {
            "header": dict(_DEFAULT_HEADER),
            "app_source": None,  # None = no app, use default if auto
            "eeprom": None,
            "mode": "virtual",  # "virtual" or "bridge"
            "inserted": False,
        }
    return _ports[port]


def configure_port(port, header_config=None, app_source=None):
    """Configure a virtual hexpansion port.

    Called from JS via the bridge when user edits port settings.
    """
    state = get_port_state(port)
    if header_config:
        state["header"].update(header_config)
    if app_source is not None:
        state["app_source"] = app_source


def get_virtual_eeprom(port):
    """Get or create a VirtualEEPROM for a port, populated with header."""
    state = get_port_state(port)
    if state["eeprom"] is None:
        hdr = state["header"]
        eeprom = VirtualEEPROM(
            size=hdr["eeprom_total_size"],
            base_addr=0x50,
        )
        eeprom.write_header(build_header_bytes(**hdr))
        state["eeprom"] = eeprom
    return state["eeprom"]


def setup_hexpansion_files(port, app_source=None):
    """Create the /hexpansion_N/ directory with app.py for a virtual hexpansion."""
    mountpoint = f"/hexpansion_{port}"
    os.makedirs(mountpoint, exist_ok=True)

    # Create __init__.py so the directory is a Python package
    # (needed for __import__("hexpansion_N.app") to work)
    init_path = f"{mountpoint}/__init__.py"
    if not os.path.exists(init_path):
        with open(init_path, "w") as f:
            f.write("")

    # Ensure "/" is in sys.path so the firmware's os.chdir("/") + import works
    if "/" not in sys.path:
        sys.path.insert(0, "/")

    source = app_source or get_port_state(port).get("app_source")
    if source:
        with open(f"{mountpoint}/app.py", "w") as f:
            f.write(source)
    else:
        # Write default app
        with open(f"{mountpoint}/app.py", "w") as f:
            f.write(_DEFAULT_APP)

    return mountpoint


def cleanup_hexpansion_files(port):
    """Remove hexpansion files on removal."""
    mountpoint = f"/hexpansion_{port}"
    try:
        for f in os.listdir(mountpoint):
            try:
                os.remove(f"{mountpoint}/{f}")
            except Exception:
                pass
        os.rmdir(mountpoint)
    except Exception:
        pass

    # Clean up sys.modules
    prefix = f"hexpansion_{port}"
    to_remove = [m for m in sys.modules if m.startswith(prefix)]
    for m in to_remove:
        del sys.modules[m]


# ---------------------------------------------------------------------------
# FakeI2C (port-aware)
# ---------------------------------------------------------------------------

class PortAwareI2C:
    """I2C fake that routes operations through VirtualEEPROM per port.

    When a hexpansion is inserted on a port, I2C operations on that port's
    bus are routed to the virtual EEPROM. Otherwise returns empty results.
    """

    IN = 1
    OUT = 3

    def __init__(self, port=-1, *args, **kwargs):
        self.port = port
        self._last_write_addr = None

    def _get_eeprom(self, addr=0x50):
        """Get the virtual EEPROM for this port, if any."""
        state = _ports.get(self.port)
        if state and state["inserted"]:
            eeprom = get_virtual_eeprom(self.port)
            if eeprom.base_addr == addr:
                return eeprom
        return None

    def scan(self):
        """Return I2C addresses present on this bus."""
        state = _ports.get(self.port)
        if state and state["inserted"]:
            eeprom = get_virtual_eeprom(self.port)
            return [eeprom.base_addr]
        return []

    def writeto(self, addr, data, stop=True):
        """Write data to an I2C device.

        For EEPROM: if data is 1-2 bytes, it sets the internal address pointer.
        If data is longer, it's address bytes + write data.
        """
        eeprom = self._get_eeprom(addr)
        if eeprom is None:
            return 0

        data = bytes(data)
        if len(data) <= 2:
            # Setting address pointer (or ACK poll with 1 byte)
            eeprom.set_addr(data)
        else:
            # Address bytes + data (2-byte addressing)
            write_addr = (data[0] << 8) | data[1]
            eeprom.write(write_addr, data[2:])
        return len(data)

    def writevto(self, addr, bufs, stop=True):
        """Write multiple buffers to an I2C device (MicroPython extension).

        Used by EEPROM driver: (addr_bytes, data_bytes)
        """
        eeprom = self._get_eeprom(addr)
        if eeprom is None:
            return 0

        # Concatenate all buffers
        combined = b""
        for b in bufs:
            combined += bytes(b)

        if len(combined) >= 2:
            write_addr = (combined[0] << 8) | combined[1]
            eeprom.write(write_addr, combined[2:])
        return len(combined)

    def readfrom(self, addr, nbytes, stop=True):
        """Read bytes from an I2C device."""
        eeprom = self._get_eeprom(addr)
        if eeprom is None:
            return b"\xff" * nbytes
        return eeprom.read(nbytes)

    def readfrom_into(self, addr, buf, stop=True):
        """Read into a buffer from an I2C device."""
        eeprom = self._get_eeprom(addr)
        if eeprom is None:
            for i in range(len(buf)):
                buf[i] = 0xFF
            return
        eeprom.read_into(buf)

    def writeto_mem(self, addr, memaddr, data, addrsize=8):
        """Write to a memory address on an I2C device."""
        eeprom = self._get_eeprom(addr)
        if eeprom is not None:
            eeprom.write(memaddr, bytes(data))
        return 0

    def readfrom_mem(self, addr, memaddr, nbytes, addrsize=8):
        """Read from a memory address on an I2C device."""
        eeprom = self._get_eeprom(addr)
        if eeprom is None:
            return b"\xff" * nbytes
        eeprom._addr_ptr = memaddr
        return eeprom.read(nbytes)

    def readfrom_mem_into(self, addr, memaddr, buf, addrsize=8):
        """Read from a memory address into a buffer."""
        eeprom = self._get_eeprom(addr)
        if eeprom is None:
            for i in range(len(buf)):
                buf[i] = 0xFF
            return
        eeprom._addr_ptr = memaddr
        eeprom.read_into(buf)


# ---------------------------------------------------------------------------
# Monkey-patch HexpansionManagerApp
# ---------------------------------------------------------------------------

def monkey_patch_hexpansion_manager():
    """Replace HexpansionManagerApp's insertion handler with emulator-aware version.

    Instead of going through I2C → EEPROM → LittleFS2 → mount, we:
    1. Read config from JS (or use defaults)
    2. Create /hexpansion_N/ directory with app files
    3. Set up the mountpoint
    4. Let the normal _launch_hexpansion_app() do the import
    """
    try:
        from system.hexpansion.app import HexpansionManagerApp
    except ImportError:
        print("[hexpansion] Could not import HexpansionManagerApp")
        return

    _original_insertion = HexpansionManagerApp.handle_hexpansion_insertion

    async def _emulator_handle_insertion(self, event):
        port = event.port
        print(f"[hexpansion] Emulator handling insertion on port {port}")

        # Load config from JS if available
        _load_port_config_from_js(port)

        state = get_port_state(port)
        state["inserted"] = True

        if state["mode"] == "bridge":
            # WebSerial bridge mode — try to read from real hardware
            success = await _bridge_handle_insertion(self, port)
            if not success:
                print(f"[hexpansion] Bridge mode failed for port {port}, falling back to virtual")
                state["mode"] = "virtual"

        if state["mode"] == "virtual":
            # Virtual mode — set up files and mountpoint
            header = state["header"]

            # Show notification
            name = header.get("friendly_name", "VIRTUAL")
            if name:
                try:
                    from system.notification.events import ShowNotificationEvent
                    from system.eventbus import eventbus
                    eventbus.emit(ShowNotificationEvent(message=name, port=port))
                except Exception:
                    pass

            # Create hexpansion directory with app files
            mountpoint = setup_hexpansion_files(port, state.get("app_source"))
            self.mountpoints[port] = mountpoint
            print(f"[hexpansion] Virtual hexpansion mounted at {mountpoint}")

            # Print header info
            print(f"[hexpansion] Header: name={name}, vid=0x{header.get('vid', 0):04X}, "
                  f"pid=0x{header.get('pid', 0):04X}")

            # Try to list files
            try:
                files = os.listdir(mountpoint)
                print(f"[hexpansion] Files: {files}")
            except Exception:
                pass

            # Launch the app
            if state.get("app_source") is not None or True:  # Always try to launch
                self._launch_hexpansion_app(port)

    HexpansionManagerApp.handle_hexpansion_insertion = _emulator_handle_insertion

    # Fix _stop_hexpansion_app to not mutate dict during iteration (CPython issue)
    _original_stop_app = HexpansionManagerApp._stop_hexpansion_app

    def _safe_stop_hexpansion_app(self, app, port):
        print(f"Trying to stop app: {app}")
        from system.scheduler.events import RequestStopAppEvent
        from system.eventbus import eventbus
        eventbus.emit(RequestStopAppEvent(app))
        del self.hexpansion_apps[port]
        # Clean up imported hexpansion modules (safe: build list first)
        mount = self.mountpoints.get(port, f"/hexpansion_{port}").lstrip("/")
        to_remove = [m for m in sys.modules if m.startswith(mount)]
        for m in to_remove:
            print(f"Deleting module: {m}")
            del sys.modules[m]

    HexpansionManagerApp._stop_hexpansion_app = _safe_stop_hexpansion_app

    # Also patch the removal handler to clean up virtual files
    _original_removal = HexpansionManagerApp.handle_hexpansion_removal

    async def _emulator_handle_removal(self, event):
        port = event.port

        # Stop app and clean up modules (from original handler)
        if port in self.hexpansion_apps:
            self._stop_hexpansion_app(self.hexpansion_apps[port], port)

        if port in self.mountpoints:
            print(f"[hexpansion] Unmounting {self.mountpoints[port]}")
            try:
                import vfs
                vfs.umount(self.mountpoints[port])
            except Exception:
                pass
            del self.mountpoints[port]

        # Clean up virtual state
        state = _ports.get(port)
        if state:
            state["inserted"] = False
            state["eeprom"] = None  # Reset EEPROM

        cleanup_hexpansion_files(port)

        # Reset pins
        try:
            from system.hexpansion.config import HexpansionConfig
            for ls in HexpansionConfig(port).ls_pin:
                ls.init(ls.IN)
                ls.irq()
            for hs in HexpansionConfig(port).pin:
                hs.init(hs.IN)
        except Exception:
            pass

        print(f"[hexpansion] Port {port} removed")

    HexpansionManagerApp.handle_hexpansion_removal = _emulator_handle_removal

    print("[hexpansion] HexpansionManagerApp patched for emulator")


def _load_port_config_from_js(port):
    """Load port configuration from JS window.tildagonHex.getPortConfig(port)."""
    try:
        from js import window
        config_js = window.tildagonHex.getPortConfig(port)
        if config_js:
            import json
            config = json.loads(str(config_js))
            header_config = {}
            for key in ("friendly_name", "vid", "pid", "unique_id",
                        "fs_offset", "eeprom_page_size", "eeprom_total_size"):
                if key in config:
                    header_config[key] = config[key]
            app_source = config.get("app_source")
            mode = config.get("mode", "virtual")

            state = get_port_state(port)
            state["header"].update(header_config)
            if app_source:
                state["app_source"] = app_source
            state["mode"] = mode
    except Exception as e:
        # JS bridge not available or no config — use defaults
        pass


async def _bridge_handle_insertion(manager, port):
    """Handle insertion in WebSerial bridge mode.

    Reads EEPROM header from real hardware via JS WebSerial bridge,
    then reads app files and sets up the virtual mount.
    """
    try:
        from js import window
        import json

        # Ask JS to read EEPROM header from connected device
        result_js = await window.tildagonSerial.readHexpansionHeader(port)
        if not result_js:
            print(f"[hexpansion-bridge] No response from device for port {port}")
            return False

        result = json.loads(str(result_js))
        if result.get("error"):
            print(f"[hexpansion-bridge] Error: {result['error']}")
            return False

        # Update port state with real header
        state = get_port_state(port)
        header_data = result.get("header", {})
        state["header"].update(header_data)

        print(f"[hexpansion-bridge] Read header from real device: "
              f"name={header_data.get('friendly_name')}, "
              f"vid=0x{header_data.get('vid', 0):04X}")

        # Try to read app source from device
        app_js = await window.tildagonSerial.readHexpansionApp(port)
        if app_js:
            app_data = json.loads(str(app_js))
            if app_data.get("source"):
                state["app_source"] = app_data["source"]
                print(f"[hexpansion-bridge] Loaded app from device ({len(state['app_source'])} bytes)")

        # Set up files and mount
        mountpoint = setup_hexpansion_files(port, state.get("app_source"))
        manager.mountpoints[port] = mountpoint
        manager._launch_hexpansion_app(port)

        return True
    except Exception as e:
        print(f"[hexpansion-bridge] Bridge error: {e}")
        return False


# ---------------------------------------------------------------------------
# JS Bridge registration
# ---------------------------------------------------------------------------

def register_js_bridge():
    """Register Python callables on window for JS to call."""
    from js import window
    from pyodide.ffi import create_proxy

    def _configure_hex_port(port, config_json):
        """Called from JS to configure a virtual hexpansion port."""
        import json
        try:
            config = json.loads(str(config_json))
            header_config = {}
            for key in ("friendly_name", "vid", "pid", "unique_id",
                        "fs_offset", "eeprom_page_size", "eeprom_total_size"):
                if key in config:
                    header_config[key] = config[key]
            configure_port(int(port), header_config, config.get("app_source"))
            print(f"[hexpansion] Port {int(port)} configured: {header_config.get('friendly_name', '?')}")
        except Exception as e:
            print(f"[hexpansion] Configure error: {e}")

    def _upload_hex_app(port, source):
        """Called from JS when user uploads a hexpansion app for a port."""
        try:
            p = int(port)
            src = str(source)
            state = get_port_state(p)
            state["app_source"] = src
            print(f"[hexpansion] App uploaded for port {p} ({len(src)} bytes)")

            # If already inserted, hot-reload the app
            if state["inserted"]:
                _hot_reload_hexpansion_app(p)
        except Exception as e:
            print(f"[hexpansion] Upload error: {e}")

    def _get_hex_port_info(port):
        """Return JSON info about a hexpansion port for the UI."""
        import json
        try:
            state = get_port_state(int(port))
            return json.dumps({
                "header": state["header"],
                "inserted": state["inserted"],
                "mode": state["mode"],
                "has_app": state["app_source"] is not None,
            })
        except Exception as e:
            return "{}"

    window._pyConfigureHexPort = create_proxy(_configure_hex_port)
    window._pyUploadHexApp = create_proxy(_upload_hex_app)
    window._pyGetHexPortInfo = create_proxy(_get_hex_port_info)

    print("[hexpansion] JS bridge registered")


def _hot_reload_hexpansion_app(port):
    """Hot-reload a hexpansion app without remove/insert cycle."""
    try:
        from system.scheduler import scheduler
        from system.hexpansion.app import HexpansionManagerApp

        # Find the hexpansion manager
        manager = None
        for a in scheduler.apps:
            if isinstance(a, HexpansionManagerApp):
                manager = a
                break

        if manager is None:
            print("[hexpansion] No HexpansionManagerApp found for hot reload")
            return

        # Stop existing app
        if port in manager.hexpansion_apps:
            manager._stop_hexpansion_app(manager.hexpansion_apps[port], port)

        # Clean up old modules
        cleanup_hexpansion_files(port)

        # Re-setup files and relaunch
        state = get_port_state(port)
        mountpoint = setup_hexpansion_files(port, state.get("app_source"))
        manager.mountpoints[port] = mountpoint
        manager._launch_hexpansion_app(port)

        print(f"[hexpansion] Hot-reloaded app on port {port}")
    except Exception as e:
        print(f"[hexpansion] Hot reload error: {e}")
        import traceback
        traceback.print_exc()
