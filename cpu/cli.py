"""The command line of explorer.py."""
from __future__ import annotations

import argparse
import functools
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
import deepcli
import pycore


def serve(port, browser):
    import server
    try:
        httpd, key = server.make(port)
    except OSError as err:
        raise SystemExit(f"Port {port} is taken. Choose another with --port.") from err
    server.write_state(httpd.server_port, key)
    url = f"http://127.0.0.1:{httpd.server_port}"
    print(f"Program profiler: {url}/profile/\nCPU explorer: {url}/cpu/\nAMD GPU explorer: {url}/amd/\nTenstorrent explorer: {url}/tt/\nRTL explorer: {url}/rtl/\nChip designer: {url}/chip/\nRaspberry Pi and microcontrollers: {url}/embedded/\nChip forensics: {url}/forensics/\nGPU explorer, recorded example: {url}/ide/#p=scratch&t=guest_kernel", flush=True)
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
    if args.units:
        return tt_units(args, source, lang)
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


def tt_units(args, source, lang):
    """`tt FILE --units`: which unit takes each instruction, what it waits for and what may be working beside it."""
    import ttcore
    out = {}
    for chip in args.chip or list(ttcore.CHIPS):
        built = ttcore.compile_kernel(source, chip, args.flags, lang)
        if not built["ok"]:
            raise SystemExit("\n".join(f"{args.file}:{x['line']}:{x['col']}: {x['text']}" for x in built["problems"]))
        names = built["pipeline"]["units"]
        out[chip] = {"kind": built["pipeline"]["kind"], "functions": built["pipeline"]["functions"], "rows": [{"row": i, **r} for i, r in enumerate(built["rows"])]}
        if args.json:
            continue
        print(f"{ttcore.CHIPS[chip]['label']}, modelled from Tenstorrent's documents: the earliest cycle each instruction could start, never a measured time")
        for f in built["functions"]:
            rows = [(i, r) for i, r in enumerate(built["rows"][f["start"]:f["end"]], f["start"]) if r.get("vec") == "tensix" or r.get("pipe", {}).get("why")]
            if not rows:
                continue
            print(f"  {f['name']}")
            built_later = sum(r["pipe"]["unit"] is None and r["op"] == "sw" for _, r in rows)
            if built_later:
                print(f"    {built_later} instructions are built while running, so their units aren't known here.")
            for _, r in rows:
                p = r["pipe"]
                if p["unit"] is None and r["op"] == "sw":
                    continue
                print(f"    {'' if p['at'] is None else p['at']:>4}  {r['op']:<12} {names.get(p['unit'], '?'):<19} {'beside ' + ', '.join(names[u].lower() for u in p['beside']) if p['beside'] else ''}".rstrip())
                for text in ([p["why"]] if p.get("why") else []) + [f"waits for {w['for']}" + (f": {w['cycles']} cycle{'s' * (w['cycles'] != 1)}" if w["cycles"] else "" if w["sure"] else " (if it isn't there yet)") for w in p["waits"]]:
                    print(f"          {text}")
    if args.json:
        print(json.dumps(out, indent=1))
    return 0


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


CACHE_WHY = {"first": "first time", "capacity": "too big", "conflict": "badly placed", "taken": "taken by another unit", "pushed": "pushed out from below"}
AMD_LETTER = {"valu": "v", "trans": "t", "matrix": "m", "salu": "s", "smem": "L", "vmem": "G", "lds": "l", "scratch": "p", "atomic": "A", "wait": "W", "sync": "B", "branch": "b", "other": "."}


