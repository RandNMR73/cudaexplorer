"""The explorers' local server: the CPU explorer at /cpu/, AMD's at /amd/, Tenstorrent's at /tt/, hardware designs at /rtl/, the chip designer at /chip/, Raspberry Pi and microcontrollers at /embedded/, the instruction atlas at /atlas/, what each chip is made of at /chips/, chip forensics at /forensics/, the recorded GPU one at /ide/ and /isa/.

It compiles and runs code, so it only listens on 127.0.0.1, answers only to that name (no DNS rebinding) and takes an
API call only with the key in its own page, which another site can't read. The key is also in state.json (mode 0600)
for the command line.
"""
from __future__ import annotations

import collections
import contextlib
import hashlib
import hmac
import html
import http.server
import importlib
import importlib.util
import json
import mimetypes
import os
import re
import secrets
import shlex
import sys
import threading
import urllib.parse
from pathlib import Path

import across
import anyfn
import callers
import control
import core
import pycore

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "cpu/web"
ME = "python3 " + shlex.quote(str(ROOT / "explorer.py"))          # commands on a page start with this, so they work from any folder
WEBUI = ROOT / "studio/kernelscope/webui"
STATE = control.STATE
SHARED = {"studio_tokens.css": WEBUI, "shell.css": WEB, "shell.js": WEB, "lower.css": ROOT / "lower/web", "lower.js": ROOT / "lower/web"}     # files every page loads, and where each is kept
MAX_BODY = 1_000_000
BIG = {"timeline": 300_000_000, "launch": 100_000_000, "roofline": 100_000_000}          # a page that takes files of measurements, not source
DRAFTS: collections.OrderedDict = collections.OrderedDict()
OUTPUTS: collections.OrderedDict = collections.OrderedDict()   # the last runs' results, to compare ARM with x86
LOWERED: collections.OrderedDict = collections.OrderedDict()   # the last documents of forms
LOCK = threading.Lock()

sys.path.insert(0, str(ROOT / "studio/recorded"))
import serve as recorded  # noqa: E402

sys.path.insert(0, str(ROOT / "tt"))
BROKEN = {}                 # page: why it couldn't be loaded


def part(page, load):
    """What a page needs, or None with the reason kept: a fault in one page's code must not take the others down."""
    try:
        return load()
    except Exception as err:            # noqa: BLE001  whatever it is, the other pages go on
        BROKEN[page] = f"This page couldn't be loaded on Python {sys.version.split()[0]}: {type(err).__name__}: {err}"
        print(f"/{page}/: {BROKEN[page]}", file=sys.stderr, flush=True)
        return None


def load_cli(folder):
    spec = importlib.util.spec_from_file_location(folder + "_cli", ROOT / folder / "cli.py")          # by its file: this folder has a cli.py too
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


ttapi = part("tt", lambda: importlib.import_module("ttapi"))
sys.path.append(str(ROOT / "amd"))
amdapi = part("amd", lambda: importlib.import_module("amdapi"))
isa = part("atlas", lambda: load_cli("isa"))
chips = part("chips", lambda: load_cli("chips"))
sys.path.append(str(ROOT / "embedded"))
emapi = part("embedded", lambda: importlib.import_module("emapi"))
sys.path.append(str(ROOT / "forensics"))
sys.path.append(str(ROOT / "timeline"))
timeline = part("timeline", lambda: importlib.import_module("timeline_api"))
sys.path.append(str(ROOT / "job"))
job = part("job", lambda: importlib.import_module("job_api"))
sys.path.append(str(ROOT / "launch"))
launch = part("launch", lambda: importlib.import_module("launch_api"))
sys.path.append(str(ROOT / "roofline"))
roofline = part("roofline", lambda: importlib.import_module("roofline_api"))
sys.path.append(str(ROOT / "layout"))
data = part("data", lambda: importlib.import_module("layout_api"))
sys.path.append(str(ROOT / "profiler"))
profile = part("profile", lambda: importlib.import_module("profile_api"))
sys.path.append(str(ROOT / "gpu"))
studio_here = part("gpu", lambda: importlib.import_module("studio_here"))
forensics = part("forensics", lambda: importlib.import_module("forensic_api"))
sys.path.append(str(ROOT / "lower"))
import providers  # noqa: E402


