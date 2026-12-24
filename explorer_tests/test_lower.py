"""Every form a CPU kernel takes, made with each compiler here: python3 -m unittest explorer_tests/test_lower.py   (under a minute)

The kernel below is small enough that its answers are known: which line multiplies, and which line loops.
"""
import io
import json
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "perf"), str(ROOT / "cpu"), str(ROOT / "lower")]
import core  # noqa: E402
import lowering  # noqa: E402
import mcp  # noqa: E402
import providers  # noqa: E402
import pycore  # noqa: E402

CPU = providers.load("cpu")
C = """#include <stddef.h>
//@ n = 64
void kernel(size_t n, const float *restrict x, float *restrict y) {
  for (size_t i = 0; i < n; i++)
    y[i] = x[i] *
           3.0f;
}
"""
PY = "#@ n = 16\n#@ x: f32[n]\n#@ out y: f32[n]\ndef kernel(n, x, y):\n    for i in range(n):\n        y[i] = x[i] * 3.0\n"
TOOLS = core.tools()["compilers"]
BUILDS = [(c, t) for c, x in TOOLS.items() for t, arch in (("arm-native", "arm64"), ("x86-v3", "x86_64"), ("x86-v4", "x86_64")) if arch in x["archs"]]


def form(doc, ident):
    return next(f for f in doc["forms"] if f["id"] == ident)


def goes_to(doc, line, ident):
    """The text that a source line became in a form that is linked to the source."""
    link = next(k for k in doc["links"] if (k["from"], k["to"]) == ("source", ident))
    rows = form(doc, ident)["text"].splitlines()
    return "\n".join(rows[i - 1] for a, b in link["pairs"] if a[0] <= line <= a[1] for i in range(b[0], b[1] + 1))


def code(text):
    return [b.split() for b in re.findall(r"^\s*[0-9a-f]+:\s+((?:[0-9a-f]{2}\s)+|[0-9a-f]{8})", text, re.M)]


def command(*args):
    done = subprocess.run([sys.executable, str(ROOT / "explorer.py"), "lower", *map(str, args)], capture_output=True, text=True, timeout=90)
    return done.returncode, done.stdout, done.stderr