def amd_views(args):
    """`amd FILE --waves`, `--wave N` and `--memory`: a run in AMD's emulator, or a recorded thread trace, step by step."""
    import amdcore
    import amdemu
    import amdobj
    import amdtrace
    path, inputs, out = Path(args.file).expanduser(), {}, {}
    for x in args.input or []:
        name, eq, value = x.partition("=")
        if not eq:
            raise SystemExit("Write an input as name=number, such as --input width=128.")
        inputs[name] = value
    recorded = path.is_dir() or path.name == "code.json"
    for chip in ["recording"] if recorded else args.chip or ["gfx942"]:
        much = (amdtrace.STEPS, amdtrace.ADDRESSES)
        if recorded:
            tr = amdtrace.recorded(path, args.kernel)
        elif path.suffix in (".cl", ".hip"):
            tr = amdtrace.simulated(amdemu.run(path.read_text(), chip, args.flags, path.suffix[1:], args.kernel, inputs, trace=much))
        else:
            part, kernel = amdobj.pick(amdobj.load(args.file, chip if args.chip else None), args.kernel)
            chip = part["chip"]
            tr = amdtrace.simulated(amdemu.run_object(part, kernel, inputs, trace=much))
        got = out[chip] = {}
        if args.waves:
            got["waves"] = amdtrace.waves(tr)
        if args.wave is not None:
            got["wave"] = amdtrace.wave(tr, args.wave, args.start, args.count)
        if args.memory:
            got["memory"] = {**amdtrace.accesses(tr), **({"picture": amdtrace.picture(tr, args.buffer, row=None)} if args.buffer else {})}
        if args.issue:
            import amdpipe
            got["issue"] = amdpipe.of_run(tr)
        if args.cache:
            import amdcache
            got["cache"] = amdcache.document(tr, args.order)
        if args.json:
            continue
        print(f"{tr.kernel}, recorded on a card by rocprofv3. Times are in shader clock cycles" if recorded else
              f"{tr.kernel} on {amdcore.CHIPS[chip]['label']} ({chip}), simulated by rocjitsu: the order of steps, not their time")
        for n in tr.notes:
            print(f"  note  {n}")
        if args.waves:
            amd_say_waves(got["waves"], amdtrace.strip(tr, bins=64))
        if args.wave is not None:
            amd_say_wave(got["wave"], amdtrace)
        if args.memory:
            amd_say_memory(got["memory"], amdtrace)
        if args.issue:
            amd_say_issue(got["issue"], tr.rows)
        if args.cache:
            amd_say_cache(got["cache"])
    if args.json:
        print(json.dumps(out, indent=1))
    return 0


def amd_say_waves(got, strip):
    import amdcore
    timed = got["order"] == "cycles"
    for p in got["paths"][:6]:
        print(f"  path {p['path']}: {len(p['waves']):,} waves ran the same {p['steps']:,} instructions in the same order")
    if len(got["paths"]) > 6:
        print(f"  and {len(got['paths']) - 6} more paths")
    print(f"  {'wave':>5} {'group':>5} {'path':>4} {'steps':>7} " + (f"{'starts':>9} {'cycles':>9} {'in waits':>9}  " if timed else f"{'lanes on':>8}  ") + ("each letter is a piece of the time" if timed else f"each letter is up to {strip['to'] - strip['from']:,}/{strip['bins']} steps"))
    said = []
    for w, s in zip(got["waves"], strip["strips"]):
        line = "".join(" " if k < 0 else AMD_LETTER[strip["names"][k]] for k in s["kinds"])
        said.append((w["id"], f" {w.get('group', ''):>5} {w['path']:>4} {w['steps']:>7,} " + (f"{w['start']:>9,} {w['cycles']:>9,} {w['cycles_waiting']:>9,}  " if timed else f"{'' if w['lanes_on'] is None else format(w['lanes_on'], '.0%'):>8}  ") + line,
                     None if timed else (w["path"], w["lanes_on"])))
    amd_say_same(said)
    print("  letters: " + ", ".join(f"{v} {amdcore.KINDS[k].lower()}" for k, v in AMD_LETTER.items()))


def amd_say_same(said, most=40):
    """Print numbered lines, with a run that says the same as the one before it folded into one. `said` is [(number, text, what makes it the same)]."""
    shown, n = 0, 0
    while n < len(said) and shown < most:
        end = n + 1
        while end < len(said) and said[end][2] is not None and said[end][2] == said[n][2]:
            end += 1
        print(f"  {said[n][0]:>5}{said[n][1]}")
        if end - n > 1:
            print(f"  {'':>5} waves {said[n + 1][0]} to {said[end - 1][0]} are the same")
        n, shown = end, shown + 1
    if n < len(said):
        print(f"  and {len(said) - n:,} more waves; --json has them all")


def amd_say_access(a, amdtrace):
    said = f"{amdtrace.HOW[a['how']]}s {a['lanes']} x {a['bytes']} bytes at {a['place']}+{a['first']:,}"
    if a["lanes"] > 1:
        said += f", {a['pattern']}"
    return said + (f", {a['lines']} line{'s' * (a['lines'] != 1)}" if "lines" in a else "")


