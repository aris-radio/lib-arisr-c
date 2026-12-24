# Copyright (C) 2025-2026 - ARIS Alliance
# SPDX-License-Identifier: GPL-2.0-or-later
import json
import random
import struct
import unittest

import arisr
from arisr import data
from arisr.bridge import Bridge
from arisr.doctor import doctor, one
from arisr.survey import summary, survey


class Fake:
    """Module with canned answers."""

    def __init__(self, answers):
        self.answers, self.out, self.seen, self.parser = answers, b"", [], arisr.Parser()

    def write(self, data):
        for kind, p in self.parser.feed(data):
            self.seen.append((kind, p))
            self.out += b"".join(arisr.frame(k, v) for k, v in self.answers.get(kind, []))

    def read(self, n):
        r, self.out = self.out[:n], self.out[n:]
        return r


class Driver(unittest.TestCase):
    def test_crc(self):
        self.assertEqual(arisr.crc16(b"123456789"), 0x29B1)

    def test_parser_survives_noise_and_split_frames(self):
        rnd, p, sent, got = random.Random(1), arisr.Parser(200), [], []
        for _ in range(300):
            body = bytes(rnd.randrange(256) for _ in range(rnd.randrange(60)))
            sent.append((rnd.randrange(256), body))
            data = b"\x00" * rnd.randrange(4) + arisr.frame(*sent[-1])
            cut = rnd.randrange(len(data))
            got += p.feed(data[:cut]) + p.feed(data[cut:])
        self.assertEqual(sent, got)
        p.feed(bytes(rnd.randrange(256) for _ in range(5000)) + b"\x00" * 300)
        self.assertEqual(p.feed(arisr.frame(1, b"x"))[-1:], [(1, b"x")])

    def test_send_and_result(self):
        msg = bytes([0, 1, 3]) + b"ARIS" + bytes(range(6)) + b"\xff" * 6 + b"hey"
        f = Fake({0x10: [(0xC0, msg), (0x90, b"\x00\x07"), (0xC1, b"\x00\x07\x01")]})
        m = arisr.Module(f, timeout=1)
        h = m.send("hello", to=["00:11:22:33:44:55", "0011223344aa"], reliable=True)
        self.assertEqual(f.seen, [(0x10, b"\x01\x00\x02" + bytes.fromhex("0011223344550011223344aa") + b"hello")])
        self.assertTrue(m.wait(h, 1))
        got = next(m.messages(1))
        self.assertEqual((got.data, got.hops, got.origin), (b"hey", 3, "00:01:02:03:04:05"))

    def test_a_cut_answer_does_not_swallow_the_next_one(self):
        f = Fake({0x10: [(0x90, b"\x00\x07")]})
        m = arisr.Module(f, timeout=1)
        f.out = b"\xa5\x04\x00\xc0\xa5\xa5"            # it announced 1 KB, and restarted
        self.assertEqual(m.send("x"), 7)
        self.assertEqual(m.send("x"), 7)

    def test_errors(self):
        m = arisr.Module(Fake({0x10: [(0xF1, b"\x10\x11")]}), timeout=0.05)
        with self.assertRaisesRegex(arisr.ArisrError, "no resources"):
            m.send("x")
        with self.assertRaisesRegex(arisr.ArisrError, "does not answer"):
            m.info()
        with self.assertRaises(ValueError):
            m.configure(net_a=("ARIS", b"short"))

    def test_configure_raises_the_counter_floor(self):
        f = Fake({2: [(0xF0, b"\x02")], 3: [(0xF0, b"\x03")]})
        arisr.Module(f, timeout=1).configure(net_a=("ARIS", bytes(16)), sf=9)
        body = f.seen[0][1]
        self.assertEqual(body[:22], b"\x0a\x14ARIS" + bytes(16))
        self.assertGreater(struct.unpack(">I", body[24:28])[0], 0)
        self.assertEqual(body[28:], b"\x05\x01\x09")

    def test_second_radio(self):
        f = Fake({2: [(0xF0, b"\x02")], 3: [(0xF0, b"\x03")], 4: [(0x84, b"\x04\x01\x07" b"\x0d\x04\0\0\0\0" b"\x11\x01\x01" b"\x12\x01\x00")]})
        m = arisr.Module(f, timeout=1)
        m.configure(region="EU869", radio_b="fsk50", region_b="eu868", sf_b="same")
        self.assertEqual(f.seen[0], (2, b"\x04\x01\x07" b"\x11\x01\x01" b"\x12\x01\x00" b"\x13\x00"))
        self.assertEqual(m.second_radio(), {"radio_b": "fsk50", "region_b": "EU868"})

    def test_change_of_key(self):
        mac, k, adm = "02:00:00:00:00:06", b"K" * 16, b"A" * 16
        ok = [(0x92, b"\x00\x03"), (0xC1, b"\x00\x03\x01"), (0xC5, arisr.mac_bytes(mac) + b"\x00")]
        f = Fake({0x12: ok, 0x13: [(0xF0, b"\x13")]})
        m = arisr.Module(f, timeout=1)
        self.assertTrue(m.set_key(k, mac, adm) and m.set_key(k, mac, adm))
        a, b = (p for _, p in f.seen)
        self.assertEqual((a[:22], a[28:]), (arisr.mac_bytes(mac) + adm, b"\x00" + k))
        self.assertGreater(b[22:28], a[22:28])
        m.use_key()
        f.answers[0x12] = ok[:1] + [(0xC1, b"\x00\x03\x00")]
        self.assertFalse(m.set_key(k, mac, adm, timeout=1))
        f.answers[0x12] = ok[:2] + [(0xC5, arisr.mac_bytes(mac) + b"\x02")]
        with self.assertRaisesRegex(arisr.ArisrError, "refused the key"):
            m.set_key(k, mac, adm)

    def test_survey_counts_what_the_protocol_hides(self):
        me, other = bytes([2, 0, 0, 0, 0, 1]), bytes([2, 0, 0, 0, 0, 2])

        def chunk(rx, opt, o, d, snr=0, relayed=0):
            raw = b"ARISARIS" + struct.pack(">I", 3 << 28 | opt << 17 | relayed << 16) + o + d + bytes(20)
            return 0xC3, struct.pack(">BBhb", 0 if rx else 1, 0, -100, snr) + raw
        ok = (0xF0, b"\x30")
        info = struct.pack(">4B6sBBIIBH", 1, 0, 3, 0, me, 0, 7, 868300000, 125000, 1, 1024) + b"2.0.0"
        f = Fake({0x01: [(0x81, info)], 0x30: [ok], 0x10: [
            (0x90, b"\x00\x05"), chunk(0, 0, me, other), chunk(0, 2, me, b"\xff" * 6), chunk(0, 0, me, other),
            chunk(1, 1, me, other), chunk(0, 0, other, me), (0xC1, b"\x00\x04\x00"),       # none of these count
            chunk(1, 1, other, me, -7), (0xC1, b"\x00\x05\x01")]})
        got = list(survey(arisr.Module(f, timeout=1), arisr.mac_text(other), count=2, interval=0, timeout=2))
        self.assertEqual([(s.ok, s.transmissions, s.rssi, s.snr, s.relayed) for s in got], [(True, 2, -100, -7, False)] * 2)
        self.assertEqual([p for k, p in f.seen if k == 0x30], [b"\x01", b"\x00"])
        t = summary(got)
        self.assertEqual((t["delivered"], t["first_try"], t["transmissions"], t["snr_min"]), (2, 0, 4, -7))


