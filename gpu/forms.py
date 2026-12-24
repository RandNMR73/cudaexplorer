"""Every form an NVIDIA kernel takes, as one document (lower/FORMAT.md). Free: nothing here starts a GPU or Modal.

    python3 gpu/forms.py KERNEL.cu [FUNCTION] [-o OUT.json]     Clang's route, on this computer
    python3 gpu/forms.py FOLDER [-o OUT.json]                   files a compiler left: a Triton cache or bundle, or nvcc --keep

Clang is a different compiler from nvcc, so what it writes is marked `rebuilt` and never called nvcc's. Lines are linked only by the
locations a tool wrote itself.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "lower"), str(ROOT / "perf" / "backends" / "cuda")]
import lowering  # noqa: E402

WORDS = """#define __global__ __attribute__((global))
#define __device__ __attribute__((device))
#define __host__ __attribute__((host))
#define __shared__ __attribute__((shared))
#define __constant__ __attribute__((constant))
#include <__clang_cuda_builtin_vars.h>
"""
PTXAS = {"title": "What ptxas does between PTX and SASS", "how": "",
         "why": "NVIDIA doesn't publish ptxas's internal forms or passes. PTX goes in and machine code comes out."}
NVVM = {"title": "NVVM IR from nvcc", "how": "Clang's route shows LLVM IR for the same source, from a different compiler.",
        "why": "nvcc has no documented option that writes the NVVM IR it makes. --keep saves only the files between its programs."}


# ---- which source line each line of a form says it came from: {line of the form: line of the source}

def _same(name, source):
    return Path(name).name == Path(source).name


def lines_llvm(text, source):
    nodes = dict(re.findall(r"^!(\d+) = (?:distinct )?(![A-Z]\w+\(.*\))$", text, re.M))
    ref = lambda n, k: (re.search(rf"\b{k}: !(\d+)", nodes.get(n, "")) or [None, None])[1]

    def file(scope):
        for _ in range(64):
            if scope is None:
                return ""
            f = ref(scope, "file")
            if f:
                return (re.search(r'filename: "([^"]*)"', nodes.get(f, "")) or ["", ""])[1]
            scope = ref(scope, "scope")
        return ""

    def line(loc):
        for _ in range(64):         # innermost first, out to the caller that is in the source
            if loc is None:
                return None
            if _same(file(ref(loc, "scope")), source):
                return int((re.search(r"\bline: (\d+)", nodes.get(loc, "")) or [0, 0])[1]) or None
            loc = ref(loc, "inlinedAt")
        return None
    known, out = {}, {}
    for i, row in enumerate(text.splitlines(), 1):
        m = re.search(r"!dbg !(\d+)", row)
        if m:
            known.setdefault(m[1], line(m[1]))
            if known[m[1]]:
                out[i] = known[m[1]]
    return out


def lines_ptx(text, source):
    files = {n: f for n, f in re.findall(r'^\s*\.file\s+(\d+)\s+"([^"]*)"', text, re.M)}
    now, out = None, {}
    for i, row in enumerate(text.splitlines(), 1):
        m = re.match(r"\s*\.loc\s+(\d+)\s+(\d+)\s+\d+(?:.*?inlined_at\s+(\d+)\s+(\d+))?", row)
        if m:
            now = next((int(n) for f, n in ((m[1], m[2]), (m[3], m[4])) if f and _same(files.get(f, ""), source) and int(n)), None)
        elif re.match(r"\s*(\}|\.section|\.file|\.visible|\.func|\.entry)", row):
            now = None
        elif now and row.strip() and not re.match(r"\s*(//|\$?[\w$]+:|\.|\{)", row):
            out[i] = now
    return out


def lines_mlir(text, source):
    named = dict(re.findall(r"^(#\w+) = loc\((.*)\)$", text, re.M))

    def line(s, depth=0):
        m = re.search(r'"([^"]+)":(\d+):\d+', s)
        if m and _same(m[1], source):
            return int(m[2]) or None
        for a in re.findall(r"#\w+", s) if depth < 16 else ():
            got = line(named.get(a, ""), depth + 1)
            if got:
                return got
        return None
    out = {}
    for i, row in enumerate(text.splitlines(), 1):
        m = re.search(r"\bloc\((#\w+|.*)\)\s*$", row)
        got = line(m[1]) if m and not row.startswith("#") else None
        if got:
            out[i] = got
    return out


def lines_expanded(text, source):
    out, at = {}, None
    for i, row in enumerate(text.splitlines(), 1):
        m = re.match(r'#(?:line)?\s+(\d+)\s+"([^"]*)"', row)
        if m:
            at = int(m[1]) if _same(m[2], source) else None
        elif re.match(r"#\s*\d+\s*$", row):       # a place without a file says nothing sure
            at = None
        elif at:
            if row.strip() and not row.lstrip().startswith("#"):
                out[i] = at
            at += 1
    return out


def lines_tree(text, source):
    """Clang writes a place only as far as it differs from the last one it wrote."""
    file, line, out = None, 0, {}
    for i, row in enumerate(text.splitlines(), 1):
        first = None
        head = re.match(r"[\s|`-]*\w+ 0x[0-9a-f]+ (?:(?:parent|prev) 0x[0-9a-f]+ )*<([^>]*)>(?: ([\w./-]+:\d+(?::\d+)?))?", row)
        for part in ([*head[1].split(", "), head[2] or ""] if head else ()):
            m = re.fullmatch(r"(.*?):?(\d+):(\d+)", part)
            if m and m[1] != "col" and not part.startswith("col:"):
                line, file = int(m[2]), file if m[1] == "line" else m[1]
            elif not re.fullmatch(r"col:\d+", part):
                continue
            first = first or (line if file and _same(file, source) else None)
        if first:
            out[i] = first
    return out


def lines_machine(text, source):
    out = {}
    for i, row in enumerate(text.splitlines(), 1):
        for f, n in re.findall(r"([^\s;@\[\]]+):(\d+):\d+", row.partition("debug-location")[2]):
            if _same(f, source) and int(n):
                out[i] = int(n)
                break
    return out


def lines_sass(text, source):
    """nvdisasm -g writes the place above the instructions it belongs to, the inlined one first."""
    now, fresh, out = None, True, {}
    for i, row in enumerate(text.splitlines(), 1):
        m = re.match(r'\s*//## File "([^"]*)", line (\d+)(?: inlined at "([^"]*)", line (\d+))?', row)
        if m:
            got = next((int(n) for f, n in ((m[1], m[2]), (m[3], m[4])) if f and _same(f, source)), None)
            now, fresh = (now if not fresh and now else got), False
        elif re.match(r"\s*/\*[0-9a-f]+\*/", row):
            fresh = True
            if now:
                out[i] = now
    return out


LINES = {"llvm": lines_llvm, "ptx": lines_ptx, "mlir": lines_mlir, "cpp": lines_expanded, "ast": lines_tree, "mir": lines_machine, "sass": lines_sass}


def pairs(found):
    """[[source, source], [first, last]] for each run of lines that came from one source line."""
    out = []
    for i, line in sorted(found.items()):
        if out and out[-1][0][0] == line and out[-1][1][1] == i - 1:
            out[-1][1][1] = i
        else:
            out.append([[line, line], [i, i]])
    return out


# ---- documents

class Document:
    def __init__(self, name, detail, file, function, text, language):
        self.source, self.n = file, len(text.splitlines())
        self.d = {"format": 1, "target": {"name": name, "detail": detail},
                  "subject": {"file": file, "function": function or "", "digest": hashlib.sha256(text.encode()).hexdigest()},
                  "forms": [], "steps": [], "links": [], "missing": []}
        self.form("source", "Source", "source", language, None, "", "", text, "emitted")

    def form(self, id, title, kind, language, made_from, tool, command, text, origin, note=""):
        self.d["forms"].append({"id": id, "title": title, "kind": kind, "language": language, "from": made_from, "tool": tool,
                                "command": command, "text": text, "origin": origin, "note": note})
        if made_from is not None and language in LINES:
            got = {i: n for i, n in LINES[language](text, self.source).items() if n <= self.n}
            if got:
                # the tool wrote the places, but a separate build's places belong to that build
                self.d["links"].append({"from": "source", "to": id, "origin": origin, "pairs": pairs(got)})

    def missing(self, title, why, how=""):
        self.d["missing"].append({"title": title, "why": why, "how": how})

    def done(self):
        bad = lowering.problems(self.d)
        if bad:
            raise ValueError("; ".join(bad))
        return self.d


def passes(log, function):
    """(LLVM IR steps, machine steps, the last machine text) from `-print-changed`, which also names the passes that did nothing."""
    ir, machine, last = [], [], {"ir": None, "machine": None}
    parts = re.split(r"^(?:# )?\*\*\* (IR Dump (?:At Start|After .*?)|IR Pass .*?) \*\*\*.*$", log, flags=re.M)
    for head, body in zip(parts[1::2], parts[2::2]):
        if not head.startswith("IR Dump After"):
            if head.startswith("IR Dump At Start"):
                last["ir"] = around(body, function)
            continue
        idle = re.search(r" omitted because no change$| filtered out$", head)
        name = head[len("IR Dump After "):idle.start() if idle else None]
        name, _, on = name.rpartition(" on ")
        level = "machine" if "# Machine code for function" in body or idle and machine else "ir"
        steps = machine if level == "machine" else ir
        if idle:
            if on in ("[module]", f"({function})", function) or function in on:
                steps.append({"name": name, "changed": False, "before": None, "after": None, "seconds": None})
            continue
        text = body.strip("\n") if level == "machine" else around(body, function)
        before, last[level] = last[level], text
        # a pass can change only what is outside this function
        same = before is not None and before == text
        steps.append({"name": name, "changed": not same, "before": before, "after": text, "seconds": None})
    return ir, machine, last["machine"]


def around(text, function):
    """The function's own definition out of a module, or the text as it is when that can't be found."""
    m = re.search(rf"^define [^\n]*@{re.escape(function)}\(.*?^\}}", text, re.M | re.S)
    return (m[0] if m else text).strip("\n")


def clang():
    for c in (os.environ.get("CUDA_CLANG"), "/opt/homebrew/opt/llvm/bin/clang++", "/usr/local/opt/llvm/bin/clang++", shutil.which("clang++")):
        if c and Path(c).exists() and "nvptx64" in subprocess.run([c, "--print-targets"], capture_output=True, text=True).stdout:
            return c
    return None


def from_clang(path, function=None, arch="sm_89"):
    """Source, expanded source, syntax tree, LLVM IR before and after the passes, machine IR and PTX, all by Clang."""
    import cuda_plan
    path = Path(path).resolve()
    text = path.read_text(encoding="utf-8", errors="replace")
    function = cuda_plan.pick(text, function)["name"]
    doc = Document(f"NVIDIA {arch}", "Clang's CUDA route, compiled on this computer. Not what nvcc does", path.name, function, text, "cuda")
    cc = clang()
    if not cc:
        doc.missing("Clang's forms", "No Clang here can write code for NVIDIA cards.", "Install LLVM (brew install llvm), or set CUDA_CLANG to its clang++.")
    else:
        tool = subprocess.run([cc, "--version"], capture_output=True, text=True).stdout.splitlines()[0]
        note = "Built by Clang without NVIDIA's headers: the CUDA words are defined by this tool. nvcc's own output differs."
        with tempfile.TemporaryDirectory(prefix="lower-") as tmp:
            (Path(tmp) / "cuda_words.h").write_text(WORDS)
            base = ["-x", "cuda", "--cuda-device-only", "-nogpulib", "-nogpuinc", f"--cuda-gpu-arch={arch}", "-O3", "-g1", "-ffast-math",
                    "-ffile-compilation-dir=.", "-I", tmp, "-include", "cuda_words.h"]

            def run(*more):
                r = subprocess.run([cc, *base, *more, path.name], cwd=path.parent, capture_output=True, text=True, timeout=120)
                show = " ".join(["clang++", *(a if a != tmp else "FOLDER_OF_cuda_words.h" for a in base), *more, path.name])
                return r.returncode, r.stdout, r.stderr, show
            made = "source"
            for id, title, kind, language, args in (
                    ("expanded", "After the preprocessor", "expanded", "cpp", ["-E", "-o", "-"]),
                    ("tree", "Clang's syntax tree", "tree", "ast", ["-fsyntax-only", "-Xclang", "-ast-dump", "-Xclang", f"-ast-dump-filter={function}"]),
                    ("llvm0", "LLVM IR, before any pass", "ir", "llvm", ["-S", "-emit-llvm", "-Xclang", "-disable-llvm-passes", "-o", "-"]),
                    ("llvm", "LLVM IR, after its passes", "ir", "llvm", ["-S", "-emit-llvm", "-o", "-"]),
                    ("ptx", "PTX", "assembly", "ptx", ["-S", "-o", "-", "-mllvm", "-print-changed", "-mllvm", f"-filter-print-funcs={function}"])):
                code, out, err, show = run(*args)
                if code or not out.strip():
                    first = next((x for x in err.splitlines() if "error:" in x), "it wrote nothing").replace(tmp + "/", "")
                    doc.missing(f"{title} (Clang)", f"Clang stopped: {first}", "Set CUDA_CLANG to a Clang that finds NVIDIA's CUDA headers.")
                    continue
                if id == "ptx":
                    ir, machine, final = passes(err, function)
                    if final:
                        doc.form("mir", "LLVM machine IR", "machine_ir", "mir", made, tool, show, final, "rebuilt", note)
                        made = "mir"
                    ids = {f["id"] for f in doc.d["forms"]}
                    doc.d["steps"] += [{"form": "llvm", **s} for s in ir if "llvm" in ids] + [{"form": "mir", **s} for s in machine if final]
                doc.form(id, title, kind, language, made, tool, show, out, "rebuilt", note)
                made = id
    doc.missing("nvcc's own files, PTX and SASS", "nvcc runs on Linux, and this document was made without it.", "Build the kernel in the studio, or give a folder made with nvcc --keep.")
    doc.d["missing"] += [NVVM, PTXAS]
    return doc.done()


NVCC = (    # what nvcc --keep leaves (nvcc's own documentation, "Keeping Intermediate Phase Files"): ending, form
    (".cpp1.ii", "device_expanded", "Device code after the preprocessor", "expanded", "cpp", "cpp (run by nvcc)"),
    (".cpp4.ii", "host_expanded", "Host code after the preprocessor", "expanded", "cpp", "cpp (run by nvcc)"),
    (".cudafe1.cpp", "host_split", "Host code after the front end split it off", "expanded", "cpp", "cudafe++"),
    (".cudafe1.stub.c", "stub", "The host's launch stub", "expanded", "cpp", "cicc"),
    (".cudafe1.gpu", "device_split", "Device code after the front end", "expanded", "cpp", "cicc"),
    (".ptx", "ptx", "PTX", "assembly", "ptx", "cicc"),
    (".sass", "sass", "SASS", "machine_code", "sass", "nvdisasm"),
)
TRITON = ((".source", "triton0", "Triton IR as first written", "ir", "mlir"), (".ttir", "ttir", "Triton IR", "ir", "mlir"),
          (".ttgir", "ttgir", "Triton GPU IR", "ir", "mlir"), (".llir", "llir", "LLVM IR", "ir", "llvm"), (".ptx", "ptx", "PTX", "assembly", "ptx"),
          (".sass", "sass", "SASS", "machine_code", "sass"))


def from_folder(folder):
    """The files a compiler already left. Read as text, never run."""
    folder = Path(folder)
    files = sorted(p for p in folder.rglob("*") if p.is_file() and p.stat().st_size < 1 << 26)
    if any(re.search(r"\.ttg?ir(\.mlir)?$", p.name) for p in files):
        return from_triton(folder, files)
    if any(p.name.endswith((".cudafe1.cpp", ".cpp1.ii", ".cudafe1.gpu")) for p in files):
        return from_nvcc(folder, files)
    raise SystemExit(f"{folder} has neither Triton's files (.ttir, .ttgir) nor nvcc --keep's (.cpp1.ii, .cudafe1.cpp).")


def from_triton(folder, files):
    def find(ending):
        return next((p for p in files if re.search(re.escape(ending) + r"(\.mlir|\.ll)?$", p.name)), None)
    first = (find(".ttir") or find(".ttgir")).read_text(encoding="utf-8")
    where = re.search(r'loc\("([^"]+\.py)":\d+', first)
    name = Path(where[1]).name if where else "kernel.py"
    kernel = (re.search(r"tt\.func (?:public )?@(\w+)", first) or ["", ""])[1]
    source = next((p for p in files if p.suffix == ".py" and re.search(rf"def {re.escape(kernel)}\b", p.read_text(encoding="utf-8", errors="replace"))), None)
    if source is None and where and Path(where[1]).is_file():
        source = Path(where[1])
    if source is None:
        raise SystemExit(f"The Python file {name} that this Triton kernel came from isn't there. Put it in {folder}.")
    ptx = find(".ptx")
    arch = (re.search(r"^\.target\s+(\w+)", ptx.read_text(encoding="utf-8"), re.M) or ["", "an NVIDIA card"])[1] if ptx else "an NVIDIA card"
    doc = Document(f"NVIDIA {arch}", "files Triton left when it compiled the kernel", name, kernel, source.read_text(encoding="utf-8"), "python")
    made = "source"
    for ending, id, title, kind, language in TRITON:
        p = find(ending)
        if p is None:
            if ending != ".source":
                doc.missing(title, f"There is no {ending} file in the folder.", "nvdisasm -c -g kernel.cubin writes it, on Linux." if id == "sass" else "")
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        doc.form(id, title, kind, language, made, "nvdisasm" if id == "sass" else "Triton", "", text, "decoded" if id == "sass" else "emitted", f"read from {p.name}")
        made = id
    doc.missing("Triton's passes, one by one", "Triton saves only the result of each stage.", "Run the program with MLIR_ENABLE_DUMP=1 to have every pass printed.")
    doc.d["missing"].append(PTXAS)
    return doc.done()


def from_nvcc(folder, files):
    source = next((p for p in files if p.suffix == ".cu"), None)
    if source is None:
        raise SystemExit(f"Put the .cu file in {folder} too, so the forms can be linked to it.")
    text = source.read_text(encoding="utf-8", errors="replace")
    names = re.findall(r"__global__[^;{(]*?(\w+)\s*\(", text)
    doc = Document("NVIDIA", "files left by nvcc --keep", source.name, names[0] if len(names) == 1 else "", text, "cuda")
    log = next((p.read_text(errors="replace") for p in files if p.name == "dryrun.txt"), "")
    for ending, id, title, kind, language, tool in NVCC:
        p = next((p for p in files if p.name.endswith(ending)), None)
        if p is None or not p.stat().st_size:
            doc.missing(title, f"This nvcc left no {ending} file.")
            continue
        command = f"nvdisasm -c -g {p.stem}.cubin" if id == "sass" else next((x.split("#$ ", 1)[-1] for x in log.splitlines() if f"{p.name}\"" in x and "-o" in x), "nvcc --keep --dryrun shows it")
        made = {"ptx": "device_expanded", "device_split": "device_expanded", "stub": "device_expanded", "host_split": "host_expanded", "sass": "ptx"}.get(id, "source")
        made = made if made in {f["id"] for f in doc.d["forms"]} else "source"
        doc.form(id, title, kind, language, made, tool, command, p.read_text(encoding="utf-8", errors="replace"), "decoded" if id == "sass" else "emitted", f"read from {p.name}")
    doc.d["missing"] += [NVVM, PTXAS]
    return doc.done()


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("path", type=Path)
    a.add_argument("function", nargs="?")
    a.add_argument("-o", "--out", type=Path)
    a = a.parse_args(argv)
    doc = from_folder(a.path) if a.path.is_dir() else from_clang(a.path, a.function)
    if a.out:
        a.out.write_text(json.dumps(doc), encoding="utf-8")
    for f in doc["forms"]:
        steps = [s for s in doc["steps"] if s["form"] == f["id"]]
        linked = next((len(k["pairs"]) for k in doc["links"] if k["to"] == f["id"]), 0)
        print(f"{f['id']:<16} {f['title']:<34} {len(f['text'].splitlines()):>6} lines  {f['origin']:<8} {linked} links"
              + (f", {sum(s['changed'] for s in steps)} of {len(steps)} passes changed it" if steps else ""))
    for m in doc["missing"]:
        print(f"not here: {m['title']}. {m['why']}")


if __name__ == "__main__":
    main()