class Compiled(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.docs = {b: CPU.compiled(C, *b) for b in BUILDS}

    def each(self, check):
        for (compiler, target), doc in self.docs.items():
            with self.subTest(compiler=compiler, target=target):
                check(compiler, target, doc)

    def test_every_document_is_valid_and_has_its_forms(self):
        self.assertTrue(BUILDS)
        def check(compiler, _t, doc):
            self.assertEqual(lowering.problems(doc), [])
            known = {f["id"] for f in doc["forms"]} | {k for k, v in CPU.TITLES.items() if v in {m["title"] for m in doc["missing"]}}
            self.assertEqual(known, set(CPU.FORMS[TOOLS[compiler]["kind"]]))
            self.assertEqual(form(doc, "preprocessed")["kind"], "expanded")
            self.assertIn("Micro-operations", [m["title"] for m in doc["missing"]])
        self.each(check)

    def test_the_last_pass_left_the_final_form(self):
        def check(_c, _t, doc):
            for f in doc["forms"]:
                changed = [s for s in doc["steps"] if s["form"] == f["id"] and s["changed"]]
                if changed:
                    self.assertIn(changed[-1]["after"].strip(), f["text"], f["id"])
                    for a, b in zip(changed, changed[1:]):
                        self.assertNotEqual(a["after"], b["after"])
        self.each(check)

    def test_the_bytes_are_the_normal_builds(self):
        """Built again with nothing but the command the document gives, by hand."""
        def check(compiler, _t, doc):
            words = shlex.split(form(doc, "bytes")["command"].split(" && ")[0])
            words[0] = TOOLS[compiler]["path"]
            self.assertFalse([w for w in words if w.startswith(("-g", "-fdump", "-mllvm"))], words)
            with tempfile.TemporaryDirectory() as tmp:
                Path(tmp, "kernel.c").write_text(C)
                subprocess.run(words + ["-o", "kernel.o"], cwd=tmp, check=True, capture_output=True, timeout=60)
                plain = subprocess.run(["/usr/bin/objdump", "-d", "kernel.o"], cwd=tmp, check=True, capture_output=True, text=True, timeout=60).stdout
            self.assertGreater(len(code(plain)), 5)
            self.assertEqual(code(form(doc, "bytes")["text"]), code(plain))
            self.assertEqual(form(doc, "asm")["origin"], "emitted")
        self.each(check)

    def test_the_multiplication_is_on_its_line_everywhere(self):
        multiply = {"preprocessed": r"\*", "ast": "BinaryOperator.*'\\*'", "ir": "fmul", "ir-opt": "fmul", "mir": "MUL", "mir-final": "MUL",
                    "generic": r"\* 3\.0", "gimple": r"\* 3\.0", "gimple-final": r"\* ", "rtl": "mult:", "rtl-final": "mult:", "asm": "mul", "bytes": "mul"}
        def check(_c, _t, doc):
            for f in (f for f in doc["forms"][1:] if f["id"] != "ir-target"):       # that one is tied to the IR before it, by comparing
                self.assertRegex(goes_to(doc, 5, f["id"]), multiply[f["id"]], f["id"])
                self.assertNotRegex(goes_to(doc, 4, f["id"]), "BinaryOperator.*'\\*'|fmul|FMUL|MULPS|mult:|vmulps", f["id"])
            self.assertEqual({k["origin"] for k in doc["links"] if k["from"] == "source"}, {"emitted"})
        self.each(check)

    def test_a_vectorizer_is_seen_to_change_it(self):
        def check(_c, target, doc):
            name = "vect" if any(f["id"] == "gimple-final" for f in doc["forms"]) else "LoopVectorize"
            steps = [s for s in doc["steps"] if name in s["name"] and s["changed"]]
            self.assertTrue(steps, target)
            self.assertTrue(any(not s["changed"] for s in doc["steps"]))
            self.assertRegex("".join(s["after"] for s in steps), r"<\d+ x float>|vector\(\d+\) float")
        self.each(check)

    def test_unusual_builds(self):
        first = BUILDS[0][0]
        for made in (CPU.compiled(C, first, flags="-O0"), CPU.compiled(C, first, lang="c++"), CPU.compiled(C, first, "x86-v3", syntax="att") if "x86_64" in TOOLS[first]["archs"] else None,
                     CPU.compiled("#include <algorithm>\n#include <cstddef>\nvoid kernel(size_t n, float *y) { std::sort(y, y + n); }\n", first, lang="c++")):
            if made:
                self.assertEqual(lowering.problems(made), [])
                self.assertEqual(form(made, "asm")["origin"], "emitted")

    def test_a_failing_build_says_what_the_compiler_said(self):
        bad = C.replace("x[i] *", "nope *")
        for compiler in TOOLS:
            with self.assertRaisesRegex(CPU.Refused, r"^mine\.c:5:\d+: .*nope"):
                CPU.compiled(bad, compiler, name="mine.c")
        made = CPU.compiled("int other(void) { return 1; }\n", next(iter(TOOLS)))      # any function will do, whatever its name
        self.assertEqual(made["subject"]["function"], "other")
        self.assertEqual(lowering.problems(made), [])
        for source, function in (("int nothing;\n", None), ("int other(void) { return 1; }\n", "missing")):
            with self.assertRaisesRegex(CPU.Refused, "function"):
                CPU.compiled(source, next(iter(TOOLS)), function=function)


class Python(unittest.TestCase):
    def test_each_python(self):
        tools = pycore.interpreters()
        self.assertTrue(tools)
        seen = set()
        for ident, tool in tools.items():
            minor = tool["version"].rsplit(".", 1)[0]
            if minor in seen:
                continue
            seen.add(minor)
            with self.subTest(python=tool["version"]):
                doc = CPU.python(PY, ident, "py-arm")
                self.assertEqual(lowering.problems(doc), [])
                missing = [m["title"] for m in doc["missing"]]
                self.assertIn("Machine code made from your source", missing)
                self.assertRegex(goes_to(doc, 6, "bytecode"), "BINARY_OP|BINARY_MULTIPLY")
                if tuple(map(int, minor.split("."))) >= (3, 11):
                    self.assertRegex(form(doc, "specialized")["text"], "BINARY_OP_MULTIPLY_FLOAT")
                if any(f["id"] == "processor" for f in doc["forms"]):
                    self.assertEqual(form(doc, "processor")["origin"], "recorded")
                    self.assertRegex(form(doc, "processor")["text"], "fmul")
                else:
                    self.assertIn(CPU.TITLES["processor"], missing)

    def test_a_mistake_names_the_line(self):
        with self.assertRaisesRegex(CPU.Refused, "5"):
            CPU.python(PY.replace("range(n):", "range(n)"), next(iter(pycore.interpreters())), "py-arm")


class Ways(unittest.TestCase):
    """The command and the agents' tool."""
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.file = Path(cls.tmp.name, "scale.c")
        cls.file.write_text(C)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_command(self):
        clang = next(c for c, t in TOOLS.items() if t["kind"] == "clang")
        doc = json.loads(command(self.file, "--compiler", clang, "--json")[1])
        self.assertEqual(lowering.problems(doc), [])
        listed = command(self.file, "--compiler", clang, "--list")[1]
        for f in doc["forms"]:
            self.assertIn(f["title"], listed)
        self.assertEqual(command(self.file, "--compiler", clang, "--form", "asm")[1], form(doc, "asm")["text"])
        steps = [s for s in doc["steps"] if s["form"] == "ir-opt"]
        at = next(i for i, s in enumerate(steps) if s["changed"] and s["before"])
        self.assertEqual(command(self.file, "--compiler", clang, "--form", "ir-opt", "--pass", at + 1)[1].strip(), steps[at]["after"].strip())
        diff = command("--diff", "--form", "ir-opt", "--compiler", clang, "--pass", at + 1, self.file)[1]
        self.assertRegex(diff, r"(?m)^--- before\n\+\+\+ after")
        self.assertIn("-O0", command(self.file, "--flags", "-O0")[1])
        self.assertEqual(len(command(self.file, "--form", "asm", "--lines", "2:4")[1].splitlines()), 3)
        code, _, err = command(self.file, "--form", "micro")
        self.assertEqual((code, "can't be shown" in err), (1, True))
        self.assertIn("nothing", command(ROOT / "README.md")[2].lower())

    def test_published_examples_are_named_as_such(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location("lower_cli", ROOT / "lower/cli.py")
        lower_cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(lower_cli)
        sys.path.append(str(ROOT / "lower/tests"))
        import test_page
        text = lower_cli.show_outline(test_page.toy(), False)
        own, theirs = text.split("The vendor's example, not your program:")
        self.assertIn("Pack microcode", own)
        self.assertNotIn("Example", own)
        self.assertIn("loom-docs, examples/plain.mlir at 4f1c2aa", theirs)

    def test_agents_tool(self):
        ask = mcp.Server(io.StringIO(), io.StringIO()).do_forms
        file = str(self.file)
        names = ask({"file": file})
        self.assertNotIn("text", names)
        last = [f for f in names["forms"] if f["changed"]][-1]
        got = ask({"file": file, "form": last["id"], "limit": 5})
        self.assertEqual((len(got["text"].splitlines()), got["next_offset"]), (5, 5))
        at = next(s["number"] for s in last["steps"] if s["changed"])
        self.assertEqual(ask({"file": file, "form": last["id"], "pass": str(at), "show": "diff"})["pass"]["number"], at)
        with self.assertRaisesRegex(mcp.cli.Refused, "no option|unrecognized|--compiler"):
            ask({"file": file, "options": {"colour": "red"}})
        with self.assertRaisesRegex(mcp.cli.Refused, "own options"):
            ask({"file": file, "options": {"target": "x"}})
        spec = next(t for t in mcp.TOOLS if t["name"] == "forms")
        self.assertNotRegex(json.dumps(spec), r"(?i)clang|gcc|llvm|\barm\b|x86|cuda|tenst")


if __name__ == "__main__":
    unittest.main()
