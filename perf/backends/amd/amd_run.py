"""A kernel run in rocjitsu, AMD's emulator, as a record (perf/FORMAT.md).

The emulator counts instructions and has no idea of time, so the record's cost is instructions, no cause gets a share of it, and all of it is
unexplained. What the counts do show, such as lanes that were switched off, is in `advice`, without a prediction.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from . import amd_explain as x  # noqa: F401 - puts amd/ on the path
import amdcore  # noqa: E402
import amdemu  # noqa: E402
import amdobj  # noqa: E402


def record(request) -> dict:
    end, chip = request.path.suffix.lower(), request.target
    if chip and chip not in amdemu.CHIPS:
        raise RuntimeError(f"The emulator can't be {chip}. It can be {', '.join(amdemu.CHIPS)}.")
    if end in (".cl", ".hip"):
        chip, how, lines = chip or "gfx942", f"built with Clang {amdcore.version()} -O3", True
        got = amdemu.run(request.path.read_text(encoding="utf-8"), chip, "-O3", "hip" if end == ".hip" else "cl", request.function, request.inputs)
    else:                                                # any other language, or a code object that is built already
        part, kernel = amdobj.pick(amdobj.load(request.path, chip), request.function)
        chip, lines = part["chip"], part["lines"]
        how = f"built here from {amdobj.SOURCES[end]}" if end in amdobj.SOURCES else "as it was in the file"
        got = {**amdemu.run_object(part, kernel, request.inputs), "kernel": part["names"][kernel]}
    if got["problem"]:
        raise RuntimeError(f"{got['kernel']} didn't finish in the emulator. {got['problem']['text']}")
    label, total, signs = amdcore.CHIPS[chip]["label"], got["instructions"], amdemu.signs(got)
    caveats = [f"Simulated by rocjitsu, AMD's emulator, as a {label}. It counts instructions and can't say how long any of them takes, so nothing here says where the time goes.",
               "The shares of the lines are shares of the instructions, not of the time."]
    if got["strays"]:
        s = got["stray"][0]
        caveats.append(f"{got['strays']:,} accesses were outside the buffers, the first on {s['where'] or 'an instruction without a line'}, {s['offset']:,} bytes from the start of {s['near']}. Give a larger length, or the kernel has a bug.")
    if not lines:
        caveats.append("The file has no line information, so no lines are shown. Build it with -g.")
    caveats += got["notes"]
    if got["unchecked"]:
        caveats.append(f"Not among the instructions whose results were checked against a real processor: {', '.join(got['unchecked'])}.")
    answer = f"An emulator can't say why {got['kernel']} is slow. " + (" ".join(s["text"] for s in signs[:2]) if signs else f"It ran {total:,} instructions with every wave and lane doing about the same.")
    given = {a["name"]: a["count"] if "count" in a else a["value"] for a in got["args"]}
    return {"format": 1, "backend": "amd", "target": {"name": f"{label} (rocjitsu)", "detail": f"{chip}, emulated, {how}"},
            "subject": {"file": request.path.name, "function": got["kernel"], "digest": hashlib.sha256(request.path.read_bytes()).hexdigest()[:16]},
            "workload": {"inputs": {**given, "grid": "x".join(map(str, got["grid"])), "group": "x".join(map(str, got["group"]))}, "generated": any(a["generated"] for a in got["args"])},
            "metric": {"name": "instructions issued, over all waves; not a time", "unit": "instructions", "value": total, "low": total, "high": total, "samples": 1, "source": "simulated"},
            "limit": None, "causes": [], "unexplained": 1.0, "units": [], "moves": [], "spans": [],      # a unit is a share of time that something was busy, and there is no time
            "lines": [{"file": Path(l["file"]).name if l["file"] else request.path.name, "line": l["line"], "share": l["share"], "causes": [], "source": "simulated"} for l in amdemu.by_line(got) if l["line"]][:60],
            "advice": [{"cause": s["cause"], "try": s["try"], "predicted": None, "why": s["text"]} for s in signs], "caveats": caveats, "answer": answer}
