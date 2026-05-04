#!/usr/bin/env python3
"""WebSocket relay server for inter-emulator communication.

Provides a message relay so multiple browser-based emulators can
communicate as if they were on the same WiFi / ESP-NOW network.

Protocol (JSON messages over WebSocket):

  Client -> Server:
    {"type": "register", "name": "my-badge"}
    {"type": "espnow", "target": "ff:ff:ff:ff:ff:ff", "data": "<base64>"}
    {"type": "espnow", "target": "aa:bb:cc:dd:ee:01", "data": "<base64>"}
    {"type": "wifi_ap_start", "ssid": "MyNetwork", "auth": 0}
    {"type": "wifi_ap_stop"}
    {"type": "wifi_scan"}
    {"type": "mqtt_publish", "topic": "...", "payload": "..."}
    {"type": "mqtt_subscribe", "topic": "badge/#"}
    {"type": "serial_send", "port": "in|out", "data": "<base64>"}

  Server -> Client:
    {"type": "welcome", "id": "a1b2c3", "mac": "aa:bb:cc:dd:ee:01", "peers": [...]}
    {"type": "peer_joined", "id": "...", "mac": "...", "name": "..."}
    {"type": "peer_left", "id": "...", "mac": "..."}
    {"type": "espnow", "from_mac": "aa:bb:cc:dd:ee:01", "data": "<base64>"}
    {"type": "wifi_scan_result", "networks": [...]}
    {"type": "mqtt_message", "topic": "...", "payload": "...", "from_mac": "..."}
    {"type": "serial_data", "port": "in|out", "data": "<base64>", "from_mac": "..."}

Start:  python3 bridge.py [--port 8001]

MQTT broker bridge (optional):
  python3 bridge.py --mqtt broker.example.com [--mqtt-port 1883]
                     [--mqtt-user USER] [--mqtt-pass PASS]
                     [--mqtt-prefix badge/]

  When --mqtt is given, the bridge connects to a real MQTT broker:
    - Emulator publishes are forwarded to the real broker
    - Messages from the real broker are forwarded to subscribed emulators
    - Topic prefix is prepended/stripped automatically

USB serial bridge (optional):
  python3 bridge.py --serial-in /dev/cu.usbmodem1234561
                     --serial-out /dev/ttyUSB0
                     [--serial-baud 115200]

  The badge has two USB-C ports (in = device/host PC, out = host/peripherals).
  Each can be bridged to a real serial port on the host machine:
    - Data the emulator sends on a port is written to the serial device
    - Data read from the serial device is forwarded to all emulators
  Requires: pip install pyserial pyserial-asyncio
"""
import asyncio
import json
import os
import random
import sys

try:
    import websockets
    from websockets.asyncio.server import serve as ws_serve
except ImportError:
    print("Error: 'websockets' package required.  Install with:")
    print("  pip install websockets")
    sys.exit(1)


# ---- MQTT topic matching ------------------------------------------------

def _topic_matches(pattern, topic):
    """MQTT-style topic matching with + (single level) and # (multi level)."""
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


# ---- state -----------------------------------------------------------

class Peer:
    __slots__ = ("ws", "id", "mac", "name", "ap_ssid", "ap_auth", "mqtt_subs")

    def __init__(self, ws, peer_id, mac):
        self.ws = ws
        self.id = peer_id
        self.mac = mac
        self.name = ""
        self.ap_ssid = None   # None = not running AP
        self.ap_auth = 0
        self.mqtt_subs = set()  # MQTT topic patterns this peer subscribes to


peers: dict = {}   # websocket -> Peer
_id_counter = 0
_mqtt_bridge = None  # MQTTBridge instance (if --mqtt is used)
_serial_bridges = {}  # port_name -> SerialBridge (if --serial-in/--serial-out)


def _next_id():
    global _id_counter
    _id_counter += 1
    return f"e{_id_counter:04d}"


def _random_mac():
    """Generate a fake MAC address in the Tildagon OUI range."""
    b = [0x02, 0xEF, 0xCA] + [random.randint(0, 255) for _ in range(3)]
    return ":".join(f"{x:02x}" for x in b)


