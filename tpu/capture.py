"""Profiles JAX functions on the TPU it runs on and packs what it saw into one zip. It sends nothing anywhere.

This file is the notebook's code (tpu/make_notebook.py copies it in), so it needs only what a TPU notebook already has: Python and JAX.

    profile(step, x, w)                 your own function, as it is
    study(programs, cases)              the test programs and their fixed versions
"""
import glob
import hashlib
import json
import math
import os
import platform
import shutil
import statistics
import time
import traceback
import zipfile

FORMAT = 1
OUT = "tpu_capture"
WINDOW = "kernel_explorer_window"       # the host span around the traced steps, so the reader knows what to look at


def machine():
    """What this runs on, in the machine's own words."""
    import jax
    import jaxlib
    chips = jax.devices()
    out = {"format": FORMAT, "platform": chips[0].platform, "kind": chips[0].device_kind, "chips": len(chips), "hosts": jax.process_count(),
           "jax": jax.__version__, "jaxlib": jaxlib.__version__, "python": platform.python_version(), "runtime": getattr(chips[0].client, "platform_version", "")}
    try:
        out["memory"] = {k: int(v) for k, v in (chips[0].memory_stats() or {}).items() if isinstance(v, (int, float))}
    except Exception as err:  # noqa: BLE001 - some runtimes don't say
        out["memory"] = {"error": str(err)[:200]}
    return out


def why_not():
    """Which machine this really is, and what JAX says about its TPU. It only reads."""
    from importlib import metadata

    import jax
    from jax._src import xla_bridge
    out = []

    def version(name):
        try:
            return metadata.version(name)
        except metadata.PackageNotFoundError:
            return "not installed"
    found = []
    for path in glob.glob("/sys/bus/pci/devices/*/vendor"):
        try:
            if open(path).read().strip() == "0x1ae0":
                found.append(open(path[:-6] + "device").read().strip())
        except OSError:
            pass
    chips = {"0x0027": "v2 or v3", "0x005e": "v4", "0x0062": "v5p", "0x0063": "v5e", "0x006f": "v6e"}
    seen = [chips[d] for d in found if d in chips]
    out.append("TPU chips on this machine: " + (", ".join(seen) or "none found") + f" (Google devices: {' '.join(sorted(found)) or 'none'})")
    out.append("device files: " + (" ".join(sorted(glob.glob("/dev/accel*") + glob.glob("/dev/vfio/*"))) or "none"))
    out.append(f"processors: {os.cpu_count()}, " + ", ".join(f"{n} {version(n)}" for n in ("jax", "jaxlib", "libtpu")))
    out.append("settings: " + (" ".join(f"{k}={os.environ[k]}" for k in ("JAX_PLATFORMS", "PJRT_DEVICE", "TPU_ACCELERATOR_TYPE") if k in os.environ) or "none"))
    try:
        said = str(jax.devices("tpu"))
    except Exception as err:  # noqa: BLE001 - the reason is what we're after
        first = getattr(xla_bridge, "_backend_errors", {}).get("tpu")       # what went wrong when JAX tried, if it kept it
        said = " ".join(str(first or err).split())[:600]
    out.append("JAX about the TPU: " + said)
    if version("libtpu") == "not installed":
        out.append("So: the TPU's driver, libtpu, isn't installed here. Colab's TPU machines have it and its ordinary ones don't.")
    elif seen:
        out.append("So: the chip and its driver are here, but JAX didn't start it. Try Runtime > Restart session, then Run all.")
    else:
        out.append("So: the driver is here, but no TPU chip that this notebook knows.")
    return "\n".join(out)


def check():
    """Stop early, with what to do, when there is no TPU."""
    m = machine()
    if m["platform"] != "tpu":
        raise SystemExit(f"This notebook is running on {m['kind']}, not a TPU.\n"
                         "Colab: Runtime > Change runtime type > choose a TPU > Save, then Runtime > Run all.\n"
                         "Kaggle: open the notebook with Edit (the pencil), then Settings > Accelerator > choose a TPU, then Run All.\n"
                         "The Settings tab on the notebook's own page doesn't have it. A TPU that is missing or greyed out there usually needs a verified phone number.\n\n"
                         "If you did choose a TPU, this is what the machine says:\n" + why_not())
    print(f"{m['kind']}: {m['chips']} chip{'s' if m['chips'] > 1 else ''}, JAX {m['jax']}")
    if m["chips"] == 1:
        print("One chip, so traffic between chips can't be tested here. The programs for it are skipped and marked so.")
    return m


def wait(value):
    import jax
    return jax.block_until_ready(value)


def queue(args, value):
    """How many steps may wait in line at once. Each holds its own memory on the chip, so large ones go one by one."""
    import jax
    size = sum(getattr(x, "nbytes", 0) for x in jax.tree_util.tree_leaves((args, value)))
    return max(1, min(50, int(5e8 / max(size, 1))))