def amd_say_wave(got, amdtrace):
    w, timed = got["wave"], got["order"] == "cycles"
    print(f"  wave {w['id']}" + (f", group {w['group']}" if "group" in w else f", {w['place']}") + f": steps {got['from']:,} to {got['from'] + len(got['steps']) - 1:,} of {w['steps']:,}")
    for s in got["steps"]:
        print(f"  {s['step']:>6} " + (f"{s['start']:>8,} {s['cycles']:>6,} " if timed and "cycles" in s else f"{s.get('lanes', ''):>3} on " if not timed else "") + f"{'line ' + str(s['line']) if s.get('line') else '':<10}{s['text'].replace(chr(9), ' ')}")
        for a in s.get("access", []):
            print(f"{'':>18}{amd_say_access(a, amdtrace)}")
        if s.get("waits"):
            for x in s["waits"][:8]:
                print(f"{'':>18}waits for step {x['step']} ({x['ago']} before), {x['text'].replace(chr(9), ' ')}")
            if len(s["waits"]) > 8:
                print(f"{'':>18}and {len(s['waits']) - 8} more")
            if not s["sure"]:
                print(f"{'':>18}Scalar loads and local memory share this counter and can finish in either order, so it may be others of them.")
            if s["first_use"]:
                print(f"{'':>18}first used at step {s['first_use']['step']}, {s['first_use']['text'].replace(chr(9), ' ')}")
        elif "waits" in s:
            print(f"{'':>18}nothing was outstanding")
        if s.get("why"):
            print(f"{'':>18}{s['why']}")
        if s.get("meets"):
            print(f"{'':>18}meets wave{'s' * (len(s['meets']) > 1)} {', '.join(map(str, s['meets'][:16]))}")


