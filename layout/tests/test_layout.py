"""python3 layout/tests/test_layout.py      Structs against clang's own dump, the player against cache/model.py, loops, NumPy, a GPU launch and the page's calls.
The programs with planted answers are held by layout/check.py, which takes minutes."""
import json
import os
import random
import re
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE.parent / "cache"), str(HERE.parent / "launch")]
os.environ.setdefault("KERNEL_EXPLORER_HOME", tempfile.mkdtemp(prefix="layout-test-"))
import layout_api as api  # noqa: E402
import layout_arrays  # noqa: E402
import layout_gpu  # noqa: E402
import layout_loop  # noqa: E402
import layout_run as run  # noqa: E402
import layout_shapes as shapes  # noqa: E402

PLANTED = HERE / "planted"
CASES = json.loads((PLANTED / "cases.json").read_text())
MAC = os.uname().sysname == "Darwin" and os.uname().machine == "arm64"


def clangs(path):
    """{struct: (size, {field: offset})} from clang's -fdump-record-layouts, only the outer fields."""
    cpp = Path(path).suffix == ".cpp"
    r = subprocess.run(["clang++" if cpp else "clang", *(["-std=c++20"] if cpp else []), "-w", "-fsyntax-only", "-Xclang", "-fdump-record-layouts", str(path)], capture_output=True, text=True)
    out = {}
    for block in r.stdout.split("*** Dumping AST Record Layout")[1:]:
        rows = [x for x in block.splitlines() if "|" in x]
        name = rows[0].split("|", 1)[1].strip().split()[-1]
        size = int(re.search(r"sizeof=(\d+)", block)[1])
        fields = {}
        for x in rows[1:]:
            at, what = x.split("|", 1)
            if re.match(r"   \S", what) and at.strip():
                fields[what.split()[-1]] = at.strip()
        out[name] = (size, fields)
    return out


