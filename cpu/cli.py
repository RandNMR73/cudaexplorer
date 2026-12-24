"""The command line of explorer.py."""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import webbrowser
from pathlib import Path

import across
import control
import core
import pycore


def serve(port, browser):
    import server
    try:
        httpd, key = server.make(port)
    except OSError as err:
        raise SystemExit(f"Port {port} is taken. Choose another with --port.") from err
    server.write_state(httpd.server_port, key)
    url = f"http://127.0.0.1:{httpd.server_port}"
    print(f"CPU explorer: {url}/cpu/\nTenstorrent explorer: {url}/tt/\nRTL explorer: {url}/rtl/\nChip designer: {url}/chip/\nGPU explorer, recorded example: {url}/ide/#p=scratch&t=guest_kernel", flush=True)
    if browser:
        webbrowser.open(url + "/cpu/")
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            if json.loads(control.STATE.read_text()).get("pid") == os.getpid():
                control.STATE.unlink()
        except (OSError, ValueError):
            pass
    return 0


def tenstorrent(args):
    """`tt-setup`, and `tt FILE`: build, check and simulate, as text."""
    import ttcore
    if args.verb == "tt-setup":
        ttcore.setup()
        return 0
    if args.audit:
        return subprocess.run([sys.executable, str(Path(ttcore.HERE, "audit/audit.py"))]).returncode
    if not args.file:
        raise SystemExit("Name a kernel file, or use --audit.")
    source, lang = Path(args.file).read_text(), "c++" if args.file.endswith((".cc", ".cpp", ".cxx")) else "c"
    out, bad = {}, False
    for chip in args.chip or list(ttcore.CHIPS):
        built = ttcore.compile_kernel(source, chip, args.flags, lang)
        if not built["ok"]:
            raise SystemExit("\n".join(f"{args.file}:{x['line']}:{x['col']}: {x['text']}" for x in built["problems"]))
        got = ttcore.run(source, chip, args.flags, lang)
        out[chip] = {"early": built["early"], "unchecked": built["unchecked"], "used": built["used"], "run": got}
        bad = bad or bool(built["early"] or got["error"] or not got["finished"])
        if args.json:
            continue
        print(f"{ttcore.CHIPS[chip]['label']}, simulated by ttsim (results only, no speed)")
        for w in built["early"]:
            print(f"  hidden bug  line {w['line']}: {w['text']}")
        for r in built["rows"]:
            if r.get("flag") and r["flag"]["level"] == "no" and "too early" not in r["flag"]["text"]:
                print(f"  {'warning':<11} line {r['line']}: {r['op']}: {r['flag']['text']}")
        if built["unchecked"]:
            print(f"  not checked TT_ instructions built while running: {', '.join(built['unchecked'])}")
        unread = [u["op"] for u in built["used"] if u["state"] == "read" and u["op"] not in ("NOP", "SFPNOP")]
        if unread:
            print(f"  not compared with the docs: {', '.join(unread)}")
        if got["error"]:
            print(f"  stopped     {got['error']['kind']}: {got['error']['text']}")
        for b in got["buffers"]:
            if b["out"]:
                print(f"  {b['name']:<11} {', '.join(f'{v:.6g}' if isinstance(v, float) else str(v) for v in b['values'][:8])}{', …' if b['count'] > 8 else ''}")
        if not got["error"] and not got["finished"]:
            print(f"  not done    still running at the clock limit: {', '.join(got['waiting'])}")
    if args.json:
        print(json.dumps(out, indent=1))
    return 1 if bad else 0


def bench_python(args, source):
    tools, out = pycore.interpreters(), {}
    if args.python and not any(t["version"].startswith(args.python) for t in tools.values()):
        raise SystemExit(f"No Python {args.python} here. There is {', '.join(t['version'] for t in tools.values())}.")
    for target, goal in pycore.TARGETS.items():
        fits = [k for k, t in tools.items() if goal["arch"] in t["archs"] and t["version"].startswith(args.python or "")]
        if not fits:
            out[target] = {"command": "python", "run_error": f"No Python {args.python or ''} here has an {'x86' if goal['arch'] == 'x86_64' else 'ARM'} half."}
            continue
        built = pycore.compile_kernel(source, fits[0], target)
        if not built["ok"]:
            raise SystemExit("\n".join(f"{args.file}:{x['line']}:{x['col']}: {x['text']}" for x in built["problems"]))
        out[target] = {"command": built["command"]}
        try:
            out[target]["run"] = pycore.run(source, fits[0], target, args.n)
            out[target]["run"].pop("output")
        except core.Refused as err:
            out[target]["run_error"] = str(err)
    return report(args, out, pycore.TARGETS)