def text(body, name, default=""):
    value = body.get(name, default)
    if not isinstance(value, str):
        raise core.Refused(f"{name} must be text.")
    return value


def language(name):
    if name.endswith((".cl", ".hip")):
        return name.rpartition(".")[2]
    return "python" if name.endswith(".py") else "c++" if name.endswith((".cc", ".cpp", ".cxx")) else "c"


def build_args(body):
    lang = text(body, "lang", "c")
    if lang == "python":
        return {"source": text(body, "source"), "compiler": text(body, "compiler"), "target": text(body, "target"), "lang": lang}
    if lang not in ("c", "c++"):
        raise core.Refused("The language must be c, c++ or python.")
    return {"source": text(body, "source"), "compiler": text(body, "compiler", "clang"),
            "target": text(body, "target", "arm-native"), "flags": text(body, "flags", "-O3"), "lang": lang, "function": text(body, "function", "") or None}


def api_state(_):
    t, steps = core.tools(), providers.load("cpu")
    return {"compilers": {k: {x: v[x] for x in ("label", "version", "archs", "kind")} for k, v in t["compilers"].items()},
            "mca": bool(t["mca"]), "rosetta": t["rosetta"], "targets": core.TARGETS, "models": core.MODELS,
            "machine": core.machine(), "forms": {k: [[i, steps.TITLES[i]] for i in v] for k, v in steps.FORMS.items()},
            "python": {"compilers": {k: {x: v[x] for x in ("label", "version", "archs", "numpy")} for k, v in pycore.interpreters().items()},
                       "targets": pycore.TARGETS},
            "examples": [{"id": f.stem, "name": f.name, "lang": "python" if f.suffix == ".py" else "c", "source": f.read_text()}
                         for f in sorted((ROOT / "cpu/examples").glob("*.*"), key=lambda f: (f.suffix, f.stem)) if f.suffix in (".c", ".py")]}


def api_compile(body):
    args = build_args(body)
    if args.pop("lang") == "python":
        return pycore.compile_kernel(**args)
    names = anyfn.names(text(body, "source"))
    try:
        return {**core.compile_kernel(**build_args(body), syntax="att" if body.get("syntax") == "att" else "intel"), "functions_here": names}
    except core.Refused as err:
        if not getattr(err, "names", None):             # it can mean several functions: the page offers them
            raise
        return {"ok": False, "choose": str(err), "problems": [], "remarks": [], "plan": None, "functions_here": names}


def api_model(body):
    if body.get("lang") == "python":
        raise core.Refused("Python has no loop of machine code to model.")
    built = api_compile(body)
    if not built["ok"]:
        raise core.Refused("Fix the build first.")
    start, end = body.get("start"), body.get("end")
    if not isinstance(start, int) or not isinstance(end, int):
        raise core.Refused("Choose a loop in the listing.")
    return core.model(built["rows"], start, end, built["arch"], text(body, "cpu"),
                      "att" if body.get("syntax") == "att" else "intel")


def api_run(body):
    args = build_args(body)
    n = body.get("n")
    if n is not None and not isinstance(n, int):
        raise core.Refused("n must be a whole number.")
    python = args["lang"] == "python"
    got = pycore.run(args["source"], args["compiler"], args["target"], n) if python else core.run(**args, n=n)
    made = got.pop("output")
    name = hashlib.sha256(f"{args['lang']}\0{args['source']}\0{args.get('function') or ''}\0{got['n']}".encode()).hexdigest()
    with LOCK:
        others = OUTPUTS.setdefault(name, {})
        others[args["target"]] = made
        OUTPUTS.move_to_end(name)
        while len(OUTPUTS) > 4:
            OUTPUTS.popitem(last=False)
        p = pycore.plan(args["source"]) if python else core.plan(args["source"], args["lang"], args["function"], args["target"])
        got["agrees"] = {t: core.agree(p, made, o) for t, o in others.items() if t != args["target"]}
    return got


def api_steps(body):
    args = build_args(body)
    if args.pop("lang") != "python":
        raise core.Refused("Only Python needs this: the listing of a compiled kernel is already what the processor runs.")
    return pycore.steps(**args)


def api_sweep(body):
    args = build_args(body)
    if args["lang"] == "python":
        return pycore.run(args["source"], args["compiler"], args["target"], sweep=True)
    return core.run(**args, sweep=True)


