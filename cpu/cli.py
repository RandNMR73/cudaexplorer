"""The command line of explorer.py."""
from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

import core
import pycore

PORT = 8770


def ask(name, body=None, timeout=60):
    """One call to the running explorer, or None when there is none. A busy Mac can take a while to answer."""
    import server
    try:
        state = json.loads(server.STATE.read_text())
        req = urllib.request.Request(f"http://127.0.0.1:{state['port']}/cpu/api/{name}", json.dumps(body or {}).encode(),
                                     {"Content-Type": "application/json", "X-Explorer-Key": state["key"]})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return state, json.loads(r.read())
    except urllib.error.HTTPError as err:
        raise SystemExit(json.loads(err.read() or b"{}").get("error", str(err))) from err
    except (OSError, ValueError, KeyError):
        return None


def serve(port, browser):
    import server
    try:
        httpd, key = server.make(port)
    except OSError as err:
        raise SystemExit(f"Port {port} is taken. Choose another with --port.") from err
    server.write_state(httpd.server_port, key)
    url = f"http://127.0.0.1:{httpd.server_port}"
    print(f"CPU explorer: {url}/cpu/\nAMD GPU explorer: {url}/amd/\nTenstorrent explorer: {url}/tt/\nRTL explorer: {url}/rtl/\nGPU explorer, recorded example: {url}/ide/#p=scratch&t=guest_kernel", flush=True)
    if browser:
        webbrowser.open(url + "/cpu/")
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            if json.loads(server.STATE.read_text()).get("pid") == os.getpid():
                server.STATE.unlink()
        except (OSError, ValueError):
            pass
    return 0


