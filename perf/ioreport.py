"""What macOS keeps count of about the chip's energy and clocks, without root: IOReport. Standard library only.

    import ioreport
    r = ioreport.Reader(("Energy Model",))              # Unavailable says why when this Mac can't
    a = r.read(); ...; b = r.read()
    ioreport.since(a, b)                                # {(group, subgroup, channel): {"unit", "value", "joules"} or {"unit", "states"}}

    python3 perf/ioreport.py [GROUP ...]                # one second of this Mac, to look at

IOReport is a PRIVATE library: Apple documents neither it nor its channels, and a macOS update can change both. The energies are Apple's own estimate
and count the whole Mac, every program and the screen's drawing too. Some channels contain others ("CPU Energy" holds "ECPU" and "PCPU"; "GPU" and
"GPU Energy" are one quantity twice), so never add up a group. Channel names carry no serial numbers, and nothing else is read.
"""
from __future__ import annotations

import ctypes
import sys
import time
from ctypes import POINTER, byref, c_bool, c_char_p, c_int32, c_int64, c_long, c_uint32, c_uint64, c_void_p

JOULES = {"J": 1.0, "mJ": 1e-3, "uJ": 1e-6, "µJ": 1e-6, "nJ": 1e-9, "pJ": 1e-12}
UTF8 = 0x08000100
SIMPLE, STATE = 1, 2                # IOReportChannelGetFormat; histograms and arrays are left out
CF = {"CFRelease": (None, [c_void_p]), "CFStringCreateWithCString": (c_void_p, [c_void_p, c_char_p, c_uint32]),
      "CFStringGetCString": (c_bool, [c_void_p, c_char_p, c_long, c_uint32]), "CFDictionaryGetValue": (c_void_p, [c_void_p, c_void_p]),
      "CFArrayGetCount": (c_long, [c_void_p]), "CFArrayGetValueAtIndex": (c_void_p, [c_void_p, c_long])}
IO = {"IOReportCopyChannelsInGroup": (c_void_p, [c_void_p, c_void_p, c_uint64, c_uint64, c_uint64]),
      "IOReportMergeChannels": (None, [c_void_p, c_void_p, c_void_p]),
      "IOReportCreateSubscription": (c_void_p, [c_void_p, c_void_p, POINTER(c_void_p), c_uint64, c_void_p]),
      "IOReportCreateSamples": (c_void_p, [c_void_p, c_void_p, c_void_p]), "IOReportChannelGetFormat": (c_int32, [c_void_p]),
      "IOReportChannelGetGroup": (c_void_p, [c_void_p]), "IOReportChannelGetSubGroup": (c_void_p, [c_void_p]),
      "IOReportChannelGetChannelName": (c_void_p, [c_void_p]), "IOReportChannelGetUnitLabel": (c_void_p, [c_void_p]),
      "IOReportSimpleGetIntegerValue": (c_int64, [c_void_p, c_void_p]), "IOReportStateGetCount": (c_int32, [c_void_p]),
      "IOReportStateGetNameForIndex": (c_void_p, [c_void_p, c_int32]), "IOReportStateGetResidency": (c_int64, [c_void_p, c_int32])}


class Unavailable(Exception):
    """This computer can't say, and the text says why."""


def _library(path, functions):
    try:
        lib = ctypes.CDLL(path)         # libIOReport is only in the system's shared cache, so there is no file to look for
    except OSError as err:
        raise Unavailable(f"{path} doesn't load here.") from err
    for name, (result, arguments) in functions.items():
        try:
            f = getattr(lib, name)
        except AttributeError as err:
            raise Unavailable(f"{path} has no {name}; this macOS may have changed it.") from err
        f.restype, f.argtypes = result, arguments
    return lib


