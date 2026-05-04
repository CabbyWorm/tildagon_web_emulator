#!/usr/bin/env python3
"""Hexpansion Bridge Device Script.

Run this on a Tildagon badge (or any ESP32 with I2C) to bridge
hexpansion hardware to the web emulator via USB serial.

Usage:
    # Copy to badge and run:
    mpremote connect /dev/cu.usbmodem* cp hexpansion_bridge_device.py :bridge.py
    mpremote connect /dev/cu.usbmodem* exec "import bridge"

    # Or run directly:
    mpremote connect /dev/cu.usbmodem* run hexpansion_bridge_device.py

    # Then connect from the emulator's WebSerial panel.

Protocol (JSON over serial, newline-delimited):
    Request:  {"cmd": "scan", "port": 1}
    Response: {"ok": true, "result": [80, 87]}

    Request:  {"cmd": "read_header", "port": 1}
    Response: {"ok": true, "header": {"friendly_name": "...", "vid": 51829, ...}}

    Request:  {"cmd": "read_app", "port": 1}
    Response: {"ok": true, "source": "import app\\n..."}

    Request:  {"cmd": "list_ports"}
    Response: {"ok": true, "ports": {1: {"inserted": true, "name": "FOO"}, ...}}

    Request:  {"cmd": "pin_read", "port": 1, "pin": 0, "type": "hs"}
    Response: {"ok": true, "value": 1}

    Request:  {"cmd": "pin_write", "port": 1, "pin": 0, "type": "hs", "value": 1}
    Response: {"ok": true}

    Request:  {"cmd": "i2c_raw", "port": 1, "addr": 80, "write": [0,0], "read": 32}
    Response: {"ok": true, "data": [84,72,69,88,...]}
"""
import sys
import json
import time

# Detect environment
_is_micropython = sys.implementation.name == "micropython"

if _is_micropython:
    from machine import I2C
    from system.hexpansion.config import HexpansionConfig
    from system.hexpansion.util import detect_eeprom_addr, read_hexpansion_header
    import os


def _respond(data):
    """Send a JSON response over stdout."""
    print(json.dumps(data))


def _error(msg):
    """Send an error response."""
    _respond({"ok": False, "error": msg})


def _scan_port(port):
    """Scan I2C bus on a port for EEPROM devices."""
    try:
        i2c = I2C(port)
        devices = i2c.scan()
        return devices
    except Exception as e:
        return []


def _read_header(port):
    """Read hexpansion header from a port."""
    try:
        i2c = I2C(port)
        addr, addr_len = detect_eeprom_addr(i2c)
        if addr is None:
            return None

        header = read_hexpansion_header(i2c, addr, addr_len=addr_len)
        if header is None:
            return None

        return {
            "friendly_name": header.friendly_name,
            "vid": header.vid,
            "pid": header.pid,
            "unique_id": header.unique_id,
            "fs_offset": header.fs_offset,
            "eeprom_page_size": header.eeprom_page_size,
            "eeprom_total_size": header.eeprom_total_size,
        }
    except Exception as e:
        return None


def _read_app(port):
    """Read the app.py from a mounted hexpansion filesystem."""
    mountpoint = f"/hexpansion_{port}"
    app_path = f"{mountpoint}/app.py"

    # Check if already mounted
    try:
        files = os.listdir(mountpoint)
        if "app.py" in files:
            with open(app_path, "r") as f:
                return f.read()
    except OSError:
        pass

    # Try to mount it ourselves
    try:
        from system.hexpansion.util import get_hexpansion_block_devices
        import vfs

        i2c = I2C(port)
        addr, addr_len = detect_eeprom_addr(i2c)
        if addr is None:
            return None

        header = read_hexpansion_header(i2c, addr, addr_len=addr_len)
        if header is None:
            return None

        eep, partition = get_hexpansion_block_devices(i2c, header, addr, addr_len=addr_len)

        try:
            vfs.mount(partition, mountpoint)
        except OSError:
            # Already mounted
            pass

        try:
            with open(app_path, "r") as f:
                source = f.read()
            return source
        except OSError:
            return None
        finally:
            try:
                vfs.umount(mountpoint)
            except Exception:
                pass
    except Exception as e:
        return None