def api_lower(body):
    """Every form the kernel takes (lower/FORMAT.md). The last few are kept, so going back to one is quick."""
    args, style = build_args(body), "att" if body.get("syntax") == "att" else "intel"
    name = text(body, "name", "") or {"python": "kernel.py", "c++": "kernel.cpp"}.get(args["lang"], "kernel.c")
    key = json.dumps([args, style, name], sort_keys=True)
    with LOCK:
        if key in LOWERED:
            LOWERED.move_to_end(key)
            return LOWERED[key]
    mod = providers.load("cpu")
    if args.pop("lang") == "python":
        got = mod.python(**args, name=name)
    else:
        got = mod.compiled(**build_args(body), syntax=style, name=name)
    with LOCK:
        LOWERED[key] = got
        while len(LOWERED) > 4:
            LOWERED.popitem(last=False)
    return got


def api_draft(body):
    """A file opened from the command line or an editor: kept in memory, under a name the page asks for."""
    source, name = text(body, "source"), text(body, "name", "kernel.c")[:120]
    if len(source) > core.MAX_SOURCE:
        raise core.Refused("The source is over 200 KB.")
    ident = secrets.token_urlsafe(6)
    with LOCK:
        DRAFTS[ident] = {"name": name, "source": source, "lang": language(name)}
        while len(DRAFTS) > 50:
            DRAFTS.popitem(last=False)
    return {"id": ident}


def api_drafted(body):
    got = DRAFTS.get(text(body, "id"))
    if not got:
        raise core.Refused("That draft is gone. Open the file again.")
    return got


def api_of(mod):
    return {name: own_refusal(mod, call) for name, call in (mod.API if mod else {}).items()}


def own_refusal(mod, call):
    def go(body):
        try:
            return call(body)
        except mod.Refused as err:
            raise core.Refused(str(err)) from None
    go.guarded = getattr(call, "guarded", False)
    return go


def stoppable(name, call):
    def go(body):
        with core.stoppable(f"cpu {name} {text(body, 'token', '')}"):
            return call(body)
    return go


def api_stop(body):
    """Ends what this page has running: the process, not only the waiting for it."""
    return {"stopped": [x for x in ("run", "steps", "sweep") if core.stop(f"cpu {x} {text(body, 'token', '')}")]}


API = {"stop": api_stop, "state": api_state, "compile": api_compile, "model": api_model, "run": stoppable("run", api_run), "steps": stoppable("steps", api_steps), "sweep": stoppable("sweep", api_sweep), "lower": api_lower,
       "draft": api_draft, "drafted": api_drafted, **across.API}
API.update(part("cycles and memory", lambda: importlib.import_module("deep").api(build_args)) or {})      # the two close-up views
def rtl(name):
    """A call of the RTL page. Its backend is loaded on the first one, so that a fault in it can't stop the other pages."""
    def call(body):
        if str(ROOT / "perf") not in sys.path:
            sys.path.append(str(ROOT / "perf"))
        import backends
        backends.load("rtl")
        api = importlib.import_module("perf_backend_rtl.api")
        try:
            return api.API[name](body)
        except api.Refused as err:
            raise core.Refused(str(err)) from err
    return call


def suite(name):
    """A call of the chip design suite, loaded on the first one, for the same reason."""
    def call(body):
        if str(ROOT / "chip") not in sys.path:
            sys.path.append(str(ROOT / "chip"))
        api = importlib.import_module("chipsuite.api")
        try:
            return api.API[name](body)
        except api.Refused as err:
            raise core.Refused(str(err)) from err
    call.guarded = name in ("add", "create", "forget", "save", "start", "stop")      # it writes files, or starts and stops the person's own program
    return call


