"""A run that the solver found: read from the VCD of yosys-smtbmc, asked about single signals and cycles, and written again as a file with a real clock."""
from __future__ import annotations

import re

from .net import HIDDEN


class Run:
    """signals: name -> (bits, [its value in each cycle, None where the solver never needed one]). A memory's words are signals too: words[3]."""

    def __init__(self, file):
        self.signals, self.cycles = {}, 0
        at, codes, now, seen = [], {}, {}, []
        with open(file) as f:
            for s in f:
                w = s.split()
                if not w:
                    continue
                if w[0] == "$scope":
                    at.append(w[2])
                elif w[0] == "$upscope":
                    at.pop()
                elif w[0] == "$var":
                    if w[1] == "wire" and at and at[1:2] != ["_witness_"]:
                        name = ".".join([*at[1:], w[4]])
                        codes[w[3]] = (re.sub(r"<(\d+)>", r"[\1]", name), int(w[2]))
                elif s[0] == "#":
                    if now.pop("cycle", None):
                        seen.append(dict(now))
                elif s.startswith("1!"):                                # one for each cycle, and none for the falling edges between them
                    now["cycle"] = True
                elif s[0] == "b" and len(w) == 2 and w[1] in codes and now.get("cycle"):
                    now[w[1]] = int(w[0][1:], 2) if w[0][1:].isdigit() else None
        if now.pop("cycle", None):
            seen.append(now)
        self.cycles = len(seen)
        for c, (name, bits) in codes.items():
            self.signals[name] = (bits, [s.get(c) for s in seen])

    def value(self, name, cycle):
        got = self.signals.get(name)
        return got[1][cycle] if got and 0 <= cycle < self.cycles else None

    def shown(self) -> dict:
        return {n: s for n, s in self.signals.items() if not HIDDEN.search(n)}

    def write(self, file, clock=None, top="design", only=None) -> dict:
        """As a VCD in which cycle n lasts from 10n to 10n + 10 and the clock's edge, where the design looks, is in the middle of it. Returns {name: its full path}."""
        out, paths = ["$comment found by a solver, not measured and not simulated $end", "$timescale 1ns $end", f"$scope module {top} $end", "$var wire 1 ! kx_clock $end"], {}
        names = {n: s for n, s in self.shown().items() if n != clock and (only is None or n in only)}
        codes = {n: "".join(chr(35 + i // 90 ** k % 90) for k in range(3)) for i, n in enumerate(names)}
        for n, (bits, _) in names.items():
            out.append(f"$var wire {bits} {codes[n]} {n} $end")
            paths[n] = f"{top}.{n}"
        out += ["$upscope $end", "$enddefinitions $end"]
        for c in range(self.cycles):
            out += [f"#{10 * c}", "0!"]
            for n, (_, v) in names.items():
                if c == 0 or v[c] != v[c - 1]:
                    out.append(f"b{'x' if v[c] is None else format(v[c], 'b')} {codes[n]}")
            out += [f"#{10 * c + 5}", "1!"]
        out.append(f"#{10 * self.cycles}")
        with open(file, "w") as f:
            f.write("\n".join(out) + "\n")
        return paths


EDGE = lambda cycle: 10 * cycle + 5                                     # noqa: E731  the time of a cycle's clock edge in a file that write() made
