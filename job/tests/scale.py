"""How large a job this takes, measured. The recordings are MADE UP: numbers with a slow rank in them, so that the answer can be checked at every size.

    python3 job/tests/scale.py devices FOLDER 10000 [--steps 100] [--jobs 8]     make a log for each device, summarise, join, open
    python3 job/tests/scale.py trace FOLDER 5000000                              one PyTorch-style trace with this many events
"""
from __future__ import annotations

import argparse
import gzip
import json
import random
import resource
import subprocess
import sys
import time
from array import array
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE.parents[1] / "perf")]
PEAK = 1 if sys.platform == "darwin" else 1024
MS = 1_000_000


def devices(folder, n, steps, host=8):
    """A step: work, an all-reduce inside the machine, work, an all-reduce of all. The rank at 70% of the way takes 1.3 times as long."""
    slow, r = int(n * 0.7), random.Random(n)
    starts, a1, e1, a2, e2 = (array("q", bytes(8 * n)) for _ in range(5))
    now = array("q", bytes(8 * n))
    logs, lines = [folder / f"part_{i:05d}.joblog" for i in range(n)], [[] for _ in range(n)]
    for i in range(n):
        h = i // host
        near = list(range(h * host, min(n, (h + 1) * host)))
        lines[i] += [json.dumps({"job log": 1, "made_up": True, "kind": "gpu", "rank": i, "world": n, "local_rank": i % host, "host": f"node{h:04d}", "device": f"cuda:{i % host}", "job": "made-up", "process": i, "clock": {"kind": "unix", "zero": 0}, "machine": "a made-up device"}),
                     json.dumps(["g", "near", near, "near"]), json.dumps(["g", "all", None if n > 4096 else list(range(n)), "all"])]
    for s in range(steps):
        for i in range(n):
            starts[i] = now[i]
            a1[i] = now[i] + int(5 * MS * (1.3 if i == slow else 1) * r.gauss(1, 0.01))
        for h in range(0, n, host):
            end = max(a1[h:h + host]) + 300_000
            for i in range(h, min(n, h + host)):
                e1[i] = end
                a2[i] = end + int(5 * MS * (1.3 if i == slow else 1) * r.gauss(1, 0.01))
        end = max(a2) + 2 * MS
        for i in range(n):
            lines[i].append(f'["w",{starts[i]},{a1[i]},"a"]\n["c","all_reduce",{a1[i]},{e1[i]},4000000,"near",null,null]\n["w",{e1[i]},{a2[i]},"b"]\n["c","all_reduce",{a2[i]},{end},25000000,"all",null,null]\n["s",null,{s},{starts[i]},{end},32,null]')
            now[i] = end
        if s % 10 == 9 or s == steps - 1:                 # so that this script's memory stays small
            for f, x in zip(logs, lines):
                with open(f, "a") as out:
                    out.write("\n".join(x) + "\n")
                x.clear()
    for f in logs:
        with open(f, "a") as out:
            out.write('["end"]\n')
    return slow


