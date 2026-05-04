# Fake aioespnow module for the web emulator.
# Routes ESP-NOW messages through the WebSocket bridge relay.
import asyncio
import sys

# Also register as plain 'espnow' since some code imports that directly
_BROADCAST_MAC = b"\xff\xff\xff\xff\xff\xff"


def _mac_bytes_to_str(mac_bytes):
    """Convert bytes MAC to colon-separated hex string."""
    return ":".join(f"{b:02x}" for b in mac_bytes)


def _mac_str_to_bytes(mac_str):
    """Convert colon-separated hex string to bytes MAC."""
    return bytes(int(x, 16) for x in mac_str.split(":"))


def _b64encode(data):
    import base64
    return base64.b64encode(data).decode("ascii")


def _b64decode(data):
    import base64
    return base64.b64decode(data)


class ESPNow:
    """Fake ESPNow compatible with MicroPython's espnow.ESPNow API."""

    MAX_DATA_LEN = 250
    ADDR_LEN = 6

    def __init__(self):
        self._active = False
        self._peers = {}  # mac_bytes -> {"lmk": None, "channel": 0, ...}
        self._recv_queue = asyncio.Queue()
        self._callback_registered = False

    def active(self, flag=None):
        if flag is None:
            return self._active
        self._active = bool(flag)
        if self._active and not self._callback_registered:
            self._register_callback()
        return self._active

    def _register_callback(self):
        """Register JS callback to push received messages into our queue."""
        try:
            from js import window
            from pyodide.ffi import create_proxy

            def _on_recv(from_mac_str, data_b64):
                if not self._active:
                    return
                mac = _mac_str_to_bytes(str(from_mac_str))
                data = _b64decode(str(data_b64))
                try:
                    self._recv_queue.put_nowait((mac, data))
                except asyncio.QueueFull:
                    pass

            window.tildagonBridge.setEspnowCallback(create_proxy(_on_recv))
            self._callback_registered = True
        except Exception as e:
            print(f"[espnow] Could not register bridge callback: {e}")

    def config(self, **kwargs):
        """Configure ESP-NOW parameters (no-op in emulator)."""
        pass

    def add_peer(self, mac, lmk=None, channel=0, ifidx=0, encrypt=False):
        if isinstance(mac, (bytes, bytearray)) and len(mac) == 6:
            self._peers[bytes(mac)] = {
                "lmk": lmk, "channel": channel,
                "ifidx": ifidx, "encrypt": encrypt,
            }
        else:
            raise ValueError("Invalid MAC address")

    def del_peer(self, mac):
        self._peers.pop(bytes(mac), None)

    def get_peer(self, mac):
        info = self._peers.get(bytes(mac))
        if info is None:
            raise OSError("Peer not found")
        return (mac, info["lmk"], info["channel"], info["ifidx"], info["encrypt"])

    def get_peers(self):
        return tuple(
            (mac, v["lmk"], v["channel"], v["ifidx"], v["encrypt"])
            for mac, v in self._peers.items()
        )

    def peers_table(self):
        return self.get_peers()

    def mod_peer(self, mac, lmk=None, channel=None, ifidx=None, encrypt=None):
        info = self._peers.get(bytes(mac))
        if info is None:
            raise OSError("Peer not found")
        if lmk is not None:
            info["lmk"] = lmk
        if channel is not None:
            info["channel"] = channel
        if ifidx is not None:
            info["ifidx"] = ifidx
        if encrypt is not None:
            info["encrypt"] = encrypt

    def send(self, mac, msg, sync=True):
        """Send a message to a peer or broadcast."""
        if not self._active:
            raise OSError("ESP-NOW not active")
        if isinstance(msg, str):
            msg = msg.encode()
        mac_str = _mac_bytes_to_str(mac)
        data_b64 = _b64encode(msg)
        try:
            from js import window
            return window.tildagonBridge.espnowSend(mac_str, data_b64)
        except Exception as e:
            print(f"[espnow] send failed: {e}")
            return False

    def recv(self, timeout_ms=None):
        """Synchronous receive — checks the JS queue."""
        try:
            from js import window
            msg = window.tildagonBridge.espnowRecv()
            if msg:
                mac = _mac_str_to_bytes(str(msg.from_mac))
                data = _b64decode(str(msg.data))
                return (mac, data)
        except Exception:
            pass
        return (None, None)

    async def arecv(self):
        """Async receive — waits for a message."""
        # First drain any JS-queued messages
        try:
            return self._recv_queue.get_nowait()
        except asyncio.QueueEmpty:
            pass
        # Wait with timeout
        try:
            return await asyncio.wait_for(self._recv_queue.get(), timeout=1.0)
        except asyncio.TimeoutError:
            return (None, None)

    def any(self):
        """Check if messages are available."""
        try:
            from js import window
            return int(window.tildagonBridge.espnowPending()) + self._recv_queue.qsize()
        except Exception:
            return self._recv_queue.qsize()

    def stats(self):
        return (0, 0, 0, 0, 0)

    def __iter__(self):
        return self

    def __next__(self):
        mac, msg = self.recv()
        if mac is None:
            raise StopIteration
        return mac, msg


class AIOESPNow(ESPNow):
    """Async-first ESP-NOW interface (matches aioespnow.AIOESPNow)."""

    def __aiter__(self):
        return self

    async def __anext__(self):
        mac, msg = await self.arecv()
        if mac is None:
            raise StopAsyncIteration
        return mac, msg

    async def asend(self, mac, msg, sync=True):
        return self.send(mac, msg, sync)