def amd_say_memory(got, amdtrace):
    print(f"  lines are {got['line_bytes']} bytes, as in the level-2 cache. {got['shared']['lines']:,} of the {got['shared']['of']:,} touched were touched by more than one wave")
    for b in got["buffers"]:
        print(f"  {b['name']}: {b['bytes']:,} bytes, {b['touched']:,} of its {b['lines']:,} lines touched" + (f", {b['shared']:,} by more than one wave" if b["shared"] else "")
              + (f"; {b['fought']:,} are written by one and used by another, " + ("at the same bytes" if b["same_bytes"] == b["fought"] else "at different bytes" if not b["same_bytes"] else f"{b['same_bytes']:,} at the same bytes") if b["fought"] else ""))
    same = {}
    for x in got["instructions"]:
        said = (f"  {'line ' + str(x['line']) if x['line'] else 'no line':<9}{x['op']:<24}{x['place'][:20]:<21}{x['runs']:>7,} times, {x['pattern']}"
                + (f"; {x['lines']:.3g} line{'s' * (x['lines'] != 1)} each time" + (f" where {x['lines_needed']:.3g} would hold it" if x["lines"] > x["lines_needed"] else "") if "lines" in x else "")
                + (f"; next time {x['again'][0][0]:+,} bytes" if x["again"] and x["again"][0][1] * 2 > x["runs"] * 0.8 else ""))
        same[said] = same.get(said, 0) + 1
    for said, n in same.items():
        print(said + (f"  ({n} instructions like this)" if n > 1 else ""))
    if got.get("picture"):
        p = got["picture"]
        print(f"  {p['buffer']} from byte {p['from']:,} to {p['to']:,}, {p['each'] * max(1, -(-p['bins'] // 96)):,} bytes a letter (r read, w written, x both); the numbers are waves")
        fold = max(1, -(-p["bins"] // 96))
        lines = ["".join(" rwx"[functools.reduce(lambda a, b: a | b, row[n:n + fold])] for n in range(0, len(row), fold)) for row in p["waves"]]
        amd_say_same([(i, " " + line, line) for i, line in enumerate(lines)])


def amd_say_issue(got, rows):
    """How often each issue slot is needed, and which vector instructions could have been one."""
    print(f"  Issue slots, from chips/{got['chip']}.json. Instructions a wave on average over {got['waves']:,} waves; a slot takes one a turn, and a SIMD has a turn every {got['turn'].replace('1 cycle', 'cycle')}")
    for s in got["slots"]:
        kinds = ", ".join(f"{got['names'].get(c, c).lower()} {n / got['waves']:,.1f}" for c, n in sorted(s["by"].items(), key=lambda x: -x[1]) if n)
        print(f"    {s['name']:<30}{s['a_wave']:>10,.1f}{'  needed most' if s['id'] == got['busiest'] else '':<13}  {kinds}")
    if got["together"]:
        print(f"  One wave sends at most one instruction a turn, so alone it needs at least {got['alone']:,.0f} turns. Many waves together can reach {got['together']:.2f} instructions a turn, and {got['bound'] or 'no more'}.")
    dual = got["dual"]
    if dual["why_not"]:
        print(f"  Two vector instructions at once: {dual['why_not']}")
    else:
        print(f"  Dual instructions: {len(dual['made'])} made by Clang. Of the other vector instructions in a row, {len(dual['could'])} pairs could be made too.")
        for p in dual["tried"]:
            a, b = (rows[i] for i in p["rows"])
            if p["kind"] in ("could", "banks", "literal", "scalar"):
                print(f"    line {a['line']}: {a['op']} and {b['op']}: {p['why']}")
        lost = {k: sum(p["kind"] == k for p in dual["tried"]) for k in ("needs", "kind")}
        print(f"    {lost['needs']} pairs need each other's result, and {lost['kind']} have an operation that can't be in a pair.")
    print("  Not in this:")
    for x in got["left_out"]:
        print(f"    {x}")


def amd_say_cache(got):
    """The caches: what each level was asked, what it had, and why it lacked the rest."""
    share = lambda x: "–" if x is None else f"{x:.1%}"  # noqa: E731
    why = lambda t: ", ".join(f"{n:,} {CACHE_WHY[r]}" for r, n in t["reasons"].items() if n)  # noqa: E731
    print(f"  The caches are modelled, from chips/{got['chip']}.json: {got['requests']:,} requests of up to {got['line']} bytes. Work-groups are dealt out over {got['units']} compute units" + (f" on {got['dies']} dies" if got["dies"] > 1 else ""))
    print(f"  {'':<36}{'asked':>10}{'had it':>8}   across the orders       why it missed")
    for x in got["levels"]:
        if not x["accesses"]:
            continue
        apart = "(one order only)" if x["least"] is None else f"{share(x['least'])} to {share(x['most'])}"
        print(f"  {x['name'][:35]:<36}{x['accesses']:>10,}{share(x['hit_rate']) if x['simulated'] and x['kind'] not in ('main', 'scratchpad') else '':>8}   {apart if x['simulated'] and x['kind'] != 'main' else '' if x['kind'] in ('main', 'scratchpad') else 'not known enough':<19}   {why(x)}" + (f"{', ' if x['misses'] else ''}{x['passed']:,} writes passed on" if x["passed"] else ""))
    for x in got["levels"]:
        if x["misses"] and x["kind"] != "main":
            print(f"  {x['name']}, where it missed:")
            for r in x["lines"][:6]:
                if r["misses"]:
                    print(f"    {'line ' + str(r['line']) if r['line'] else 'no line':<9}{r['misses']:>9,} of {r['accesses']:,}: {why(r)}")
            print("    by buffer: " + ", ".join(f"{b['name']} {b['misses']:,} of {b['accesses']:,}" for b in x["buffers"]))
    print("  Orders compared:")
    for o in got["orders"]:
        print(f"    {o['name']}{' (used above)' if o['shown'] else ''}: {o['about']}")
    print("  Not in the model:")
    for x in got["left_out"]:
        print(f"    {x}")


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
    if args.waves or args.memory or args.cache or args.issue or args.wave is not None:
        return amd_views(args)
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
    import anyfn
    import deep
    args.file, function = deep.parts(args.file)
    source = Path(args.file).read_text()
    if args.file.endswith(".py"):
        return bench_python(args, source)
    lang = deep.language(args.file)
    out = {}
    for target in args.target or ["arm-native", "x86-v3"]:
        built = core.compile_kernel(source, args.compiler, target, args.flags, lang, function=function)
        if not built["ok"]:
            raise SystemExit("\n".join(f"{args.file}:{x['line']}:{x['col']}: {x['text']}" for x in built["problems"]))
        got = out[target] = {"command": built["command"]}
        if anyfn.own_loops(built):
            loop = anyfn.own_loops(built)[0]
            try:
                m = core.model(built["rows"], loop["start"], loop["end"], built["arch"], core.TARGETS[target].get("cpu") or core.MODELS[built["arch"]][0]["id"])
                got["model"] = {k: m[k] for k in ("kind", "cycles", "ipc", "limit", "cpu")}
            except core.Refused as err:
                got["model_error"] = str(err)
        if core.TARGETS[target]["runs"]:
            got["run"] = core.run(source, target, args.compiler, args.flags, lang, args.n, function=function)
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
                if r.get("says"):
                    print(f"  {r['says']}")
                if r["kind"] == "simulated":
                    print(f"  {r['kind']:<11}by {r['label']}: {r['instructions']:,} instructions, n = {r['n']}. No time: an emulator has none to give.\n  {'check':<11}{across.answer({**r, 'ok': r['native']['ok']})}, against this Mac's own run")
                else:
                    each = f"{r['per_element']:.3f} an element, " if r.get("scaled", True) else ""
                    print(f"  {r['kind']:<11}{r['cycles']:,.0f} cycles a call, {each}{r['ipc']:.2f} instructions a cycle, n = {r['n']}")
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


def amd_place(args):
    """The same for the AMD page, where the target is the chip."""
    return {"chip": args.target or "gfx942", "flags": args.flags, "lower": 1, "form": args.form, **({"pass": args.step} if args.step else {})}


def main(argv=None):
    parser = argparse.ArgumentParser(prog="explorer.py", description="Kernel explorers for CPU, NVIDIA and AMD GPUs, and Tenstorrent, on this computer.",
                                     epilog="Also: lower FILE, every form it takes on the way to the hardware (lower FILE --help); why FILE[:FUNCTION], history, compare and hardware, which say what limits a function. See docs/PERF.md; rtl, which follows one through a hardware design. See docs/PERF_RTL.md. "
                                            "And isa, which looks up any instruction. See isa/FORMAT.md.")
    control.options(parser)
    sub = parser.add_subparsers(dest="verb")
    control.add(sub)
    g = sub.add_parser("amd", help="read a kernel for AMD GPUs: registers, waves and assembly, as text")
    g.add_argument("file", help="OpenCL C, HIP, C, C++, Rust, MLIR or LLVM IR, or a built code object from any language (.hsaco, .o, or a program with one inside)")
    g.add_argument("--chip", action="append", choices=["gfx90a", "gfx942", "gfx950", "gfx1100", "gfx1201"])
    g.add_argument("--flags", default="-O3")
    g.add_argument("--asm", action="store_true", help="the listing too")
    g.add_argument("--run", action="store_true", help="run it in AMD's emulator: results and counts, no times (needs amd-setup)")
    g.add_argument("--waves", action="store_true", help="every wave of an emulator run and the path it took; or, for a ui_output_ folder that rocprofv3 recorded, with real cycles")
    g.add_argument("--wave", type=int, metavar="N", help="one wave's instructions in order: lanes on, addresses, and what each wait waits for")
    g.add_argument("--from", dest="start", type=int, default=0, metavar="STEP", help="with --wave: the first step to show")
    g.add_argument("--count", type=int, default=100, metavar="N", help="with --wave: how many steps")
    g.add_argument("--memory", action="store_true", help="the memory map: strides, cache lines an instruction touches, and lines that waves share")
    g.add_argument("--cache", action="store_true", help="the caches, modelled: hits and misses by level, line and buffer, why each missed, and how much the order of the waves changes")
    g.add_argument("--issue", action="store_true", help="which issue slot and unit each instruction takes, how often each slot is needed, and which vector instructions could have been one")
    g.add_argument("--order", default="turns", choices=["turns", "through", "mixed", "packed"], help="with --cache: the order of the waves whose details to show")
    g.add_argument("--buffer", metavar="NAME", help="with --memory: draw this buffer against the waves")
    g.add_argument("--kernel", help="which kernel, when there are several")
    g.add_argument("--input", action="append", metavar="NAME=N", help="with --run, --waves, --wave, --memory, --cache or --issue: an argument's value or a buffer's length (f32:1024 where the file has no types), or grid=1024, group=64")
    g.add_argument("--json", action="store_true")
    sub.add_parser("amd-setup", help="fetch AMD's emulator, rocjitsu, from GitHub and build it here (20 minutes or more, half a GB)")
    sub.add_parser("tt-setup", help="fetch ttsim's source from GitHub and build it here")
    t = sub.add_parser("tt", help="build, check and simulate a Tenstorrent kernel, as text")
    t.add_argument("file", nargs="?")
    t.add_argument("--chip", action="append", choices=["wh", "bh"])
    t.add_argument("--flags", default="-O2")
    t.add_argument("--json", action="store_true")
    t.add_argument("--units", action="store_true", help="which unit takes each instruction, what it waits for and what may work beside it, without simulating")
    t.add_argument("--audit", action="store_true", help="compare ttsim with the docs again and rewrite tt/audit/audit.json")
    b = sub.add_parser("bench", help="compile, model and run a file, as text")
    b.add_argument("file", metavar="FILE[:FUNCTION]", help="any C or C++ function: kernel or the only one, unless you name another")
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
    deepcli.add(sub)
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
        if args.verb in deepcli.VERBS:
            return deepcli.do(args)
        if args.verb in ("tt", "tt-setup"):
            sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tt"))
            return tenstorrent(args)
        if args.verb in ("amd", "amd-setup"):
            sys.path.append(str(Path(__file__).resolve().parents[1] / "amd"))
            return amd(args)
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
