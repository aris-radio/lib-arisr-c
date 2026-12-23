# Copyright (C) 2025-2026 - ARIS Alliance
# SPDX-License-Identifier: GPL-2.0-or-later
import argparse
import csv
import getpass
import os
import sys

from . import ArisrError, BROADCAST, Chunk, Message, Module, RADIOS, REGIONS, ROLES, data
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


def secret(name, prompt):
    """From the environment or typed: a key in the command line would stay in the history."""
    return bytes.fromhex(os.environ.get(name) or getpass.getpass(prompt + " (32 hexadecimal digits): "))


def rekey(m, a):
    with open(a.modules) as f:
        rows = [x.split() for x in (line.split("#")[0] for line in f) if x.strip()]
    if any(len(r) != 2 for r in rows):
        raise ValueError("each line of %s must have a MAC and an administration key" % a.modules)
    todo = [(mac, bytes.fromhex(k)) for mac, k in rows]
    key, silent = secret("ARISR_NEXT_KEY", "Next key of the network"), []
    for mac, admin in todo:
        ok = any(m.set_key(key, mac, admin, a.net, 30) for _ in range(a.tries))
        print("%s %s" % (mac, "has the next key" if ok else "DOES NOT ANSWER"), flush=True)
        if not ok:
            silent.append(mac)
    if silent and not a.leave_out:
        print("\nThe key has not changed. Run it again when they answer, or with --leave-out to go on without them.")
        return 1
    m.set_key(key, net=a.net)
    m.use_key(a.net)
    print("changed: the modules follow as soon as they hear it")
    return 0


def bridge(m, a):
    from .bridge import Bridge, connect
    client, start = connect(a.broker, a.user, os.environ.get("ARIS_MQTT_PASSWORD") or (getpass.getpass("Password of the broker: ") if a.user else None), a.tls)
    b = Bridge(m, client, a.prefix, None if a.no_discovery else a.discovery, a.public, not a.read_only, lambda x: print(x, flush=True))
    start(b)
    print("from the radio to %s, topics %s/#" % (a.broker, a.prefix), flush=True)
    try:
        b.run()
    finally:
        client.publish(a.prefix + "/bridge/status", "offline", retain=True).wait_for_publish(2)
        client.disconnect()
        client.loop_stop()


def quantities(words):
    out = b""
    for w in words:
        name, eq, v = w.partition("=")
        name, _, ch = name.partition(":")
        if not eq:
            raise ValueError("write it as quantity=value: %s" % w)
        value = tuple(float(x) for x in v.split(",")) if name == "position" else float(v)
        if name == "position" and len(value) != 2:
            raise ValueError("write a position as position=39.48,-0.34")
        out += data.item(name, value, int(ch or 0))
    return out


