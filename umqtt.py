# Fake umqtt module for the web emulator.
# Implements umqtt.simple.MQTTClient and umqtt.robust.MQTTClient APIs,
# routing messages through the WebSocket bridge relay (and optionally
# through to a real MQTT broker via bridge.py --mqtt).
import asyncio
import sys


class MQTTClient:
    """Drop-in replacement for umqtt.simple.MQTTClient.

    Publish/subscribe are routed through the JS tildagonBridge which relays
    via the WebSocket bridge server.  If the bridge is connected to a real
    MQTT broker (bridge.py --mqtt), messages reach the outside world too.
    """

    def __init__(self, client_id, server, port=0, user=None, password=None,
                 keepalive=0, ssl=False, ssl_params=None):
        self.client_id = client_id if isinstance(client_id, str) else client_id.decode()
        self.server = server
        self.port = port
        self.user = user
        self.password = password
        self.keepalive = keepalive
        self.ssl = ssl
        self.ssl_params = ssl_params or {}
        self._callback = None
        self._last_will = None
        self._subscriptions = set()  # topic patterns
        self._recv_queue = asyncio.Queue()
        self._callback_registered = False
        self._connected = False

    # -- connection --------------------------------------------------------

    def connect(self, clean_session=True):
        """Connect to the 'broker' (registers JS callback)."""
        if not self._callback_registered:
            self._register_callback()
        self._connected = True
        # Tell the bridge about our subscriptions (reconnect case)
        for topic in self._subscriptions:
            self._bridge_subscribe(topic)
        return 0

    def disconnect(self):
        self._connected = False

    def ping(self):
        pass

    # -- publish / subscribe -----------------------------------------------

    def set_callback(self, f):
        """Set the message callback: f(topic, msg) where both are bytes."""
        self._callback = f

    def set_last_will(self, topic, msg, retain=False, qos=0):
        self._last_will = (topic, msg, retain, qos)

    def publish(self, topic, msg, retain=False, qos=0):
        if isinstance(topic, bytes):
            topic = topic.decode()
        if isinstance(msg, bytes):
            msg = msg.decode("utf-8", "replace")
        try:
            from js import window
            window.tildagonBridge.mqttPublish(topic, msg)
        except Exception as e:
            print(f"[mqtt] publish failed: {e}")

    def subscribe(self, topic, qos=0):
        if isinstance(topic, bytes):
            topic = topic.decode()
        self._subscriptions.add(topic)
        self._bridge_subscribe(topic)

    # -- receive -----------------------------------------------------------

    def check_msg(self):
        """Non-blocking: process one queued message via callback."""
        try:
            topic, msg = self._recv_queue.get_nowait()
        except asyncio.QueueEmpty:
            return None
        if self._callback:
            self._callback(topic, msg)
        return None

    def wait_msg(self):
        """Blocking wait — in the emulator this polls with a short sleep.

        Prefer check_msg() in an async loop instead.
        """
        import time
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                topic, msg = self._recv_queue.get_nowait()
                if self._callback:
                    self._callback(topic, msg)
                return None
            except asyncio.QueueEmpty:
                time.sleep(0.05)
        return None

    # -- internals ---------------------------------------------------------

    def _topic_matches(self, pattern, topic):
        """MQTT topic matching with + and # wildcards."""
        pat_parts = pattern.split("/")
        top_parts = topic.split("/")
        for i, pat in enumerate(pat_parts):
            if pat == "#":
                return True
            if i >= len(top_parts):
                return False
            if pat != "+" and pat != top_parts[i]:
                return False
        return len(pat_parts) == len(top_parts)

    def _matches_any_sub(self, topic):
        if not self._subscriptions:
            return True  # no subscriptions = receive all (lenient)
        return any(self._topic_matches(pat, topic) for pat in self._subscriptions)

    def _register_callback(self):
        """Register JS callback to receive MQTT messages from bridge."""
        try:
            from js import window
            from pyodide.ffi import create_proxy

            def _on_mqtt(topic_js, payload_js, from_mac_js):
                topic_str = str(topic_js)
                payload_str = str(payload_js)
                if not self._connected:
                    return
                if not self._matches_any_sub(topic_str):
                    return
                topic_bytes = topic_str.encode()
                msg_bytes = payload_str.encode()
                try:
                    self._recv_queue.put_nowait((topic_bytes, msg_bytes))
                except asyncio.QueueFull:
                    pass

            window._pyMqttMessage = create_proxy(_on_mqtt)
            self._callback_registered = True
        except Exception as e:
            print(f"[mqtt] Could not register bridge callback: {e}")

    def _bridge_subscribe(self, topic):
        """Notify the bridge relay about our subscription."""
        try:
            from js import window
            window.tildagonBridge.mqttSubscribe(topic)
        except Exception:
            pass


class MQTTClientRobust(MQTTClient):
    """Drop-in for umqtt.robust.MQTTClient — adds reconnect semantics."""

    DELAY = 2
    DEBUG = False

    def reconnect(self):
        self.connect(clean_session=False)

    def publish(self, topic, msg, retain=False, qos=0):
        try:
            super().publish(topic, msg, retain, qos)
        except Exception:
            self.reconnect()
            super().publish(topic, msg, retain, qos)

    def wait_msg(self):
        try:
            return super().wait_msg()
        except Exception:
            self.reconnect()
            return super().wait_msg()


# --- Module registration -------------------------------------------------
# MicroPython exposes umqtt.simple and umqtt.robust as separate modules.

def _register_modules():
    from types import ModuleType

    # umqtt package
    pkg = ModuleType("umqtt")
    pkg.__path__ = ["umqtt"]
    sys.modules["umqtt"] = pkg

    # umqtt.simple
    simple = ModuleType("umqtt.simple")
    simple.MQTTClient = MQTTClient
    sys.modules["umqtt.simple"] = simple

    # umqtt.robust
    robust = ModuleType("umqtt.robust")
    robust.MQTTClient = MQTTClientRobust
    sys.modules["umqtt.robust"] = robust


_register_modules()
