# Fake USB serial module for the web emulator.
# The Tildagon has two USB-C ports:
#   - USB In  (device mode): connects to host PC for REPL/data
#   - USB Out (host mode):   connects to USB peripherals
#
# Each port gets its own serial channel routed through the WebSocket
# bridge relay.  When the bridge is started with --serial-in or
# --serial-out, data reaches a real serial port on the host.
#
# Usage from badge apps:
#   from usb_serial import USBSerial
#   host = USBSerial("in")     # talk to the host PC
#   device = USBSerial("out")  # talk to a connected USB device
#   host.write(b"hello host")
#   data = device.read(10)
#
# machine.UART(0) is aliased to USBSerial("in") (the REPL port).
import asyncio
import sys


def _b64encode(data):
    import base64
    return base64.b64encode(data).decode("ascii")


def _b64decode(data):
    import base64
    return base64.b64decode(data)


class USBSerial:
    """Bidirectional serial channel over the WebSocket bridge.

    port_name selects which USB port:
      "in"  — USB input (device mode, connects to host PC)
      "out" — USB output (host mode, connects to USB peripherals)
    """

    _instances = {}  # port_name -> instance

    def __new__(cls, port_name="in", **kwargs):
        port_name = str(port_name)
        if port_name not in cls._instances:
            inst = super().__new__(cls)
            inst._initialised = False
            cls._instances[port_name] = inst
        return cls._instances[port_name]

    def __init__(self, port_name="in", baudrate=115200, **kwargs):
        if self._initialised:
            return
        self._initialised = True
        self._port_name = str(port_name)
        self._baudrate = baudrate
        self._buf = bytearray()
        self._recv_queue = asyncio.Queue()
        self._callback_registered = False
        self._connected = False
        self._register_callback()

    # -- connection --------------------------------------------------------

    def init(self, baudrate=None, **kwargs):
        if baudrate is not None:
            self._baudrate = baudrate

    def deinit(self):
        self._connected = False

    def isconnected(self):
        try:
            from js import window
            return bool(window.tildagonBridge.isConnected())
        except Exception:
            return False

    # -- write -------------------------------------------------------------

    def write(self, data):
        """Send data over the serial bridge. Returns number of bytes sent."""
        if isinstance(data, str):
            data = data.encode()
        b64 = _b64encode(data)
        try:
            from js import window
            window.tildagonBridge.serialSend(self._port_name, b64)
            return len(data)
        except Exception as e:
            print(f"[usb_serial:{self._port_name}] write failed: {e}")
            return 0

    # -- read --------------------------------------------------------------

    def read(self, nbytes=None):
        """Read up to nbytes from the buffer. Returns bytes or None."""
        self._drain_queue()
        if not self._buf:
            return None
        if nbytes is None:
            out = bytes(self._buf)
            self._buf.clear()
            return out
        out = bytes(self._buf[:nbytes])
        del self._buf[:nbytes]
        return out if out else None

    def readline(self):
        """Read until newline or end of buffer."""
        self._drain_queue()
        idx = self._buf.find(b"\n")
        if idx < 0:
            return None
        out = bytes(self._buf[:idx + 1])
        del self._buf[:idx + 1]
        return out

    def readinto(self, buf):
        """Read into a pre-allocated buffer. Returns count or None."""
        data = self.read(len(buf))
        if data is None:
            return None
        n = len(data)
        buf[:n] = data
        return n

    def any(self):
        """Return the number of bytes available to read."""
        self._drain_queue()
        return len(self._buf)

    # -- async read --------------------------------------------------------

    async def aread(self, nbytes=None, timeout=1.0):
        """Async read — waits for data if buffer is empty."""
        self._drain_queue()
        if not self._buf:
            try:
                chunk = await asyncio.wait_for(self._recv_queue.get(), timeout=timeout)
                self._buf.extend(chunk)
            except asyncio.TimeoutError:
                return None
        return self.read(nbytes)

    # -- internals ---------------------------------------------------------

    def _drain_queue(self):
        """Move all queued chunks into the read buffer."""
        while True:
            try:
                chunk = self._recv_queue.get_nowait()
                self._buf.extend(chunk)
            except asyncio.QueueEmpty:
                break

    def _register_callback(self):
        """Register JS callback to receive serial data from bridge."""
        try:
            from js import window
            from pyodide.ffi import create_proxy

            port = self._port_name

            def _on_serial(data_b64_js):
                data = _b64decode(str(data_b64_js))
                try:
                    self._recv_queue.put_nowait(data)
                except asyncio.QueueFull:
                    pass

            window.tildagonBridge.setSerialCallback(port, create_proxy(_on_serial))
            self._callback_registered = True
            self._connected = True
        except Exception as e:
            print(f"[usb_serial:{self._port_name}] Could not register callback: {e}")


class FakeUART:
    """Drop-in for machine.UART.

    UART(0) routes to USBSerial("in") — the USB device/REPL port.
    UART(1) routes to USBSerial("out") — the USB host port.
    Other IDs are silent no-ops.
    """

    _UART_MAP = {0: "in", 1: "out"}

    def __new__(cls, id=0, *args, **kwargs):
        port_name = cls._UART_MAP.get(id)
        if port_name is not None:
            return USBSerial(port_name)
        # Other UARTs: return a dummy
        inst = object.__new__(cls)
        inst._id = id
        return inst

    def __init__(self, id=0, baudrate=115200, **kwargs):
        port_name = self._UART_MAP.get(id)
        if port_name is not None:
            # __new__ already returned a USBSerial, init handled there
            return
        self._baudrate = baudrate

    def write(self, data):
        return len(data) if data else 0

    def read(self, n=None):
        return b""

    def readline(self):
        return None

    def readinto(self, buf):
        return None

    def any(self):
        return 0

    def init(self, **kwargs):
        pass

    def deinit(self):
        pass