class Reader:
    """Reads the named groups, such as "Energy Model" and "GPU Stats". Use it from one thread; close() it, or use `with`."""

    def __init__(self, groups=("Energy Model",)):
        self._sub = self._channels = self._chosen = None
        if sys.platform != "darwin":
            raise Unavailable("IOReport is part of macOS.")
        self._cf = _library("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation", CF)
        self._io = _library("/usr/lib/libIOReport.dylib", IO)
        self._key = self._string("IOReportChannels")
        try:
            for g in groups:
                name = self._string(g)
                found = self._io.IOReportCopyChannelsInGroup(name, None, 0, 0, 0)
                self._cf.CFRelease(name)
                if not found:
                    raise Unavailable(f"This Mac has no IOReport group called {g}.")
                if self._channels is None:
                    self._channels = found
                else:
                    self._io.IOReportMergeChannels(self._channels, found, None)
                    self._cf.CFRelease(found)
            chosen = c_void_p()
            self._sub = self._io.IOReportCreateSubscription(None, self._channels, byref(chosen), 0, None)
            self._chosen = chosen.value
            if not self._sub or not self._chosen:
                raise Unavailable("macOS refused to report on " + ", ".join(groups) + ".")
        except BaseException:
            self.close()
            raise

    def _string(self, text):
        return self._cf.CFStringCreateWithCString(None, text.encode(), UTF8)

    def _text(self, ref):
        room = ctypes.create_string_buffer(256)
        return room.value.decode("utf-8", "replace").strip() if ref and self._cf.CFStringGetCString(ref, room, 256, UTF8) else ""

    def read(self) -> dict:
        """{"at": seconds on time.monotonic(), "took": seconds this reading took, "channels": {(group, subgroup, channel): {...}}}, counted since the Mac started."""
        if not self._sub:
            raise Unavailable("The reader is closed.")
        start = time.monotonic()
        sample = self._io.IOReportCreateSamples(self._sub, self._chosen, None)
        end = time.monotonic()
        if not sample:
            raise Unavailable("macOS gave no sample.")
        out = {}
        try:
            rows = self._cf.CFDictionaryGetValue(sample, self._key)
            for i in range(self._cf.CFArrayGetCount(rows) if rows else 0):
                c = self._cf.CFArrayGetValueAtIndex(rows, i)
                form = self._io.IOReportChannelGetFormat(c)
                if form not in (SIMPLE, STATE):
                    continue
                key = tuple(self._text(f(c)) for f in (self._io.IOReportChannelGetGroup, self._io.IOReportChannelGetSubGroup, self._io.IOReportChannelGetChannelName))
                row = {"unit": self._text(self._io.IOReportChannelGetUnitLabel(c))}
                if form == SIMPLE:
                    row["value"] = self._io.IOReportSimpleGetIntegerValue(c, None)
                else:
                    row["states"] = {}
                    for s in range(self._io.IOReportStateGetCount(c)):
                        name = self._text(self._io.IOReportStateGetNameForIndex(c, s))
                        row["states"][name] = row["states"].get(name, 0) + self._io.IOReportStateGetResidency(c, s)
                n = 2
                while key in out:                   # the same name twice: keep both
                    key = key[:2] + (f"{key[2].split(' #')[0]} #{n}",)
                    n += 1
                out[key] = row
        finally:
            self._cf.CFRelease(sample)
        return {"at": (start + end) / 2, "took": end - start, "channels": out}

    def close(self) -> None:
        for name in ("_sub", "_chosen", "_channels", "_key"):
            ref = getattr(self, name, None)
            if ref:
                self._cf.CFRelease(ref)
            setattr(self, name, None)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def since(a, b) -> dict:
    """What was added between two readings. `joules` is there when the unit is one of energy. A counter that went backwards was reset and is left out."""
    out = {}
    for key, new in b["channels"].items():
        old = a["channels"].get(key)
        if old is None or old["unit"] != new["unit"] or ("states" in old) != ("states" in new):
            continue
        row = {"unit": new["unit"]}
        if "states" in new:
            row["states"] = {k: v - old["states"].get(k, 0) for k, v in new["states"].items()}
            if min(row["states"].values(), default=0) < 0:
                continue
        else:
            row["value"] = new["value"] - old["value"]
            if row["value"] < 0:
                continue
            if new["unit"] in JOULES:
                row["joules"] = row["value"] * JOULES[new["unit"]]
        out[key] = row
    return out


def main(argv=None) -> int:
    try:
        with Reader(tuple(argv or ()) or ("Energy Model",)) as r:
            a = r.read()
            time.sleep(1)
            b = r.read()
    except Unavailable as err:
        print(err, file=sys.stderr)
        return 1
    print(f"{b['at'] - a['at']:.3f} s; a reading took {b['took'] * 1e3:.1f} ms")
    for key, row in since(a, b).items():
        said = {k: v for k, v in row["states"].items() if v} if "states" in row else f"{row['value']} {row['unit']}"
        if said and not str(said).startswith("0 "):
            print(" / ".join(k for k in key if k), said)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
