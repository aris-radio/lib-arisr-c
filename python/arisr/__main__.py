# Copyright (C) 2025-2026 - ARIS Alliance
# SPDX-License-Identifier: GPL-2.0-or-later
import argparse
import csv
import getpass
import os
import sys

from . import ArisrError, Chunk, Message, Module, REGIONS, ROLES
from .survey import Sample, summary, survey


def measure(m, a):
    done, out = [], open(a.csv, "a", newline="") if a.csv else None
    try:
        table = csv.writer(out) if out else None
        if out and out.tell() == 0:
            table.writerow(Sample._fields)
        for s in survey(m, a.to, a.count, a.interval, a.size, a.net):
            done.append(s)
            signal = "rssi=%d snr=%d%s" % (s.rssi, s.snr, " relayed" if s.relayed else "") if s.rssi is not None else ""
            print("%3d %-4s %6.2f s  transmissions=%d  %s" % (s.n, "ok" if s.ok else "LOST", s.seconds, s.transmissions, signal), flush=True)
            if out:
                table.writerow(s)
                out.flush()
    except KeyboardInterrupt:
        pass                            # walking away from the other module, one stops when it is far enough
    finally:
        if out:
            out.close()
    t = summary(done)
    if not t:
        return 1
    print("\n%(delivered)d of %(messages)d delivered, %(first_try)d at the first try, %(transmissions)d transmissions" % t)
    if t["rssi"] is not None:
        print("median %.2f s, mean RSSI %.0f dBm, SNR mean %.1f dB, lowest %d dB" % (t["median_s"] or 0, t["rssi"], t["snr"], t["snr_min"]))
    if t["relayed"]:
        print("%(relayed)d answers came through another node: this is not the range of a direct link" % t)
    return 0 if t["delivered"] else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="arisr", description="Talk to an ARISR LoRa module")
    ap.add_argument("-p", "--port", default=os.environ.get("ARISR_PORT"), help="serial port or pyserial URL (default: $ARISR_PORT)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("info", help="state of the module")
    sub.add_parser("peers", help="nodes heard or reachable")
    sub.add_parser("stats", help="counters")
    sub.add_parser("listen", help="print the messages received")
    sub.add_parser("monitor", help="print every chunk on the air")
    sub.add_parser("keygen", help="create a random network key")
    s = sub.add_parser("send", help="send a text")
    s.add_argument("text")
    s.add_argument("-t", "--to", action="append", help="destination MAC, repeatable (default: broadcast)")
    s.add_argument("-n", "--net", type=int, default=0)
    s.add_argument("-u", "--urgent", action="store_true")
    s.add_argument("--courier", metavar="NET", help="destination network, through a courier")
    r = sub.add_parser("range", help="measure the link with another module")
    r.add_argument("-t", "--to", required=True, help="MAC of the other module")
    r.add_argument("-c", "--count", type=int, default=20), r.add_argument("-i", "--interval", type=float, default=1, metavar="SECONDS")
    r.add_argument("-s", "--size", type=int, default=16, metavar="BYTES"), r.add_argument("-n", "--net", type=int, default=0)
    r.add_argument("--csv", metavar="FILE", help="add the samples to this file")
    c = sub.add_parser("config", help="configure the module")
    c.add_argument("--net-a", metavar="ID"), c.add_argument("--net-b", metavar="ID")
    c.add_argument("--public-a", action="store_true"), c.add_argument("--public-b", action="store_true")
    c.add_argument("--role", choices=ROLES), c.add_argument("--region", choices=REGIONS)
    c.add_argument("--sf", type=int, choices=range(7, 13)), c.add_argument("--power", type=int, metavar="dBm")
    c.add_argument("--relay", type=int, choices=(0, 1)), c.add_argument("--legacy", type=int, choices=(0, 1))
    c.add_argument("--hello-s", type=int), c.add_argument("--mac")
    c.add_argument("--freq-a", type=int, metavar="Hz"), c.add_argument("--freq-b", type=int, metavar="Hz")
    c.add_argument("--position", type=float, nargs=2, metavar=("LAT", "LON"))
    a = ap.parse_args(argv)

    if a.cmd == "keygen":
        print(os.urandom(16).hex())
        return 0
    if not a.port:
        ap.error("--port or ARISR_PORT is needed")
    with Module(a.port) as m:
        if a.cmd == "info":
            for k, v in m.info()._asdict().items():
                print("%-9s %s" % (k, v))
        elif a.cmd == "peers":
            print("%-17s %3s %-8s %-9s %4s %5s %5s  %s" % ("mac", "net", "role", "route", "hops", "rssi", "snr", "next hop"))
            for p in m.peers():
                print("%-17s %3d %-8s %-9s %4s %5d %5d  %s" % (p.mac, p.net, p.role, "direct" if p.mac == p.next else "relayed" if p.reachable else "-",
                                                              p.metric if p.reachable else "-", p.rssi, p.snr, p.next if p.reachable else "-"))
        elif a.cmd == "stats":
            for k, v in m.stats().items():
                print("%-11s %d" % (k, v))
        elif a.cmd == "send":
            if a.courier:
                if not a.to or len(a.to) != 1:
                    ap.error("--courier needs exactly one --to")
                h = m.send_courier(a.text, a.to[0], a.courier, a.net)
            elif a.to:
                h = m.send(a.text, a.to, a.net, reliable=True, urgent=a.urgent)
            else:
                m.send(a.text, net=a.net)
                return 0
            ok = m.wait(h)
            print("handed to a courier" if ok and a.courier else "delivered" if ok else "not delivered")
            return 0 if ok else 1
        elif a.cmd == "range":
            return measure(m, a)
        elif a.cmd == "config":
            kw = {k: getattr(a, k) for k in "role region sf power relay legacy hello_s mac freq_a freq_b position".split()}
            for x in "ab":
                net = getattr(a, "net_" + x)
                if net:                 # the key never travels through the command line: it would stay in the history
                    key = b"" if getattr(a, "public_" + x) else bytes.fromhex(
                        os.environ.get("ARISR_KEY_" + x.upper()) or getpass.getpass("Key of network %s (32 hexadecimal digits): " % net))
                    kw["net_" + x] = (net, key)
            m.configure(**kw)
            print("saved, the module restarts")
        else:
            if a.cmd == "monitor":
                m.monitor()
            for e in m.events():
                if isinstance(e, Message):
                    print("%s -> %s  hops=%d%s  %r" % (e.origin, e.dest, e.hops, "" if e.authenticated else "  UNAUTHENTICATED", e.data), flush=True)
                elif isinstance(e, Chunk) and a.cmd == "monitor":
                    print("%s radio=%d rssi=%d snr=%d %s" % (e.direction, e.radio, e.rssi, e.snr, e.raw.hex()), flush=True)
    return 0


def run():
    try:
        sys.exit(main())
    except (ArisrError, ValueError, OSError) as e:
        sys.exit("arisr: %s" % e)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    run()
