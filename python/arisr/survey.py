# Copyright (C) 2025-2026 - ARIS Alliance
# SPDX-License-Identifier: GPL-2.0-or-later
"""Measures a link: sends acknowledged messages and watches every chunk they cost.

The protocol repeats what gets lost, so counting delivered messages hides a bad link. Here the transmissions are counted too.
"""
import collections
import struct
import time

from . import ArisrError, Chunk, Result, mac_bytes

# rssi and snr are those of the acknowledgement as heard here, None if none was heard. relayed: it came through another node
Sample = collections.namedtuple("Sample", "n time ok seconds transmissions rssi snr relayed")


def header(raw):
    """(opt, relayed, origin, destination) of a version 3 chunk, None if it is something else."""
    if len(raw) < 24 or raw[8] >> 4 != 3:
        return None
    ctrl = struct.unpack(">I", raw[8:12])[0]
    return ctrl >> 17 & 7, bool(ctrl >> 16 & 1), raw[12:18], raw[18:24]


def survey(m, to, count=20, interval=1.0, size=16, net=0, timeout=300):
    """Yields a Sample for each message. The other messages that arrive meanwhile are dropped."""
    me, other = mac_bytes(m.info().mac), mac_bytes(to)
    m.monitor(True)
    try:
        for n in range(1, count + 1):
            for _ in m.events(0):
                pass
            start, when = time.monotonic(), time.time()
            h = m.send((b"range %d " % n).ljust(size, b".")[:size], to=other, net=net, reliable=True)
            sent, ack, ok = 0, (None, None, False), None
            for e in m.events(timeout):
                if isinstance(e, Chunk):
                    c = header(e.raw)
                    if c and e.direction == "tx" and c[0] == 0 and c[2] == me and c[3] == other and not c[1]:
                        sent += 1
                    elif c and e.direction == "rx" and c[0] == 1 and c[2] == other and c[3] == me:
                        ack = (e.rssi, e.snr, c[1])
                elif isinstance(e, Result) and e.handle == h:
                    ok = e.ok
                    break
            if ok is None:
                raise ArisrError("no result within %s s: the duty cycle of the region may be used up" % timeout)
            yield Sample(n, when, ok, time.monotonic() - start, sent, *ack)
            if n < count:
                time.sleep(interval)
    finally:
        m.monitor(False)


def summary(samples):
    """Totals of a list of samples, None if it is empty."""
    if not samples:
        return None
    heard = [s for s in samples if s.rssi is not None]
    good = sorted(s.seconds for s in samples if s.ok)
    return dict(messages=len(samples), delivered=sum(s.ok for s in samples),
                first_try=sum(s.ok and s.transmissions == 1 for s in samples), transmissions=sum(s.transmissions for s in samples),
                relayed=sum(s.relayed for s in samples), median_s=good[len(good) // 2] if good else None,
                rssi=sum(s.rssi for s in heard) / len(heard) if heard else None,
                snr=sum(s.snr for s in heard) / len(heard) if heard else None, snr_min=min((s.snr for s in heard), default=None))
