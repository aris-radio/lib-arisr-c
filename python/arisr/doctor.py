# Copyright (C) 2025-2026 - ARIS Alliance
# SPDX-License-Identifier: GPL-2.0-or-later
"""Looks for what is wrong with the modules connected to this computer. It never transmits and changes nothing."""
from . import ArisrError, Module

OK, NOTE, BAD = "ok", "note", "BAD"
BANDS = {"EU868": (863, 870), "EU433": (433, 435), "US915": (902, 928), "AU915": (915, 928), "AS923": (915, 928), "IN865": (865, 867), "KR920": (920, 923), "EU869": (869.4, 869.65)}


class Ear:
    """Counts what arrives: silence and noise have different causes."""

    def __init__(self, io):
        self.io, self.bytes = io, 0

    def read(self, n):
        d = self.io.read(n)
        self.bytes += len(d)
        return d

    def __getattr__(self, name):
        return getattr(self.io, name)


def usb_ports():
    from serial.tools import list_ports
    return [p.device for p in list_ports.comports() if p.vid is not None]


def one(m):
    """What a module says of itself: (Info or None, [(level, what, advice)])."""
    ear = m.io = Ear(m.io)
    try:
        i = m.info()
    except ArisrError:
        if ear.bytes:
            return None, [(BAD, "it sends something that cannot be understood", "on an STM32F411 it is the firmware for another crystal: read the metal can, and load the image with crystal25 "
                           "if it says 25.000, or the other one. If not, the adapter is not at 3.3 V or GND is not joined")]
        return None, [(BAD, "it does not answer", "is the light flashing? No: power, and load the firmware. Yes: RX and TX swapped (RX of the adapter goes to PA9), GND not joined, or another program has the port. On an STM32F411, a light that flashes three times faster or slower than it should is "
                      "the firmware for another crystal: 25.000 needs the image with crystal25")]
    out = [(OK, "firmware %s, address %s" % (i.version, i.mac), "")]
    if i.state == "unprovisioned":
        return i, out + [(BAD, "it has no network", "arisr config --net-a NAME --region %s" % i.region)]
    if i.state == "no radio":
        return i, out + [(BAD, "it does not find its radio", "3.3 V and GND of the radio, then NSS, SCK, MISO, MOSI and RESET. An SX1262 also needs BUSY on PB5, and firmware 2.3 or newer")]
    out.append((OK, "radio found: %s, %.3f MHz, %s" % (i.region, i.freq_hz / 1e6, "SF%d" % i.sf if i.sf else "FSK"), ""))
    low, high = BANDS.get(i.region, (0, 9999))
    if not low <= i.freq_hz / 1e6 <= high:
        out.append((BAD, "the frequency is outside the band of its region", "arisr config --freq-a, or the right --region"))
    peers, s = m.peers(), m.stats()
    near = [p for p in peers if p.reachable]
    if near:
        out.append((OK, "reaches %d: %s" % (len(near), ", ".join("%s (%d dBm)" % (p.mac, p.rssi) for p in near)), ""))
        if any(p.mac == p.next and p.rssi > -25 for p in near):
            out.append((NOTE, "a signal so strong can saturate the radio", "separate the nodes, or arisr config --power 2"))
    elif s["rx"] == 0 and s["foreign"] == 0 and s["dropped"] == 0:
        out.append((NOTE, "it has heard nobody yet", "wait two minutes. Then: antenna, wire of DIO0 (DIO1 on an SX1262), and the same region and SF in all the nodes"))
    elif s["foreign"]:
        out.append((NOTE, "it only hears other networks", "the name of the network (--net-a) must be equal in all the nodes"))
    else:
        out.append((NOTE, "it hears chunks and accepts none", "the key is different: write it again in all the nodes"))
    if s["auth_fail"]:
        out.append((NOTE, "%d chunks with a wrong signature" % s["auth_fail"], "a node with another key, or somebody trying"))
    if s["failed"]:
        out.append((NOTE, "%d messages were not delivered" % s["failed"], "distance, antennas, or the other node was off"))
    if s["tx"] == 0:
        out.append((NOTE, "it has not transmitted yet", "it announces itself in the first minutes"))
    return i, out


def together(found):
    """Compares the modules: {port: Info}."""
    out, ports = [], [p for p, i in found.items() if i and i.state != "unprovisioned"]
    for a, b in zip(ports, ports[1:]):
        x, y = found[a], found[b]
        for name, u, v in (("region", x.region, y.region), ("radio", x.sf and "SF%d" % x.sf or "FSK", y.sf and "SF%d" % y.sf or "FSK"), ("frequency", x.freq_hz, y.freq_hz)):
            if u != v:
                out.append((BAD, "%s differs: %s in %s, %s in %s" % (name, u, a, v, b), "they cannot hear each other: make it equal with arisr config"))
        if x.mac == y.mac:
            out.append((BAD, "%s and %s have the same address" % (a, b), "is it the same module twice? If not, arisr config --mac"))
        if x.version != y.version:
            out.append((NOTE, "different firmware: %s and %s" % (x.version, y.version), "it can work, but use the same one while you test"))
    if len(ports) > 1 and not out:
        out.append((OK, "their settings agree. The name and the key of the network cannot be read, so they are not compared", ""))
    return out


def show(lines, say):
    for level, what, advice in lines:
        say("  %-4s  %s" % (level, what))
        if advice:
            say("        -> " + advice)


def doctor(ports, say=print, connect=Module):
    ports = ports or usb_ports()
    if not ports:
        say("no USB serial port\n        -> another cable: many only charge. On Windows, the driver of the adapter")
        return 1
    found, bad = {}, False
    for p in ports:
        say(p)
        try:
            with connect(p) as m:
                found[p], lines = one(m)
        except (ArisrError, OSError) as e:
            found[p], lines = None, [(BAD, "it cannot be used: %s" % e, "close other programs that use it. On Linux, your user must be in the group dialout")]
        show(lines, say)
        bad |= any(x[0] == BAD for x in lines)
    lines = together(found)
    if lines:
        say("together")
        show(lines, say)
        bad |= any(x[0] == BAD for x in lines)
    return 1 if bad else 0