def _peer_info(p: Peer):
    return {"id": p.id, "mac": p.mac, "name": p.name}


def _peer_list(exclude=None):
    return [_peer_info(p) for p in peers.values() if p is not exclude]


async def _broadcast(msg, *, exclude=None):
    data = json.dumps(msg)
    for ws, peer in list(peers.items()):
        if peer is exclude:
            continue
        try:
            await ws.send(data)
        except Exception:
            pass


async def _broadcast_mqtt(topic, payload, *, from_mac="broker", exclude=None):
    """Send an MQTT message only to peers whose subscriptions match."""
    msg = {
        "type": "mqtt_message",
        "topic": topic,
        "payload": payload,
        "from_mac": from_mac,
    }
    data = json.dumps(msg)
    for ws, peer in list(peers.items()):
        if peer is exclude:
            continue
        # If the peer has subscriptions, only deliver matching messages.
        # If they have no subscriptions, deliver everything (lenient mode).
        if peer.mqtt_subs and not any(
            _topic_matches(pat, topic) for pat in peer.mqtt_subs
        ):
            continue
        try:
            await ws.send(data)
        except Exception:
            pass


async def _send(ws, msg):
    try:
        await ws.send(json.dumps(msg))
    except Exception:
        pass


# ---- real MQTT broker bridge --------------------------------------------

class MQTTBridge:
    """Connects to a real MQTT broker and relays messages bidirectionally."""

    def __init__(self, host, port=1883, user=None, password=None, prefix=""):
        self.host = host
        self.port = port
        self.user = user
        self.password = password
        self.prefix = prefix  # prepended to outgoing topics, stripped from incoming
        self._client = None
        self._task = None

    async def start(self):
        try:
            import aiomqtt
        except ImportError:
            print("Error: 'aiomqtt' package required for --mqtt.  Install with:")
            print("  pip install aiomqtt")
            sys.exit(1)

        self._task = asyncio.create_task(self._run())

    async def _run(self):
        import aiomqtt

        while True:
            try:
                kwargs = {"hostname": self.host, "port": self.port}
                if self.user:
                    kwargs["username"] = self.user
                if self.password:
                    kwargs["password"] = self.password

                async with aiomqtt.Client(**kwargs) as client:
                    self._client = client
                    # Subscribe to everything under our prefix
                    sub_topic = f"{self.prefix}#" if self.prefix else "#"
                    await client.subscribe(sub_topic)
                    print(f"[mqtt] Connected to {self.host}:{self.port}, subscribed to '{sub_topic}'")

                    async for message in client.messages:
                        topic = str(message.topic)
                        payload = message.payload.decode("utf-8", "replace") if isinstance(message.payload, bytes) else str(message.payload)
                        # Strip prefix before forwarding to emulators
                        if self.prefix and topic.startswith(self.prefix):
                            topic = topic[len(self.prefix):]
                        await _broadcast_mqtt(topic, payload, from_mac="broker")

            except Exception as e:
                print(f"[mqtt] Connection lost ({e}), reconnecting in 5s...")
                self._client = None
                await asyncio.sleep(5)

    async def publish(self, topic, payload):
        """Publish to the real broker (adding prefix)."""
        if self._client is None:
            return
        full_topic = f"{self.prefix}{topic}" if self.prefix else topic
        try:
            await self._client.publish(full_topic, payload)
        except Exception as e:
            print(f"[mqtt] Publish to broker failed: {e}")


# ---- real serial port bridge --------------------------------------------