def module(state=0, region=0, sf=7, mhz=868.3, mac=6, peers=b"", **stats):
    info = struct.pack(">4B6sBBIIBH", 1, state, 3, 0, bytes([2, 0, 0, 0, 0, mac]), region, sf, int(mhz * 1e6), 125000, state == 0, 1024) + b"2.3.0"
    counters = b"".join(struct.pack(">I", stats.get(k, 0)) for k in arisr.STATS)
    return arisr.Module(Fake({1: [(0x81, info)], 0x20: [(0xA0, peers)], 0x21: [(0xA1, counters)]}), timeout=0.05)


class Doctor(unittest.TestCase):
    def says(self, m):
        return " | ".join("%s %s %s" % x for x in one(m)[1])

    def test_one_module(self):
        self.assertIn("RX and TX swapped", self.says(arisr.Module(Fake({}), timeout=0.05)))
        self.assertIn("another crystal", self.says(arisr.Module(Noise(), timeout=0.05)))
        self.assertIn("BAD it has no network", self.says(module(state=1)))
        self.assertIn("BAD it does not find its radio", self.says(module(state=2)))
        self.assertIn("outside the band", self.says(module(mhz=915)))
        self.assertIn("heard nobody", self.says(module(tx=3)))
        self.assertIn("only hears other networks", self.says(module(tx=3, foreign=4)))
        self.assertIn("the key is different", self.says(module(tx=3, dropped=4)))

    def test_two_modules(self):
        def run(a, b):
            said, d = [], {"A": a, "B": b}
            return doctor(["A", "B"], said.append, d.get), "\n".join(said)
        self.assertEqual(run(module(), module(mac=7))[0], 0)
        code, said = run(module(), module(mac=7, sf=9))
        self.assertEqual(code, 1)
        self.assertIn("radio differs: SF7 in A, SF9 in B", said)
        self.assertIn("same address", run(module(), module())[1])


class Noise(Fake):
    def __init__(self):
        super().__init__({})

    def read(self, n):
        return b"\x80"[:n]


