"""One question to SBY, and its answer as data. Every run has a time limit, and nothing it started is left running (guard.py)."""
from __future__ import annotations

import os
import re
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from chipsuite import Refused

HERE = Path(__file__).resolve().parent


@dataclass
class Answer:
    mode: str
    done: int = 0                   # bmc and cover: how many cycles, from the first, were looked at to the end
    failed: dict = field(default_factory=dict)      # name -> cycle, for asserts that fail and covers that are reached
    traces: dict = field(default_factory=dict)      # name -> the VCD that shows it
    proven: bool = False            # induct: every assert holds in every run
    stuck: str = ""                 # why there is no answer, or not a whole one
    conflict: int | None = None     # the first cycle that no run which keeps the assumptions reaches
    said: str = ""
    seconds: float = 0


class Solver:
    """Asks SBY about one design after another, in folders under `work`, until `budget` seconds are used up."""

    def __init__(self, job, budget, room="work"):
        self.job, self.ends, self.count = job, time.monotonic() + budget, 0
        self.work = job.out / "work" / room if room != "work" else job.out / "work"
        self.work.mkdir(parents=True, exist_ok=True)
        self.at = {n: job.tool(n) for n in ("yosys", "sby", "z3")}
        near = Path(self.at["yosys"]).with_name("yosys-smtbmc")
        self.at["smtbmc"] = str(near) if near.exists() else shutil.which("yosys-smtbmc")
        if not self.at["smtbmc"]:
            raise Refused("yosys-smtbmc isn't here. It comes with Yosys.")

    def left(self) -> float:
        return self.ends - time.monotonic()

    def ask(self, net, mode, depth, seconds=None) -> Answer:
        """mode is bmc (does an assert fail in the first `depth` cycles), cover (which covers are reached in them) or induct (do the asserts follow from having held for up to `depth` cycles)."""
        seconds = min(seconds or 1e9, self.left())
        if seconds < 2:
            return Answer(mode, stuck="time")
        self.count += 1
        name = f"{self.count:02d}_{mode}"
        net.save(self.work / f"{name}.json")
        engine = "smtbmc --keep-going z3" if mode == "bmc" else "smtbmc --induction z3" if mode == "induct" else "smtbmc z3"
        (self.work / f"{name}.sby").write_text(f"""[options]
mode {'prove' if mode == 'induct' else mode}
depth {depth}
timeout {max(1, int(seconds))}
append 0
[engines]
{engine}
[script]
read_json design.json
[files]
design.json {self.work / f'{name}.json'}
""")
        path = os.pathsep.join(dict.fromkeys([str(Path(self.at[t]).parent) for t in ("yosys", "z3", "sby")] + os.environ.get("PATH", "").split(os.pathsep)))
        began = time.monotonic()
        # sys.executable -I: SBY's folder is the working folder, and nothing in it may be taken for a Python module
        _, said = self.job.call([sys.executable, "-I", HERE / "guard.py", int(seconds) + 10, self.at["sby"], "-f", "--yosys", self.at["yosys"], "--smtbmc", self.at["smtbmc"], "-d", name, f"{name}.sby"],
                                seconds + 20, cwd=self.work, env={"PATH": path})
        got = heard(mode, said, self.work / name)
        got.seconds = time.monotonic() - began
        return got


def heard(mode, said, folder) -> Answer:
    """What SBY's lines say. A line that isn't understood never turns into good news: only words that say so do."""
    a = Answer(mode, said=said[-6000:])
    step, last, checked = None, [], set()
    for s in said.splitlines():
        if m := re.search(r"Checking assumptions in step (\d+)", s):
            step = int(m[1])
        elif m := re.search(r"Checking (?:assertions|cover reachability) in step (\d+)", s):
            step, last = int(m[1]), []
            checked.add(step)
        elif "Assumptions are unsatisfiable" in s:
            a.conflict = step
        elif m := re.search(r"Assert failed in [^:]+: (\S+)", s):
            last.append(m[1])
            if mode != "induct":
                a.failed.setdefault(m[1], step)
            else:
                a.failed[m[1]] = None
        elif m := re.search(r"Reached cover statement in step (\d+) at [^:]+: (\S+)", s):
            a.failed.setdefault(m[2], int(m[1]))
            last.append(m[2])
        elif m := re.search(r"Writing trace to VCD file: (\S+)", s):
            for n in last:
                a.traces.setdefault(n, folder / m[1])
            last = []
        elif "Temporal induction successful" in s:
            a.proven = mode == "induct"
        elif "Unexpected response from solver" in s or re.search(r"solver.*\bunknown\b", s):
            a.stuck = "solver"
        elif re.search(r"Reached TIMEOUT|timeout", s, re.I) and "timeout " not in s:
            a.stuck = "time"
    ended = re.search(r"Status: (passed|failed|PREUNSAT)", said)
    if mode != "induct" and checked:
        a.done = max(checked) + 1 if ended and not a.stuck else max(checked)
    if not ended and not a.proven and not a.stuck:
        a.stuck = "time" if "DONE" not in said else "tool"
    return a
