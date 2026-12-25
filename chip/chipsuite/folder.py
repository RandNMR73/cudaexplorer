"""A design: a folder of Verilog, with an optional chip.json that says what can't be guessed. Opening one reads its text and runs nothing. docs/CHIP_SUITE.md has
the format."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path

from . import Refused, verilog

ROOT = Path(__file__).resolve().parents[2]
SHIPPED = [ROOT / "chip/designs/fifo", ROOT / "perf/backends/rtl/designs/abacus"]          # examples: to run and to copy, not to edit
SOURCE, HEADER = (".sv", ".v"), (".svh", ".vh")
SHOWN = (*SOURCE, *HEADER, ".vlt", ".json", ".sdc", ".mem", ".hex", ".md", ".txt", ".matmul")       # what the page shows and saves. No .py: a program is not edited from a page
COUNTS = (*SOURCE, *HEADER, ".vlt", ".json", ".sdc", ".mem", ".hex", ".matmul", ".py")              # what makes a result out of date
MOST_FILES, MOST_BYTES = 400, 900_000
FIELDS = {"title": str, "about": str, "top": str, "files": list, "include": list, "defines": dict, "parameters": dict, "clock": str, "reset": str, "testbench": (str, dict),
          "program": str, "process": str, "period_ns": (int, float), "small": str, "stages": dict}
KINDS = {str: "text", list: "a list", dict: "an object", int: "a number", float: "a number"}
STARTER = {"counter.sv": """// Counts up while `on` is high, and starts again after LAST.
module counter #(parameter int LAST = 9) (
  input  logic       clk, rst, on,
  output logic [7:0] n);
  always_ff @(posedge clk)
    if (rst) n <= 0;
    else if (on) n <= n == 8'(LAST) ? 0 : n + 1;