def asm(args):
    """A Python kernel's bytecode, and under each instruction what the processor ran for it."""
    if not args.file.endswith(".py"):
        raise SystemExit("asm is for .py files. For C and C++, the explorer's listing is what the processor runs.")
    source, target = Path(args.file).read_text(), "py-x86" if args.x86 else "py-arm"
    arch = pycore.TARGETS[target]["arch"]
    fits = [k for k, t in pycore.interpreters().items() if arch in t["archs"] and t["version"].startswith(args.python or "")]
    if not fits:
        raise SystemExit(f"No Python {args.python or ''} here has an {'x86' if args.x86 else 'ARM'} half.")
    built = pycore.compile_kernel(source, fits[0], target)
    if not built["ok"]:
        raise SystemExit("\n".join(f"{args.file}:{x['line']}:{x['col']}: {x['text']}" for x in built["problems"]))
    got = pycore.steps(source, fits[0], target, args.n)
    if args.json:
        print(json.dumps(got, indent=1))
        return 0
    print(f"Python {got['python']}, one call at n = {got['n']}: {got['instructions']:,} processor instructions, {got['per_element']:,.0f} an element")
    if got["over"]:
        print("The call was longer than the most that is recorded, so the counts are for its first part.")
    if got["differs"]:
        print(f"Python's own counts differ for {len(got['differs'])} bytecode instructions, so treat those with care.")
    for r in built["rows"]:
        if "text" not in r:
            print(f"{r['label']}:")
            continue
        o, became = got["ops"].get(r["in"], {}).get(str(r["at"])), got["became"].get(r["in"], {}).get(str(r["at"]), r["op"])
        with_ = got["fused"].get(r["in"], {}).get(str(r["at"]))
        print(f"{r['line'] or '':>5}  {r['text'].replace(chr(9), ' '):<40}" + (f"ran {o['times']:,}x as {became}, {o['instructions'] / o['times']:.0f} instructions each" if o else
              "ran as one with the instruction above" if with_ else "didn't run"))
        if not o or args.brief:
            continue
        last = None
        for i in o["path"]:
            c = got["code"][i]
            if c["in"] != last:
                s = got["symbols"][c["in"]] if c["in"] is not None else {"name": "", "image": "unknown"}
                print(f"           {s['name'] or 'no name'}  ({s['image']})")
                last = c["in"]
            offset = "" if c["offset"] is None else f"+{c['offset']:#x}"
            print(f"      {offset:>8}  {c['text'].replace(chr(9), ' ')}")
        if o["length"] > len(o["path"]):
            print(f"             and {o['length'] - len(o['path']):,} more")
    return 0


def bench(args):
    source = Path(args.file).read_text()
    if args.file.endswith(".py"):
        return bench_python(args, source)
    lang = "c++" if args.file.endswith((".cc", ".cpp", ".cxx")) else "c"
    out = {}
    for target in args.target or ["arm-native", "x86-v3"]:
        built = core.compile_kernel(source, args.compiler, target, args.flags, lang)
        if not built["ok"]:
            raise SystemExit("\n".join(f"{args.file}:{x['line']}:{x['col']}: {x['text']}" for x in built["problems"]))
        got = out[target] = {"command": built["command"]}
        if built["loops"]:
            loop = built["loops"][0]
            try:
                m = core.model(built["rows"], loop["start"], loop["end"], built["arch"], core.TARGETS[target].get("cpu") or core.MODELS[built["arch"]][0]["id"])
                got["model"] = {k: m[k] for k in ("kind", "cycles", "ipc", "limit", "cpu")}
            except core.Refused as err:
                got["model_error"] = str(err)
        if core.TARGETS[target]["runs"]:
            got["run"] = core.run(source, target, args.compiler, args.flags, lang, args.n)
            got["run"].pop("output")
        else:
            got["run_error"] = core.TARGETS[target]["why"]
    return report(args, out, core.TARGETS)


