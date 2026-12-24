"""A kernel run in rocjitsu, AMD's emulator, as a record (perf/FORMAT.md).

The emulator counts instructions and has no idea of time, so the record's cost is instructions, no cause gets a share of it, and all of it is
unexplained. What the counts do show, such as lanes that were switched off, is in `advice`, without a prediction.
"""
from __future__ import annotations

import hashlib

from . import amd_explain as x  # noqa: F401 - puts amd/ on the path
import amdcore  # noqa: E402
import amdemu  # noqa: E402


def record(request) -> dict:
    source, lang = request.path.read_text(encoding="utf-8"), "hip" if request.path.suffix.lower() == ".hip" else "cl"
    chip = request.target or "gfx942"
    if chip not in amdemu.CHIPS:
        raise RuntimeError(f"The emulator can't be {chip}. It can be {', '.join(amdemu.CHIPS)}.")
    got = amdemu.run(source, chip, "-O3", lang, request.function, request.inputs)
    if got["problem"]:
        raise RuntimeError(f"{got['kernel']} didn't finish in the emulator. {got['problem']['text']}")
    label, total, signs = amdcore.CHIPS[chip]["label"], got["instructions"], amdemu.signs(got)
    caveats = [f"Simulated by rocjitsu, AMD's emulator, as a {label}. It counts instructions and can't say how long any of them takes, so nothing here says where the time goes.",
               "The shares of the lines are shares of the instructions, not of the time."]
    if got["strays"]:
        s = got["stray"][0]
        caveats.append(f"{got['strays']:,} accesses were outside the buffers, the first on line {s['line']}, {s['offset']:,} bytes from the start of {s['near']}. Give a larger length, or the kernel has a bug.")
    caveats += got["notes"]
    if got["unchecked"]:
        caveats.append(f"Not among the instructions whose results were checked against a real processor: {', '.join(got['unchecked'])}.")
    answer = f"An emulator can't say why {got['kernel']} is slow. " + (" ".join(s["text"] for s in signs[:2]) if signs else f"It ran {total:,} instructions with every wave and lane doing about the same.")
    given = {a["name"]: a["count"] if "count" in a else a["value"] for a in got["args"]}
    return {"format": 1, "backend": "amd", "target": {"name": f"{label} (rocjitsu)", "detail": f"{chip}, emulated, built with Clang {amdcore.version()} -O3"},
            "subject": {"file": request.path.name, "function": got["kernel"], "digest": hashlib.sha256(source.encode()).hexdigest()[:16]},
            "workload": {"inputs": {**given, "grid": "x".join(map(str, got["grid"])), "group": "x".join(map(str, got["group"]))}, "generated": any(a["generated"] for a in got["args"])},
            "metric": {"name": "instructions issued, over all waves; not a time", "unit": "instructions", "value": total, "low": total, "high": total, "samples": 1, "source": "simulated"},
            "limit": None, "causes": [], "unexplained": 1.0, "units": [], "moves": [], "spans": [],      # a unit is a share of time that something was busy, and there is no time
            "lines": [{"file": request.path.name, "line": l["line"], "share": l["share"], "causes": [], "source": "simulated"} for l in amdemu.by_line(got) if l["line"]][:60],
            "advice": [{"cause": s["cause"], "try": s["try"], "predicted": None, "why": s["text"]} for s in signs], "caveats": caveats, "answer": answer}
