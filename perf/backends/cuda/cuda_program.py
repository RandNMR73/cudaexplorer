"""One answer for a whole program started by a command, in any language that reaches CUDA: `why --on cuda --run python train.py`.

It runs on a GPU in the person's own Modal workspace (cuda_worker.py), watched by a library that CUDA itself loads (cuda_watch.cpp), so the program needs no change
and no profiler of its own. A second one (cuda_calls.cpp) notes the calls that waited: files, sockets, names, timers, other processes and locks. Together they say when the
GPU ran, copied or stood idle, what for, and which line asked. They can't say why a kernel is slow inside: that part is
`unexplained`, and a single .cu kernel can be asked about by file and function.
"""
from __future__ import annotations

import ast
import base64
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

import cuda_studio
import cuda_waits as waits

HERE = Path(__file__).resolve().parent
USES = (("jax", ("jax", "flax")), ("arrays", ("cupy", "numba", "warp")), ("torch", ("torch", "triton")))
LIMIT = 300         # seconds for one run of the program. A stuck one is stopped, so it can't go on billing
WAITS = ("network", "storage", "waiting", "sync", "system")
SAYS = {
    "launch": ("starting work", "Do more in each launch: batch the small operations, or let a compiler fuse them (torch.compile, jax.jit, one kernel in place of many).",
               "The GPU stood idle while the program was inside CUDA's calls: starting work, or waiting for it to begin or to report back."),
    "overhead": ("the program's own work between launches", "Move the host work off this loop: prepare the next input while the GPU runs, or do that step on the GPU.",
                 "The GPU stood idle while the program ran code of its own or its framework's."),
    "startup": ("starting up, before any GPU work", "Do more in one run, or keep the process alive between runs; import only what is used, and build once.",
                "Most of the time without GPU work passed before the program first used CUDA."),
    "transfer": ("copies", "Copy less often: keep the data on the GPU between steps, and copy in one piece.", "The GPU's kernels waited for copies."),
    "occupancy": ("too few blocks", "Give each launch more work, so that its blocks reach every SM.", "Kernels ran with fewer blocks than the card has SMs."),
    "network": ("waiting for another machine or a server", "Ask for the next piece while the GPU works on this one, ask for many at once, or keep a copy near.",
                "Nothing moved forward until the answer came. One side alone can't tell the trip from the other machine's work."),
    "storage": ("reading or writing files", "Read ahead on another thread while the GPU works, in larger pieces, or keep the data in memory.", "Nothing moved forward until the file did."),
    "waiting": ("a timer or another process", "Wait for the event itself in place of a fixed time, or give the helper more workers.", "Nothing moved forward until the timer or the other process was done."),
    "system": ("the operating system", "Keep memory and helper processes and use them again, in place of asking for new ones at every step.",
               "Nothing moved forward while the operating system mapped memory or started a process."),
    "sync": ("waiting for another thread", "Hold the lock for less time, or give each thread its own data.", "The thread that feeds the GPU waited for another one."),
}


# Checked on Modal, 2026-12-23: after touching 102,400 new pages and sleeping 200 times, its sandbox still counted none of these, and perf_event_open isn't there
UNSEEN = ("Unseen, and counted as the program's own work: page faults, context switches, waiting for a free core, moves between cores, interrupts, swapping, clock and heat "
          "limits. Modal's sandbox (gVisor) reports none of them. Also unseen: allocation that needs no new memory from the system, loading libraries, and system calls made "
          "without the C library.")


def imports(path, root, seen) -> set:
    """The names a Python file imports, following those that are files of the person's own under `root`, which are added to `seen`."""
    seen.add(path)
    names = set()
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return names
    for node in ast.walk(tree):
        found = [a.name for a in node.names] if isinstance(node, ast.Import) else \
            [node.module or "", *(f"{node.module or ''}.{a.name}".strip(".") for a in node.names)] if isinstance(node, ast.ImportFrom) else []
        for name in filter(None, found):
            here = False
            for base in (path.parent, root):
                at = base.joinpath(*name.split("."))
                for f in (at.with_suffix(".py"), at / "__init__.py", at.parent / "__init__.py"):
                    if f.is_file() and root in f.resolve().parents and at != base:
                        here = True
                        if f.resolve() not in seen:
                            names |= imports(f.resolve(), root, seen)
            if not here:
                names.add(name.split(".")[0])
    return names


