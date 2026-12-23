# Copyright (C) 2025-2026 - ARIS Alliance
# SPDX-License-Identifier: GPL-2.0-or-later
"""From the radio to MQTT and back, with the discovery of Home Assistant.

    aris/bridge/status             online | offline
    aris/<mac>/<quantity>          last value; channel 1 of switch is switch_1
    aris/<mac>/message             any other message, in JSON
    aris/<mac>/link                rssi, snr, hops and next hop, in JSON
    aris/<mac>/<quantity>/set      order for switch or level (ON, OFF, 1, 0, a number)
    aris/<mac>/send                a text for that node
"""
import json
import queue
import re
import sys
import time

from . import ArisrError, Message, data

CLASSES = {"temperature": "temperature", "humidity": "humidity", "pressure": "atmospheric_pressure", "battery": "battery", "voltage": "voltage",
           "current": "current", "power": "power", "energy": "energy", "illuminance": "illuminance", "co2": "carbon_dioxide", "pm2_5": "pm25",
           "pm10": "pm10", "soil_moisture": "moisture", "distance": "distance", "speed": "speed", "rain": "precipitation", "weight": "weight",
           "volume": "water", "sound": "sound_pressure", "open": "opening", "motion": "motion", "leak": "moisture", "smoke": "smoke",
           "alarm": "problem", "uptime": "duration", "time": "timestamp"}
TOTALS = ("energy", "volume", "presses", "rain")
ORDER = re.compile(r"([0-9a-f]{12})/(?:(switch|level)(?:_(\d+))?/set|send)$")


class Bridge:
    """mqtt: anything with publish(topic, payload, retain=...). Orders come in through order(), from any thread."""

    def __init__(self, module, mqtt, prefix="aris", discovery="homeassistant", public=False, orders=True, log=print):
        self.m, self.mqtt, self.prefix, self.discovery = module, mqtt, prefix, discovery
        self.public, self.orders, self.log = public, orders, log
        self.known, self.pending, self.own = set(), queue.Queue(100), None

    def out(self, topic, value, retain=True):
        self.mqtt.publish("%s/%s" % (self.prefix, topic), value if isinstance(value, str) else json.dumps(value), retain=retain)

    def announce(self, node, q, key):
        """Tells Home Assistant that this quantity exists, once."""
        if not self.discovery or (node, key) in self.known:
            return
        self.known.add((node, key))
        topic, name = "%s/%s/%s" % (self.prefix, node, key), q.name.replace("_", " ").capitalize() + (" %d" % q.channel if q.channel else "")
        c = {"name": name, "unique_id": "aris_%s_%s" % (node, key), "state_topic": topic, "availability_topic": self.prefix + "/bridge/status",
             "device": {"identifiers": ["aris_" + node], "name": "ARIS " + node[-6:], "manufacturer": "ARIS"}}
        kind = "sensor"
        if q.name in CLASSES:
            c["device_class"] = CLASSES[q.name]
        if q.name == "switch" and self.orders:
            kind, c["command_topic"] = "switch", topic + "/set"
        elif q.name in data.ON_OFF:
            kind = "binary_sensor"
        elif q.name == "level" and self.orders:
            kind, c["command_topic"], c["unit_of_measurement"] = "number", topic + "/set", "%"
        elif q.name != "time":
            if q.unit:
                c["unit_of_measurement"] = q.unit
            c["state_class"] = "total_increasing" if q.name in TOTALS else "measurement"
        self.mqtt.publish("%s/%s/aris_%s/%s/config" % (self.discovery, kind, node, key), json.dumps(c), retain=True)

    def message(self, e):
        if not e.authenticated and not self.public:
            return                      # anybody could have sent it
        node = e.origin.replace(":", "")
        if e.type == data.MEASURES:
            try:
                items = data.unpack(e.data)
            except ValueError as x:
                self.log("%s: %s" % (e.origin, x))
                return
            for q in items:
                if q.name == "position":
                    self.out(node + "/position", {"latitude": q.value[0], "longitude": q.value[1]})
                    continue
                key = (q.name or "quantity_%d" % q.id) + ("_%d" % q.channel if q.channel else "")
                if q.name:
                    self.announce(node, q, key)
                self.out("%s/%s" % (node, key), ("ON" if q.value else "OFF") if q.name in data.ON_OFF else
                         time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(q.value)) if q.name == "time" and 0 <= q.value < 1 << 33 else str(q.value))
            return
        body = {"type": e.type, "hops": e.hops, "authenticated": e.authenticated, "to": e.dest, "hex": e.data.hex()}
        try:
            body["text"] = e.data.decode()
        except UnicodeDecodeError:
            pass
        self.out(node + "/message", body, retain=False)

    def order(self, topic, payload):
        if not self.orders or not topic.startswith(self.prefix + "/"):
            return
        try:
            self.pending.put_nowait((topic[len(self.prefix) + 1:], bytes(payload)))
        except queue.Full:
            self.log("too many orders: %s is lost" % topic)

    def obey(self):
        while True:
            try:
                topic, payload = self.pending.get_nowait()
            except queue.Empty:
                return
            hit = ORDER.match(topic)
            if not hit:
                continue
            mac, name, channel = hit.groups()
            try:
                if name is None:
                    self.m.send(payload, bytes.fromhex(mac), reliable=True)
                    continue
                word = payload.decode().strip().upper()
                value = {"ON": 1, "OFF": 0}[word] if word in ("ON", "OFF") else int(float(word))
                self.m.send(data.item(name, value, int(channel or 0)), bytes.fromhex(mac), reliable=True, type=data.COMMANDS)
            except (ArisrError, ValueError, OverflowError) as x:
                self.log("%s: %s" % (topic, x))

    def links(self):
        for p in self.m.peers():
            if p.reachable:
                self.out(p.mac.replace(":", "") + "/link", {"rssi": p.rssi, "snr": p.snr, "hops": p.metric, "next": p.next, "role": p.role})

    def run(self, every=60, seconds=None):
        end, links = None if seconds is None else time.monotonic() + seconds, 0
        while end is None or time.monotonic() < end:
            for e in self.m.events(0.1):
                if isinstance(e, Message):
                    self.message(e)
            self.obey()
            if time.monotonic() >= links:
                links = time.monotonic() + every
                try:
                    self.links()
                except ArisrError as x:
                    self.log("module: %s" % x)


def connect(broker, user=None, password=None, tls=False, **kw):
    """Returns (client, start): start(bridge) connects, subscribes and announces that the bridge is there."""
    try:
        import paho.mqtt.client as paho
    except ImportError:
        raise ArisrError("paho-mqtt is missing: pip install 'arisr[mqtt]'")
    host, _, port = broker.partition(":")
    c = paho.Client(paho.CallbackAPIVersion.VERSION2)
    if user:
        c.username_pw_set(user, password)
    if tls:
        c.tls_set()

    def start(b):
        status = b.prefix + "/bridge/status"

        def connected(client, _user, _flags, reason, _props):
            if reason.is_failure:
                print("arisr: the broker refused: %s" % reason, file=sys.stderr, flush=True)
                return
            client.subscribe([(b.prefix + "/+/send", 1), (b.prefix + "/+/+/set", 1)])
            client.publish(status, "online", retain=True)
        c.on_connect = connected
        c.on_message = lambda _c, _u, x: None if x.retain else b.order(x.topic, x.payload)      # an old order must not be obeyed again
        c.will_set(status, "offline", retain=True)
        c.connect(host, int(port or (8883 if tls else 1883)))
        c.loop_start()
    return c, start