def clock(fn, args, calls=1, ahead=1):
    t = time.perf_counter()
    for i in range(calls):
        value = fn(*args)
        if (i + 1) % ahead == 0:
            wait(value)
    wait(value)
    return (time.perf_counter() - t) / calls


def write(folder, name, text):
    with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
        f.write(text)


def forms(fn, args, folder, passes=False):
    """Every text the compiler gives for this function. What it won't give is written down with the reason."""
    import jax
    gone = {}

    def keep(name, make):
        try:
            text = make()
            if not text or not str(text).strip():
                raise ValueError("it came back empty")
            write(folder, name, str(text))
        except Exception as err:  # noqa: BLE001 - one form missing must not cost the others
            gone[name] = f"{type(err).__name__}: {err}"[:400]

    jitted = fn if hasattr(fn, "lower") else jax.jit(fn)
    keep("jaxpr.txt", lambda: jax.make_jaxpr(fn)(*args))
    try:
        lowered = jitted.lower(*args)
    except Exception as err:  # noqa: BLE001 - a step that talks to Python can't be compiled whole
        why = f"the function isn't one compiled program ({type(err).__name__}); its parts are in the trace"
        return {**gone, **{n: why for n in ("stablehlo.txt", "hlo_before.txt", "hlo.txt")}}
    keep("stablehlo.txt", lambda: lowered.as_text())
    keep("hlo_before.txt", lambda: lowered.as_text(dialect="hlo"))
    try:
        compiled = lowered.compile()
    except Exception as err:  # noqa: BLE001
        gone["hlo.txt"] = f"{type(err).__name__}: {err}"[:400]
        return gone
    keep("hlo.txt", compiled.as_text)
    keep("cost.json", lambda: json.dumps(compiled.cost_analysis(), default=str))
    keep("memory.txt", lambda: str(compiled.memory_analysis()))
    if passes:
        dump = os.path.join(folder, "passes")
        try:
            lowered.compile(compiler_options={"xla_dump_to": dump, "xla_dump_hlo_as_text": True, "xla_dump_hlo_pass_re": ".*"})
            files = sorted(glob.glob(os.path.join(dump, "*")))
            if not files:
                raise RuntimeError("the TPU compiler wrote no files")
            total = 0
            for f in files:             # keep the zip small: the text of the first 40 MB
                total += os.path.getsize(f)
                if total > 40e6 or not f.endswith(".txt"):
                    os.remove(f)
        except Exception as err:  # noqa: BLE001
            gone["passes"] = f"{type(err).__name__}: {err}"[:400]
    return gone


def trace(fn, args, folder, calls, ahead):
    """Record `calls` calls. The compiler's trace by default; the finer one too where the runtime offers it."""
    import jax
    where = os.path.join(folder, "trace")
    asked = {"tpu_trace_mode": "TRACE_COMPUTE_AND_SYNC"}
    notes = []
    for options in (asked, {}, None):       # None: a JAX too old to take options
        shutil.rmtree(where, ignore_errors=True)
        try:
            if options is None:
                jax.profiler.start_trace(where)
            else:
                opts = jax.profiler.ProfileOptions()
                opts.host_tracer_level = 2
                opts.python_tracer_level = 0
                if options:
                    opts.advanced_configuration = options
                jax.profiler.start_trace(where, profiler_options=opts)
        except Exception as err:  # noqa: BLE001 - a runtime that doesn't know the option refuses it
            notes.append(f"{options or 'default'}: {type(err).__name__}: {err}"[:300])
            continue
        failed = None
        try:
            with jax.profiler.TraceAnnotation(WINDOW):
                for i in range(calls):
                    with jax.profiler.StepTraceAnnotation("step", step_num=i):
                        value = fn(*args)
                    if (i + 1) % ahead == 0:
                        wait(value)
                wait(value)
        except Exception as err:  # noqa: BLE001
            failed = err
        try:
            jax.profiler.stop_trace()
        except Exception as err:  # noqa: BLE001
            failed = failed or err
        files = glob.glob(os.path.join(where, "**", "*.xplane.pb"), recursive=True)
        if files and not failed:
            for i, f in enumerate(files):
                shutil.move(f, os.path.join(folder, f"trace{i or ''}.xplane.pb"))
            shutil.rmtree(where, ignore_errors=True)
            return {"options": options, "notes": notes, "files": len(files), "calls": calls, "ahead": ahead}
        notes.append(f"{options or 'default'}: {failed or 'no trace file was written'}"[:300])
    shutil.rmtree(where, ignore_errors=True)
    raise RuntimeError("no trace: " + "; ".join(notes))