def pack(command, path=None, folder=None):
    """(the command as the worker runs it, the files to send, the image, the root). Only files the command, its scripts or its imports name are sent."""
    folder = Path(folder or Path.cwd()).resolve()
    given = [Path(w) for w in command if Path(folder, w).is_file() and "/usr/" not in w and "/bin/" not in w]
    main = Path(folder, path).resolve() if path else Path(folder, given[0]).resolve() if given else None
    root = folder if main is None or folder in main.parents else main.parent
    files, out, names = set(), [], set()
    for w in command:
        f = Path(folder, w).resolve()
        if f.is_file() and root in f.parents:
            files.add(f)
            rel = str(f.relative_to(root))
            out.append(rel if out else "./" + rel)
        else:
            out.append("python" if not out and re.fullmatch(r"python[\d.]*", Path(w).name) else w)
    for f in list(files):
        if f.suffix == ".py":
            names |= imports(f, root, files)
        elif f.suffix in (".sh", ""):
            head = f.read_bytes()[:200_000]
            if b"\0" not in head:
                for w in re.findall(r"[\w./-]+", head.decode("utf-8", "replace")):
                    for at in {Path(root, w).resolve(), Path(f.parent, w).resolve()}:
                        if at.is_file() and root in at.parents:
                            files.add(at)
                            names |= imports(at, root, files) if at.suffix == ".py" else set()
    if "-m" in command:
        raise ValueError("A module run with -m can't be packed yet. Give the program's file.")
    kind = next((k for k, words in USES if names & set(words)), "native")
    return out, sorted(files), kind, root


def bundle(files, root) -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as t:
        for f in files:
            t.add(f, arcname=str(f.relative_to(root)), filter=lambda i: (setattr(i, "uname", ""), setattr(i, "gname", ""), setattr(i, "uid", 0), setattr(i, "gid", 0), i)[-1])
    return raw.getvalue()


def ask(commands, files, kind, gpu, rounds) -> dict:
    uv, config = shutil.which("uv"), cuda_studio.installation()
    if not uv or not config:
        raise cuda_studio.StudioError("Programs run in your own Modal workspace. Run: uv run deploy.py")
    with tempfile.TemporaryDirectory() as tmp:
        reply = Path(tmp, "reply.json")
        env = {**os.environ, "PERF_IMAGE": kind, "PERF_GPU": gpu, "MODAL_PROFILE": config.parent.parent.name}      # the studio's own workspace, never another
        p = subprocess.run([uv, "run", "--quiet", "--no-project", "--python", "3.12", "--with", "modal==1.5.5", "modal", "run", "--env", config.parent.name, str(HERE / "cuda_worker.py")],
                           input=json.dumps({"files": base64.b64encode(files).decode(), "commands": commands, "sms": waits.CARDS[gpu]["sms"], "rounds": rounds,
                                             "limit": LIMIT, "reply": str(reply)}), env=env, capture_output=True, text=True)
        if not reply.is_file():
            raise cuda_studio.StudioError(f"The program could not be started on Modal: {(p.stderr or p.stdout)[-900:]}")
        got = json.loads(reply.read_text(encoding="utf-8"))
    if "error" in got:
        raise RuntimeError(got["error"])
    return got


def place(where, root):
    """(the person's own file, line) for a line seen in the worker, or None."""
    if not where:
        return None
    file = where[0].removeprefix("/work/")
    return (str(Path(root, file)) if Path(root, file).is_file() else file, where[1])