class Data(unittest.TestCase):
    def test_bytes_of_the_standard(self):
        b = data.pack(temperature=-3.25, battery=80, switch=[1, 0], position=(39.4812345, -0.3401234))
        self.assertEqual(b.hex(), "0120febb" "040050" "200001" "200100" "30e0" + struct.pack(">ii", 394812345, -3401234).hex())
        self.assertEqual([(q.name, q.value, q.channel) for q in data.unpack(b)],
                         [("temperature", -3.25, 0), ("battery", 80, 0), ("switch", 1, 0), ("switch", 0, 1), ("position", (39.4812345, -0.3401234), 0)])

    def test_unknown_quantities_do_not_hide_the_rest(self):
        got = data.unpack(b"\x7f\x40\x01\x02\x03" + data.item(200, -7, 3) + data.pack(humidity=55))
        self.assertEqual([(q.name, q.id, q.value, q.channel) for q in got], [(None, 127, 0x010203, 0), (None, 200, -7, 3), ("humidity", 2, 55.0, 0)])

    def test_every_value_comes_back(self):
        rnd = random.Random(2)
        for name, k in data.KINDS.items():
            for _ in range(50):
                v = tuple(rnd.randrange(-900000000, 900000000) / 1e7 for _ in "ab") if name == "position" else round(rnd.uniform(-1, 1) * 10 ** rnd.randrange(8), k.decimals)
                self.assertEqual(data.unpack(data.item(name, v))[0].value, v)
        self.assertEqual(len({k.id for k in data.KINDS.values()}), len(data.KINDS))

    def test_noise(self):
        rnd = random.Random(3)
        for _ in range(3000):
            try:
                data.unpack(bytes(rnd.randrange(256) for _ in range(rnd.randrange(20))))
            except ValueError:
                pass
        with self.assertRaises(ValueError):
            data.pack(level=1 << 70)


class Broker(dict):
    def publish(self, topic, payload, retain=False):
        self[topic] = payload


def heard(body, kind=None, origin=b"\x02\0\0\0\0\x06", authenticated=1):
    head = bytes([0, authenticated, 1]) + b"ARIS" + origin + b"\xff" * 6
    return (0xC0, head + body) if kind is None else (0xC6, head + struct.pack(">H", kind) + body)


class Bridging(unittest.TestCase):
    def setUp(self):
        self.f = Fake({0x10: [(0x90, b"\x00\x07")], 0x20: [(0xA0, b"")]})
        self.f.in_waiting = 0
        self.mqtt, self.logs = Broker(), []
        self.b = Bridge(arisr.Module(self.f, timeout=0.2), self.mqtt, log=self.logs.append)

    def hear(self, *a, **k):
        self.f.out += arisr.frame(*heard(*a, **k))
        self.b.run(seconds=0.05)

    def test_measures_reach_home_assistant(self):
        self.hear(data.pack(temperature=21.5, switch=[1, 0], open=0, energy=1.25), data.MEASURES)
        n = "aris/020000000006/"
        self.assertEqual([self.mqtt[n + k] for k in ("temperature", "switch", "switch_1", "open", "energy")], ["21.5", "ON", "OFF", "OFF", "1.25"])
        c = json.loads(self.mqtt["homeassistant/sensor/aris_020000000006/temperature/config"])
        self.assertEqual((c["device_class"], c["unit_of_measurement"], c["state_topic"]), ("temperature", "\u00b0C", n + "temperature"))
        self.assertEqual(json.loads(self.mqtt["homeassistant/switch/aris_020000000006/switch_1/config"])["command_topic"], n + "switch_1/set")
        self.assertIn("homeassistant/binary_sensor/aris_020000000006/open/config", self.mqtt)

    def test_text_and_what_nobody_signed(self):
        self.hear(b"hello")
        self.assertEqual(json.loads(self.mqtt["aris/020000000006/message"])["text"], "hello")
        self.mqtt.clear()
        self.hear(data.pack(switch=1), data.MEASURES, authenticated=0)
        self.assertFalse(self.mqtt)
        self.hear(b"\x01", data.MEASURES)
        self.assertTrue(self.logs and not self.mqtt)

    def test_orders(self):
        for t, p in (("aris/020000000006/switch_1/set", b"ON"), ("aris/020000000006/level/set", b"40"), ("aris/020000000006/send", b"hi"),
                     ("aris/020000000006/temperature/set", b"3"), ("aris/nonsense/switch/set", b"ON"), ("aris/020000000006/switch/set", b"\xff"),
                     ("aris/020000000006/switch_99/set", b"ON"), ("aris/020000000006/level/set", b"inf"), ("other/020000000006/send", b"no")):
            self.b.order(t, p)
        self.b.run(seconds=0.05)
        to = b"\x02\0\0\0\0\x06"
        self.assertEqual([p for k, p in self.f.seen if k == 0x10], [b"\x09\x00\x01" + to + b"\x00\x02\x20\x01\x01",
                         b"\x09\x00\x01" + to + b"\x00\x02\x27\x00\x28", b"\x01\x00\x01" + to + b"hi"])
        self.assertEqual(len(self.logs), 3)

    def test_read_only(self):
        self.b.orders = False
        self.b.order("aris/020000000006/send", b"hi")
        self.b.run(seconds=0.05)
        self.assertFalse([1 for k, _ in self.f.seen if k == 0x10])


if __name__ == "__main__":
    unittest.main()
