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
import urllib.request
import webbrowser
from pathlib import Path

import core

PORT = 8770


def ask(name, body=None, timeout=5):
    """One call to the running explorer, or None when there is none."""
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
    print(f"CPU explorer: {url}/cpu/\nGPU explorer, recorded example: {url}/ide/#p=scratch&t=guest_kernel", flush=True)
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
    got = ask("state")
    if got:
        return got[0]
    server.STATE.parent.mkdir(parents=True, exist_ok=True)
    with open(server.STATE.with_name("server.log"), "ab") as log:
        subprocess.Popen([sys.executable, str(Path(__file__).resolve().parents[1] / "explorer.py"), "--no-browser", "--port", str(port)],
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    for _ in range(100):
        time.sleep(0.1)
        got = ask("state")
        if got:
            return got[0]
    raise SystemExit(f"The explorer didn't start. See {server.STATE.with_name('server.log')}.")


def bench(args):
    source = Path(args.file).read_text()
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
            print(f"{core.TARGETS[target]['label']}  ({got['command']})")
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


def main(argv=None):
    parser = argparse.ArgumentParser(prog="explorer.py", description="Kernel explorers for CPU and GPU, on this computer.")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--no-browser", action="store_true")
    sub = parser.add_subparsers(dest="verb")
    o = sub.add_parser("open", help="open a file in the CPU explorer")
    o.add_argument("file")
    b = sub.add_parser("bench", help="compile, model and run a file, as text")
    b.add_argument("file")
    b.add_argument("--target", action="append", choices=list(core.TARGETS))
    b.add_argument("--compiler", default="clang" if (core.LLVM / "clang").exists() else "apple-clang")
    b.add_argument("--flags", default="-O3")
    b.add_argument("-n", type=int)
    b.add_argument("--json", action="store_true")
    b.add_argument("--metric", action="store_true", help="METRIC lines, for a Lab run")
    sub.add_parser("status")
    sub.add_parser("stop")
    args = parser.parse_args(argv)
    try:
        if args.verb == "bench":
            return bench(args)
        if args.verb == "open":
            state = ensure(args.port)
            got = ask("draft", {"name": Path(args.file).name, "source": Path(args.file).read_text()})
            if not got:
                raise SystemExit("The explorer stopped answering.")
            url = f"http://127.0.0.1:{state['port']}/cpu/#d={got[1]['id']}"
            print(url)
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        if args.verb in ("status", "stop"):
            got = ask("state")
            if not got:
                print("Not running.")
                return 1 if args.verb == "status" else 0
            if args.verb == "stop":
                os.kill(got[0]["pid"], signal.SIGTERM)
                print("Stopped.")
            else:
                print(f"Running: http://127.0.0.1:{got[0]['port']}/cpu/")
            return 0
        running = ask("state")
        if running:
            url = f"http://127.0.0.1:{running[0]['port']}/cpu/"
            print(f"Already running: {url}")
            if not args.no_browser:
                webbrowser.open(url)
            return 0
        return serve(args.port, not args.no_browser)
    except (core.Refused, FileNotFoundError, UnicodeDecodeError) as err:
        raise SystemExit(str(err)) from err
