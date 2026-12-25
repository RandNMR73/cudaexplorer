"""The instruction atlas: python3 -m unittest cpu/isa/tests/test_isa.py   (about a minute)

Everything is checked against something else: encodings against LLVM's assembler, LLVM's tables as read here against llvm-mca, times against the
other profiler's own calibration and against planted wrong ones. The page is driven in a headless Chrome when there is one.
"""
import concurrent.futures
import copy
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT / "cpu"), str(ROOT / "isa")]
import engine  # noqa: E402

A64, X64 = engine.one("arm64"), engine.one("x86_64")
CPU = engine.books()["cpu"].module
atlas, measure, x86 = CPU.atlas, CPU.atlas.measure, CPU.atlas.x86

LLVM = Path(atlas.MC).parent
CHROME = next((c for c in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Chromium.app/Contents/MacOS/Chromium") if Path(c).exists()), None)
ARM, X86 = atlas.book("arm64"), atlas.book("x86_64")
ARGS = {"arm64": ["-triple=arm64-apple-macosx13", "-mattr=+all", "--output-asm-variant=0"], "x86_64": ["-triple=x86_64-linux-gnu", "--output-asm-variant=1"]}
exact = lambda f: f.get("exact") is not False and "becomes" not in f  # noqa: E731


def mc(arch, text, *more):
    return subprocess.run([atlas.MC, *ARGS[arch], "-show-encoding", *more], input=text, capture_output=True, text=True).stdout


def encodings(said):
    return [atlas._encoding("encoding: " + x) for x in re.findall(r"encoding: (\[[^\]]*\])", said)]


class Encoding(unittest.TestCase):
    def sample(self, book, n):
        return random.Random(7).sample([f for f in book.data["forms"] if exact(f)], n)

    def test_text_to_bytes_and_back(self):
        """A sample of both: LLVM's assembler gives the stored bytes for the stored text, and its disassembler gives the text for the bytes."""
        for book, n in ((ARM, 2500), (X86, 2500)):
            forms = [f for f in self.sample(book, n) if f["m"] != "movprfx" and not re.search(r"\b(jmp|j\w+|call|loop\w*|xbegin|b|bl|b\.\w+|bc\.\w+|cb\w+|tb\w+|adrp?|ldr) (.*, )?(short )?[#\-\d]+$", f["text"])]
            made = encodings(mc(book.arch, (".intel_syntax noprefix\n" if book is X86 else "") + "\n".join(f.get("plain", f["text"]) for f in forms)))
            self.assertEqual(len(made), len(forms))
            wrong = [(f["op"], f["text"], f["hex"], got) for f, got in zip(forms, made) if got != f["hex"]]
            # x86 often has two encodings for one line, so the assembler may choose the other; those bytes must then read back as the same line
            back = mc(book.arch, "\n".join(" ".join("0x" + f["hex"][i:i + 2] for i in range(0, len(f["hex"]), 2)) for f in forms), "--disassemble", "-show-inst")
            names = re.findall(r"<MCInst #\d+ (\w+)", back)
            self.assertEqual([f["op"] for f in forms], names)
            self.assertLess(len(wrong), 1 if book is ARM else len(forms) * 0.02, wrong[:5])

    def test_x86_parts_cover_every_byte(self):
        for f in X86.data["forms"]:
            if re.fullmatch(r"(2e|36|3e|26|64|65|66|67|f0|f2|f3|4.)+", f["hex"]):
                continue                    # a prefix alone isn't an instruction
            parts = x86.parts(bytes.fromhex(f["hex"]))["parts"]
            self.assertEqual("".join(p["hex"] for p in parts), f["hex"], f["op"])

    def test_a_set_field_is_what_the_assembler_makes(self):
        rng, done = random.Random(3), 0
        for f in rng.sample([f for f in ARM.data["forms"] if exact(f) and f["fields"]], 60):
            name, bits, *_ = rng.choice(f["fields"])
            v = rng.randrange(1 << len(bits))
            got = engine.change("arm64", f["hex"], field=f.get("official", {}).get("names", {}).get(name, name), value=v)
            self.assertEqual(atlas.pull(int.from_bytes(bytes.fromhex(got["code"]), "little"), bits), v)
            if got["form"] and got["form"].split(":")[0] == f["op"]:
                try:
                    self.assertEqual(engine.look(got["text"], "arm64")["code"], got["code"], got["text"])
                    done += 1
                except engine.Refused:          # a branch's target prints as a number that can't be typed back
                    self.assertRegex(got["text"], r"#")
        self.assertGreater(done, 30)

    def test_known_edits(self):
        for line, edit, want in (("add x0, x1, x2", {"bit": 30}, "sub x0, x1, x2"), ("add x0, x1, #5", {"field": "imm12", "value": 9}, "add x0, x1, #9"), ("fmla v0.8h, v1.8h, v2.h[5]", {"field": "index", "value": 2}, "fmla v0.8h, v1.8h, v2.h[2]"),
                                 ("ldr x0, [x1, #-8]!", {"field": "Rn", "value": 7}, "ldr x0, [x7, #-8]!")):
            self.assertEqual(engine.change("arm64", engine.look(line, "arm64")["code"], **edit)["text"], want)
        at = engine.look("vfmadd231ps ymm0, ymm1, [rdi+rax*4+16]")
        self.assertEqual((at["set"], [p["name"] for p in at["parts"]]), ("x86_64", ["VEX (3 bytes)", "opcode", "ModRM", "SIB", "displacement"]))
        for edit, want in (({"part": 0, "field": "vvvv", "value": 9}, "ymm0, ymm9, ymmword ptr [rdi + 4*rax + 16]"), ({"part": 4, "field": "value", "value": 64}, "ymm0, ymm1, ymmword ptr [rdi + 4*rax + 64]"), ({"part": 2, "field": "reg", "value": 3}, "ymm3, ymm1"), ({"part": 0, "field": "L", "value": 0}, "xmm0, xmm1"), ({"part": 2, "bit": 3}, "ymm1, ymm1")):
            self.assertIn(want, engine.change("x86_64", at["code"], **edit)["text"])
        self.assertIn("bad", engine.change("arm64", "00000000", bit=25))
        with self.assertRaisesRegex(engine.Refused, "0 to 63"):
            engine.change("arm64", engine.look("add x0, x1, x2", "arm64")["code"], field="imm6", value=64)

    def test_one_line_can_never_be_a_directive(self):
        for text in ("add x0, x0, x0 %% .include \"/etc/hosts\"", ".include \"/etc/hosts\"", "nop\n.include \"/etc/hosts\"", "nop; .include \"/etc/hosts\""):
            for s in (A64, X64):
                try:
                    self.assertEqual(engine.look(text, s.id)["text"], "nop")
                except engine.Refused as err:
                    self.assertNotIn("localhost", str(err))

    def test_every_form_fits_the_format(self):
        for s in (A64, X64):
            bad, n = engine.check.check(s.head, s.everything(), {o.id: o.ids() for o in (A64, X64) if o is not s})
            self.assertEqual(bad[:5], [])
            self.assertEqual(n["instructions"], len(s.b.pages))
            self.assertGreaterEqual(n["forms"], len(s.b.forms))


class Official(unittest.TestCase):
    """What Arm and Intel say about their own instructions, laid beside LLVM's by cpu/isa/official.py."""

    def test_nearly_every_form_is_found(self):
        for book, n in ((ARM, 7480), (X86, 20493)):
            self.assertEqual(sum("official" in f for f in book.data["forms"]), n)

    def test_arm_names_every_bit_and_agrees_with_llvm(self):
        """Two sources that never saw each other: a feature LLVM asks for is one that Arm lists."""
        same = {"sme": "SME", "sme2": "SME2", "sve2": "SVE2", "lse": "LSE", "mops": "MOPS", "fp8": "FP8", "lsui": "LSUI", "cssc": "CSSC", "mte": "MTE", "i8mm": "I8MM", "dotprod": "DotProd", "crc": "CRC32", "lse128": "LSE128", "sve2p1": "SVE2p1", "bf16": "BF16"}
        checked = 0
        for f in ARM.data["forms"]:
            o = f.get("official")
            for x in f["ext"] if o else []:
                if isinstance(x, str) and x in same:
                    self.assertRegex(o["needs"], rf"FEAT_\w*{same[x]}", f["op"])
                    checked += 1
            for n, low, width, v in o.get("fixed", []) if o else []:
                self.assertEqual(f["word"] >> low & (1 << width) - 1, v, (f["op"], n))
        self.assertGreater(checked, 1300)
        whole = engine.look("add x0, x1, x2, lsl #3", "arm64")
        self.assertEqual([(f["name"], f["value"]) for f in whole["fields"]], [("sf", 1), ("op", 0), ("S", 0), ("op1", 0), ("shift", 0), ("Rm", 2), ("imm6", 3), ("Rn", 1), ("Rd", 0)])

    def test_flags_one_by_one(self):
        def note(op, id="flags"):
            return next((n for n in X64.form(op).get("notes", []) if n["id"] == id), None)
        self.assertEqual(note("INC32r")["verdict"], "sets OF, SF, ZF, AF and PF")
        self.assertIn("doesn't touch CF", note("INC32r")["say"])
        self.assertIn("clears", note("AND32rr")["say"])
        self.assertIn("AF undefined", note("AND32rr")["say"])
        self.assertIn("By more", note("SHL32ri")["say"])
        self.assertIsNone(note("LEA64r"))
        self.assertIsNone(note("ADD32rr_NF"))
        for f in X86.data["forms"]:             # LLVM and XED agree on which plain instructions write the flags at all
            if f.get("enc") == "legacy" and f.get("official") and f["m"] in ("add", "sub", "and", "or", "xor", "cmp", "test", "inc", "dec", "neg", "not", "mov", "lea", "mul", "imul"):
                wrote = any(k != "reads" for _, g in f["official"].get("flags", []) for k in g)
                self.assertEqual(wrote, "EFLAGS" in f["writes"], f["op"])

    def test_privilege_and_corrected_extensions(self):
        self.assertIn("privileged", X64.facts("MOV64cr")["acts"])
        self.assertNotIn("privileged", X64.facts("ADD32rr")["acts"])
        for op, want in (("PEXTRWmri", ["sse4.1"]), ("CMPCCXADDmr32_EVEX", ["apx", "cmpccxadd"]), ("SFENCE", ["sse"])):
            self.assertEqual(X86.forms[op]["ext"], want)


class Times(unittest.TestCase):
    def setUp(self):
        self.saved = json.loads((atlas.DATA / "timing/apple_m3.json").read_text())
        theirs = ROOT / "perf/backends/cpu/costs/apple_m3.json"        # the CPU profiler's calibration, or the copy of it kept here until that is merged
        self.costs = json.loads((theirs if theirs.exists() else HERE / "costs_apple_m3.json").read_text())

    def test_agree_with_the_profilers_own_calibration(self):
        self.assertEqual([x for x in measure.against(self.saved["forms"], self.costs) if not x[-1]], [])

    def test_planted_wrong_times_are_caught(self):
        for op, what in (("FADDDrr", "lat"), ("SDIVXr", "lat"), ("LDRXui", "lat"), ("FDIVDrr", "each"), ("ADDXri", "each")):
            planted = copy.deepcopy(self.saved["forms"])
            if what == "lat":
                for x in planted[op]["lat"]:
                    x["P"][0] *= 1.4
            else:
                planted[op]["each"]["P"][0] *= 1.5
            self.assertEqual([(x[0], x[1]) for x in measure.against(planted, self.costs) if not x[-1]], [(op, what)])
            self.assertTrue(all(x[0] == op for x in measure.compare(self.saved["forms"], planted)))
            self.assertTrue(measure.compare(self.saved["forms"], planted))

    def test_only_a_running_grade_is_waited_for(self):
        for command, want in (("/usr/bin/python3 perf/check.py cpu --grade", True), ("/opt/Python.app/Contents/MacOS/Python -I /Users/a b/perf/check.py cpu --grade", True),
                              ("/opt/Python.app/Contents/MacOS/Python /a b/queue.py python3 /c/perf/check.py cpu --grade", False), ("/bin/zsh -c python3 perf/check.py cpu --grade", False),
                              ("/usr/bin/python3 perf/check.py cpu", False), ("vim perf/check.py --grade", False)):
            with unittest.mock.patch.object(measure.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "/sbin/launchd\n" + command + "\n")):
                self.assertEqual(measure.busy(), want, command)

    def test_a_second_run_finds_the_same(self):
        """A few forms timed again now. Skipped on another chip."""
        if measure.chip() != self.saved["chip"]:
            self.skipTest("this isn't an " + self.saved["chip"])
        forms = [ARM.forms[x] for x in ("ADDXri", "MADDXrrr", "FADDv4f32", "SDIVWr", "EXTv16i8")]
        forms += measure.variants(ARM.forms["ADDXrs"])
        got = measure.settled(forms, cores="P", say=lambda *_: None)["forms"]
        self.assertEqual([x for x in measure.compare(self.saved["forms"], got) if x[2] == "P"], [])
        self.assertGreater(sum(bool(v.get("lat")) for v in got.values()), 4)

    def test_every_missing_time_has_a_reason(self):
        for op, m in self.saved["forms"].items():
            self.assertIn(op.split(":")[0], ARM.forms)
            self.assertTrue("why" in m or m["each"] or m["lat"], op)
        runs = {f["op"] for f in ARM.data["forms"] if measure.runs(f, set(atlas.measure.APPLE) - {"sme", "sme2", "cssc", "hbc", "wfxt", "mte", "mops", "rcpc3", "cmpbr", "fp8", "sme2p1", "sme-f64f64", "sme-i16i64"} | measure.ALWAYS)}
        self.assertEqual(runs - set(self.saved["forms"]), set())

    def test_no_x86_time_is_called_a_measurement(self):
        for op in ("VFMADD231PSYr", "ADD32rr", "IDIV64r"):
            f = engine.form("x86_64", op)
            self.assertEqual({t["source"] for t in f["times"] if t.get("value") is not None}, {"modelled"})
            self.assertEqual({b["source"] for b in f["brief"]}, {"modelled"})
            self.assertIn("translate", next(t["why"] for t in f["times"] if t.get("why")))

    def test_a_shift_is_timed_apart(self):
        plain, shifted = engine.look("add x0, x1, x2", "arm64"), engine.look("add x0, x1, x2, lsl #4", "arm64")
        self.assertEqual((plain["form"], shifted["form"]), ("ADDXrs:plain", "ADDXrs"))
        late = lambda x: A64.facts(x["form"])["brief"][0]  # noqa: E731
        self.assertEqual((late(plain)["source"], late(shifted)["source"]), ("measured", "measured"))
        self.assertLess(late(plain)["latency"], late(shifted)["latency"] - 0.5)

    def test_a_search_by_time_uses_one_source(self):
        """An ARM form with only LLVM's number never counts as slow in a search that goes by measurements."""
        got = engine.find("latency>4", "arm64", 2000)
        self.assertEqual(got["times_from"], {"arm64": "measured"})
        for h in got["hits"]:
            self.assertEqual(h["brief"][0]["source"], "measured", h["id"])

    def mca(self, book, cpu, fs):
        """The forms llvm-mca can take and what it says of each. LLVM 23 crashes on a few instructions, so a listing that fails is halved until they are out."""
        r = subprocess.run([str(LLVM / "llvm-mca"), "-mtriple=" + ("arm64-apple-macosx13" if book is ARM else "x86_64-linux-gnu"), "-mcpu=" + cpu, "-instruction-tables", "-instruction-info", "-iterations=1", "--json"],
                           input=(".intel_syntax noprefix\n" if book is X86 else "") + "\n".join(f["text"] for f in fs), capture_output=True, text=True, timeout=30)
        if not r.returncode:
            return fs, json.loads(r.stdout)["CodeRegions"][0]["InstructionInfoView"]["InstructionList"]
        if len(fs) == 1:
            return [], []
        (a, x), (b, y) = self.mca(book, cpu, fs[:len(fs) // 2]), self.mca(book, cpu, fs[len(fs) // 2:])
        return a + b, x + y

    def test_llvms_tables_are_read_as_llvm_mca_reads_them(self):
        for book in (ARM, X86):
            for cpu in book.data["chips"]:
                fs = [f for f in book.data["forms"] if exact(f) and f["t"].get(cpu) is not None and book.data["timings"][f["t"][cpu]] and book.data["timings"][f["t"][cpu]][0] >= 0 and "{evex}" not in f["text"]]
                fs = random.Random(5).sample(fs, 120)
                fs, info = self.mca(book, cpu, fs)
                self.assertGreater(len(fs), 115, cpu)
                self.assertEqual(len(info), len(fs), cpu)
                for f, x in zip(fs, info):
                    lat, each, uops, *_ = book.data["timings"][f["t"][cpu]]
                    self.assertEqual((x["Latency"], x["NumMicroOpcodes"], round(x.get("RThroughput") or 0, 2)), (lat, uops, round(each or 0, 2)), (cpu, f["op"]))


class Finding(unittest.TestCase):
    def names(self, q, *a):
        return [h["id"] for h in engine.find(q, *a)["hits"]]

    def test_by_name_meaning_and_property(self):
        self.assertEqual(self.names("fmla")[0], "fmla")
        self.assertEqual(set(self.names("popcount")[:3]), {"popcnt", "cnt"} | set(self.names("popcount")[:3]) & {"vpopcntb", "vpopcntd", "vpopcntq", "vpopcntw"})
        self.assertIn("ror", self.names("rotate right")[:2])
        self.assertEqual(self.names("vfmaq_f32")[0], "fmla")
        self.assertEqual(self.names("jne")[0], "jcc")
        self.assertEqual(self.names("addl", "x86")[0], "add")
        self.assertIn("sdiv", engine.find("sdivv")["near"])

    def test_every_hit_has_the_property(self):
        for q, holds in (("reads flags", lambda b, f: {"NZCV", "EFLAGS"} & set(f["reads"])), ("needs avx512 compare", lambda b, f: any("avx512" in str(x) for x in f["ext"])), ("more than 4 cycles on this mac", lambda b, f: max(atlas.main_latency(m) or atlas.main_latency(m, atmost=True)) > 4 if (m := next((m for m in atlas.measured(f, b.arch) if "lat" in m), None)) else False)):
            got = engine.find(q, None, 500)
            if not atlas.have() and "mac" in q:
                continue
            self.assertGreater(got["total"], 10, q)
            for h in got["hits"]:
                s = engine.one(h["set"])
                self.assertTrue(holds(s.b, s.raw(h["form"])), (q, h["id"], h["form"]))

    def test_a_search_is_quick(self):
        import time
        engine.find("reads flags")
        t = time.process_time()
        for q in ("a", "add", "multiply", "reads flags", "kind:load"):
            engine.find(q)
        self.assertLess((time.process_time() - t) / 5, 0.25)

    def test_every_page_and_alias_opens(self):
        for a in atlas.ARCHES:
            b = atlas.book(a)
            for name, p in b.pages.items():
                self.assertTrue(p["say"], name)
                self.assertEqual(atlas.resolve(a, name), name)
            for name in random.Random(1).sample(sorted(b.pages), 60):
                doc = engine.page(a, name)
                self.assertTrue(all(engine.one(a).of(f["id"]) == name for f in doc["forms"]))
        for rule, names in atlas.FAMILIES:
            self.assertTrue(any(rule.match(n) for n in ARM.pages), rule.pattern)
            for n in names:
                self.assertTrue(atlas.resolve("x86_64", n), n)
        for x, y in atlas.PAIRS:
            self.assertTrue(atlas.resolve("arm64", x) and atlas.resolve("x86_64", y), (x, y))

    def test_a_better_source_can_be_laid_over(self):
        """The file a machine-readable manual would be turned into. It adds words and fields; it can't take a form away or change a time."""
        data = {"arch": "arm64", "pages": {"add": {"say": "old", "kind": "x", "n": 1}}, "forms": [{"op": "ADDXri", "ext": [], "fields": [], "t": {"apple-m3": 0}}]}
        atlas.overlay(data, {"arch": "arm64", "source": "A made-up manual", "pages": {"add": {"say": "new", "n": 9}, "nope": {"say": "x"}}, "forms": {"ADDXri": {"ext": ["neon"], "t": {}}, "NOPE": {}}})
        self.assertEqual(data["pages"], {"add": {"say": "new", "kind": "x", "n": 1, "source": "A made-up manual"}})
        self.assertEqual(data["forms"], [{"op": "ADDXri", "ext": ["neon"], "fields": [], "t": {"apple-m3": 0}, "source": "A made-up manual"}])
        with self.assertRaises(engine.Refused):
            atlas.overlay(data, {"arch": "x86_64", "source": "x"})


class Outside(unittest.TestCase):
    def test_terminal(self):
        run = lambda *a: subprocess.run([sys.executable, str(ROOT / "explorer.py"), "isa", *a], capture_output=True, text=True, cwd=ROOT)  # noqa: E731
        r = run("fmla v0.4s, v1.4s, v2.4s")
        for word in ("4e22cc20", "Rm", "Modelled", "Source that becomes it"):
            self.assertIn(word, r.stdout)
        got = json.loads(run("--json", "--short", "4e22cc20").stdout)
        self.assertEqual((got["is"], got["form"], got["whole"]["text"]), ("line", "FMLAv4f32", "fmla v0.4s, v1.4s, v2.4s"))
        r = run("frobnicate x0, x1")
        self.assertNotIn("Traceback", r.stdout + r.stderr)

    def test_a_source_line_leads_to_its_instructions(self):
        got = engine.listing(ROOT / "cpu/examples/saxpy.c", [(14, None)])
        self.assertIn("fmla", [x["id"] for x in got["lines"][0]["rows"]])

    def test_every_instruction_in_the_explorers_examples_opens(self):
        """What the CPU explorer's listing links to: each line, labels and all, has a page. One assembler run a line, so a sample."""
        import core
        for target, arch in (("arm-native", "arm64"), ("x86-v3", "x86_64")):
            lines = {" ".join(r["text"].split()) for f in sorted((ROOT / "cpu/examples").glob("*.c")) for r in core.compile_kernel(f.read_text(), "clang" if "clang" in core.tools()["compilers"] else "apple-clang", target)["rows"] if "text" in r}
            some = random.Random(2).sample(sorted(lines), min(90, len(lines)))
            with concurrent.futures.ThreadPoolExecutor(4) as pool:
                for line, got in zip(some, pool.map(lambda x: engine.look(x, arch), some)):
                    self.assertTrue(got.get("id"), (arch, line))

    def test_the_agents_server_names_no_cpu(self):
        """perf/mcp.py asks the shared atlas, which finds every set itself."""
        self.assertNotRegex((ROOT / "perf/mcp.py").read_text(), r"(?i)\barm64|x86|aarch64|cpu/isa")
        ask = [{"method": "initialize", "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}}, {"method": "tools/call", "params": {"name": "instruction", "arguments": {"what": "add x0, x1, x2"}}},
               {"method": "tools/call", "params": {"name": "find_instructions", "arguments": {"query": "rotate right", "limit": 3}}}, {"method": "tools/call", "params": {"name": "instruction", "arguments": {}}}]
        p = subprocess.Popen([sys.executable, str(ROOT / "perf/mcp.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        try:
            for i, a in enumerate(ask):
                p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": i, **a}) + "\n")
            p.stdin.flush()
            got = {x["id"]: x["result"] for x in (json.loads(p.stdout.readline()) for _ in ask)}
        finally:
            p.stdin.close()
            p.wait(20)
            p.stdout.close()
        one = json.loads(got[1]["content"][0]["text"])
        self.assertEqual((one["form"], one["id"]), ("ADDXrs:plain", "add"))
        self.assertIn("not a measurement", one["whole"]["reading"])
        self.assertEqual({t["source"] for t in one["whole"]["times"]}, {"measured"})
        self.assertEqual(len(json.loads(got[2]["content"][0]["text"])["hits"]), 3)
        self.assertTrue(got[3]["isError"])


class Page(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import server
        cls.httpd, cls.key = server.make(0)
        cls.url = f"http://127.0.0.1:{cls.httpd.server_port}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()

    def call(self, name, body, key=None):
        r = urllib.request.Request(f"{self.url}/atlas/api/{name}", json.dumps(body).encode(), {"X-Explorer-Key": key or self.key})
        try:
            with urllib.request.urlopen(r) as got:
                return got.status, json.load(got)
        except urllib.error.HTTPError as err:
            with err:
                return err.code, json.load(err)

    def test_calls(self):
        self.assertEqual(self.call("find", {"q": "fmla"})[1]["hits"][0]["id"], "fmla")
        self.assertEqual(self.call("change", {"set": "arm64", "code": "2000028b", "bit": 30})[1]["text"], "sub x0, x1, x2")
        for name, body in (("change", {"set": "arm64", "code": "zz"}), ("change", {"set": "arm64", "code": "2000028b", "bit": 99}), ("change", {"set": "x86_64", "code": "90", "part": 7, "field": "value", "value": 1}), ("page", {"set": "arm64", "id": "nope"}), ("find", {"q": 3}), ("look", {"text": "x" * 999}), ("change", {"set": "arm64"}), ("form", {"set": "nope", "id": "x"})):
            code, got = self.call(name, body)
            self.assertEqual(code, 422, (name, body, got))
        self.assertEqual(self.call("find", {"q": "a"}, "wrong")[0], 403)
        with urllib.request.urlopen(f"{self.url}/atlas/arm64/b.cond") as got:                 # a link to an instruction is the page itself
            self.assertIn(b"isa.js", got.read())

    @unittest.skipUnless(CHROME and shutil.which("node"), "needs Chrome and node")
    def test_main_paths_in_a_browser(self):
        with tempfile.TemporaryDirectory(prefix="isa-page-") as tmp:
            r = subprocess.run(["node", str(HERE / "page.mjs"), CHROME, self.url, tmp], capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


if __name__ == "__main__":
    unittest.main()
