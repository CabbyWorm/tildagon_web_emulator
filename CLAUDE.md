# CLAUDE.md

Guidance for AI assistants (and humans) working on this repo. Everything here also applies to manual development.

## Project Overview

Browser-based emulator for the [Tildagon badge](https://tildagon.badge.emfcamp.org/) (EMF Camp 2024). Runs real badge firmware (`badge-2024-software`) in the browser via PyScript/Pyodide, with monkey-patched MicroPython APIs replaced by browser equivalents.

No build step — this is a static site served directly.

## Quick Start

```bash
# One-time: clone badge firmware at repo root
git clone https://github.com/emfcamp/badge-2024-software

# Serve on http://localhost:8000
python3 ./serve.py
```

The `badge-2024-software/` directory must exist at the repo root (it's gitignored). The deploy workflow checks it out automatically.

## File Map

| File | Role |
|------|------|
| `index.html` | Badge UI: 240x240 screen canvas, 12 LED canvases, 6 buttons (A-F). All positioned absolutely over `background.png`. |
| `pyscript_main.py` | **Core emulator.** Entry point. Contains `FakeCtx` (ctx drawing API -> Canvas 2D), all `monkey_patch_*` functions, button/keyboard handlers, and the async boot sequence. |
| `pyscript.toml` | Maps badge firmware files into PyScript's virtual filesystem. **Edit this when adding support for new badge modules.** |
| `leds.py` | Fake `leds` C-extension module (set_rgb, set_hsv, etc.) |
| `sys_display.py` | Fake `sys_display` C-extension module |
| `sys_colors.py` | HSV/RGB color conversion (replaces badge's C-extension) |
| `async_helpers.py` | Replaces MicroPython's `threadsafe.Message` with asyncio equivalent |
| `serve.py` | Dev server with CORS headers |
| `coi-serviceworker.js` | SharedArrayBuffer CORS workaround for GitHub Pages |
| `background.png` | Badge PCB background image |
| `.github/workflows/deploy.yml` | Auto-deploys `main` to GitHub Pages |

## Architecture & Boot Sequence

```
index.html
  -> loads PyScript (2024.1.1)
  -> runs pyscript_main.py
  -> main() -> badge() -> start_tildagon_os()
    -> monkey_patch_time()         # adds ticks_us, ticks_ms, etc.
    -> monkey_patch_display()      # FakeDisplay with FakeCtx
    -> monkey_patch_machine()      # FakePin, FakeI2C, FakeSPI
    -> monkey_patch_tildagon()     # fake tildagon module
    -> monkey_patch_neopixel()     # FakeNeoPixel -> renders to LED canvases
    -> monkey_patch_ePin()         # fake egpio module
    -> monkey_patch_sys()          # adds sys.print_exception
    -> monkey_patch_network()      # fake WLAN
    -> monkey_patch_tildagon_helpers()  # fake wifi helpers
    -> monkey_patch_micropython()  # fake micropython.const, sets sys.implementation.name
    -> await monkey_patch_http()   # installs pyodide-http + requests, adds CORS proxy
    -> patch_filesystem()          # creates /apps and /backgrounds dirs
    -> import main                 # imports badge firmware entry point
```

**Patching order matters.** `monkey_patch_http()` is async and must complete before `patch_filesystem()`. All other patches must run before `import main`.

## How Monkey Patching Works

Each `monkey_patch_*` function creates a fake class/module and injects it into `sys.modules` before the badge firmware is imported. The fakes implement just enough of the real hardware API to run badge apps in the browser.

Key fake: `FakeCtx` translates the badge's `ctx` drawing API (240x240 coordinate system, origin at center) to HTML Canvas 2D calls. Coordinate transform: `web_x = (badge_x + translate_x + 120) * scale + border`.

## Keyboard Mapping

| Key | Badge Button | Action |
|-----|-------------|--------|
| Arrow Up | A | UP |
| Arrow Down | D | DOWN |
| Arrow Left | E | LEFT |
| Arrow Right | B | RIGHT |
| Enter | C | CONFIRM |
| Escape | F | CANCEL |

All buttons are accessible via keyboard. On-screen buttons also work (labelled with action).

## Common Tasks

### Adding support for a new badge module
1. Check if the module needs a fake (hardware-dependent) or can run as-is
2. If it runs as-is: add a file mapping in `pyscript.toml` under `[files]`
3. If it needs a fake: create the fake in `pyscript_main.py` (or a new file), inject into `sys.modules`, and add to `start_tildagon_os()` before `import main`

### Adding a user app to the emulator
1. Create `apps/<name>/app.py` and `apps/<name>/metadata.json`
2. Add file mappings to `pyscript.toml` under `[files]`:
   ```toml
   "./apps/<name>/app.py" = "apps/<name>/app.py"
   "./apps/<name>/metadata.json" = "apps/<name>/metadata.json"
   ```
3. Reload the page — the app appears in the launcher menu

### Adding a new FakeCtx drawing method
Add the method to the `FakeCtx` class in `pyscript_main.py`. Use `self._x_to_web()` / `self._y_to_web()` for coordinate transforms. All methods return `self` for chaining (FakeCtx is mutable, not clone-based). Use `self._scale` and `self._border` (underscore prefix) to avoid shadowing the `ctx.scale()` method. Check the [ctx API docs](https://ctx.graphics/) for the expected signature.

### Testing changes
Run `python3 ./serve.py` and open http://localhost:8000 in a browser. The emulator loads slowly (~15-20s for PyScript bootstrapping + micropip installs). Errors from app crashes are displayed in the `#errors` div below the badge — readable via `rodney text "#errors"`.

Cache-busting is built in: `index.html` appends `Date.now()` to pyscript.toml and pyscript_main.py URLs, and `serve.py` sends `Cache-Control: no-cache` headers. A simple page reload picks up code changes.

### Testing IMU via rodney

The emulator exposes `window.tildagonIMU` for programmatic IMU control from JavaScript. Use with rodney:

```bash
# Set accelerometer (m/s^2) — x, y, z
rodney js "tildagonIMU.setAccel(0, -6.9, 6.9)"    # tilt left

# Set gyroscope (deg/s)
rodney js "tildagonIMU.setGyro(0, 0, 100)"         # spinning on z-axis

# Read current values
rodney js "JSON.stringify(tildagonIMU.getAccel())"  # {"x":0,"y":-6.9,"z":6.9}

# Apply presets: flat, tiltLeft, tiltRight, tiltForward, tiltBack, faceDown, shake
rodney js "tildagonIMU.preset('tiltRight')"
rodney js "tildagonIMU.preset('shake')"             # 1s random shake

# Shake with custom duration (ms) and intensity (m/s^2)
rodney js "tildagonIMU.shake(2000, 20)"

# Play a scripted sequence of frames (50ms apart by default)
rodney js "tildagonIMU.sequence([{acc:{x:0,y:0,z:9.81}},{acc:{x:5,y:0,z:7}},{acc:{x:-5,y:0,z:7}},{acc:{x:0,y:0,z:9.81}}], 100)"

# Stop any running shake/sequence
rodney js "tildagonIMU.stop()"

# Set step counter and pressure/temperature
rodney js "tildagonIMU.setSteps(42)"
rodney js "tildagonIMU.setPressure(101325, 22.5)"
```

The UI also has an "IMU Controls" collapsible panel with sliders and preset buttons. Sliders and the JS API stay in sync bidirectionally.

### Testing other hardware via rodney

```bash
# WiFi: toggle connected state
rodney js "tildagonWifi.setConnected(false)"
rodney js "tildagonWifi.isConnected()"

# Battery: set voltage (3.0-4.2V range)
rodney js "tildagonBattery.setVoltage(3.2)"
rodney js "tildagonBattery.getVoltage()"

# Hexpansion ports: insert/remove (ports 1-6)
rodney js "tildagonHex.insert(1)"
rodney js "tildagonHex.remove(1)"
rodney js "tildagonHex.toggle(3)"
rodney js "JSON.stringify(tildagonHex.getState())"
```

The UI has collapsible panels for WiFi (toggle), Battery (slider + presets), Hexpansion Ports (insert/remove buttons), and an LED Inspector that shows the current color of all 12 LEDs.

### JS-Python bridge architecture

PyScript 2024.1.1 does NOT expose the interpreter as a JS global. The emulator uses:
- **Pull model** (JS→Python state): Python fakes read from `js.window.tildagonXxx` on each call
- **Push model** (Python→JS state): `NeoPixel.write()` sets `window._ledState` as JSON
- **Proxy model** (JS→Python events): `create_proxy()` registers `window._pyHexEvent` callable

Do NOT attempt to use `_getInterpreter().runPython(...)` — it will silently fail.

## Known Limitations & Gotchas

- **FakeCtx uses Canvas2D** which approximates the badge's ctx drawing. `text_width()` uses `measureText()` (reasonable but not pixel-exact). Font rendering uses browser sans-serif, not the badge's bitmap font.
- **CORS proxy for requests.** HTTP requests are rewritten through `api.codetabs.com` proxy. This is fragile and may break.
- **No `__init__.py` files** needed for the emulator's own modules -- PyScript handles them differently.
- **PyScript version is pinned** to `2024.1.1` in `index.html`.
- **LED indexing in FakeNeoPixel** uses `item - 1` (1-indexed from badge API to 0-indexed array).
- **`sys_display.get_mode()`** references `osd` before it's defined as a module-level variable -- works because it's called at runtime, not import time.
- **`self._scale` not `self.scale`** in FakeCtx — `scale` is a method name so the attribute uses underscore prefix.

## Deployment

When GitHub Pages is enabled on the repo, pushes to `main` auto-deploy via `.github/workflows/deploy.yml`. The workflow clones `badge-2024-software` into the build as a subpath, since it's gitignored locally.

## Fonts & Licensing

The repo bundles `fonts/Beon-Regular.woff2` (Camp Font 1) under SIL OFL 1.1 — see `fonts/License-OFL.txt` and `fonts/Beon-FONTLOG.md`. Camp Fonts 2 and 3 (Saira Stencil One, Questrial) are loaded from Google Fonts. Other fonts (Arimo, Roboto, Cousine, Tinos, Comic Neue) come from Google Fonts as well.
