# Copyright (C) 2025-2026 - ARIS Alliance
# SPDX-License-Identifier: GPL-2.0-or-later
"""The bridge against a real MQTT broker: ARIS_TEST_BROKER=localhost:1883 python3 -m unittest tests.test_broker"""
import os
import threading
import time
import unittest

import arisr
from arisr import data
from arisr.bridge import Bridge, connect
from tests.test_arisr import Fake, heard

BROKER = os.environ.get("ARIS_TEST_BROKER")


@unittest.skipUnless(BROKER, "ARIS_TEST_BROKER is not set")
class RealBroker(unittest.TestCase):
    def test_both_ways(self):
        import paho.mqtt.client as paho
        got, prefix = {}, "aris-test-%d" % os.getpid()
        house = paho.Client(paho.CallbackAPIVersion.VERSION2)
        house.on_message = lambda c, u, m: got.__setitem__(m.topic, (m.payload, m.retain))
        ready = threading.Event()
        house.on_subscribe = lambda *a: ready.set()
        host, _, port = BROKER.partition(":")
        house.connect(host, int(port or 1883))
        house.subscribe(prefix + "/#")
        house.loop_start()
        self.assertTrue(ready.wait(5))
        house.publish(prefix + "/020000000006/switch/set", "ON", qos=1, retain=True).wait_for_publish(5)      # left there long ago: not to be obeyed

        f = Fake({0x10: [(0x90, b"\x00\x07")], 0x20: [(0xA0, b"")]})
        client, start = connect(BROKER)
        b = Bridge(arisr.Module(f, timeout=1), client, prefix, prefix + "-ha")
        start(b)
        f.out += arisr.frame(*heard(data.pack(temperature=21.5), data.MEASURES))
        b.run(seconds=1)
        self.assertFalse([1 for k, _ in f.seen if k == 0x10])
        house.publish(prefix + "/020000000006/switch/set", "OFF", qos=1).wait_for_publish(5)
        b.run(seconds=1)
        time.sleep(0.3)
        self.assertEqual(got[prefix + "/bridge/status"][0], b"online")
        self.assertEqual(got[prefix + "/020000000006/temperature"][0], b"21.5")
        self.assertEqual([p[9:] for k, p in f.seen if k == 0x10], [b"\x00\x02\x20\x00\x00"])
        house.publish(prefix + "/020000000006/switch/set", "", qos=1, retain=True).wait_for_publish(5)
        for c in (client, house):
            c.disconnect()
            c.loop_stop()


if __name__ == "__main__":
    unittest.main()