def profile(fn, *args, name=None, source=None, passes=True, against=None, rounds=9):
    """Time, trace and dump one function. `against` is (fn, args) of another version, timed in turn with this one."""
    name = name or getattr(fn, "__name__", "function")
    folder = os.path.join(OUT, name)
    shutil.rmtree(folder, ignore_errors=True)
    os.makedirs(folder)
    if source is None:
        try:
            import inspect
            source = inspect.getsource(fn)
        except (OSError, TypeError):
            source = ""
    write(folder, "source.py", source)
    run = {"name": name, "function": getattr(fn, "__name__", "step"), "digest": hashlib.sha256(source.encode()).hexdigest(), "error": None}
    try:
        t = time.perf_counter()
        ahead = queue(args, wait(fn(*args)))
        run["first_call"] = time.perf_counter() - t             # compiling included
        once = min(clock(fn, args) for _ in range(2))
        calls = max(1, min(50, math.ceil(0.02 / max(once, 1e-6))))    # short steps are timed several at a time
        if against:
            wait(against[0](*against[1]))
            clock(*against)
        mine, theirs = [], []
        for i in range(rounds):                                 # in turn, and in turn about who goes first
            for who in ((0, 1) if i % 2 else (1, 0)):
                if who == 0:
                    mine.append(clock(fn, args, calls, ahead))
                elif against:
                    theirs.append(clock(*against, calls, ahead))
        run.update(seconds=mine, calls=calls, ahead=ahead)
        if theirs:
            ratios = sorted(b / a for a, b in zip(mine, theirs))
            run["fixed"] = {"seconds": theirs, "ratios": ratios, "ratio": statistics.median(ratios)}
        run["trace"] = trace(fn, args, folder, max(3, min(20, math.ceil(0.05 / max(once, 1e-6)))), ahead)
        run["missing"] = forms(fn, args, folder, passes)
    except Exception as err:  # noqa: BLE001 - keep what there is and go on
        run["error"] = f"{type(err).__name__}: {err}"[:600]
        write(folder, "error.txt", traceback.format_exc())
    write(folder, "run.json", json.dumps(run, indent=1))
    return run


def study(programs, cases, minutes=15.0):
    """The test programs, one after another. A slow machine skips the last ones and says which."""
    import gc

    import jax
    chips, start, rows = len(jax.devices()), time.perf_counter(), []
    for i, c in enumerate(cases):
        name = c["file"][:-3]
        left = f"{i + 1:>2} of {len(cases)}  {name:<16}"
        why = None
        if c.get("chips", 1) > chips:
            why = f"it needs {c['chips']} chips and there {'is' if chips == 1 else 'are'} {chips}"
        elif time.perf_counter() - start > minutes * 60:
            why = f"{minutes:g} minutes were up"
        if why:
            rows.append({"name": name, "skipped": why})
            print(f"{left} skipped: {why}")
            continue
        t = time.perf_counter()
        spaces = []
        try:
            for file in [c["file"]] + ([c["fixed"]] if c.get("fixed") else []):
                space = {"__name__": file[:-3]}
                exec(compile(programs[file], file, "exec"), space)  # noqa: S102 - our own programs, shown above in the notebook
                spaces.append((space["step"], space["setup"]()))
            run = profile(spaces[0][0], *spaces[0][1], name=name, source=programs[c["file"]], passes=name in ("matmul", "rows"),
                          against=spaces[1] if len(spaces) > 1 else None)
        except Exception as err:  # noqa: BLE001
            run = {"name": name, "error": f"{type(err).__name__}: {err}"[:600]}
        rows.append({"name": name, "error": run["error"]})
        cost = f"{statistics.median(run['seconds']) * 1e3:9.3f} ms a step" if run.get("seconds") else ""
        print(f"{left} {time.perf_counter() - t:5.1f} s  {cost}  {run['error'] or 'ok'}", flush=True)
        del spaces
        jax.clear_caches()
        gc.collect()
    return rows


def pack(info, rows=()):
    """One zip with everything, and how to get it to your computer."""
    os.makedirs(OUT, exist_ok=True)
    write(OUT, "machine.json", json.dumps({**info, "programs": list(rows)}, indent=1))
    kind = "".join(ch if ch.isalnum() else "-" for ch in info["kind"].lower()).strip("-")
    file = shutil.make_archive(f"tpu-capture-{kind}-{info['chips']}", "zip", ".", OUT)
    with zipfile.ZipFile(file) as z:
        bad = z.testzip()
    if bad:
        raise RuntimeError(f"The zip is damaged at {bad}. Run this cell again.")
    print(f"\n{os.path.basename(file)}: {os.path.getsize(file) / 1e6:.1f} MB")
    try:
        from google.colab import files
        files.download(file)
        print("Your browser is downloading it. If it doesn't, find it under Files on the left.")
    except ImportError:
        print("Download it from the output files on the right.")
    return file
