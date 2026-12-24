# /// script
# requires-python = ">=3.11"
# dependencies = ["modal==1.5.5"]
# ///
"""Runs a person's own program on a GPU in their Modal workspace and watches it. Started by cuda_program.py, which reads the reply from stdout.

The image has a compiler and the Python packages below. Only the files cuda_program.py lists are sent. Nothing stays: the app ends with the run.
"""
import base64
import io
import json
import os
import resource
import signal
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import modal

HERE = Path(__file__).resolve().parent
WATCH = "/opt/cuda_watch"
CUDA = ("nvidia-cuda-nvcc", "nvidia-cuda-crt", "nvidia-nvvm", "nvidia-cuda-runtime", "nvidia-cuda-cupti", "nvidia-cuda-nvrtc", "nvidia-nvjitlink")
# one image for each set of packages that can live together
IMAGES = {
    "torch": ("torch==2.12.1", "numpy", *CUDA[:3]),
    "arrays": ("cupy-cuda13x", "numba-cuda[cu13]", "warp-lang", "numpy<2.4", *CUDA),
    "jax": ("jax[cuda13]", "numpy", CUDA[4]),
    "native": CUDA}

# PyTorch's compiler helpers sometimes never end in Modal's sandbox: 2 of 4 plain runs hung at exit with nothing of ours loaded (2.12.1, 2026-12-23)
SETTINGS = {"torch": {"TORCHINDUCTOR_COMPILE_THREADS": "1"}}


def image(kind):
    if not modal.is_local():
        return None
    return (modal.Image.debian_slim(python_version="3.12").apt_install("build-essential", "binutils").uv_pip_install(*IMAGES[kind])
            .add_local_file(HERE / "cuda_watch.cpp", f"{WATCH}/cuda_watch.cpp", copy=True)
            .add_local_file(HERE / "cuda_watch_start.cpp", f"{WATCH}/cuda_watch_start.cpp", copy=True)
            .add_local_file(HERE / "cuda_calls.cpp", f"{WATCH}/cuda_calls.cpp", copy=True)
            .add_local_file(HERE / "cuda_python_gc.py", f"{WATCH}/python/sitecustomize.py", copy=True)
            .add_local_file(HERE / "cuda_python.h", f"{WATCH}/cuda_python.h", copy=True)
            .add_local_file(HERE / "cuda_watch.sh", f"{WATCH}/cuda_watch.sh", copy=True).run_commands(f"bash {WATCH}/cuda_watch.sh")
            .add_local_file(HERE / "cuda_timeline.py", f"{WATCH}/cuda_timeline.py", copy=True)
            .env({"PATH": "/opt/cuda/bin:/usr/local/bin:/usr/bin:/bin", "PYTHONUNBUFFERED": "1", "CUDA_HOME": "/opt/cuda", "PERF_IMAGE": kind,
                  **SETTINGS.get(kind, {})}))


app = modal.App("perf-program")
KIND = os.environ.get("PERF_IMAGE", "native")
GPU = os.environ.get("PERF_GPU", "L4")


def native_line(addresses, kernel, known={}):  # noqa: B006 - a cache
    """The innermost place the person wrote, from the program's own debug tables; for a kernel, where it is launched and not its launch stub."""
    stub = None
    for a in addresses:
        if a not in known:
            module, _, at = a.rpartition("+")
            got = subprocess.run(["addr2line", "-i", "-f", "-C", "-e", module, "0x" + at], capture_output=True, text=True).stdout.splitlines()
            known[a] = []           # with -i: a function and its place for each call the compiler inlined here, innermost first
            for name, place in zip(got[::2], got[1::2]):
                file, _, line = place.partition(" ")[0].rpartition(":")
                if line.isdigit() and int(line) and file.startswith("/work"):
                    known[a].append((file, int(line), name))
        for place in known[a]:
            if kernel and place[2].partition("(")[0].partition("<")[0].removeprefix("__device_stub__") == kernel.partition("(")[0].partition("<")[0]:
                stub = stub or place
            else:
                return place
    return stub


def once(command, watched, limit):
    """One run: its wall time, and when watched also the CPU time of it and its helpers and the two logs' files. An unwatched run is the plain program."""
    for f in [*Path("/tmp").glob("watch.*"), *Path("/tmp").glob("calls.*")]:
        f.unlink()
    env = {**os.environ, **({"CUDA_INJECTION64_PATH": f"{WATCH}/cuda_watch_start.so", "CUDA_WATCH_OUT": "/tmp/watch", "CUDA_CALLS_OUT": "/tmp/calls",
                             "LD_PRELOAD": f"{WATCH}/cuda_calls.so", "PYTHONPATH": f"{WATCH}/python"} if watched else {})}
    cpu = resource.getrusage(resource.RUSAGE_CHILDREN)
    begin = time.time_ns()
    p = subprocess.Popen(command, cwd="/work", env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, errors="replace", start_new_session=True)
    try:
        said, wrong = p.communicate(timeout=limit)
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)        # with anything it started
        p.communicate()
        return {"error": f"The program was still running after {limit} seconds and was stopped" + (", while it was being recorded." if watched else ".")}
    end = time.time_ns()
    if p.returncode:
        return {"error": f"The program ended with exit code {p.returncode}: {(wrong or said)[-1500:]}"}
    used = resource.getrusage(resource.RUSAGE_CHILDREN)
    return {"wall": (end - begin) * 1e-9, "begin": begin, "end": end, "user": used.ru_utime - cpu.ru_utime, "system": used.ru_stime - cpu.ru_stime}


@app.function(image=image(KIND), gpu=GPU, cpu=2, memory=8192, timeout=1500, max_containers=1)
def run(files, commands, sms, rounds, limit):
    sys.path.insert(0, WATCH)
    import cuda_timeline as timeline
    os.makedirs("/work", exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(files), mode="r:gz") as t:
        t.extractall("/work", filter="data")
    times = [[] for _ in commands]
    for command in commands:       # a new container's first run mostly reads libraries from a cold disk
        got = once(command, False, limit)
        if "error" in got:
            return got
    cold = got["wall"]
    for r in range(rounds):        # programs take turns, and who goes first changes, so that a drift falls on both
        for i in (range(len(commands)) if r % 2 == 0 else reversed(range(len(commands)))):
            got = once(commands[i], False, limit)
            if "error" in got:
                return got
            times[i].append(got["wall"])
    if len(commands) > 1:
        return {"times": times}
    got = once(commands[0], True, limit)
    if "error" in got:
        return got
    seen = [s for s in (timeline.read(f.read_text(errors="replace")) for f in Path("/tmp").glob("watch.*")) if s["begin"] and s["end"]]
    seen.sort(key=lambda s: -sum(k[1] - k[0] for k in s["kernels"]))
    processes = [p for p in (timeline.read_calls(f.read_text(errors="replace"), got["end"]) for f in Path("/tmp").glob("calls.*")) if p]
    top = seen[0] if seen else {**timeline.read(""), "pid": min(processes, key=lambda p: p["start"])["pid"] if processes else None}
    return {**got, "settings": SETTINGS.get(KIND, {}), "cold": cold, "times": times, "processes": sum(bool(s["kernels"] or s["copies"]) for s in seen),
            "summary": timeline.summary(top, sms, native_line, processes, got["begin"], got["end"])}


@app.local_entrypoint()
def main():
    ask = json.loads(sys.stdin.read())
    out = run.remote(base64.b64decode(ask["files"]), ask["commands"], ask["sms"], ask["rounds"], ask["limit"])
    Path(ask["reply"]).write_text(json.dumps(out), encoding="utf-8")