PAGES = {"cpu": (WEB, API), "tt": (ROOT / "tt/web", {**(ttapi.API if ttapi else {}), "draft": api_draft, "drafted": api_drafted}),
         "amd": (ROOT / "amd/web", {**(amdapi.API if amdapi else {}), "draft": api_draft, "drafted": api_drafted}),
         "embedded": (ROOT / "embedded/web", {**(emapi.API if emapi else {}), "draft": api_draft, "drafted": api_drafted}),
         "rtl": (ROOT / "rtl/web", {n: rtl(n) for n in ("state", "run", "open", "rows", "signals", "longest")}),
         "chip": (ROOT / "chip/web", {**{n: rtl("chip_" + n) for n in ("state", "run", "stops")},
                  **{n: suite(n) for n in ("designs", "open", "read", "save", "add", "create", "forget", "start", "job", "stop", "output")}}),
         "forensics": (ROOT / "forensics/web", {name: own_refusal(forensics.forensic, call) for name, call in (forensics.API if forensics else {}).items()}),
         "profile": (ROOT / "profiler/web", {**api_of(profile), "draft": api_draft}),
         "timeline": (ROOT / "timeline/web", api_of(timeline)), "launch": (ROOT / "launch/web", api_of(launch)), "job": (ROOT / "job/web", api_of(job)), "data": (ROOT / "layout/web", api_of(data)),
         "roofline": (ROOT / "roofline/web", api_of(roofline)),
         "atlas": (ROOT / "isa/web", api_of(isa)), "chips": (ROOT / "chips/web", api_of(chips))}


ME = "python3 " + shlex.quote(str(ROOT / "explorer.py"))          # commands on a page start with this, so they work from any folder
BAR = re.compile(r'<nav class="kinds"[^>]*>.*?</nav>', re.S)


def with_bar(data: bytes, here: str, first=True) -> bytes:
    """A page with the links to all of them, made here from control.CALLED so that no page can miss one or name it otherwise. `here` is its folder in the address."""
    name = next((p["name"] for p in control.pages() if first and p["path"].split("/")[1] == here), None)
    links = "".join(f'<a href="{html.escape(p["path"])}" title="{html.escape(p["about"])}"' + (' aria-current="page"' if p["path"].split("/")[1] == here else "") + f'>{html.escape(p["name"])}</a>' for p in control.pages())
    page = BAR.sub(lambda _: f'<nav class="kinds" aria-label="Pages">{links}</nav>', data.decode(), count=1)
    if name:                                            # a page's own first screen is headed as the bar calls it
        page = re.sub(r"<(title|h1)>[^<]*</\1>", lambda m: f"<{m[1]}>{html.escape(name)}</{m[1]}>", page)
    return page.encode()