def report(args, out, targets):
    if args.json:
        print(json.dumps(out, indent=1))
    elif args.metric:
        # the Lab's own format (astral-hub lab, docs/lab.md): only numbers that were counted, named by where they ran
        for target, got in out.items():
            if "cycles" in got.get("run", {}):
                name = f"{got['run']['kind']}_{target.replace('-', '_')}"
                print(f"METRIC {name}_cycles_per_element={got['run']['per_element']:.6g}")
                print(f"METRIC {name}_cycles={got['run']['cycles']:.6g}")
    else:
        for target, got in out.items():
            print(f"{targets[target]['label']}  ({got['command']})")
            if "run" in got:
                r = got["run"]
                if r["kind"] == "simulated":
                    print(f"  {r['kind']:<11}by {r['label']}: {r['instructions']:,} instructions, n = {r['n']}. No time: an emulator has none to give.\n  {'check':<11}{across.answer({**r, 'ok': r['native']['ok']})}, against this Mac's own run")
                else:
                    print(f"  {r['kind']:<11}{r['cycles']:,.0f} cycles a call, {r['per_element']:.3f} an element, {r['ipc']:.2f} instructions a cycle, n = {r['n']}")
                if r.get("reference"):
                    c = r["reference"]
                    size = "the same bits" if c["same"] else f"largest difference {c['max']:.2g}" if c["max"] is not None else "not finite"
                    print(f"  {'check':<11}{'pass' if c['ok'] else 'FAIL'}, {size}")
                for note in r["notes"]:
                    print(f"  {'note':<11}{note}")
            else:
                print(f"  {'not run':<11}{got['run_error']}")
            if "model" in got:
                m = got["model"]
                print(f"  {'modelled':<11}{m['cycles']} cycles an iteration of the main loop on {m['cpu']['label']}. {m['limit']['text']}")
            elif "model_error" in got:
                print(f"  {'no model':<11}{got['model_error']}")
    failed = any(g.get("run", {}).get(x, {}).get("ok") is False for g in out.values() for x in ("reference", "native"))
    return 1 if failed else 0


def place(args):
    """The part of the address that shows one form, built as `lower FILE` builds it, so that a pass has the same number in both."""
    import lower
    suffix = Path(args.file).suffix.lower()
    ids = lower.targets(suffix)
    target = args.target or next(iter(ids))
    if target not in ids:
        raise core.Refused(f"There is no target {target} for this file. There is {', '.join(ids)}.")
    side = "x86" if (lower.pycore.TARGETS if suffix == ".py" else core.TARGETS)[target]["arch"] == "x86_64" else "arm"
    return {"lower": side, "target": target, "compiler": lower.choose(suffix, target, args.compiler), "flags": args.flags, "form": args.form,
            **({"pass": args.step} if args.step else {})}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="explorer.py", description="Kernel explorers for CPU, GPU and Tenstorrent, on this computer.",
                                     epilog="Also: lower FILE, every form it takes on the way to the hardware (lower FILE --help); why FILE[:FUNCTION], history, compare and hardware, which say what limits a function. See docs/PERF.md; rtl, which follows one through a hardware design. See docs/PERF_RTL.md. "
                                            "And isa, which looks up any instruction. See isa/FORMAT.md.")
    control.options(parser)
    sub = parser.add_subparsers(dest="verb")
    control.add(sub)
    sub.add_parser("tt-setup", help="fetch ttsim's source from GitHub and build it here")
    t = sub.add_parser("tt", help="build, check and simulate a Tenstorrent kernel, as text")
    t.add_argument("file", nargs="?")
    t.add_argument("--chip", action="append", choices=["wh", "bh"])
    t.add_argument("--flags", default="-O2")
    t.add_argument("--json", action="store_true")
    t.add_argument("--audit", action="store_true", help="compare ttsim with the docs again and rewrite tt/audit/audit.json")
    b = sub.add_parser("bench", help="compile, model and run a file, as text")
    b.add_argument("file")
    b.add_argument("--target", action="append", choices=list(core.TARGETS))
    b.add_argument("--compiler", default="clang" if (core.LLVM / "clang").exists() else "apple-clang")
    b.add_argument("--flags", default="-O3")
    b.add_argument("--python", help="for a .py file: a version, such as 3.12")
    b.add_argument("-n", type=int)
    b.add_argument("--json", action="store_true")
    b.add_argument("--metric", action="store_true", help="METRIC lines, for a Lab run")
    across.add(sub)
    a = sub.add_parser("asm", help="a Python file's bytecode, and the processor instructions that ran for each")
    a.add_argument("file")
    a.add_argument("--python", help="a version, such as 3.14")
    a.add_argument("--x86", action="store_true", help="the x86 half, in Rosetta 2")
    a.add_argument("-n", type=int, help="the size, 32 at most")
    a.add_argument("--brief", action="store_true", help="only how many instructions each took")
    a.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if args.verb in control.VERBS:
        return control.do(args)
    try:
        if args.verb == "bench":
            return bench(args)
        if args.verb == "across":
            return across.main(args)
        if args.verb == "asm":
            return asm(args)
        if args.verb in ("tt", "tt-setup"):
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tt"))
            return tenstorrent(args)
        there = control.running() and control.ask("state")
        if there:
            url = f"http://127.0.0.1:{there[0]['port']}/cpu/"
            print(f"Already running: {url}")
            control.say_outdated()
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        return serve(args.port, not args.no_browser)
    except (core.Refused, FileNotFoundError, UnicodeDecodeError) as err:
        raise SystemExit(str(err)) from err