def unwatched(s, plain) -> dict:
    """What to multiply the recorded run's seconds by, to get shares of the plain run. What the GPU did and what the program waited for take as long in both. The
    program's own work and its launches were slowed by the recording, so they get what is left of the plain run, and never more than was recorded."""
    slowed = sum(s["states"].get(k, 0.0) for k in ("overhead", "launch"))
    fixed = sum(v for k, v in s["states"].items() if k not in ("overhead", "launch", "own"))
    fit = min(1.0, plain / fixed) if fixed else 1.0
    return {"fixed": fit / plain, "slowed": min(1.0, max(0.0, plain - fixed * fit) / slowed) / plain if slowed else 0.0}


def operations(s, plain, root) -> list:
    out = []
    for o in s["waits"]:
        if o["blocking"] < 0.0005 * plain and o["seconds"]["total"] < 0.01 * plain:
            continue
        at = place(o["where"], root)
        out.append({"name": o["name"], "unit": None, "with": o["with"], "cause": o["cause"], "count": o["count"], "failed": o["failed"], "seconds": o["seconds"],
                    "blocking": round(min(1.0, o["blocking"] / plain), 5), "bytes": o["bytes"] or None, "file": at and at[0], "line": at and at[1], "source": "measured"})
    for name, n, seconds in s["short"]:
        if seconds >= 0.001 * plain:
            out.append({"name": f"{name}, short calls", "unit": None, "with": None, "cause": "system", "count": n, "failed": 0, "seconds": {"total": seconds, "median": None, "p99": None, "longest": None},
                        "blocking": None, "bytes": None, "file": None, "line": None, "source": "measured"})
    return out