class SerialBridge:
    """Connects to a real serial port and relays data bidirectionally.

    Data sent by emulators on this port is written to the serial device.
    Data read from the serial device is broadcast to all emulators.
    """

    def __init__(self, device, port_name, baudrate=115200):
        self.device = device
        self.port_name = port_name  # "in" or "out"
        self.baudrate = baudrate
        self._serial = None
        self._task = None

    async def start(self):
        try:
            import serial_asyncio
        except ImportError:
            print("Error: 'pyserial-asyncio' package required for --serial-*.  Install with:")
            print("  pip install pyserial pyserial-asyncio")
            sys.exit(1)

        self._task = asyncio.create_task(self._run())

    async def _run(self):
        import serial_asyncio

        while True:
            try:
                reader, writer = await serial_asyncio.open_serial_connection(
                    url=self.device, baudrate=self.baudrate)
                self._serial = writer
                print(f"[serial:{self.port_name}] Opened {self.device} @ {self.baudrate}")

                while True:
                    data = await reader.read(4096)
                    if not data:
                        break
                    import base64
                    data_b64 = base64.b64encode(data).decode("ascii")
                    # Forward to all emulators on this port
                    await _broadcast({
                        "type": "serial_data",
                        "port": self.port_name,
                        "data": data_b64,
                        "from_mac": "serial",
                    })

            except Exception as e:
                print(f"[serial:{self.port_name}] Error ({e}), reconnecting in 5s...")
                self._serial = None
                await asyncio.sleep(5)

    async def write(self, data_b64):
        """Write base64-encoded data to the real serial port."""
        if self._serial is None:
            return
        try:
            import base64
            data = base64.b64decode(data_b64)
            self._serial.write(data)
            await self._serial.drain()
        except Exception as e:
            print(f"[serial:{self.port_name}] Write failed: {e}")


# ---- handler ----------------------------------------------------------

async def handler(ws):
    peer_id = _next_id()
    mac = _random_mac()
    peer = Peer(ws, peer_id, mac)
    peers[ws] = peer

    print(f"[+] {peer_id} connected  mac={mac}  ({len(peers)} peers)")

    # Welcome
    await _send(ws, {
        "type": "welcome",
        "id": peer_id,
        "mac": mac,
        "peers": _peer_list(exclude=peer),
    })

    # Announce to others
    await _broadcast(
        {"type": "peer_joined", **_peer_info(peer)},
        exclude=peer,
    )

    try:
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                continue
            await _handle(peer, msg)
    except websockets.ConnectionClosed:
        pass
    finally:
        ap_was = peer.ap_ssid
        del peers[ws]
        print(f"[-] {peer_id} disconnected  ({len(peers)} peers)")
        await _broadcast({"type": "peer_left", "id": peer_id, "mac": mac})
        if ap_was:
            await _broadcast({
                "type": "wifi_ap_gone",
                "mac": mac,
                "ssid": ap_was,
            })


async def _handle(peer: Peer, msg: dict):
    t = msg.get("type")

    if t == "register":
        peer.name = str(msg.get("name", ""))[:32]
        await _broadcast(
            {"type": "peer_updated", **_peer_info(peer)},
            exclude=peer,
        )

    elif t == "espnow":
        target = msg.get("target", "")
        payload = {
            "type": "espnow",
            "from_mac": peer.mac,
            "data": msg.get("data", ""),
        }
        if target == "ff:ff:ff:ff:ff:ff":
            # Broadcast
            await _broadcast(payload, exclude=peer)
        else:
            # Targeted
            for p in peers.values():
                if p is not peer and p.mac == target:
                    await _send(p.ws, payload)
                    break

    elif t == "wifi_ap_start":
        peer.ap_ssid = str(msg.get("ssid", f"Badge-{peer.id}"))[:32]
        peer.ap_auth = int(msg.get("auth", 0))
        await _broadcast({
            "type": "wifi_ap_available",
            "mac": peer.mac,
            "ssid": peer.ap_ssid,
            "auth": peer.ap_auth,
        }, exclude=peer)

    elif t == "wifi_ap_stop":
        ssid = peer.ap_ssid
        peer.ap_ssid = None
        if ssid:
            await _broadcast({
                "type": "wifi_ap_gone",
                "mac": peer.mac,
                "ssid": ssid,
            })

    elif t == "wifi_scan":
        # Return all peers running APs
        networks = []
        for p in peers.values():
            if p is not peer and p.ap_ssid:
                networks.append({
                    "ssid": p.ap_ssid,
                    "bssid": p.mac,
                    "channel": 6,
                    "rssi": -40 - random.randint(0, 30),
                    "auth": p.ap_auth,
                })
        await _send(peer.ws, {
            "type": "wifi_scan_result",
            "networks": networks,
        })

    elif t == "mqtt_subscribe":
        topic = str(msg.get("topic", "#"))
        peer.mqtt_subs.add(topic)

    elif t == "mqtt_publish":
        topic = msg.get("topic", "")
        payload = msg.get("payload", "")
        # Relay to other emulator peers
        await _broadcast_mqtt(topic, payload, from_mac=peer.mac, exclude=peer)
        # Forward to real MQTT broker if connected
        if _mqtt_bridge:
            await _mqtt_bridge.publish(topic, payload)

    elif t == "serial_send":
        port_name = msg.get("port", "in")
        data_b64 = msg.get("data", "")
        # Relay to other emulators (they receive on the opposite port)
        opposite = "out" if port_name == "in" else "in"
        await _broadcast({
            "type": "serial_data",
            "port": opposite,
            "data": data_b64,
            "from_mac": peer.mac,
        }, exclude=peer)
        # Forward to real serial port if configured
        bridge = _serial_bridges.get(port_name)
        if bridge:
            await bridge.write(data_b64)


