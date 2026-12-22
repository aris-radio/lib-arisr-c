# Copyright (C) 2025-2026 - ARIS Alliance
# SPDX-License-Identifier: GPL-2.0-or-later
import random
import struct
import unittest

import arisr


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


if __name__ == "__main__":
    unittest.main()
