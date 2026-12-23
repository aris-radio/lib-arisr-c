# Copyright (C) 2025-2026 - ARIS Alliance
# SPDX-License-Identifier: GPL-2.0-or-later
"""ARIS Data: measurements that devices of different makers understand.

    from arisr import data
    m.send(data.pack(temperature=21.5, battery=80), type=data.MEASURES)
    for q in data.unpack(msg.data): print(q.name, q.value, q.unit)
"""
import collections

MEASURES, COMMANDS = 1, 2               # types of message: "this is what I have", "set this"
PRIVATE = 0xC0                          # quantities from here on mean what each maker decides

Kind = collections.namedtuple("Kind", "id unit decimals")
Quantity = collections.namedtuple("Quantity", "name value unit channel id")

KINDS = {
    "temperature": Kind(1, "\u00b0C", 2), "humidity": Kind(2, "%", 2), "pressure": Kind(3, "hPa", 2), "battery": Kind(4, "%", 0),
    "voltage": Kind(5, "V", 3), "current": Kind(6, "A", 3), "power": Kind(7, "W", 3), "energy": Kind(8, "kWh", 3),
    "illuminance": Kind(9, "lx", 0), "co2": Kind(10, "ppm", 0), "pm2_5": Kind(11, "\u00b5g/m\u00b3", 1), "pm10": Kind(12, "\u00b5g/m\u00b3", 1),
    "soil_moisture": Kind(13, "%", 2), "distance": Kind(14, "m", 3), "speed": Kind(15, "m/s", 2), "direction": Kind(16, "\u00b0", 1),
    "rain": Kind(17, "mm", 1), "weight": Kind(18, "kg", 3), "volume": Kind(19, "m\u00b3", 3), "flow": Kind(20, "L/min", 2),
    "sound": Kind(21, "dB", 1), "ph": Kind(22, "", 2), "conductivity": Kind(23, "\u00b5S/cm", 0), "acceleration": Kind(24, "m/s\u00b2", 3),
    "switch": Kind(32, "", 0), "open": Kind(33, "", 0), "motion": Kind(34, "", 0), "leak": Kind(35, "", 0), "smoke": Kind(36, "", 0),
    "alarm": Kind(37, "", 0), "presses": Kind(38, "", 0), "level": Kind(39, "%", 0),
    "position": Kind(48, "\u00b0", 7), "altitude": Kind(49, "m", 2), "uptime": Kind(50, "s", 0), "time": Kind(51, "s", 0),
}
NAMES = {k.id: n for n, k in KINDS.items()}
ON_OFF = ("switch", "open", "motion", "leak", "smoke", "alarm")


def _int(v):
    n = next((n for n in range(1, 9) if -1 << 8 * n - 1 <= v < 1 << 8 * n - 1), 0)
    if not n:
        raise ValueError("the value does not fit in 8 bytes")
    return v.to_bytes(n, "big", signed=True)


def item(name, value, channel=0):
    """One quantity. name: one of KINDS, or the number of a private one (0xC0 to 0xFF, whole values)."""
    if not 0 <= channel <= 31:
        raise ValueError("a channel goes from 0 to 31")
    if isinstance(name, int):
        if not PRIVATE <= name <= 255:
            raise ValueError("private quantities go from 192 to 255")
        code, v = name, _int(value)
    elif name not in KINDS:
        raise ValueError("unknown quantity: %s" % name)
    elif name == "position":
        code, v = 48, b"".join(round(x * 1e7).to_bytes(4, "big", signed=True) for x in value)
    else:
        code, v = KINDS[name].id, _int(round(value * 10 ** KINDS[name].decimals))
    return bytes([code, len(v) - 1 << 5 | channel]) + v


def pack(**quantities):
    """pack(temperature=21.5, switch=[1, 0]): a list gives the values of channels 0, 1, 2..."""
    out = b""
    for name, v in quantities.items():
        for ch, x in enumerate(v if isinstance(v, list) else [v]):
            out += item(name, x, ch)
    return out


def unpack(data):
    """List of Quantity. The ones of a newer version of the standard come with the name None and their raw value."""
    out, i = [], 0
    while i < len(data):
        if i + 2 > len(data):
            raise ValueError("ARIS Data: cut")
        code, n, ch = data[i], (data[i + 1] >> 5) + 1, data[i + 1] & 31
        raw = data[i + 2:i + 2 + n]
        if len(raw) < n:
            raise ValueError("ARIS Data: cut")
        i += 2 + n
        name = NAMES.get(code)
        if name == "position":
            if n != 8:
                raise ValueError("ARIS Data: a position has 8 bytes")
            v = tuple(int.from_bytes(raw[k:k + 4], "big", signed=True) / 1e7 for k in (0, 4))
        else:
            v = int.from_bytes(raw, "big", signed=True)
            if name and KINDS[name].decimals:
                v = round(v / 10 ** KINDS[name].decimals, KINDS[name].decimals)
        out.append(Quantity(name, v, KINDS[name].unit if name else "", ch, code))
    return out


def text(data):
    """For people: "temperature 21.5 C, switch[1] 0"."""
    return ", ".join("%s%s %s%s" % (q.name or "quantity %d" % q.id, "[%d]" % q.channel if q.channel else "",
                                    "%.6f %.6f" % q.value if q.name == "position" else q.value, " " + q.unit if q.unit and q.name != "position" else "")
                     for q in unpack(data))