def ensure(port):
    """The running explorer's state, starting one in the background when there is none."""
    import server
    got = running() and ask("state")
    if got:
        return got[0]
    server.STATE.parent.mkdir(parents=True, exist_ok=True)
    with open(server.STATE.with_name("server.log"), "ab") as log:
        subprocess.Popen([sys.executable, str(Path(__file__).resolve().parents[1] / "explorer.py"), "--no-browser", "--port", str(port)],
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    for _ in range(300):
        time.sleep(0.1)
        got = running() and ask("state")
        if got:
            return got[0]
    raise SystemExit(f"The explorer didn't start. See {server.STATE.with_name('server.log')}.")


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


def amd_run(args, source=None, lang=None):
    """`amd FILE --run`: what the kernel did in AMD's emulator. Without a source it is a code object, or a language amdobj builds."""
    import amdcore
    import amdemu
    import amdobj
    inputs, out = {}, {}
    for x in args.input or []:
        name, eq, value = x.partition("=")
        if not eq:
            raise SystemExit("Write an input as name=number, such as --input width=128.")
        inputs[name] = value
    for chip in args.chip or [None if source is None else "gfx942"]:
        if source is None:
            part, kernel = amdobj.pick(amdobj.load(args.file, chip), args.kernel)
            chip = part["chip"]
            got = amdemu.run_object(part, kernel, inputs)
        else:
            got = amdemu.run(source, chip, args.flags, lang, args.kernel, inputs)
        got = out[chip] = amdemu.answer(got)
        if args.json:
            continue
        print(f"{got['kernel']} on {amdcore.CHIPS[chip]['label']} ({chip}), simulated by rocjitsu: what it did, not how long it takes")
        print(f"  {'x'.join(map(str, got['grid']))} work-items in groups of {'x'.join(map(str, got['group']))}: {got['waves']:,} waves of {got['wave_size']} lanes")
        print("  " + ", ".join(f"{a['name']}={a['count'] if 'count' in a else a['value']}" for a in got["args"]) + (" (made up)" if any(a["generated"] for a in got["args"]) else ""))
        if got["problem"]:
            print(f"  stopped     {got['problem']['text']}" + (f" (line {got['problem']['line']})" if got["problem"]["line"] else ""))
        for s in got["stray"][:3]:
            print(f"  outside     {s['where'] or 'no line'}: a {'write' if s['write'] else 'read'} of {s['size']} bytes at byte {s['offset']:,} of {s['near']}, which isn't in it")
        if got["strays"] > 3:
            print(f"              {got['strays']:,} such accesses in all")
        print(f"  {got['instructions']:,} instructions, {got['wave_least']:,} to {got['wave_most']:,} a wave: " + ", ".join(f"{amdcore.KINDS[k].lower()} {n / got['instructions']:.0%}" for k, n in sorted(got["kinds"].items(), key=lambda kv: -kv[1])[:6]))
        if got["lanes_on"] is not None:
            print(f"  {got['lanes_on']:.0%} of the lanes were on in vector instructions; {got['bytes_touched']:,} bytes of memory touched")
        named = {x["file"]: Path(x["file"]).name for x in got["by_line"] if x["file"]}
        for x in got["by_line"][:8]:
            print(f"  {(named[x['file']] + ':' if len(named) > 1 and x['file'] else 'line ') + str(x['line']) if x['line'] else 'no line':<9}{x['share']:>5.0%}  " + (f"{x['lanes_on']:.0%} of lanes on" if x["lanes_on"] is not None else "scalar only") + (f", {x['bytes']:,} bytes of global memory" if x["bytes"] else "") + (f", {x['local']:,} of local" if x["local"] else ""))
        for s in got["signs"]:
            print(f"  {s['cause']:<11} {s['text']}")
        for a in got["args"]:
            if a.get("changed"):
                print(f"  {a['name']:<11} {', '.join(f'{v:.6g}' if isinstance(v, float) else str(v) for v in a['first'])}, …")
        for n in got["notes"]:
            print(f"  note        {n}")
        if got["unchecked"]:
            print(f"  note        not among the instructions checked against a real processor: {', '.join(got['unchecked'][:8])}" + (f" and {len(got['unchecked']) - 8} more" if len(got["unchecked"]) > 8 else ""))
    if args.json:
        print(json.dumps(out, indent=1))
    return 0 if all(g["ok"] and not g["strays"] for g in out.values()) else 1


def amd_object(args):
    """`amd FILE` for a code object, a program with some inside, or a source in another language: what is in it, from the file itself."""
    import amdcore
    import amdobj
    out = {}
    for chip in args.chip or [None]:
        parts = amdobj.load(args.file, chip)
        out[parts[0]["chip"]] = [{"kernels": [{**p["meta"][k], "short": p["names"][k]} for k in p["meta"]], "rows": p["built"]["rows"], "functions": p["built"]["functions"],
                                  "missing": p["built"]["missing"], "lines": p["lines"]} for p in parts]
        if args.json:
            continue
        label = amdcore.CHIPS.get(parts[0]["chip"], {}).get("label", "a chip this doesn't know more of")
        print(f"Built for {label} ({parts[0]['chip']})" + (f"; the file also has {', '.join(c for c in parts[0]['chips'] if c != parts[0]['chip'])}" if len(parts[0]["chips"]) > 1 else "") + ". Read from the file; nothing ran.")
        for p in parts:
            rows = p["built"]["rows"]
            for f in p["built"]["functions"]:
                m = p["meta"].get(f["name"])
                if not m or args.kernel and args.kernel not in (f["name"], p["names"][f["name"]]):
                    continue
                kinds = {}
                for r in rows[f["start"]:f["end"]]:
                    kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
                print(f"  {p['names'][f['name']]}({', '.join((a.get('type_name') + ' ' if a.get('type_name') else '') + a.get('name', a.get('value_kind', '')) for a in m['args'] if not a.get('value_kind', '').startswith('hidden_'))})")
                print(f"    {m.get('vgpr_count')} vector and {m.get('sgpr_count')} scalar registers, {m.get('group_segment_fixed_size', 0):,} bytes of local memory, {m.get('private_segment_fixed_size', 0):,} of scratch, {m.get('wavefront_size')} lanes a wave")
                print("    in the listing: " + ", ".join(f"{amdcore.KINDS[k].lower()} {n}" for k, n in sorted(kinds.items(), key=lambda kv: -kv[1])))
                if args.asm:
                    for r in rows[f["start"]:f["end"]]:
                        print(f"{Path(r['file']).name + ':' + str(r['line']) if r['line'] else '':>16}  {r['text'].replace(chr(9), ' ')}")
            if not p["lines"]:
                print("  No line information. Build with -g to see source lines.")
            if p["built"]["missing"]:
                print(f"  can't run: it calls {', '.join(p['built']['missing'][:8])}, which isn't in the file")
    if args.json:
        print(json.dumps(out, indent=1))
    return 0


def amd(args):
    """`amd FILE`: build a kernel for AMD GPUs, and say what the compiler says of its registers and waves."""
    import amdcore
    if args.verb == "amd-setup":
        import amdemu
        amdemu.setup()
        return 0
    if not args.file.endswith((".cl", ".hip")):
        return amd_run(args) if args.run else amd_object(args)
    if args.run:
        return amd_run(args, Path(args.file).read_text(), "hip" if args.file.endswith(".hip") else "cl")
    source, lang, out = Path(args.file).read_text(), "hip" if args.file.endswith(".hip") else "cl", {}
    for chip in args.chip or list(amdcore.CHIPS):
        built = out[chip] = amdcore.compile_kernel(source, chip, args.flags, lang)
        if not built["ok"]:
            raise SystemExit("\n".join(f"{args.file}:{x['line']}:{x['col']}: {x['text']}" for x in built["problems"]))
        if args.json:
            continue
        print(f"{amdcore.CHIPS[chip]['label']} ({chip}), {amdcore.CHIPS[chip]['family']}. The compiler's own numbers; nothing ran.")
        for k in built["kernels"]:
            waves = "waves not known" if k["waves"] is None or k["dynamic"] else f"{k['waves']} of {k['most']} waves a SIMD"
            print(f"  {k['name']}: {waves}. {k['limited_by']}")
            print(f"    {k['vgprs']} vector and {k['sgprs']} scalar registers, {k['lds']:,} bytes of local memory, {k['scratch']:,} of scratch, {k['wave']} lanes a wave")
            print("    in the listing: " + ", ".join(f"{amdcore.KINDS[x].lower()} {n}" for x, n in sorted(k["kinds"].items(), key=lambda kv: -kv[1])))
        if built["missing"]:
            print(f"  can't link: nothing here defines {', '.join(built['missing'])}")
        if args.asm:
            for r in built["rows"]:
                print(f"{r['label']}:" if "label" in r else f"{r['line'] or '':>5}  {r['text'].replace(chr(9), ' '):<58}{('  ; ' + r['flag']['text']) if r['flag'] else ''}".rstrip())
    if args.json:
        print(json.dumps(out, indent=1))
    return 0


def running():
    """The explorer's process id from its own file, when that process is alive and is this program."""
    import server
    try:
        pid = json.loads(server.STATE.read_text())["pid"]
        said = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout
        return pid if "explorer.py" in said else None
    except (OSError, ValueError, KeyError):
        return None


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
                m = core.model(built["rows"], loop["start"], loop["end"], built["arch"], core.MODELS[built["arch"]][0]["id"])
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
            if "run" in got:
                name = f"{got['run']['kind']}_{target.replace('-', '_')}"
                print(f"METRIC {name}_cycles_per_element={got['run']['per_element']:.6g}")
                print(f"METRIC {name}_cycles={got['run']['cycles']:.6g}")
    else:
        for target, got in out.items():
            print(f"{targets[target]['label']}  ({got['command']})")
            if "run" in got:
                r = got["run"]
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
    failed = any(g.get("run", {}).get("reference", {}).get("ok") is False for g in out.values())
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


def amd_place(args):
    """The same for the AMD page, where the target is the chip."""
    return {"chip": args.target or "gfx942", "flags": args.flags, "lower": 1, "form": args.form, **({"pass": args.step} if args.step else {})}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="explorer.py", description="Kernel explorers for CPU, NVIDIA and AMD GPUs, and Tenstorrent, on this computer.",
                                     epilog="Also: lower FILE, every form it takes on the way to the hardware (lower FILE --help); why FILE[:FUNCTION], history, compare and hardware, which say what limits a function. See docs/PERF.md; rtl, which follows one through a hardware design. See docs/PERF_RTL.md. "
                                            "And isa, which looks up any instruction. See isa/FORMAT.md.")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--no-browser", action="store_true")
    sub = parser.add_subparsers(dest="verb")
    o = sub.add_parser("open", help="open a C, C++ or Python file in the CPU explorer")
    o.add_argument("file")
    o.add_argument("--form", help="show this form of it, such as ir-opt (lower FILE names them)")
    o.add_argument("--pass", dest="step", type=int, help="with --form: as it was after this pass, by number")
    o.add_argument("--target", help="with --form: as for lower FILE")
    o.add_argument("--compiler", default="", help="with --form: as for lower FILE")
    o.add_argument("--flags", default="-O3", help="with --form: as for lower FILE, written --flags=-O2")
    o.add_argument("--tt", action="store_true", help="in the Tenstorrent explorer instead")
    o.add_argument("--amd", action="store_true", help="in the AMD GPU explorer instead, as .cl and .hip files are anyway")
    g = sub.add_parser("amd", help="read a kernel for AMD GPUs: registers, waves and assembly, as text")
    g.add_argument("file", help="OpenCL C, HIP, C, C++, Rust, MLIR or LLVM IR, or a built code object from any language (.hsaco, .o, or a program with one inside)")
    g.add_argument("--chip", action="append", choices=["gfx90a", "gfx942", "gfx950", "gfx1100", "gfx1201"])
    g.add_argument("--flags", default="-O3")
    g.add_argument("--asm", action="store_true", help="the listing too")
    g.add_argument("--run", action="store_true", help="run it in AMD's emulator: results and counts, no times (needs amd-setup)")
    g.add_argument("--kernel", help="which kernel, when there are several")
    g.add_argument("--input", action="append", metavar="NAME=N", help="with --run: an argument's value or a buffer's length (f32:1024 where the file has no types), or grid=1024, group=64")
    g.add_argument("--json", action="store_true")
    sub.add_parser("amd-setup", help="fetch AMD's emulator, rocjitsu, from GitHub and build it here (20 minutes or more, half a GB)")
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
    a = sub.add_parser("asm", help="a Python file's bytecode, and the processor instructions that ran for each")
    a.add_argument("file")
    a.add_argument("--python", help="a version, such as 3.14")
    a.add_argument("--x86", action="store_true", help="the x86 half, in Rosetta 2")
    a.add_argument("-n", type=int, help="the size, 32 at most")
    a.add_argument("--brief", action="store_true", help="only how many instructions each took")
    a.add_argument("--json", action="store_true")
    sub.add_parser("start", help="start it in the background and print where it is")
    st = sub.add_parser("status")
    st.add_argument("--json", action="store_true", help="for other programs: {running, url, pages}")
    sub.add_parser("stop")
    args = parser.parse_args(argv)
    try:
        if args.verb == "bench":
            return bench(args)
        if args.verb == "asm":
            return asm(args)
        if args.verb in ("tt", "tt-setup"):
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tt"))
            return tenstorrent(args)
        if args.verb in ("amd", "amd-setup"):
            sys.path.append(str(Path(__file__).resolve().parents[1] / "amd"))
            return amd(args)
        if args.verb == "open":
            state = ensure(args.port)
            got = ask("draft", {"name": Path(args.file).name, "source": Path(args.file).read_text()})
            if not got:
                raise SystemExit("The explorer stopped answering.")
            page = "tt" if args.tt else "amd" if args.amd or args.file.endswith((".cl", ".hip")) else "cpu"
            url = f"http://127.0.0.1:{state['port']}/{page}/#d={got[1]['id']}"
            if args.form and page != "tt":
                url += "&" + urllib.parse.urlencode(amd_place(args) if page == "amd" else place(args))
            print(url)
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        if args.verb == "start":
            print(f"http://127.0.0.1:{ensure(args.port)['port']}/cpu/")
            return 0
        if args.verb in ("status", "stop"):
            pid = running()
            if args.verb == "status" and args.json:
                import server
                url = f"http://127.0.0.1:{json.loads(server.STATE.read_text())['port']}" if pid else None
                print(json.dumps({"running": bool(pid), "url": url, "pages": {"cpu": "/cpu/", "isa": "/atlas/", "gpu": "/ide/#p=scratch&t=guest_kernel", "amd": "/amd/", "tt": "/tt/", "rtl": "/rtl/"}}))
                return 0
            if not pid:
                print("Not running.")
                return 1 if args.verb == "status" else 0
            if args.verb == "stop":
                os.kill(pid, signal.SIGTERM)
                for _ in range(100):
                    if not running():
                        break
                    time.sleep(0.1)
                print("Stopped.")
            else:
                import server
                print(f"Running: http://127.0.0.1:{json.loads(server.STATE.read_text())['port']}/cpu/")
            return 0
        there = running() and ask("state")
        if there:
            url = f"http://127.0.0.1:{there[0]['port']}/cpu/"
            print(f"Already running: {url}")
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        return serve(args.port, not args.no_browser)
    except (core.Refused, FileNotFoundError, UnicodeDecodeError) as err:
        raise SystemExit(str(err)) from err