def record(got, command, main, root, gpu, sent) -> dict:
    s, times = got["summary"], sorted(got["times"][0])
    plain = times[len(times) // 2]
    whole = got["wall"] - s["states"].get("own", 0.0)
    of = unwatched(s, min(plain, whole))         # a recorded run that was quicker than the plain ones is explained as it was: every moment of it is known
    scale = lambda cause: of["slowed" if cause in ("overhead", "launch") else "fixed"]
    st = {k: v * scale(k) for k, v in s["states"].items() if k != "own"}
    kernel, few = st.get("kernel", 0.0), s["few"] * of["fixed"]
    before = {k: v * scale(k) for k, v in s["startup"].items()}
    says = dict(SAYS)
    if before.get("overhead", 0.0) > st.get("overhead", 0.0) / 2:
        says["overhead"] = SAYS["startup"]
    named = [o for o in s["waits"] if o["blocking"] > 0]
    evidence = {
        "overhead": f"no kernel, copy or wait: the program was running code. {before.get('overhead', 0.0):.0%} of the run was this before it first used CUDA, and "
                    f"{s['tail'].get('overhead', 0.0) * scale('overhead'):.0%} after its last work on the GPU. All its processes together "
                    f"used {got['user'] + got['system']:.1f} s of processor time",
        "launch": "no kernel or copy ran while the program was in CUDA's calls, the largest part in " + ", ".join(list(s["calls"])[:3]),
        "transfer": f"copies ran with no kernel beside them: {sum(o['bytes'] for o in s['ops'] if o['kind'] == 'copy') / 1e6:,.1f} MB in {s['copies']:,} copies",
        "occupancy": f"kernels with fewer blocks than the card's {waits.CARDS[gpu]['sms']} SMs, counted by the SMs they could not reach"}
    for k in WAITS:
        top = max((o for o in named if o["cause"] == k), key=lambda o: o["blocking"], default=None)
        if top:
            evidence[k] = f"the GPU stood idle while the program waited, the largest part in \"{top['name']}\"" + (f" with {top['with']}" if top["with"] else "") + f", {top['count']:,} times"
    helper = sum(o["blocking"] for o in named if o["cause"] == "overhead") * scale("overhead")
    if helper >= 0.05:
        evidence["overhead"] = f"for {helper:.0%} of the run the program waited for a helper process, and that was running code; " + evidence["overhead"]
        says["overhead"] = ("the program's own work in a helper process", "Give the helper less to do for each batch, or start more helpers (for a DataLoader, num_workers).",
                            "The GPU stood idle while the program waited for a helper that was busy.")
    begun = sum(o["blocking"] for o in named if o["cause"] == "system" and o["kind"] == "p") * scale("system")
    if begun > st.get("system", 0.0) / 2:
        evidence["system"] = f"for {begun:.0%} of the run the program waited for processes it had started that had not begun to run yet"
    shares = {k: st.get(k, 0.0) for k in ("overhead", "launch", *WAITS)}
    shares.update(transfer=st.get("copy", 0.0) + st.get("collective", 0.0), occupancy=few)
    causes = sorted(({"id": k, "share": round(v, 5), "source": "modelled" if k == "occupancy" else "measured", "evidence": evidence.get(k, says[k][2]), "detail": says[k][0]}
                     for k, v in shares.items() if v >= 0.0005), key=lambda c: -c["share"])
    unexplained = round(max(0.0, 1 - sum(c["share"] for c in causes)), 5)
    lines = {}

    def charge(where, cause, share):
        at = place(where, root)
        if at and share > 0:
            by = lines.setdefault(at, {})
            by[cause] = by.get(cause, 0.0) + share
    for o in s["ops"]:
        charge(o["where"], "transfer" if o["kind"] == "copy" else "kernel", o["seconds"] * of["fixed"])
        for k, v in o["idle"].items():
            charge(o["where"], k, v * scale(k))
    for o in named:
        charge(o["where"], o["cause"], o["blocking"] * scale(o["cause"]))
    ranked = sorted(lines.items(), key=lambda kv: -sum(kv[1].values()))[:15]
    slower = got["wall"] / plain
    caveats = [f"The program ran {len(times) + 2} times: once to warm up ({got['cold']:.3g} s), {len(times)} timed with nothing recorded, and one recorded. The times come from the plain runs. "
               f"The recorded one took {slower:.2f} times as long" + ("; what the recording slowed is scaled back to the plain run." if whole > plain else ", so the shares are of that run as it was."),
               "Why a kernel is slow inside can't be read for a whole program, because NVIDIA's stall sampling doesn't start on Modal. Time in kernels is under unexplained.",
               "It is the time on Modal: its disk, network and processors are not yours, so waits for files and servers can differ on your machine.",
               UNSEEN,
               f"Sent to your Modal workspace: {', '.join(sent)}.", *s["notes"]]
    if got.get("settings"):
        caveats.append("Every run had " + ", ".join(f"{k}={v}" for k, v in got["settings"].items()) + ": without it torch.compile's helper processes sometimes never end in Modal's "
                       "sandbox. Compiling can take longer than on your machine.")
    if got.get("processes", 1) > 1:
        caveats.append(f"{got['processes']} processes used the GPU. This is about the one that used it most.")
    if not s["kernels"] and not s["copies"]:
        caveats.append("The program gave the GPU nothing to do.")
    if s["ops"] and not any(place(o["where"], root) for o in s["ops"]):
        caveats.append("No launch could be traced to a line. For C++, build with -g.")
    elif any(o["where"] is None for o in s["ops"]):
        caveats.append("Some work has no source line, so the lines don't add up to the whole.")
    if ranked and s["ops"]:
        caveats.append("Idle time without a wait of its own is charged to the line that gave the GPU its next work, which is where it ended and not always what caused it.")
    top = causes[0] if causes and causes[0]["share"] > unexplained else None
    answer = f"The program ran for {plain:.3g} s"
    if top:
        at = max(ranked, key=lambda kv: kv[1].get(top["id"], 0), default=None)
        answer += f", and {top['share']:.0%} of that was lost to kernels with too few blocks to fill the card" if top["id"] == "occupancy" else \
            f", and for {top['share']:.0%} of that the GPU had nothing to run because of {says[top['id']][0]}"
        answer += f", {'most of it' if at[1][top['id']] >= top['share'] / 2 else 'the largest part'} at {Path(at[0][0]).name} line {at[0][1]}." if at and at[1].get(top["id"], 0) > 0 and says[top["id"]] is not SAYS["startup"] else "."
    else:
        big = max((o for o in s["ops"] if o["kind"] == "kernel"), key=lambda o: o["seconds"], default=None)
        at = big and place(big["where"], root)
        answer += f", and the GPU ran kernels for {kernel:.0%} of it" + (f", longest in {big['name'][:80]}" + (f" from {Path(at[0]).name} line {at[1]}" if at else "") if big else "")
        answer += ". What slows those kernels inside isn't known."
    advice = [{"cause": c["id"], "try": says[c["id"]][1], "why": says[c["id"]][2], "predicted": {"low": round(max(0.005, 0.9 * (1 - c["share"])), 3), "high": round(1 - c["share"] / 3, 3)}}
              for c in causes if c["share"] >= 0.05]
    digest = hashlib.sha256(main.read_bytes() if main else " ".join(command).encode()).hexdigest()
    return {"format": 1, "backend": "cuda", "target": {"name": f"NVIDIA {gpu}", "detail": "on Modal, in a container of its own"},
            "subject": {"file": main.name if main else command[0], "function": None, "digest": digest},
            "workload": {"inputs": " ".join(command), "generated": False},
            "metric": {"name": "time from the program's start to its end", "unit": "ms", "value": plain * 1e3, "low": times[0] * 1e3, "high": times[-1] * 1e3, "samples": len(times), "source": "measured"},
            "limit": {"value": kernel * plain * 1e3, "unit": "ms", "reason": "the kernels as they are, with nothing between them", "source": "measured"},
            "causes": causes, "unexplained": unexplained,
            "units": [{"id": "GPU", "kind": "GPU", "parent": None, "busy": min(1.0, kernel), "share": 1.0, "source": "measured", "causes": []}],
            "moves": [], "spans": [{"unit": "GPU", "name": n[:120], "start": max(0.0, a), "end": b, "cause": "transfer" if k == "copy" else None, "source": "measured"} for k, n, a, b in s["spans"]],
            "lines": [{"file": f, "line": n, "share": round(min(1.0, sum(by.values())), 5), "source": "measured",
                       "causes": [{"id": k, "share": round(v / sum(by.values()), 4)} for k, v in sorted(by.items(), key=lambda kv: -kv[1]) if k != "kernel"]} for (f, n), by in ranked],
            "operations": operations(s, plain, root), "advice": advice, "caveats": caveats, "answer": answer}


def why(request, card) -> dict:
    gpu = request.target or card
    if gpu not in waits.CARDS:
        raise ValueError(f"{gpu} isn't supported yet. There is: {', '.join(waits.CARDS)}.")
    if request.function or request.inputs or request.threads:
        raise ValueError("A whole program takes no function, inputs or threads: put them in its own arguments.")
    command, files, kind, root = pack(request.command, request.path)
    got = ask([command], bundle(files, root), kind, gpu, 3)
    main = next((f for f in files if request.path and f == Path(request.path).resolve()), files[0] if files else None)
    return record(got, command, main, root, gpu, [str(f.relative_to(root)) for f in files])


def prove(slow, fixed, case, card, rounds=4) -> dict:
    """The fixed program's time over the slow one's, from start to end, taking turns on one card."""
    folder = Path(str(slow)[:-len(case["file"])])          # where the case's ./names start
    swap = lambda w, name: str(folder / name) if w == f"./{case['file']}" else str(folder / w[2:]) if w.startswith("./") else w
    a, fa, kind, root = pack([swap(w, case["file"]) for w in case["run"]], slow)
    b, fb, other, _ = pack([swap(w, case["fixed"]) for w in case.get("fixed_run", case["run"])], fixed)
    if kind != other:
        raise ValueError("The two programs need different images.")
    got = ask([a, b], bundle(sorted({*fa, *fb}), root), kind, card, rounds)
    one, two = (sorted(side) for side in got["times"])
    return {"ratio": two[len(two) // 2] / one[len(one) // 2], "low": two[0] / one[-1], "high": two[-1] / one[0], "samples": rounds}