def _list_ports():
    """Scan all 6 ports for inserted hexpansions."""
    result = {}
    for port in range(1, 7):
        devices = _scan_port(port)
        inserted = len(devices) > 0
        header = None
        if inserted:
            header = _read_header(port)

        result[port] = {
            "inserted": inserted,
            "devices": devices,
            "name": header["friendly_name"] if header else None,
            "header": header,
        }
    return result


def _pin_read(port, pin_idx, pin_type="hs"):
    """Read a pin value on a hexpansion port."""
    try:
        config = HexpansionConfig(port)
        if pin_type == "hs":
            return config.pin[pin_idx].value()
        else:
            return config.ls_pin[pin_idx].value()
    except Exception as e:
        return None


def _pin_write(port, pin_idx, value, pin_type="hs"):
    """Write a pin value on a hexpansion port."""
    try:
        config = HexpansionConfig(port)
        if pin_type == "hs":
            config.pin[pin_idx].value(value)
        else:
            config.ls_pin[pin_idx].value(value)
        return True
    except Exception as e:
        return False


def _i2c_raw(port, addr, write_data=None, read_len=0):
    """Raw I2C read/write on a port."""
    try:
        i2c = I2C(port)
        if write_data:
            i2c.writeto(addr, bytes(write_data))
        if read_len > 0:
            return list(i2c.readfrom(addr, read_len))
        return []
    except Exception as e:
        return None


def handle_command(line):
    """Process a single JSON command line."""
    try:
        cmd = json.loads(line.strip())
    except (ValueError, json.JSONDecodeError):
        _error("Invalid JSON")
        return

    op = cmd.get("cmd")
    port = cmd.get("port")

    if op == "scan":
        devices = _scan_port(port)
        _respond({"ok": True, "result": devices})

    elif op == "read_header":
        header = _read_header(port)
        if header:
            _respond({"ok": True, "header": header})
        else:
            _error(f"No hexpansion header on port {port}")

    elif op == "read_app":
        source = _read_app(port)
        if source:
            _respond({"ok": True, "source": source})
        else:
            _error(f"No app found on port {port}")

    elif op == "list_ports":
        result = _list_ports()
        _respond({"ok": True, "ports": result})

    elif op == "pin_read":
        value = _pin_read(port, cmd.get("pin", 0), cmd.get("type", "hs"))
        if value is not None:
            _respond({"ok": True, "value": value})
        else:
            _error("Pin read failed")

    elif op == "pin_write":
        ok = _pin_write(port, cmd.get("pin", 0), cmd.get("value", 0), cmd.get("type", "hs"))
        _respond({"ok": ok})

    elif op == "i2c_raw":
        data = _i2c_raw(port, cmd.get("addr", 0x50), cmd.get("write"), cmd.get("read", 0))
        if data is not None:
            _respond({"ok": True, "data": data})
        else:
            _error("I2C operation failed")

    elif op == "ping":
        _respond({"ok": True, "device": "tildagon", "version": "1.0"})

    else:
        _error(f"Unknown command: {op}")


def main_loop():
    """Read JSON commands from stdin and respond on stdout."""
    print(json.dumps({"ok": True, "type": "ready", "device": "tildagon-bridge"}))

    while True:
        try:
            line = sys.stdin.readline()
            if not line:
                time.sleep(0.01)
                continue
            line = line.strip()
            if line:
                handle_command(line)
        except KeyboardInterrupt:
            break
        except Exception as e:
            _error(str(e))


if __name__ == "__main__" or _is_micropython:
    main_loop()