endmodule
""", "counter_tb.sv": """`timescale 1ns/1ps
module counter_tb;
  logic clk = 0, rst = 1, on = 0;
  logic [7:0] n;
  counter dut (.*);
  always #5 clk = ~clk;

  initial begin
    repeat (2) @(posedge clk);
    @(negedge clk) rst = 0;
    on = 1;
    for (int i = 0; i < 25; i++) begin
      assert (n == 8'(i % 10)) else $error("n is %0d, not %0d", n, i % 10);
      @(negedge clk);
    end
    $finish;
  end
endmodule
""", "chip.json": """{
  "title": "Counter",
  "top": "counter",
  "clock": "clk",
  "reset": "rst",
  "testbench": "counter_tb.sv"
}
"""}


def home() -> Path:
    return Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer")) / "chip"


def hashed(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def key_of(path) -> str:
    """A design's short name in addresses and in the folder of its results. The path is in it, so two folders with one name stay apart."""
    return f"{re.sub(r'[^A-Za-z0-9_-]+', '-', path.name)[:40]}-{hashed(str(path).encode())[:10]}"


class Folder:
    """A design as it is on disk now. What is wrong with it is in `wrong`, as messages, so that a broken one can still be opened and put right; `check()` raises them."""

    def __init__(self, path):
        self.path = Path(path).expanduser().resolve()
        if not self.path.is_dir():
            raise Refused(f"There is no folder {self.path}.")
        self.key = key_of(self.path)
        self.shipped = self.path in SHIPPED
        self.wrong, self.guessed, self.settings, self.where = [], [], {}, lambda k: None
        self.names = self.walk()
        self.read_settings()
        self.settle()

    # --- what is in it

    def walk(self) -> list[str]:
        out = []
        for at, folders, files in os.walk(self.path):
            here = Path(at).relative_to(self.path)
            folders[:] = sorted(f for f in folders if f[0] not in "._" and f not in ("node_modules", "obj_dir")) if len(here.parts) < 5 else []
            for f in sorted(files):
                if f[0] != "." and Path(f).suffix in {*SHOWN, *COUNTS} and self.inside(here / f, True):
                    out.append(str(here / f))
                    if len(out) > MOST_FILES:
                        raise Refused(f"{self.path} has over {MOST_FILES} files of source. Open the design's own folder.")
        return sorted(out, key=lambda n: (n.count("/"), n))

    def inside(self, name, quiet=False) -> Path | None:
        """The file of that name, only if it really is in this folder: no way up, and no link out."""
        try:
            full = (self.path / str(name)).resolve()
            if str(name) and "\0" not in str(name) and full != self.path and full.is_relative_to(self.path):
                return full
        except (OSError, ValueError, RuntimeError):
            pass
        if quiet:
            return None
        raise Refused(f"{name} is not in the design's folder.")

    def text(self, name) -> str:
        file = self.inside(name)
        try:
            if file.stat().st_size > MOST_BYTES:
                raise Refused(f"{name} is over {MOST_BYTES // 1000} KB.")
            return file.read_bytes().decode()
        except UnicodeDecodeError:
            raise Refused(f"{name} isn't text in UTF-8.") from None
        except OSError as err:
            raise Refused(f"{name} can't be read: {err.strerror}.") from None

    def fault(self, text, file="chip.json", line=None):
        self.wrong.append({"level": "error", "file": file, "line": line, "column": None, "code": None, "text": text})

    # --- chip.json

    def read_settings(self):
        if "chip.json" not in self.names:
            return
        try:
            raw = self.text("chip.json")
            got = json.loads(raw)
        except Refused as err:
            return self.fault(str(err))
        except ValueError as err:
            return self.fault(f"chip.json isn't valid JSON: {getattr(err, 'msg', err)}.", line=getattr(err, "lineno", None))
        if not isinstance(got, dict):
            return self.fault("chip.json must hold an object.", line=1)
        where = lambda k: next((i for i, s in enumerate(raw.splitlines(), 1) if f'"{k}"' in s), None)              # noqa: E731
        for k, v in got.items():
            if k not in FIELDS:
                self.fault(f"chip.json has no field {k}. It can have: {', '.join(FIELDS)}.", line=where(k))
            elif not isinstance(v, FIELDS[k]) or isinstance(v, bool):
                kinds = FIELDS[k] if isinstance(FIELDS[k], tuple) else (FIELDS[k],)
                self.fault(f"{k} should be {' or '.join(dict.fromkeys(KINDS[t] for t in kinds))}.", line=where(k))
            else:
                self.settings[k] = v
        for k, v in self.settings.get("parameters", {}).items():
            if not re.fullmatch(r"[A-Za-z_]\w*", k) or isinstance(v, bool) or not isinstance(v, (int, str)) or isinstance(v, str) and not re.fullmatch(r"[\w .+-]*", v):
                self.fault(f"parameters: {k} should be a whole number, or plain text.", line=where(k))
        for k, v in self.settings.get("defines", {}).items():
            if not re.fullmatch(r"[A-Za-z_]\w*", k) or not re.fullmatch(r"[\w'.+-]*", str(v)):
                self.fault(f"defines: {k} should be a name and a plain value.", line=where(k))
        for k, v in self.settings.get("stages", {}).items():
            if not isinstance(v, dict):
                self.fault(f"stages: {k} should be an object of that stage's settings.", line=where(k))
        for k in ("files", "include"):
            for f in self.settings.get(k, []):
                there = self.inside(f, True) if isinstance(f, str) else None
                if not there or not (there.is_dir() if k == "include" else there.is_file()):
                    self.fault(f"{k}: there is no {'folder' if k == 'include' else 'file'} {f} in the design.", line=where(k))
        self.where = where

    # --- what follows from the files

    def settle(self):
        s, code, texts = self.settings, [n for n in self.names if n.endswith(SOURCE)], {}
        for n in code:
            try:
                texts[n] = self.text(n)
            except Refused as err:
                self.fault(str(err), n)
        self.modules = {n: verilog.modules(t) for n, t in texts.items()}
        bench = s.get("testbench", {})
        bench = {"files": [bench]} if isinstance(bench, str) else bench
        tb = bench.get("files", [])
        if not isinstance(tb, list) or not all(isinstance(f, str) for f in tb) or not isinstance(bench.get("top", ""), str):
            self.fault("testbench should be a file, or an object with files, a list, and top, a module.")
            tb, bench = [], {}
        for f in tb:
            if f not in texts:
                self.fault(f"testbench: there is no file {f} in the design.", line=self.where("testbench"))
        if "testbench" not in s and "program" not in s:
            tb = [n for n in code if re.search(r"(^|_)(tb|test|testbench)(_|$)", Path(n).stem, re.I)]
            if tb:
                self.guessed.append("testbench")
        self.bench_files = [f for f in tb if f in texts]
        if "files" in s:
            self.files = [f for f in s["files"] if isinstance(f, str) and f in texts]
        else:
            self.files = verilog.in_order({n: texts[n] for n in code if n in texts and n not in self.bench_files})
        own = [m for f in self.files for m in self.modules[f]]
        self.top = s.get("top") or self.only(own, "top")
        self.bench_top = bench.get("top") or self.only([m for f in self.bench_files for m in self.modules[f]], "testbench's top")
        for name, among, key in ((self.top, own, "top"), (self.bench_top, [m for f in self.bench_files for m in self.modules[f]], "testbench")):
            if name and among and name not in {m["name"] for m in among}:
                self.fault(f"{key}: no file has a module {name}. There are: {', '.join(m['name'] for m in among)}.", line=self.where(key) if key in s else None)
        self.ports = next((m["ports"] for m in own if m["name"] == self.top), [])
        inputs = [p["name"] for p in self.ports if p["way"] == "input"]

        def pin(key, pattern):
            if key in s:
                if inputs and s[key].lstrip("!") not in inputs:
                    self.fault(f"{key}: {self.top} has no input {s[key].lstrip('!')}. It has: {', '.join(inputs)}.", line=self.where(key))
                return s[key]
            got = next((n for n in inputs if re.fullmatch(pattern, n, re.I)), None)
            if got:
                self.guessed.append(key)
            return got
        self.clock = pin("clock", r"(i_)?(clk|clock)(_i)?")
        reset = pin("reset", r"(i_)?(a?rst|a?reset)(_?n)?(_i|_ni)?")
        if reset and "reset" in self.guessed and re.search(r"_?n(_i|i)?$", reset, re.I):
            reset = "!" + reset
        self.reset, self.reset_low = (reset or "").lstrip("!") or None, (reset or "").startswith("!")
        self.parameters, self.defines = dict(s.get("parameters", {})), dict(s.get("defines", {}))
        self.title, self.program = s.get("title") or self.path.name, s.get("program")
        self.process, self.period_ns = s.get("process"), s.get("period_ns")          # for the stages after Prove: which chip process, and the clock period aimed at
        self.small = s.get("small")                                       # a block that slow stages can be tried on first
        if self.small and not self.block(self.small)[0]:
            self.fault("small should be a block of the design, with parameters it has if it needs any: grid (GRID=2).", line=self.where("small"))
        if self.program and not self.inside(self.program, True):
            self.fault(f"program: {self.program} is not in the design.", line=self.where("program"))
        if not self.files:
            self.fault("There is no Verilog here yet: add a file that ends in .sv or .v.", None)

    def only(self, among, what):
        """The module that no other one uses, when there is just one."""
        free = [m["name"] for m in among if not any(m["name"] in o["uses"] for o in among if o is not m)]
        if len(free) == 1:
            self.guessed.append(what)
            return free[0]
        if free:
            self.fault(f"Which module is the {what}? It could be {', '.join(free[:8])}. Say so in chip.json.", None)
        return None

    # --- for the stages

    def check(self):
        if self.wrong:
            raise Refused(self.wrong[0]["text"])

    def sources(self) -> list[Path]:
        """The design's own files, in the order tools want them. The testbench isn't among them."""
        return [self.path / f for f in self.files]

    def includes(self) -> list[Path]:
        return [self.path, *(self.path / f for f in self.settings.get("include", []))]

    def contents(self) -> dict:
        """The bytes of every file that a result could depend on."""
        return {n: (self.path / n).read_bytes() for n in self.names if n.endswith(COUNTS)}

    def digest(self, contents=None) -> str:
        """Changes when anything a result could depend on does."""
        h = hashlib.sha256()
        for n, data in (self.contents() if contents is None else contents).items():
            h.update(n.encode() + b"\0" + hashed(data).encode())
        return h.hexdigest()[:16]

    def block(self, text) -> tuple:
        """(module, {parameter: value}) from "grid" or "grid (GRID=2, OVERLAP=0)". (None, why not) when the design has no such block."""
        m = re.fullmatch(r"\s*([A-Za-z_]\w*)\s*(?:\((.*)\))?\s*", str(text))
        known = {x["name"]: x["params"] for f in self.files for x in self.modules[f]}
        if not m or m[1] not in known:
            return None, f"There is no block {str(text).strip()}. There are: {', '.join(sorted(known))}."
        given = {}
        for piece in (m[2] or "").split(",") if (m[2] or "").strip() else []:
            p = re.fullmatch(r"\s*([A-Za-z_]\w*)\s*=\s*([\w .+-]*?)\s*", piece)
            if not p or p[1] not in known[m[1]]:
                return None, f"{m[1]} has no parameter {(p[1] if p else piece.strip())}. " + (f"It has: {', '.join(known[m[1]])}." if known[m[1]] else "It has none.")
            given[p[1]] = int(p[2]) if re.fullmatch(r"-?\d+", p[2]) else p[2]
        return m[1], given

    def described(self) -> dict:
        return {"key": self.key, "path": str(self.path), "title": self.title, "about": self.settings.get("about", ""), "shipped": self.shipped, "top": self.top, "clock": self.clock,
                "reset": self.reset, "reset_low": self.reset_low, "parameters": self.parameters, "testbench": self.bench_files, "testbench_top": self.bench_top, "program": self.program, "process": self.process, "period_ns": self.period_ns, "small": self.small,
                "guessed": self.guessed, "wrong": self.wrong, "digest": self.digest(), "ports": self.ports,
                "files": [{"name": n, "kind": "testbench" if n in self.bench_files else "design" if n in self.files else "other",
                           "modules": [{"name": m["name"], "line": m["line"]} for m in self.modules.get(n, [])]} for n in self.names if n.endswith(SHOWN)]}

    # --- writing

    def read(self, name) -> dict:
        text = self.text(name)
        return {"file": name, "text": text, "hash": hashed(text.encode())}

    def save(self, name, text, was) -> dict:
        """Write one file, if it still is what was read: `was` is the hash that read() gave, or None for a file that isn't there yet."""
        if self.shipped:
            raise Refused(f"{self.title} comes with the explorer, so it isn't changed from here. Copy it to a folder of your own first.")
        file, data = self.inside(name), text.encode()
        if file.suffix not in SHOWN or any(p[0] == "." for p in Path(name).parts):
            raise Refused(f"{name} can't be saved from here. A design's files end in {' '.join(SHOWN)}.")
        if len(data) > MOST_BYTES:
            raise Refused(f"{name} would be over {MOST_BYTES // 1000} KB.")
        if not file.parent.is_dir():
            raise Refused(f"There is no folder {file.parent.relative_to(self.path)} in the design.")
        there = file.read_bytes() if file.is_file() else None
        if (hashed(there) if there is not None else None) != was:
            return {"saved": False, "now": None if there is None else {"text": there.decode("utf-8", "replace"), "hash": hashed(there)}}
        fd, tmp = tempfile.mkstemp(prefix=".saving-", dir=file.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(data)
            if there is None:
                os.chmod(tmp, 0o644)
                try:
                    os.link(tmp, file)                                  # unlike a rename, this never replaces a file that came in the meantime
                except FileExistsError:
                    return {"saved": False, "now": self.read(name)}
            else:
                os.chmod(tmp, file.stat().st_mode & 0o777)
                os.replace(tmp, file)
                tmp = None
        finally:
            if tmp:
                os.unlink(tmp)
        return {"saved": True, "hash": hashed(data)}


# --- the designs this computer knows of: a list of folders, nothing more

def listed() -> list[Path]:
    try:
        got = json.loads((home() / "designs.json").read_text())
        return [Path(p) for p in got if isinstance(p, str)]
    except (OSError, ValueError):
        return []


def keep(paths):
    home().mkdir(parents=True, exist_ok=True)
    tmp = home() / f".designs.{os.getpid()}"
    tmp.write_text(json.dumps([str(p) for p in paths]))
    os.replace(tmp, home() / "designs.json")


def known() -> list[Folder]:
    out = []
    for p in [*listed(), *SHIPPED]:
        try:
            out.append(Folder(p))
        except Refused:                                                 # moved or deleted since: it comes back if the folder does
            continue
    return out


def add(path) -> Folder:
    path = Path(str(path)).expanduser()
    if not path.is_absolute():
        raise Refused("Give the folder's whole path, from / or ~.")
    if path.resolve() in (Path("/"), Path.home()):
        raise Refused("That is too much for one design. Give the folder with its Verilog.")
    f = Folder(path)
    if not f.files and "chip.json" not in f.names:
        raise Refused(f"{f.path} has no Verilog: no file that ends in .sv or .v.")
    if not f.shipped:
        keep([f.path, *(p for p in listed() if p != f.path)])
    return f


def forget(key):
    """Take a design off the list. Its files stay."""
    keep([p for p in listed() if key_of(p) != key])


def create(path, like: Folder | None = None) -> Folder:
    """A new folder with a small working design in it, or with a copy of another's files."""
    path = Path(str(path)).expanduser()
    if not path.is_absolute():
        raise Refused("Give the new folder's whole path, from / or ~.")
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise Refused(f"{path} exists and isn't empty. Nothing was written.")
    if not path.parent.is_dir():
        raise Refused(f"There is no folder {path.parent} to make it in.")
    if like and any(n.endswith(".py") for n in like.names):
        raise Refused(f"{like.title} is run by programs beside its Verilog, so a copy wouldn't work by itself. Its parameters can be changed on its own page.")
    path.mkdir(exist_ok=True)
    for name, data in ({n: (like.path / n).read_bytes() for n in like.names} if like else {n: t.encode() for n, t in STARTER.items()}).items():
        (path / name).parent.mkdir(parents=True, exist_ok=True)
        (path / name).write_bytes(data)
    return add(path)


def find(which) -> Folder:
    """A design by its key, or its title's or folder's name when only one has it."""
    every = known()
    got = [f for f in every if which == f.key] or [f for f in every if str(which).lower() in (f.path.name.lower(), f.title.lower())]
    if len(got) != 1:
        raise Refused(f"{'Several designs are' if got else 'No design is'} called {which}. " + ("Give its folder." if got else f"There are: {', '.join(f.path.name for f in every)}. Or give a folder."))
    return got[0]