def trace(path, events):
    """Kernels and host calls, 200 of each to a step, with an all-reduce of 4 ranks after every 20 kernels."""
    with gzip.open(path, "wt", compresslevel=1) as f:
        f.write('{"schemaVersion":1,"made_up":true,"distributedInfo":{"backend":"nccl","rank":0,"world_size":4},"deviceProperties":[{"id":0,"name":"a made-up device"}],"baseTimeNanoseconds":1700000000000000000,"traceEvents":[\n')
        t, step = 0, 0
        for i in range(events // 2):
            if i % 200 == 0:
                f.write(f'{{"ph":"X","cat":"user_annotation","name":"ProfilerStep#{step}","pid":1,"tid":1,"ts":{t},"dur":{200 * 50 + 10 * 100}}},\n')
                step += 1
            f.write(f'{{"ph":"X","cat":"cpu_op","name":"aten::op{i % 40}","pid":1,"tid":1,"ts":{t}.125,"dur":20.5,"args":{{"External id":{i},"Input Dims":[[64,256],[256,64]]}}}},\n')
            f.write(f'{{"ph":"X","cat":"kernel","name":"kernel{i % 40}","pid":0,"tid":7,"ts":{t + 5}.250,"dur":44.0,"args":{{"device":0,"stream":7,"correlation":{i},"External id":{i},"grid":[64,1,1]}}}},\n')
            t += 50
            if i % 20 == 19:
                f.write(f'{{"ph":"X","cat":"kernel","name":"ncclDevKernel_AllReduce_Sum_f32_RING","pid":0,"tid":20,"ts":{t},"dur":100.0,"args":{{"device":0,"stream":20,"External id":{i},"Collective name":"allreduce","In msg nelems":1000000,"dtype":"Float","Process Group Name":"0","Process Group Ranks":"[0, 1, 2, 3]","Seq":{i // 20}}}}},\n')
                t += 100
        f.write('{"ph":"M","name":"end","pid":0,"tid":0,"ts":0}]}')


def timed(name, argv):
    """A command's time and the most memory one of its processes held."""
    before, t = resource.getrusage(resource.RUSAGE_CHILDREN), time.perf_counter()
    got = subprocess.run([sys.executable, *argv], capture_output=True, text=True)
    took, u = time.perf_counter() - t, resource.getrusage(resource.RUSAGE_CHILDREN)
    if got.returncode:
        raise SystemExit(f"{name} failed: {got.stderr[-2000:]}")
    print(f"{name}: {took:.1f} s, {u.ru_utime + u.ru_stime - before.ru_utime - before.ru_stime:.1f} s of processor time, at most {u.ru_maxrss * PEAK / 1e6:,.0f} MB in one process so far", flush=True)
    return got.stdout


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=("devices", "trace"))
    ap.add_argument("folder", type=Path)
    ap.add_argument("n", type=int)
    ap.add_argument("--steps", type=int, default=100)
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    a.folder.mkdir(parents=True, exist_ok=True)
    job = str(HERE.parent / "cli.py")
    if a.what == "trace":
        file = a.folder / "rank0.pt.trace.json.gz"
        trace(file, a.n)
        print(f"{a.n:,} events, {file.stat().st_size / 1e6:,.0f} MB packed")
        timed("one part", [job, "part", str(file), "--out", str(a.folder / "out")])
        print(f"its summary: {sum(f.stat().st_size for f in (a.folder / 'out').iterdir()) / 1e3:,.0f} kB")
        return
    slow = devices(a.folder, a.n, a.steps)
    raw = sum(f.stat().st_size for f in a.folder.glob("*.joblog"))
    print(f"{a.n:,} devices, {a.steps} steps, {a.n * a.steps * 2:,} exchanges, {raw / 1e6:,.0f} MB of logs")
    logs = sorted(map(str, a.folder.glob("*.joblog")))
    timed("summarise and join", ["-c", f"import sys; sys.path.insert(0, {str(HERE.parent)!r}); import cli; from pathlib import Path\nif __name__ == '__main__': cli.join(Path({str(a.folder)!r}), {a.jobs}, lambda s: None)"])
    file = a.folder / "parts" / f"{a.folder.name}.job"
    print(f"{len(logs):,} summaries of {sum(f.stat().st_size for f in (a.folder / 'parts').glob('*.jobpart')) / 1e6:,.0f} MB, the job {file.stat().st_size / 1e6:.1f} MB")
    said = json.loads(timed("the answer from the .job file", [job, str(file), "--json"]))
    print(f"the answer: {len(json.dumps(said)):,} characters: {said['answer']}")
    late = [f["ranks"] for f in said["findings"] if "hold" in f["title"]]
    print("right: rank", slow if late == [[slow]] else f"NO, wanted {slow} and got {late}")


if __name__ == "__main__":
    main()