# ---- main -------------------------------------------------------------

def _parse_args():
    port = 8001
    mqtt_host = None
    mqtt_port = 1883
    mqtt_user = None
    mqtt_pass = None
    mqtt_prefix = ""
    serial_in = None      # device path for USB-in port
    serial_out = None     # device path for USB-out port
    serial_baud = 115200

    args = sys.argv[1:]
    i = 0
    while i < len(args):
        if args[i] == "--port" and i + 1 < len(args):
            port = int(args[i + 1]); i += 2
        elif args[i] == "--mqtt" and i + 1 < len(args):
            mqtt_host = args[i + 1]; i += 2
        elif args[i] == "--mqtt-port" and i + 1 < len(args):
            mqtt_port = int(args[i + 1]); i += 2
        elif args[i] == "--mqtt-user" and i + 1 < len(args):
            mqtt_user = args[i + 1]; i += 2
        elif args[i] == "--mqtt-pass" and i + 1 < len(args):
            mqtt_pass = args[i + 1]; i += 2
        elif args[i] == "--mqtt-prefix" and i + 1 < len(args):
            mqtt_prefix = args[i + 1]; i += 2
        elif args[i] == "--serial-in" and i + 1 < len(args):
            serial_in = args[i + 1]; i += 2
        elif args[i] == "--serial-out" and i + 1 < len(args):
            serial_out = args[i + 1]; i += 2
        elif args[i] == "--serial-baud" and i + 1 < len(args):
            serial_baud = int(args[i + 1]); i += 2
        else:
            i += 1

    return (port, mqtt_host, mqtt_port, mqtt_user, mqtt_pass, mqtt_prefix,
            serial_in, serial_out, serial_baud)


async def main():
    global _mqtt_bridge

    (port, mqtt_host, mqtt_port, mqtt_user, mqtt_pass, mqtt_prefix,
     serial_in, serial_out, serial_baud) = _parse_args()

    if mqtt_host:
        _mqtt_bridge = MQTTBridge(
            host=mqtt_host, port=mqtt_port,
            user=mqtt_user, password=mqtt_pass,
            prefix=mqtt_prefix,
        )
        await _mqtt_bridge.start()

    if serial_in:
        b = SerialBridge(serial_in, "in", serial_baud)
        _serial_bridges["in"] = b
        await b.start()

    if serial_out:
        b = SerialBridge(serial_out, "out", serial_baud)
        _serial_bridges["out"] = b
        await b.start()

    async with ws_serve(handler, "0.0.0.0", port):
        print(f"Bridge relay running on ws://localhost:{port}")
        print(f"Connect emulators to this address to enable inter-badge comms")
        if mqtt_host:
            print(f"MQTT broker bridge: {mqtt_host}:{mqtt_port} (prefix: '{mqtt_prefix}')")
        if serial_in:
            print(f"USB-in serial bridge: {serial_in} @ {serial_baud}")
        if serial_out:
            print(f"USB-out serial bridge: {serial_out} @ {serial_baud}")
        await asyncio.Future()  # run forever


if __name__ == "__main__":
    asyncio.run(main())