def readable(e):
    if e.type in (data.MEASURES, data.COMMANDS):
        try:
            return ("set " if e.type == data.COMMANDS else "") + data.text(e.data)
        except ValueError:
            pass
    return "%s%r" % ("" if e.type is None else "type=0x%04x " % e.type, e.data)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="arisr", description="Talk to an ARISR radio module")
    ap.add_argument("-p", "--port", default=os.environ.get("ARISR_PORT"), help="serial port or pyserial URL (default: $ARISR_PORT)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    o = sub.add_parser("doctor", help="find out what is wrong. It does not transmit")
    o.add_argument("ports", nargs="*", help="default: --port, or every USB serial port")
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
    d = sub.add_parser("measure", help="send measurements that any ARIS device understands")
    d.add_argument("quantities", nargs="+", metavar="QUANTITY[:CHANNEL]=VALUE", help="for example temperature=21.5 battery=80. Known: " + " ".join(data.KINDS))
    d.add_argument("-t", "--to", help="destination MAC (default: broadcast)"), d.add_argument("-n", "--net", type=int, default=0)
    d.add_argument("--set", action="store_true", help="it is an order, not a measurement")
    b = sub.add_parser("bridge", help="connect the radio with MQTT and Home Assistant")
    b.add_argument("--broker", default="localhost", metavar="HOST[:PORT]"), b.add_argument("--user", help="the password is asked, or taken from $ARIS_MQTT_PASSWORD")
    b.add_argument("--tls", action="store_true"), b.add_argument("--prefix", default="aris"), b.add_argument("--discovery", default="homeassistant", metavar="PREFIX")
    b.add_argument("--no-discovery", action="store_true"), b.add_argument("--read-only", action="store_true", help="nobody can send by radio through MQTT")
    b.add_argument("--public", action="store_true", help="also messages without authentication, which anybody can forge")
    r = sub.add_parser("range", help="measure the link with another module")
    r.add_argument("-t", "--to", required=True, help="MAC of the other module")
    r.add_argument("-c", "--count", type=int, default=20), r.add_argument("-i", "--interval", type=float, default=1, metavar="SECONDS")
    r.add_argument("-s", "--size", type=int, default=16, metavar="BYTES"), r.add_argument("-n", "--net", type=int, default=0)
    r.add_argument("--csv", metavar="FILE", help="add the samples to this file")
    k = sub.add_parser("rekey", help="change the network key by radio")
    k.add_argument("modules", metavar="FILE", help="a line for each of the other modules: MAC and administration key")
    k.add_argument("-n", "--net", type=int, default=0), k.add_argument("--tries", type=int, default=3)
    k.add_argument("--leave-out", action="store_true", help="change even if some do not answer: they will be out of the network")
    c = sub.add_parser("config", help="configure the module")
    c.add_argument("--net-a", metavar="ID"), c.add_argument("--net-b", metavar="ID")
    c.add_argument("--public-a", action="store_true"), c.add_argument("--public-b", action="store_true")
    c.add_argument("--admin", action="store_true", help="ask for an administration key, which allows rekey")
    c.add_argument("--radio", choices=RADIOS, help="lora: far. fsk50: 9 times faster, nearer. The same in the whole network")
    c.add_argument("--role", choices=ROLES), c.add_argument("--region", choices=REGIONS)
    c.add_argument("--radio-b", choices=RADIOS + ["same"], help="of the second radio, which carries network B")
    c.add_argument("--region-b", choices=REGIONS + ["same"]), c.add_argument("--sf-b", choices=[str(x) for x in range(7, 13)] + ["same"])
    c.add_argument("--sf", type=int, choices=range(7, 13)), c.add_argument("--power", type=int, metavar="dBm")
    c.add_argument("--relay", type=int, choices=(0, 1)), c.add_argument("--legacy", type=int, choices=(0, 1))
    c.add_argument("--hello-s", type=int), c.add_argument("--mac")
    c.add_argument("--freq-a", type=int, metavar="Hz"), c.add_argument("--freq-b", type=int, metavar="Hz")
    c.add_argument("--position", type=float, nargs=2, metavar=("LAT", "LON"))
    a = ap.parse_args(argv)

    if a.cmd == "keygen":
        print(os.urandom(16).hex())
        return 0
    if a.cmd == "doctor":
        from .doctor import doctor
        return doctor(a.ports or ([a.port] if a.port else []))
    if not a.port:
        ap.error("--port or ARISR_PORT is needed")
    with Module(a.port) as m:
        if a.cmd == "info":
            for k, v in m.info()._asdict().items():
                print("%-9s %s" % (k, v))
            for k, v in m.second_radio().items():
                print("%-9s %s" % (k, v))
        elif a.cmd == "peers":
            print("%-17s %3s %-8s %-9s %4s %5s %5s  %s" % ("mac", "net", "role", "route", "cost", "rssi", "snr", "next hop"))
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
        elif a.cmd == "measure":
            h = m.send(quantities(a.quantities), a.to or BROADCAST, a.net, reliable=bool(a.to), type=data.COMMANDS if a.set else data.MEASURES)
            if a.to:
                ok = m.wait(h)
                print("delivered" if ok else "not delivered")
                return 0 if ok else 1
        elif a.cmd == "bridge":
            bridge(m, a)
        elif a.cmd == "range":
            return measure(m, a)
        elif a.cmd == "rekey":
            return rekey(m, a)
        elif a.cmd == "config":
            kw = {k: getattr(a, k) for k in "radio role region sf radio_b region_b sf_b power relay legacy hello_s mac freq_a freq_b position".split()}
            for x in "ab":
                net = getattr(a, "net_" + x)
                if net:
                    key = b"" if getattr(a, "public_" + x) else secret("ARISR_KEY_" + x.upper(), "Key of network " + net)
                    kw["net_" + x] = (net, key)
            if a.admin:
                kw["admin_key"] = secret("ARISR_ADMIN_KEY", "Administration key of this module")
            m.configure(**kw)
            print("saved, the module restarts")
        else:
            if a.cmd == "monitor":
                m.monitor()
            for e in m.events():
                if isinstance(e, Message):
                    print("%s -> %s  hops=%d%s  %s" % (e.origin, e.dest, e.hops, "" if e.authenticated else "  UNAUTHENTICATED", readable(e)), flush=True)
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