class Handler(recorded.Handler):
    """/cpu/ here; everything else is the recorded GPU explorer's handler."""
    key = ""

    @property
    def more(self):
        """For studio.js on the GPU page: that the other pages are here, and the key to ask about the person's own studio, for this user alone."""
        return b' data-explorers="1"' + (b"" if callers.refusal(self.client_address[1], self.server.server_port) else b' data-explorer-key="%s"' % self.key.encode())

    def send_page(self, data, kind):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "img-src 'self' data:; font-src 'self' data:; worker-src 'self' blob:; connect-src 'self'; "
                         "frame-ancestors 'self'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def answer(self):
        host = self.headers.get("Host") or ""
        if host not in (f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"):
            return self.reply(403, b'{"error":"Open the explorer at 127.0.0.1."}')
        path = urllib.parse.urlsplit(self.path).path
        if path == "/":
            self.send_response(302)
            self.send_header("Location", "/cpu/")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return None
        if path == "/pages.json" and self.command in ("GET", "HEAD"):            # the GPU page is upstream's, and draws its own bar from this
            return self.reply(200, json.dumps(control.pages()).encode())
        page, _, rel = urllib.parse.unquote(path).lstrip("/").partition("/")
        if page == "gpu" and rel.startswith("api/"):                  # the GPU page itself is at /ide/
            return self.api(api_of(studio_here).get(rel.removeprefix("api/")), rel)
        if page in PAGES and path == "/" + page:
            self.send_response(302)                     # relative links need the slash
            self.send_header("Location", path + "/")
            self.send_header("Content-Length", "0")
            return self.end_headers()
        if page in BROKEN:
            return self.reply(500, json.dumps({"error": BROKEN[page]}).encode())
        if page in PAGES and rel.startswith("api/"):
            return self.api(PAGES[page][1].get(rel.removeprefix("api/")), rel, BIG.get(page, MAX_BODY))
        if page in PAGES and self.command in ("GET", "HEAD"):
            rel = "index.html" if not rel or page == "atlas" and "/" in rel or page == "chips" and "." not in rel else rel        # /atlas/SET/ID and /chips/ID are places on the page
            base = SHARED.get(rel, PAGES[page][0])
            if page == "chip" and re.fullmatch(r"stages/[a-z0-9_]+/view\.(js|css)", rel):
                base = ROOT / "chip"                    # a stage's own drawing is kept with the stage
            file = (base / rel).resolve()
            if not file.is_relative_to(base) or not file.is_file():
                return self.reply(404, b'{"error":"No such file."}')
            data = file.read_bytes()
            if file.suffix == ".html":
                # Any user of this computer can reach the port, and with the key read what is saved here. So the key goes only to the one who started the explorer
                if b"%KEY%" in data and (why := callers.refusal(self.client_address[1], self.server.server_port)):
                    self.send_response(503 if "Reload" in why else 403)
                    self.send_header("Content-Type", "text/plain; charset=utf-8")
                    self.send_header("Content-Length", str(len(why.encode())))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    return self.wfile.write(why.encode()) if self.command != "HEAD" else None
                data = with_bar(data.replace(b'data-key="%KEY%"', b'data-me="%s" data-key="%%KEY%%"' % html.escape(ME).encode()).replace(b"%KEY%", self.key.encode()), page, file.name == "index.html")
            return self.send_page(data, mimetypes.guess_type(file.name)[0] or "application/octet-stream")
        return super().answer()

    def refuse(self, body, code=403):
        """Refuse a call. What it sent is read first, up to a size: a connection closed on unread bytes is reset, and the page would then say
        that the server stopped instead of why."""
        size = self.headers.get("Content-Length") or "0"
        if size.isdigit() and int(size) <= 1 << 20:
            self.connection.settimeout(2)
            with contextlib.suppress(OSError):
                self.rfile.read(int(size))
        return self.reply(code, body)

    def api(self, call, name, most=MAX_BODY):
        origin = self.headers.get("Origin")
        same = origin in (None, f"http://{self.headers.get('Host')}")
        self.close_connection = True                    # until the body is read: what is left of it would be taken for the next request
        if not same or not hmac.compare_digest((self.headers.get("X-Explorer-Key") or "").encode(), self.key.encode()):
            return self.refuse(b'{"error":"This page lost its key. Reload it."}')
        # A call that starts or stops a program of the person's: from a page of ours, never without an Origin, and by this user, not another one of this computer
        if getattr(call, "guarded", False) and (origin is None or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"):
            return self.refuse(b'{"error":"Only this page, opened by you on this computer, can start or stop a program."}')
        if getattr(call, "guarded", False) and (why := callers.refusal(self.client_address[1], self.server.server_port)):
            return self.refuse(json.dumps({"error": why}).encode())
        if self.command != "POST" or not call:
            return self.refuse(b'{"error":"Unknown call."}', 404)
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 <= size <= most:
                raise core.Refused("The request is too large.")
            raw = self.rfile.read(size)
            self.close_connection = False
            body = json.loads(raw or b"{}")
            if not isinstance(body, dict):
                raise core.Refused("The request must be an object.")
            code, got = 200, call(body)
        except core.Refused as err:
            code, got = 422, {"error": str(err)}
        except ValueError:
            code, got = 400, {"error": "The request isn't valid JSON."}
        except Exception as err:                       # one bad request never ends the server; the log has the rest
            print(f"{name}: {type(err).__name__}: {err}", file=sys.stderr, flush=True)
            code, got = 500, {"error": "The explorer hit a bug on this request. Its log has the details."}
        return self.reply(code, json.dumps(got).encode())

    do_GET = do_POST = do_HEAD = answer


class Server(http.server.ThreadingHTTPServer):
    request_queue_size = 64

    def handle_error(self, request, client_address):
        if not isinstance(sys.exc_info()[1], ConnectionError):     # a closed tab is not news
            super().handle_error(request, client_address)


def make(port):
    threading.Thread(target=lambda: (core.tools(), pycore.interpreters(), isa and isa.warm()), daemon=True).start()     # ready before the first page asks
    class Bound(Handler):
        key = secrets.token_urlsafe(24)
        store = recorded.load()
    return Server(("127.0.0.1", port), Bound), Bound.key


def write_state(port, key):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(f".{os.getpid()}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"port": port, "key": key, "pid": os.getpid()}, f)
    os.replace(tmp, STATE)