class Structs(unittest.TestCase):
    def test_as_written_down(self):
        got = {s["name"]: s for s in shapes.shapes([str(PLANTED / "holes.c")])["structs"]}
        for name, want in CASES["structs"].items():
            if name == "file":
                continue
            s = got[name]
            with self.subTest(name):
                self.assertEqual(s["bytes"], want["bytes"])
                self.assertEqual([[h["at"], h["bytes"]] for h in s["holes"]], want["holes"])
                self.assertEqual(s["changeable"], want["changeable"])
                self.assertEqual(s["better"] and s["better"]["bytes"], want["better"])

    def test_same_as_clang(self):
        seen = 0
        for f in sorted([*PLANTED.glob("*.c"), *PLANTED.glob("*.cpp")]):
            theirs = clangs(f)
            try:
                ours = shapes.shapes([str(f)])["structs"]
            except shapes.Refused:
                continue
            for s in ours:
                name = s["name"].split("::")[-1]
                if name not in theirs:
                    continue
                size, fields = theirs[name]
                with self.subTest(f"{f.name}:{name}"):
                    self.assertEqual(s["bytes"], size)
                    for x in s["fields"]:
                        if x["name"] in fields and x["bits"] is None:
                            self.assertEqual(x["at"], int(fields[x["name"]].split(":")[0]), x["name"])
                            seen += 1
        self.assertGreater(seen, 40)

    def test_better_order_compiles_to_what_was_said(self):
        """The order the tool gives is really written down and compiled."""
        types = {"Sensor", "Pair", "Tail"}
        for s in shapes.shapes([str(PLANTED / "holes.c")])["structs"]:
            if s["name"] not in types:
                continue
            by = {f["name"]: f for f in s["fields"]}

            def said(n):
                t = by[n]["type"]
                m = re.match(r"(.*?)((?:\[\d*\])+)$", t)
                return f"{m[1]} {n}{m[2]};" if m else f"{t} {n};"
            with tempfile.TemporaryDirectory() as d:
                f = Path(d) / "x.c"
                f.write_text("#include <stdint.h>\n#include <stdbool.h>\ntypedef struct { " + " ".join(said(n) for n in s["better"]["order"]) + f" }} T;\n_Static_assert(sizeof(T) == {s['better']['bytes']}, \"\");\nT keep;\n")
                r = subprocess.run(["clang", "-fsyntax-only", str(f)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f"{s['name']}: {r.stderr[:300]}")


@unittest.skipUnless(MAC, "recording works on a Mac with an Apple chip")
class Player(unittest.TestCase):
    """The player in C and cache/model.py must count the same misses for the same accesses."""

    def both(self, accesses, l1=(4, 2), l2=64):
        import model
        with tempfile.TemporaryDirectory() as d:
            write_recording(Path(d), accesses)
            got = run.play(run.tools(), d, [f"C {l1[0]} {l1[1]} {l2} 160 3136", "G 0 0 0 0"])
        ours = run.total(got)
        v = lambda x: {"value": x}  # noqa: E731
        levels = [{"id": "l1", "kind": "cache", "name": "L1", "size": v(l1[0] * l1[1] * 128), "line": v(128), "ways": v(l1[1]), "sets": v(l1[0]), "policy": v("lru"), "write": v("back"), "allocate": v("yes"), "count": v(8), "shared_by": v(1), "next": "l2"},
                  {"id": "l2", "kind": "cache", "name": "L2", "size": v(l2 * 128), "line": v(128), "ways": v(l2), "sets": v(1), "policy": v("lru"), "count": v(1), "shared_by": v(8), "next": "dram"}, {"id": "dram", "kind": "main", "name": "Memory"}]
        out = {x["id"]: x for x in model.run(levels, [(i, t, a, n, "w" if w else "r", 0) for i, (t, a, n, w) in enumerate(accesses)], enter="l1")["levels"]}
        return ours, out

    def test_one_thread(self):
        r = random.Random(5)
        for k in range(4):
            some = [(0, 0x100000000 + (r.randrange(1 << 14) if r.random() < 0.6 else i * 24 % 40000) // 8 * 8, 8, r.random() < 0.3) for i in range(6000)]
            ours, out = self.both(some)
            self.assertEqual(ours["l1"], out["l1"]["misses"])
            self.assertEqual(ours["l2"], out["l2"]["misses"])

    def test_two_threads_on_a_line(self):
        some = [(i % 2, 0x100000000 + 8 * (i % 2), 8, True) for i in range(4000)]
        ours, out = self.both(some)
        self.assertEqual(ours["l1"], out["l1"]["misses"])
        self.assertEqual(ours["taken"], out["l1"]["reasons"].get("taken", 0))


    def test_threads_that_share_at_random(self):
        r = random.Random(9)
        some = [(r.randrange(3), 0x100000000 + r.randrange(6000) // 8 * 8, 8, r.random() < 0.3) for i in range(9000)]
        ours, out = self.both(some)
        self.assertEqual(ours["l1"], out["l1"]["misses"])
        self.assertEqual(ours["l2"], out["l2"]["misses"])
        self.assertEqual(ours["taken"], out["l1"]["reasons"].get("taken", 0))


def write_recording(folder, accesses):
    """accesses [(thread, address, bytes, writes)] in the recorder's own format, trace.h."""
    by = {}
    for i, (t, a, n, w) in enumerate(accesses):
        by.setdefault(t, []).append(struct.pack("<QII", a | (n - 1) << 48 | int(w) << 55, 4, i + 1))
    (folder / "events.bin").write_bytes(b"")
    (folder / "trace.bin").write_bytes(b"".join(struct.pack("<IIQ", t, len(x), 0) + b"".join(x) for t, x in by.items()))


@unittest.skipUnless(MAC, "recording works on a Mac with an Apple chip")
class Loops(unittest.TestCase):
    def test_as_written_down(self):
        self.hold("loops")

    def test_held_out(self):
        self.hold("loops_held")

    def test_what_only_adds(self):
        """Whether a statement's result is used decides whether its turns may change places."""
        for row, word, want in (("  for (int i = 0; i < N; i++) t[i] = t[i - 7] + 1;", "t[i -", None), ("for (;;) counts[keys[i]]++;", "++;", "+"), ("  x[k] += y;", "+=", "+"), ("  y[n++] = 3;", "++", None), ("return n++;", "n++", None), ("  if (a) { s.n -= 2; }", "s.n", "+"),
                                ("x[i] += x[i - 1];", "+=", None), ("x *= 3;", "x", "*"), ("  ++n;", "++", "+"), ("for (int i = 0; i < 3; i++) f(i);", "i++", None), ("*p += 1;", "+=", "+"), ("total = total + 1;", "total", None), ("if (n++ > 3) f();", "n++", None)):
            with self.subTest(row):
                self.assertEqual(layout_loop.adds(row, row.index(word) + 1), want)

    def hold(self, key):
        file = PLANTED / CASES[key]["file"]
        rows = file.read_text().splitlines()
        for name, want in CASES[key].items():
            if name in ("file", "about"):
                continue
            line = next(i for i, x in enumerate(rows, 1) if f"/* {name} */" in x)
            with self.subTest(name):
                d = layout_loop.loop([str(file)], line)
                self.assertEqual(d["verdict"], want["verdict"], d["answer"])
                for k in ("stops", "needs"):
                    self.assertEqual(sorted({x["what"] for x in d[k]} - set(want.get("right_too", []))), sorted(want.get(k, [])), (k, d[k]))
                if want.get("apart"):
                    m = next(x for x in d["memory"] if x["name"] == want["stops"][0])
                    self.assertEqual((m["needs"]["nearest"], m["needs"]["farthest"]), (want["apart"],) * 2)
                self.assertTrue(any("inputs that ran" in n for n in d["notes"]))

    def test_a_line_without_a_loop(self):
        with self.assertRaises(run.Refused):
            layout_loop.loop([str(PLANTED / "healthy.c")], 1)


@unittest.skipUnless(MAC, "recording works on a Mac with an Apple chip")
class Programs(unittest.TestCase):
    """One quick program here; check.py holds all of them."""

    def test_false_sharing_is_named(self):
        d = run.use([str(PLANTED / "counters.c")], runs=1)
        self.assertIn("false sharing", d["answer"])
        f = next(f for f in d["fights"] if f["false"])
        self.assertEqual({f["mine"]["field"], f["theirs"]["field"]}, {"found", "missed"})
        self.assertTrue(any("finder" in s["who"] for s in (f["mine"], f["theirs"])))
        self.assertEqual(d["next"][0]["id"], "apart")
        self.assertEqual(d["next"][0]["source"], "modelled")

    def program(self, text, name="x.c", **more):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / name
            f.write_text(text)
            return run.use([str(f)], runs=1, **more)

    def test_every_load_is_seen(self):
        """What a program reads is known from its source: three fields of 3,000 structs on the heap, and 1,000 numbers on the stack, 8 bytes each. Vector loads and stack arrays were once left out."""
        n, m = 3000, 1000
        for name, text in {
            "x.c": f"#include <stdio.h>\n#include <stdlib.h>\ntypedef struct {{ double x, y, z; }} P;\n__attribute__((noinline)) static double f(const P *p, const int *k) {{ double w[{m}], s = 0; for (int i = 0; i < {m}; i++) w[i] = k[0] + i;\n for (int i = 0; i < {n}; i++) s += p[i].x * p[i].y + p[i].z;\n k++; for (int i = 0; i < {m}; i++) s += w[i] * k[0]; return s; }}\n"
                   f"int main(int c, char **v) {{ int k[2] = {{c, c + 1}}; P *p = malloc({n} * sizeof *p); for (int i = 0; i < {n}; i++) p[i] = (P){{i, c, i}}; printf(\"%g\\n\", f(p, k)); }}\n",
            "x.rs": f"#[derive(Clone)] struct P {{ x: f64, y: f64, z: f64 }}\n#[inline(never)] fn f(p: &[P], k: f64) -> f64 {{ let mut w = [0f64; {m}]; for i in 0..{m} {{ w[i] = k + i as f64; }} std::hint::black_box(&mut w);\n let mut s = 0.0; for q in p {{ s += q.x * q.y + q.z; }}\n for v in w.iter() {{ s += v * k; }} s }}\n"
                    f"fn main() {{ let k = std::env::args().count() as f64; let p: Vec<P> = (0..{n}).map(|i| P {{ x: i as f64, y: k, z: i as f64 }}).collect(); println!(\"{{}}\", f(&p, k)); }}\n",
            "x.swift": f"struct P {{ var x: Double; var y: Double; var z: Double }}\n@inline(never) func f(_ p: UnsafeMutablePointer<P>) -> Double {{ var s = 0.0\n for i in 0..<{n} {{ s += p[i].x * p[i].y + p[i].z }}\n return s }}\n"
                       f"let p = UnsafeMutablePointer<P>.allocate(capacity: {n})\nfor i in 0..<{n} {{ p[i] = P(x: Double(i), y: Double(CommandLine.arguments.count), z: 1) }}\nprint(f(p))\n"}.items():
            with self.subTest(name):
                got = {}
                shaped = run.shaped
                run.shaped = lambda names, lib, folder, about, plain, took, whatif, groups, plan, g: got.update(groups=groups, play=g) or shaped(names, lib, folder, about, plain, took, whatif, groups, plan, g)
                try:
                    d = self.program(text, name, whatif=False)
                finally:
                    run.shaped = shaped
                read = {}
                for g, f, t, pc, times, writes, size, *_ in got["play"]["tally"]:
                    if not writes:
                        read[g] = read.get(g, 0) + size
                structs = [i for i, g in enumerate(got["groups"]) if g["stride"] == 24 and g["kind"] == "heap"]
                self.assertEqual(sum(read.get(i, 0) for i in structs), n * 24, [(o["name"], o["type"], o["accesses"]) for o in d["objects"]])
                if name != "x.swift":
                    stack = [i for i, g in enumerate(got["groups"]) if g["kind"] == "stack" and g["bytes"] == m * 8]
                    self.assertGreaterEqual(sum(read.get(i, 0) for i in stack), m * 8, [(o["name"], o["kind"], o["accesses"]) for o in d["objects"]])

    def test_a_program_that_fails_is_not_explained(self):
        d = self.program('#include <stdio.h>\n#include <stdlib.h>\nstatic int big[1 << 20];\nint main(void) { long s = 0; for (int k = 0; k < 9; k++) for (int i = 0; i < 1 << 20; i += 64) s += big[i]++; fprintf(stderr, "no such file %ld\\n", s); return 3; }\n')
        self.assertEqual(d["failed"]["code"], 3)
        self.assertIn("exit code 3", d["answer"])
        self.assertEqual([n["id"] for n in d["next"]], ["failed"])
        self.assertIn("no such file", d["next"][0]["why"])

    def test_a_program_without_main(self):
        with self.assertRaisesRegex(run.Refused, "no main"):
            self.program("int f(int x) { return x; }\n")

    def test_it_can_not_write_outside(self):
        with tempfile.TemporaryDirectory() as d:
            goal = Path(d) / "made"
            r = self.program(f'#include <stdio.h>\nint main(void) {{ FILE *f = fopen("{goal}", "w"); printf("%d\\n", f != 0); }}\n')
            self.assertFalse(goal.exists())
            self.assertIsNone(r["failed"])

    def test_a_sample_says_its_error(self):
        text = (PLANTED / "lookup.c").read_text()
        whole, some = self.program(text, room=32), self.program(text, room=2)
        self.assertEqual(whole["stride"], 1)
        self.assertGreater(some["stride"], 1)
        a, b = whole["objects"][0], some["objects"][0]
        self.assertEqual(a["name"], b["name"])
        self.assertEqual(whole["next"][0]["id"], some["next"][0]["id"])
        self.assertIn("standard error", " ".join(some["notes"]))


class Scripts(unittest.TestCase):
    def setUp(self):
        try:
            layout_arrays.python()
        except run.Refused:
            self.skipTest("no NumPy here")

    def test_as_written_down(self):
        want, d = CASES["arrays"], layout_arrays.arrays(PLANTED / "table.py")
        self.assertIsNone(d["failed"])
        for t in want["order"]:
            self.assertTrue(any(n["id"] == "order" and t in n["why"] for n in d["next"]), (t, d["next"]))
        self.assertTrue(any(n["id"] == "copy" and n["line"] == want["copies"] for n in d["next"]), d["next"])
        for line, use in want["line_use"].items():
            self.assertEqual(min(s["line_use"] for s in d["sites"] if s["line"] == int(line) and s["kind"] == "call" and s["line_use"]), use)

    def script(self, text):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "s.py"
            f.write_text(text)
            return layout_arrays.arrays(f)

    def test_the_script_does_the_same(self):
        d = self.script('from __future__ import annotations\nimport numpy as np\nclass A:\n    def __init__(self, n: int | None = 3):\n        super().__init__()\n        self.x = np.arange(12.0).reshape(3, 4)\n    def f(self, *a, k=2, **kw):\n        return self.x[1:, ::2] * k + sum(a)\n'
                        'x = A().f(1, 2, k=3)\nx[0] += 1\na, *b = [i for i in range(4) if i % 2]\nprint(f"{x[1, 1]:.2f}", x.shape, a, b, "%d" % 3, [*map(len, ["a"])], locals()["a"])\nassert x.tolist() == [[16.0, 22.0], [27.0, 33.0]]\n')
        self.assertIsNone(d["failed"], d["failed"])
        self.assertFalse(any("printed something else" in n for n in d["notes"]))

    def test_a_script_that_fails(self):
        d = self.script("import numpy as np\nnp.ones(5)[9]\n")
        self.assertIn("exit code", d["answer"])
        self.assertEqual([n["id"] for n in d["next"]], ["failed"])


class Launches(unittest.TestCase):
    def test_one_field_of_a_struct(self):
        d = api.answer(["launch:particles"])
        a = d["arrays"][0]
        self.assertEqual((a["type"], a["element"], a["used"]), ("Particle", 64, 0.125))
        self.assertEqual([f["name"] for f in a["fields"] if f["reads"]], ["mass"])
        t = d["tried"][0]
        self.assertEqual((t["bytes"], t["source"], t["verdict"]), ([8192, 1024], "modelled", "better"))

    def test_a_good_layout_is_left_alone(self):
        d = api.answer(["launch:blend"])
        self.assertEqual(d["next"], [])

    def test_no_such_launch(self):
        with self.assertRaises(shapes.Refused):
            api.answer(["launch:nothing"])


class Page(unittest.TestCase):
    def test_kept_and_opened(self):
        got = api.api_run({"what": "structs", "files": str(PLANTED / "holes.c")})
        self.assertEqual(api.api_open({"id": got["id"]})["doc"]["structs"], got["doc"]["structs"])
        self.assertIn(got["id"], [k["id"] for k in api.state({})["kept"]])

    def test_what_is_refused(self):
        for body in ({"files": "x.c"}, {"files": "/no/such.c"}, {"files": str(PLANTED / "holes.c"), "flags": "-fplugin /tmp/x"}, {"files": str(PLANTED / "holes.c"), "flags": "-o /tmp/x"}, {"files": "'"}, {}, {"example": "nothing"}):
            with self.subTest(str(body)), self.assertRaises(shapes.Refused):
                api.api_run(body)
        with self.assertRaises(shapes.Refused):
            api.saved("../../x")


if __name__ == "__main__":
    unittest.main()
