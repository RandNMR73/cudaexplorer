"""Reads an XProf capture (.xplane.pb) with the standard library only.

The layout is xplane.proto in openxla/xla (third_party/tsl/tsl/profiler/protobuf). Field numbers below are from that file. A capture
comes from somewhere else, so every length is checked before it is used, and a damaged file is a ValueError.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field


def fields(buf, start=0, end=None):
    """Each field of one message: (number, wire type, value). Lengths come back as (start, end) into `buf`, so nothing is copied."""
    i, end = start, len(buf) if end is None else end

    def varint(i):
        out = shift = 0
        while True:
            if i >= end or shift > 63:
                raise ValueError("The capture is damaged: a number runs past its end.")
            b = buf[i]
            i += 1
            out |= (b & 127) << shift
            if b < 128:
                return out & (1 << 64) - 1, i
            shift += 7
    while i < end:
        key, i = varint(i)
        n, kind = key >> 3, key & 7
        if kind == 0:
            v, i = varint(i)
        elif kind in (1, 5):
            size = 8 if kind == 1 else 4
            if i + size > end:
                raise ValueError("The capture is damaged: a value runs past its end.")
            v, i = bytes(buf[i:i + size]), i + size
        elif kind == 2:
            size, i = varint(i)
            if i + size > end:
                raise ValueError("The capture is damaged: a part runs past its end.")
            v, i = (i, i + size), i + size
        else:
            raise ValueError(f"This isn't an XProf capture: it has a field of kind {kind}.")
        if n == 0:
            raise ValueError("This isn't an XProf capture: it has a field numbered 0.")
        yield n, kind, v


def signed(v):
    return v - (1 << 64) if v >> 63 else v


@dataclass
class Event:
    name: str
    start: float            # seconds since the epoch of the capture's clock
    seconds: float
    stats: dict             # the event's own, over the ones all events of this name share


@dataclass
class Line:
    name: str
    events: list = field(default_factory=list)


@dataclass
class Plane:
    name: str
    lines: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    kinds: dict = field(default_factory=dict)       # event name -> shared stats, also for events that never ran (the compiled programs)

    def line(self, name):
        return next((x for x in self.lines if x.name == name), None)


def read(data) -> list[Plane]:
    """The planes of a capture: one for each chip, and some for the host."""
    buf = memoryview(data)

    def text(span):
        return bytes(buf[span[0]:span[1]]).decode("utf-8", "replace")

    def stat(span, names):
        key, value = 0, None
        for n, _, v in fields(buf, *span):
            if n == 1:
                key = v
            elif n == 2:
                value = struct.unpack("<d", v)[0]
            elif n == 3:
                value = v
            elif n == 4:
                value = signed(v)
            elif n == 5:
                value = text(v)
            elif n == 6:
                value = bytes(buf[v[0]:v[1]])
            elif n == 7:                    # a string kept once, as the name of another stat
                value = names.get(v, "")
        return names.get(key, f"stat {key}"), value

    def entry(span):
        """A map's entry: its key, and where its value is."""
        key, value = 0, None
        for n, _, v in fields(buf, *span):
            if n == 1:
                key = v
            elif n == 2:
                value = v
        return key, value

    def plane(span):
        name, lines, events, names, own = "", [], [], {}, []
        for n, _, v in fields(buf, *span):
            if n == 2:
                name = text(v)
            elif n == 3:
                lines.append(v)
            elif n == 4:
                events.append(v)
            elif n == 5:
                key, value = entry(v)
                if value:
                    names[key] = next((text(x) for m, _, x in fields(buf, *value) if m == 2), "")
            elif n == 6:
                own.append(v)
        out, kinds = Plane(name, stats=dict(stat(s, names) for s in own)), {}
        for e in events:
            key, value = entry(e)
            label, shown, shared = "", "", {}
            for n, _, v in fields(buf, *value) if value else ():
                if n == 2:
                    label = text(v)
                elif n == 4:
                    shown = text(v)
                elif n == 5:
                    k, x = stat(v, names)
                    shared[k] = x
            if shown and shown != label:
                shared["shown"] = shown
            kinds[key] = (label, shared)
            out.kinds[label] = shared
        for where in lines:
            line, zero, found = Line(""), 0, []
            for n, _, v in fields(buf, *where):
                if n == 2:
                    line.name = text(v)
                elif n == 3:
                    zero = signed(v)
                elif n == 4:
                    found.append(v)
            for e in found:
                key = offset = length = 0
                mine = []
                for n, _, v in fields(buf, *e):
                    if n == 1:
                        key = v
                    elif n == 2:
                        offset = signed(v)
                    elif n == 3:
                        length = signed(v)
                    elif n == 4:
                        mine.append(v)
                label, shared = kinds.get(key, (f"event {key}", {}))
                line.events.append(Event(label, zero / 1e9 + offset / 1e12, length / 1e12, {**shared, **dict(stat(s, names) for s in mine)} if mine else shared))
            out.lines.append(line)
        return out
    planes = [plane(v) for n, kind, v in fields(buf) if n == 1 and kind == 2]
    if not planes:
        raise ValueError("This isn't an XProf capture, or it is empty.")
    return planes
