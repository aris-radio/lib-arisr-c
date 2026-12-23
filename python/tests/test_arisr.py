# Copyright (C) 2025-2026 - ARIS Alliance
# SPDX-License-Identifier: GPL-2.0-or-later
import random
import struct
import unittest

import arisr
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


if __name__ == "__main__":
    unittest.main()
