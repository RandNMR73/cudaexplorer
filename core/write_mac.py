"""Puts what measure.py found on this Mac into core/chips/ID.json, beside what others published:  python3 core/measure.py write

Numbers come from the kept answers. What is written by hand here is what a number is of, what it leaves open, and who published what.
"""
from __future__ import annotations

import json
from pathlib import Path

import measure

HERE = Path(__file__).resolve().parent
FIRESTORM = ("Dougall Johnson", "https://dougallj.github.io/applecpu/firestorm.html", "On an M1's performance core.")
ICESTORM = ("Dougall Johnson", "https://dougallj.github.io/applecpu/icestorm.html", "On an M1's efficiency core.")
A17 = ("Dougall Johnson", "https://mastodon.social/@dougall/111107168146061508", "On an A17 Pro, whose cores are of the same generation.")
M1 = ("Jiajie Chen", "https://jia.je/hardware/2024/12/26/apple-m1/", "On an M1.")
M1_HISTORY = ("Jiajie Chen, Peng Qu and Youhui Zhang", "https://arxiv.org/abs/2411.13900", "On an M1's performance core.")
M1_SMALL = ("Adam Tuby and Adam Morrison", "https://arxiv.org/abs/2502.10719", "On an M1's efficiency core.")
FLOP = ("Jason Kim and others", "http://yuval.yarom.org/pdfs/KimCGY25.pdf", "On an M3's performance core.")
ATLAS = "python3 chips/measure_mac.py, for the chip page"


def says(who, value, unit, note="", **more):
    return {"value": value, "unit": unit, "kind": "documented", "by": who[0], "source": who[1], "note": f"{who[2]} {note}".strip(), **more}


class Core:
    """One kind of core, and what was measured on it."""

    def __init__(self, id_, answers):
        self.id, self.letter, self.all, self.parts, self.work, self.curves = id_, id_.upper(), answers, [], [], []
        self.on = measure.sysctl("machdep.cpu.brand_string")

    def points(self, name):
        return {p[0]: p for p in self.all[f"{name} {self.letter}"]["points"]}

    def got(self, name):
        return self.all.get(f"{name} {self.letter}")

    def m(self, value, unit, name, spread=None, note="", others=(), **more):
        """A measured value: the experiment that shows it, and the widest it could be."""
        when = self.got(name)["when"]
        out = {"value": value, "unit": unit, "kind": "measured", "source": f"python3 core/measure.py show {name}", "when": when, "on": self.on, **{k: v for k, v in more.items() if v is not None}}
        if spread:
            out["spread"] = list(spread)
        if note or not spread:
            out["note"] = note or "Read off a table with one steady value."
        if others:
            out["others"] = list(others)
        return out

    def atlas(self, value, unit, spread, note):
        return {"value": value, "unit": unit, "kind": "measured", "source": ATLAS, "when": self.got("nops")["when"], "on": self.on, "spread": list(spread), "note": note}

    def fits(self, name, unit, add=0, slack=0, note="", others=(), **more):
        """The size read off a curve: the last number that fits. `add`: what the chains themselves hold of the same thing; `slack`: how sure that is."""
        a, b = self.got(name)["at"]
        return self.m(a + add, unit, name, (a + add - slack, b + add + slack), note, others, curve=self.curve(name), **more)

    def last(self, name, jump):
        """The most that fits every time: the last number before the first one that takes `jump` cycles more than the shortest."""
        pts = sorted((p[0], p[1]) for p in self.got(name)["points"])
        return max(x for x, _ in pts if all(y < pts[0][1] + jump for x_, y in pts if x_ <= x))

    def rate(self, op, name="rates"):
        p = self.points(name)[op]
        return 1 / p[1], (1 / max(p[3], p[1]), 1 / p[2])

    def curve(self, name, part=None, title=None, at=None, keep=None, invert=False):
        """Keeps a curve for the part that is being written, and gives its name."""
        e, g = measure.EXPERIMENTS[name], self.got(name)
        title = f"{title or e['title']}, {'performance' if self.id == 'p' else 'efficiency'} core"
        if any(c["name"] == title for c in self.curves):
            return title
        pts = sorted([p[0], round(1 / p[1] if invert else p[1], 3)] for p in g["points"] if keep is None or keep(p[0])) if all(not isinstance(p[0], str) for p in g["points"]) else [[p[0], round(1 / p[1] if invert else p[1], 3)] for p in g["points"] if keep is None or keep(p[0])]
        if len(pts) > 90:                                   # every point near the step, and fewer far from it
            near = g["at"][0] if g["at"] else 0
            step = len(pts) // 60 + 1
            pts = [p for i, p in enumerate(pts) if abs(p[0] - near) <= max(6, near * .02) or i % step == 0]
        c = {"part": part, "name": title, "x": e["x"], "y": "a cycle" if invert else e["y"], "points": pts, "kind": "measured", "source": f"python3 core/measure.py run {name}", "when": g["when"], "on": self.on}
        if at or g["at"]:
            c["at"] = at or g["at"][0]
        if e.get("what"):
            c["note"] = f"In between: {e['what'].replace(' 1f; 1:', ' the next one')}"
        self.curves.append(c)
        return title

    def part(self, id_, stage, name, kind_of, about, extra=(), **more):
        full = f"{self.id}_{id_}"
        p = {"id": full, "core": self.id, "stage": stage, "name": name, "kind_of": kind_of, "about": about}
        for k, v in more.items():
            p[k] = [f"{self.id}_{x}" for x in v] if k == "next" else f"{self.id}_{v}" if k == "within" else v
        for c in self.curves:
            if c["part"] is None:
                c["part"] = full
        for x in extra:                                     # curves that no single value points to
            self.curve(x, full)
        self.parts.append(p)

    def cost(self, id_, name, example, latency, rate=None):
        w = {"id": id_, "core": self.id, "name": name, "example": example, "latency": latency}
        if rate:
            w["rate"] = rate
        self.work.append(w)


def main():
    _, answers = measure.kept()
    missing = [f"{n} {c}" for n in measure.EXPERIMENTS for c in "PE" if f"{n} {c}" not in answers]
    if missing:
        print("Not measured yet: " + ", ".join(missing))
        return 1
    import mac_parts
    p, e = Core("p", answers), Core("e", answers)
    mac_parts.performance(p)
    mac_parts.efficiency(e)
    out = {"id": measure.re.sub(r"[^a-z0-9]+", "_", p.on.lower()), "name": p.on, "kind": "cpu", "programs": "arm64", "about": mac_parts.ABOUT, "cores": mac_parts.CORES,
           "pipeline": p.parts + e.parts, "work": p.work + e.work, "curves": p.curves + e.curves, "notes": mac_parts.NOTES}
    rows = ",\n".join(f' "{k}": ' + ("[\n" + ",\n".join("  " + json.dumps(x, ensure_ascii=False) for x in v) + "]" if isinstance(v, list) else json.dumps(v, ensure_ascii=False)) for k, v in out.items())
    f = HERE / "chips" / f"{out['id']}.json"
    f.parent.mkdir(exist_ok=True)
    f.write_text("{\n" + rows + "}\n", encoding="utf-8")
    print(f"{f}: {len(out['pipeline'])} parts, {len(out['curves'])} curves")
    return 0
