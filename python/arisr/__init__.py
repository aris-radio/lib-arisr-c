# Copyright (C) 2025-2026 - ARIS Alliance
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host driver of an ARISR LoRa module.

    from arisr import Module
    with Module("/dev/ttyUSB0") as m:
        m.send("hello", to="02:11:22:33:44:55")
        for msg in m.messages(timeout=10):
            print(msg.origin, msg.data)
"""
import collections
import struct
import time

__version__ = "2.4.0"
__all__ = ["Module", "Message", "Peer", "Info", "KeyResult", "ArisrError", "crc16", "frame", "Parser", "EPOCH"]

ROLES = ["node", "relay", "repeater", "courier"]
REGIONS = ["EU868", "EU433", "US915", "AU915", "AS923", "IN865", "KR920", "EU869"]
STATES = ["running", "unprovisioned", "no radio"]
STATS = "tx rx forwarded delivered retries failed dropped foreign auth_fail replay airtime_ms".split()
BROADCAST = "ff:ff:ff:ff:ff:ff"
EPOCH = 1767225600                      # 2026-01-01: origin of the frame counter floor, 4 per second
ERRORS = {6: "invalid argument", 10: "message too long", 13: "truncated", 14: "bad version", 15: "authentication failed", 16: "replay",
          17: "no resources", 18: "not possible in this role or state"}
RELIABLE, URGENT, TYPED = 1, 2, 8
RADIOS = ["lora", "fsk50"]

Info = collections.namedtuple("Info", "board state protocol role mac region sf freq_hz bw_hz radios max_msg version")
Message = collections.namedtuple("Message", "net authenticated hops origin_net origin dest data type", defaults=(None,))
Peer = collections.namedtuple("Peer", "net reachable neighbour authenticated role metric snr rssi srtt_ms mac next lat lon")
Chunk = collections.namedtuple("Chunk", "direction radio rssi snr raw")
Result = collections.namedtuple("Result", "handle ok")
KeyResult = collections.namedtuple("KeyResult", "mac error")


class ArisrError(Exception):
    pass


def crc16(data, crc=0xFFFF):
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = (crc << 1 ^ 0x1021 if crc & 0x8000 else crc << 1) & 0xFFFF
    return crc


def frame(kind, payload=b""):
    body = struct.pack(">HB", len(payload) + 1, kind) + payload
    return b"\xa5" + body + struct.pack(">H", crc16(body))


def mac_bytes(mac):
    b = bytes(mac) if isinstance(mac, (bytes, bytearray)) else bytes.fromhex(mac.replace(":", "").replace("-", ""))
    if len(b) != 6:
        raise ValueError("a MAC address has 6 bytes")
    return b


def mac_text(b):
    return ":".join("%02x" % x for x in b)


def net_bytes(net):
    b = net if isinstance(net, bytes) else net.encode() if len(net) == 4 else bytes.fromhex(net)
    if len(b) != 4:
        raise ValueError("a network id has 4 bytes: 4 characters or 8 hexadecimal digits")
    return b


class Parser:
    """Turns a byte stream into (type, payload), resynchronising after garbage."""

    def __init__(self, limit=4096):
        self.buf, self.limit = bytearray(), limit

    def feed(self, data):
        self.buf += data
        out = []
        while True:
            i = self.buf.find(0xA5)
            if i < 0:
                self.buf.clear()
                return out
            del self.buf[:i]
            if len(self.buf) < 4:
                return out
            n = self.buf[1] << 8 | self.buf[2]
            if not 1 <= n <= self.limit:
                del self.buf[0]
                continue
            if len(self.buf) < n + 5:
                return out
            body, crc = bytes(self.buf[1:n + 3]), self.buf[n + 3] << 8 | self.buf[n + 4]
            if crc16(body) != crc:
                del self.buf[0]
                continue
            del self.buf[:n + 5]
            out.append((body[2], body[3:]))

    def quiet(self):
        """Nothing more came for a while: what looks like the beginning of a frame is half of one. Returns what was behind it."""
        out = []
        while self.buf:
            del self.buf[0]
            out += self.feed(b"")
        return out


class Module:
    def __init__(self, port, baud=115200, timeout=2.0):
        """port: a serial port, a pyserial URL (socket://host:1234) or an object with read(n) and write(b)."""
        if hasattr(port, "read"):
            self.io = port
        else:
            try:
                import serial
            except ImportError:
                raise ArisrError("pyserial is missing: pip install pyserial")
            s = serial.serial_for_url(port, baudrate=baud, timeout=0.02, do_not_open=True)
            s.dtr = s.rts = False       # they drive RESET and BOOT0
            s.open()
            self.io = s
        self._serial, self._last = 0, time.monotonic()
        self.timeout, self.parser, self.inbox, self.replies = timeout, Parser(), collections.deque(), collections.deque()

    def close(self):
        if hasattr(self.io, "close"):
            self.io.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _pump(self):
        data = self.io.read(1)
        waiting = getattr(self.io, "in_waiting", 0)
        if waiting:
            data += self.io.read(waiting)
        now = time.monotonic()
        if data:
            self._last = now
        for kind, p in self.parser.feed(data) if data or now - self._last < 0.3 else self.parser.quiet():
            if kind == 0xC0 and len(p) >= 19:
                self.inbox.append(Message(p[0], bool(p[1]), p[2], p[3:7], mac_text(p[7:13]), mac_text(p[13:19]), p[19:]))
            elif kind == 0xC6 and len(p) >= 21:
                self.inbox.append(Message(p[0], bool(p[1]), p[2], p[3:7], mac_text(p[7:13]), mac_text(p[13:19]), p[21:], p[19] << 8 | p[20]))
            elif kind == 0xC1 and len(p) == 3:
                self.inbox.append(Result(p[0] << 8 | p[1], bool(p[2])))
            elif kind == 0xC3 and len(p) > 5:
                d, r, rssi, snr = struct.unpack(">BBhb", p[:5])
                self.inbox.append(Chunk("tx" if d else "rx", r, rssi, snr, p[5:]))
            elif kind == 0xC5 and len(p) == 7:
                self.inbox.append(KeyResult(mac_text(p[:6]), p[6]))
            elif kind == 0xC4:
                self.inbox.append(("ready", STATES[p[0]]))
            elif kind != 0xC2:
                self.replies.append((kind, p))

    def request(self, kind, payload=b""):
        self.replies.clear()
        self.io.write(frame(kind, payload))
        end = time.monotonic() + self.timeout
        while time.monotonic() < end:
            self._pump()
            while self.replies:
                k, p = self.replies.popleft()
                if k == kind | 0x80 or (k == 0xF0 and p[:1] == bytes([kind])):
                    return p
                if k == 0xF1 and p[:1] == bytes([kind]):
                    raise ArisrError("the module refused: " + ERRORS.get(p[1], "error %d" % p[1]))
        raise ArisrError("the module does not answer")

    def events(self, timeout=None):
        """Yields Message, Result and Chunk objects until timeout seconds pass (None = for ever)."""
        end = None if timeout is None else time.monotonic() + timeout
        while True:
            while self.inbox:
                yield self.inbox.popleft()
            if end is not None and time.monotonic() >= end:
                return
            self._pump()

    def messages(self, timeout=None):
        return (e for e in self.events(timeout) if isinstance(e, Message))

    def info(self):
        p = self.request(0x01)
        b, st, ver, role, mac, reg, sf, f, bw, radios, mx = struct.unpack(">4B6sBBIIBH", p[:23])
        return Info(b, STATES[st], ver, ROLES[role], mac_text(mac), REGIONS[reg], sf, f, bw, radios, mx, p[23:].decode())

    def second_radio(self):
        """Settings of the second radio that differ from those of the first, as configure() takes them."""
        p, out = self.request(0x04), {}
        while len(p) > 2:
            i, n, v, p = p[0], p[1], p[2:2 + p[1]], p[2 + p[1]:]
            if i == 13 and any(v): out["freq_b"] = int.from_bytes(v, "big")
            elif i == 17: out["radio_b"] = RADIOS[v[0]]
            elif i == 18: out["region_b"] = REGIONS[v[0]]
            elif i == 19: out["sf_b"] = v[0]
        return out

    def configure(self, **kw):
        """radio role relay legacy region sf power hello_s position=(lat, lon) mac freq_a freq_b
        radio_b region_b sf_b: of the second radio, which carries net_b; "same" = like the first
        net_a net_b = "ARIS" (public) or ("ARIS", key of 16 bytes)
        admin_key = 16 bytes, lets you change the network key by radio (b"" = never). Restarts the module."""
        out = b""

        def item(i, v):
            nonlocal out
            out += bytes([i, len(v)]) + v
        for k, v in kw.items():
            if v is None:
                continue
            if k == "role": item(1, bytes([ROLES.index(v)]))
            elif k == "relay": item(2, bytes([bool(v)]))
            elif k == "legacy": item(3, bytes([bool(v)]))
            elif k == "region": item(4, bytes([REGIONS.index(v.upper())]))
            elif k == "sf": item(5, bytes([v]))
            elif k == "power": item(6, bytes([v]))
            elif k == "hello_s": item(7, struct.pack(">H", v))
            elif k == "position": item(8, struct.pack(">ii", *(round(x * 1e7) for x in v)))
            elif k == "mac": item(9, mac_bytes(v))
            elif k in ("net_a", "net_b"):
                net, key = (v, b"") if isinstance(v, (str, bytes)) else v
                if len(key) not in (0, 16):
                    raise ValueError("a key has 16 bytes")
                item(10 if k == "net_a" else 11, net_bytes(net) + key if net else b"")
                item(14, struct.pack(">I", max(0, int(time.time()) - EPOCH) * 4))
            elif k == "radio": item(16, bytes([RADIOS.index(v)]))
            elif k in ("radio_b", "region_b", "sf_b"):
                value = {"radio_b": RADIOS.index, "region_b": lambda x: REGIONS.index(x.upper()), "sf_b": int}[k]
                item({"radio_b": 17, "region_b": 18, "sf_b": 19}[k], b"" if v == "same" else bytes([value(v)]))
            elif k == "admin_key":
                if len(v) not in (0, 16):
                    raise ValueError("a key has 16 bytes")
                item(15, v)
            elif k in ("freq_a", "freq_b"): item(12 if k == "freq_a" else 13, struct.pack(">I", v))
            else: raise TypeError("unknown setting " + k)
        self.request(0x02, out)
        self.request(0x03)

    def send(self, data, to=BROADCAST, net=0, reliable=False, urgent=False, type=None):
        """to: a MAC address or a list. Returns a handle, reported later as Result if reliable.
        type: number of a common or private format; see arisr.data for the common ones."""
        data = data.encode() if isinstance(data, str) else bytes(data)
        dests = [mac_bytes(to)] if isinstance(to, (str, bytes)) else [mac_bytes(x) for x in to]
        p = self.request(0x10, bytes([RELIABLE * reliable | URGENT * urgent | TYPED * (type is not None), net, len(dests)])
                         + b"".join(dests) + (b"" if type is None else struct.pack(">H", type)) + data)
        return p[0] << 8 | p[1]

    def send_courier(self, data, to, dst_net, net=0):
        data = data.encode() if isinstance(data, str) else bytes(data)
        p = self.request(0x11, bytes([net]) + net_bytes(dst_net) + mac_bytes(to) + data)
        return p[0] << 8 | p[1]

    def set_key(self, key, to=None, admin_key=bytes(16), net=0, timeout=60):
        """Gives a module the next key of a network, by radio, or to this one if to is None. True when it has stored it.
        Nothing changes until use_key(). admin_key is the one that module was configured with."""
        if len(key) != 16 or len(admin_key) != 16:
            raise ValueError("a key has 16 bytes")
        mac = mac_text(mac_bytes(to or self.info().mac))
        serial = max(int(time.time() * 1000), self._serial + 1)
        self._serial = serial
        p = self.request(0x12, mac_bytes(mac) + admin_key + serial.to_bytes(6, "big") + bytes([net]) + key)
        handle, keep, end = p[0] << 8 | p[1], [], time.monotonic() + timeout
        try:
            while time.monotonic() < end:
                for e in self.events(0):
                    if isinstance(e, KeyResult) and e.mac == mac:
                        if e.error:
                            raise ArisrError("%s refused the key: %s" % (mac, ERRORS.get(e.error, "error %d" % e.error)))
                        return True
                    if isinstance(e, Result) and e.handle == handle:
                        if not e.ok:
                            return False
                    else:
                        keep.append(e)
                self._pump()
            return False
        finally:
            self.inbox.extendleft(reversed(keep))

    def use_key(self, net=0):
        """Changes to the key given with set_key(). The modules that have it follow; the others are left out in one hour."""
        self.request(0x13, bytes([net]))

    def wait(self, handle, timeout=60):
        """True if delivered. Keeps the messages that arrive in the meantime."""
        keep, end = [], time.monotonic() + timeout
        try:
            while time.monotonic() < end:
                for e in self.events(0):
                    if isinstance(e, Result) and e.handle == handle:
                        return e.ok
                    keep.append(e)
                self._pump()
            raise ArisrError("no result within %s s" % timeout)
        finally:
            self.inbox.extendleft(reversed(keep))

    def peers(self):
        p, out = self.request(0x20), []
        for i in range(0, len(p) - 28, 29):
            n, f, role, metric, snr, rssi, srtt, mac, nxt, lat, lon = struct.unpack(">4BbhH6s6sii", p[i:i + 29])
            out.append(Peer(n, bool(f & 1), bool(f & 2), bool(f & 4), ROLES[role] if role < 4 else role, metric, snr, rssi, srtt,
                            mac_text(mac), mac_text(nxt), lat / 1e7, lon / 1e7))
        return out

    def stats(self):
        p = self.request(0x21)
        return dict(zip(STATS, struct.unpack(">%dI" % (len(p) // 4), p)))

    def monitor(self, on=True):
        self.request(0x30, bytes([on]))
