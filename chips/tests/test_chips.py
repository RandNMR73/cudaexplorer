"""python3 -m unittest chips/tests/test_chips.py    no measuring needs a quiet Mac here; the page is tried in a headless Chrome when there is one."""
import copy
import importlib.util
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    sys.modules[name] = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sys.modules[name])
    return sys.modules[name]


cli = load("chips_cli", ROOT / "chips/cli.py")
check = load("chips_check", ROOT / "chips/check.py")
ask, book = cli.ask, cli.book
sys.modules["cli"] = cli                     # measure_mac.py asks for it by this name
mac = load("chips_measure_mac", ROOT / "chips/measure_mac.py")
del sys.modules["cli"]
TOY = json.loads((Path(__file__).parent / "toy_one.json").read_text())
CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


# chips filled in from what others published, each with the pages (part of the address) that are about another chip with the same core
PUBLISHED = {
    "zen3": (), "zen4": (), "zen5": ("strix-point",), "neoverse-v2": ("graviton-4",),
    "neoverse-n1": (), "neoverse-n2": ("a710-winning", "correction-for-a710"), "neoverse-v1": ("graviton",),
    "sapphire-rapids": ("popping-the-hood-on-golden-cove", "wiki/Golden_Cove", "355308-051", "intel-golden-cove", "AlderLake", "jia.je/cpu"),
    "granite-rapids": ("MeteorLake", "intels-redwood-cove", "strix-point", "lion-cove", "wiki/Lion_Cove", "355308-051", "X86SchedSapphireRapids")}
# the same for cores that core.py has no timing table for
WITHOUT_A_TABLE = {"neoverse-v3": (), "golden-cove": (), "lion-cove": (), "skymont": (), "cortex-x925": ("inside-nvidia-gb10",)}
# the same for chips that LLVM has no model of, so that the simulator can't name them
NO_MODEL = {"apple_m1": ("core-to-core-latency",), "apple_m2": ("Vol8%20Updates", "Jonathan_Zhou"), "apple_m4": ("2606.27098",)}


class Facts(unittest.TestCase):
    def test_every_file_here_keeps_to_the_format(self):
        self.assertEqual({f.name: check.check(json.loads(f.read_text()), f.stem) for f in book.files()}, {f.name: [] for f in book.files()})

    def test_no_page_calls_unknown_what_another_file_here_knows(self):
        self.assertEqual({f.stem: mac.elsewhere.contradictions(json.loads(f.read_text())) for f in book.files()}, {f.stem: [] for f in book.files()})

    def test_such_a_contradiction_is_found_and_filled(self):
        doc = json.loads((ROOT / "chips/apple_m3.json").read_text())
        fact = next(f for f in doc["facts"] if (f["unit"], f["name"]) == ("e_window", "Adds that fit"))
        was = dict(fact)
        fact.update(value=None, kind="unknown", note="Too busy.")
        self.assertEqual(len(mac.elsewhere.contradictions(doc)), 1)
        mac.elsewhere.fill(doc)
        self.assertEqual(fact, was)
        fact["value"] += 1                                  # measured again over there, and not copied
        self.assertEqual(len(mac.elsewhere.contradictions(doc)), 1)

    def test_several_cores_at_once(self):
        """Rates add up over the threads, and a sample where one strayed to the other kind of core isn't used."""
        def sample(*each):
            return {"core": "P", "what": "read", "threads": 2, "bytes": 64 << 10, "each": list(each), "when": "2026-12-24", "busy": 3}
        fine, slow, strayed = [4000, 100, 200, 0, 4, 4], [2000, 100, 200, 0, 5, 5], [9000, 100, 200, 50, 6, 6]
        got = mac.elsewhere.bandwidth.answers([sample(fine, fine), sample(fine, slow), sample(fine, strayed)])
        self.assertEqual({k: (v["gbs"], v["low"], v["cycle"], v["n"]) for k, v in got.items()}, {("P", "l1", "read", 2): (80, 60, 20, 2)})

    def test_the_toy_is_good_and_each_planted_fault_is_found(self):
        self.assertEqual(check.check(TOY, "toy_one"), [])

        def broken(change):
            doc = copy.deepcopy(TOY)
            change(doc)
            return " ".join(check.check(doc, "toy_one"))
        self.assertEqual(broken(lambda d: d["facts"][3].update(when="before 2026-12-23")), "")
        lat = next(i for i, f in enumerate(TOY["facts"]) if f["kind"] == "measured")
        hole = next(i for i, f in enumerate(TOY["facts"]) if f["kind"] == "unknown")
        for change, want in [
            (lambda d: d["facts"][lat].update(on="Toy Two"), "must name this chip"),
            (lambda d: d["facts"][lat].pop("spread"), "needs a spread"),
            (lambda d: d["facts"][lat].update(spread=[9, 10]), "value between"),
            (lambda d: d["facts"][lat].update(source=" "), "no source"),
            (lambda d: d["facts"][lat].update(when="soon"), "must be a day"),
            (lambda d: d["facts"][lat].update(kind="guessed"), "kind must be one of"),
            (lambda d: d["facts"][lat].update(unit="nowhere"), "no unit nowhere"),
            (lambda d: d["facts"][lat].update(value=True), "wrong type"),
            (lambda d: d["facts"][hole].pop("note"), "why it isn't known"),
            (lambda d: d["facts"][hole].update(value=0), "goes with the kind unknown"),
            (lambda d: d["facts"].append(d["facts"][lat]), "2 times"),
            (lambda d: d["units"][0].update(parent=d["units"][1]["id"]), "inside itself"),
            (lambda d: d["units"][1].update(parent="gone"), "no unit gone"),
            (lambda d: d["curves"][0]["points"].reverse(), "go up in x"),
            (lambda d: d.update(id="other"), "must agree"),
            (lambda d: d.update(extra=1), "doesn't have"),
            (lambda d: d["memory"][0].update(next="gone"), "no gone for its next"),
            (lambda d: d["memory"][0].update(size=64), "needs a kind and a source"),
            (lambda d: d["memory"][0]["size"].pop("source"), "has no source"),
            (lambda d: d["memory"].append(d["memory"][0]), "there twice"),
            (lambda d: d["pipeline"][1]["size"]["others"][0].pop("on"), "must name this chip"),
            (lambda d: d["pipeline"][1]["size"].update(value=None), "goes with the kind unknown"),
        ]:
            self.assertIn(want, broken(change))

    def test_parts_of_a_chip(self):
        whole = book.part(TOY)
        self.assertEqual(len(whole["facts"]), len(TOY["facts"]))
        self.assertEqual({f["unit"] for f in book.part(TOY, unit="core")["facts"]}, {"core", "l1"})
        self.assertEqual({f["kind"] for f in book.part(TOY, kind="unknown")["facts"]}, {"unknown"})
        self.assertEqual([f["name"] for f in book.part(TOY, words="cache latency")["facts"]], ["Load latency"])
        with self.assertRaisesRegex(book.Refused, "core"):
            book.part(TOY, unit="gone")
        self.assertEqual([x["id"] for x in book.part(TOY, unit="l1d")["memory"]], ["l1d"])
        self.assertEqual([x["id"] for x in book.part(TOY, unit="pipeline")["pipeline"]], ["decode", "rob", "fuse"])
        got = book.part(TOY, kind="unknown")
        self.assertEqual((len(got["memory"]), "size" in got["memory"][0], got["pipeline"]), (1, False, []))
        self.assertEqual([x["id"] for x in book.part(TOY, words="joined")["pipeline"]], ["fuse"])

    def test_one_of_a_unit(self):
        self.assertEqual([cli.amount({"value": 1, "unit_of": u}) for u in ("us", "ns", "cycles", "bytes a cycle", "ways")], ["1 us", "1 ns", "1 cycle", "1 bytes a cycle", "1 way"])

    def test_levels_and_parts_ready_to_show(self):
        got = {s["id"]: s for s in book.sections(TOY)}
        self.assertEqual(list(got), ["+memory", "+pipeline:big", "+pipeline:small", "+work:big"])
        self.assertEqual([(f["value"], f["kind"]) for f in got["+pipeline:big"]["rows"][1]["facts"]], [(100, "documented"), (98, "measured")])
        self.assertEqual(got["+memory"]["rows"][0]["next"], ["Main memory"])
        out = []
        cli.say_chip(TOY, out)
        self.assertIn("    Through in a cycle: at least 4 instructions  [documented]", out)

    def test_a_number_about_another_chip_says_so_beside_it(self):
        sys.path.insert(0, str(ROOT / "cpu"))
        import deepcli
        import pipecli
        out = []
        cli.say_chip(TOY, out)
        self.assertIn("    Latency: 1 cycle  (Toy Two, same core)  [documented]", out)
        self.assertFalse([x for x in out if "(Toy One)" in x])
        seen = 0
        for id in {**PUBLISHED, **WITHOUT_A_TABLE, **NO_MODEL}:
            doc, out = book.find(id)[1], []
            cli.say_chip(doc, out)
            for f in (f for s in book.sections(doc) for r in s["rows"] for f in r["facts"] if book.elsewhere(f, doc["name"])):
                seen += 1
                self.assertTrue(any(f"{cli.amount(f)}  ({f['on']})" in x for x in out), f)
            for p in doc["pipeline"]:
                for f in (f for k, _ in pipecli.VALUES if isinstance(p.get(k), dict) for f in (p[k], *p[k].get("others", [])) if book.elsewhere(f, doc["name"])):
                    self.assertIn(f["on"], pipecli.said(f, doc["name"], False))
                    self.assertIn(f["on"].split(",")[0], pipecli.said(f, doc["name"]))
            for m in doc["memory"]:
                for k in (k for k, f in m.items() if isinstance(f, dict) and book.elsewhere(f, doc["name"])):
                    self.assertIn(m[k]["on"].split(",")[0], deepcli.said(m, k, chip=doc["name"]))
        self.assertGreater(seen, 60)

    def test_a_number_measured_elsewhere_names_the_chip(self):
        def values(x, at):
            if isinstance(x, dict) and "source" in x and x.get("value") is not None:
                yield at, x
            for k, v in x.items() if isinstance(x, dict) else enumerate(x) if isinstance(x, list) else ():
                yield from values(v, f"{at} {v['id'] if isinstance(v, dict) and 'id' in v else k}")
        for id, pages in {**PUBLISHED, **WITHOUT_A_TABLE, **NO_MODEL}.items():
            doc = book.find(id)[1]
            for at, v in values({k: doc[k] for k in ("memory", "pipeline", "work")}, id):
                with self.subTest(at):
                    if v["unit"] != "core" and any(p in v["source"] for p in pages):
                        self.assertTrue(v.get("on"), f"{v['source']} is about another chip")
                    if v["unit"] == "ns":
                        self.assertTrue(v.get("on"), "a time belongs to one machine")
                    self.assertFalse(not v.get("on") and re.search(r"(?i)\b(measured on|they measured an?|given for the) (?!this)", v.get("note") or ""), v.get("note"))

    def test_the_close_up_view_finds_the_chip_by_its_name(self):
        sys.path.insert(0, str(ROOT / "cpu"))
        import core
        labels = [m["label"] for ms in core.MODELS.values() for m in ms]
        for id in PUBLISHED:                                    # file() in cpu/web/deep.js: the name is the model's label, or ends with it
            name = book.find(id)[1]["name"]
            self.assertEqual(len([x for x in labels if name == x or name.endswith(" " + x)]), 1, name)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_page_has_the_same_rule_for_another_chip(self):
        rule = "\n".join(x for x in (ROOT / "cpu/web/shell.js").read_text().splitlines() if "const elsewhere = " in x or "const isChip = " in x)
        cases = [({}, "Toy One"), ({"on": "Toy One"}, "Toy One"), ({"on": "the toy one, warm"}, "Toy One"), ({"on": "Toy Two, same core"}, "Toy One"), ({"on": None}, "Toy One"),
                 ({"on": "Toy One Pro"}, "Toy One"), ({"on": "Toy One 80GB"}, "Toy One"), ({"on": "Toy One4"}, "Toy One"), ({"on": "MyToy One"}, "Toy One"),
                 ({"on": "Toy One in this Mac"}, "Toy One"), ({"on": "Toy One (warm)"}, "Toy One")]
        self.assertEqual([bool(book.elsewhere(f, n)) for f, n in cases], [False, False, False, True, False, True, True, True, True, False, False])
        r = subprocess.run(["node", "-e", rule + f"console.log(JSON.stringify({json.dumps(cases)}.map(([f, n]) => [elsewhere(f, n), elsewhere(f, n, true)])))"], capture_output=True, text=True)
        self.assertEqual(json.loads(r.stdout), [[book.elsewhere(f, n), book.elsewhere(f, n, True)] for f, n in cases], r.stderr)

    def test_other_folders_add_to_a_chip(self):
        with tempfile.TemporaryDirectory() as tmp:
            for d in ("chips", "cache/chips"):
                Path(tmp, d).mkdir(parents=True)
            shutil.copy(Path(__file__).parent / "toy_one.json", Path(tmp, "chips"))
            Path(tmp, "chips/die-toy.json").write_text(json.dumps({**TOY, "id": "die-toy", "name": "Toy die", "die": "nothing here"}))
            Path(tmp, "cache/chips/toy-one.json").write_text(json.dumps({"id": "toy-one", "memory": [{"id": "l1d", "name": "Renamed"}, {"id": "l2", "name": "Second cache"}]}))
            was, book.HERE = book.HERE, Path(tmp, "chips")
            try:
                id, doc = book.find("toy_one")
                self.assertEqual([(x["id"], x["name"], "size" in x) for x in doc["memory"]], [("l1d", "Renamed", True), ("ram", "Main memory", True), ("l2", "Second cache", False)])
                self.assertEqual(book.family(id, doc)["die"]["id"], "die-toy")
                self.assertEqual([c["id"] for c in book.family("die-toy", book.find("die-toy")[1])["made_from_it"]], ["toy_one"])
            finally:
                book.HERE = was

    def test_a_number_that_a_level_states_too_is_that_levels_number(self):
        """One value for one thing: the CPU page shows the level's, so this page does too, and says what the other way of asking gave."""
        levels = {"l2": {"id": "l2", "latency": {"value": 17.5, "unit": "cycles", "kind": "measured", "source": "one", "note": "A chain of loads."}}}
        got = book.settled({"name": "Latency", "kind": "measured", "value": 18.84, "source": "two", "note": "Another chain.", "level": "l2.latency", "unit": "p_l2"}, levels)
        self.assertEqual((got["value"], got["source"], got["unit"]), (17.5, "one", "p_l2"))
        self.assertIn("Asked another way it was 18.84", got["note"])
        same = {"name": "Latency", "kind": "measured", "value": 18.84, "source": "two", "level": "l3.latency"}
        self.assertEqual(book.settled(same, levels), same)
        this = book.find("apple_m3")[1]
        for f in this["facts"]:
            if f.get("level"):
                level, field = f["level"].split(".")
                self.assertEqual(f["value"], next(m for m in this["memory"] if m["id"] == level)[field]["value"], f["name"])

    def test_the_list_counts_all_facts_and_puts_a_die_beside_its_chip(self):
        got = book.listing()["chips"]
        order = [c["id"] for c in got]
        for c in got:
            if c.get("die_of"):
                self.assertIn(order[order.index(c["id"]) - 1], {x for x in order if book.find(x)[1].get("die") == c["id"]} | {x["id"] for x in got if x.get("die_of")}, c["id"])
        for name in ("sapphire-rapids", "zen4", "neoverse-v2"):         # their numbers are in their levels and core, not in `facts`
            c = next(x for x in got if x["id"] == name)
            self.assertGreater(sum(c["facts"].values()), 50, c)

    def test_values_checked_against_the_makers_own_pages(self):
        level = lambda chip, id, field: next(m for m in json.loads((ROOT / f"chips/{chip}.json").read_text())["memory"] if m["id"] == id)[field]   # noqa: E731
        intel = level("sapphire-rapids", "dtlb", "size")
        self.assertEqual((intel["value"], intel["kind"]), (96, "documented"))         # Intel's optimization manual, page 2-15
        self.assertIn("intel.com", intel["source"])
        self.assertIn("64", intel["note"])                                            # and what the chip itself answers is said
        self.assertIn('"value": 6144', (ROOT / "chips/die-gh100.json").read_text())   # bits, for the H200's six stacks

    def test_the_highest_clock_is_read_from_macos(self):
        """The table is pairs of 32-bit numbers, a clock and a voltage: in Hz up to the M3, in kHz from the M4 on. This answer of ioreg is made up."""
        def said(name, *clocks):
            return f'"other" = "text"\n"{name}" = <{b"".join(struct.pack("<II", f, 800) for f in clocks).hex()}>\n'
        for core, name in mac.CLOCKS.items():
            self.assertEqual(mac.highest_clock(core, said(name, 1_000_000_000, 2_748_000_000)), (2.748, name))
            self.assertEqual(mac.highest_clock(core, said(name, 1_000_000, 4_512_000)), (4.512, name))
            self.assertEqual(mac.highest_clock(core, said("another", 1_000_000_000)), (None, name))

    def test_one_bad_file_leaves_the_others(self):
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copy(Path(__file__).parent / "toy_one.json", tmp)
            Path(tmp, "bad.json").write_text("{")
            was, book.HERE = book.HERE, Path(tmp)
            try:
                got = book.listing()
                self.assertEqual(([c["id"] for c in got["chips"]], list(got["broken"])), (["toy_one"], ["bad.json"]))
                self.assertEqual(book.find("Toy One")[0], "toy_one")
                with self.assertRaisesRegex(book.Refused, "can't be read"):
                    book.find("bad")
            finally:
                book.HERE = was


class Steps(unittest.TestCase):
    """Where a curve steps up, on curves made here with the step in a known place."""
    def curve(self, f):
        return [{"x": x, "cycles": f(x), "steady": True} for x in range(20, 400, 10)]

    def test_a_step_is_found_where_it_was_put(self):
        self.assertEqual(mac.step(self.curve(lambda x: (400 if x <= 200 else 800) + x / 4 + x % 30)), (205, 200, 210))
        self.assertEqual(mac.step(self.curve(lambda x: 1500 if x == 300 else 400 if x <= 200 else 800))[1:], (200, 210))        # a lone spike isn't the step
        self.assertIsNone(mac.step(self.curve(lambda x: 400 + x)))
        self.assertIsNone(mac.step(self.curve(lambda x: 400 if x <= 100 else 700 if x <= 250 else 1200)))       # two steps: neither is the answer

    def test_leaving_the_floor(self):
        self.assertEqual(mac.leaves(self.curve(lambda x: 4 if x <= 160 else min(26, 4 + (x - 160) / 5))), (165, 160, 170))
        self.assertEqual(mac.leaves(self.curve(lambda x: 9 if x == 50 else 4 if x <= 160 else 20))[1:], (160, 170))
        self.assertIsNone(mac.leaves(self.curve(lambda x: 4)))


class Questions(unittest.TestCase):
    def test_ranges(self):
        self.assertEqual(ask.values("1,2,4"), [1, 2, 4])
        self.assertEqual(ask.values("16K..64K"), [16384, 24576, 32768, 49152, 65536])
        self.assertEqual(ask.values("100..200:50"), [100, 150, 200])
        self.assertEqual(ask.values("0..2:1"), [0, 1, 2])
        for bad in ("8..4", "1..9999:1", "x", "1..5:0", "-3"):
            with self.assertRaises(ask.Refused, msg=bad):
                ask.values(bad)

    def test_instructions_are_counted_through_repeats(self):
        self.assertEqual(ask.length([".rept 3", "nop", ".rept 2", "nop", ".endr", ".endr", "1:", "add x1, x2, x3"]), 10)
        with self.assertRaises(ask.Refused):
            ask.length([".rept 3", "nop"])

    def test_a_busy_mac_is_not_believed(self):
        mac = {"cores": {"P": {"l1d": 1 << 17}}}
        q = {"points": [{"memory": True, "size": 1 << 26}]}
        good = {"P": {"points": [{"steady": True}] * 4}}
        self.assertEqual(ask.judge(q, good, {"P": 0.1}, {"P": 1.0}, mac), ([], []))
        self.assertTrue(ask.judge(q, good, {"P": 0.9}, {"P": 1.0}, mac)[0])
        self.assertTrue(ask.judge(q, good, {"P": 0.4}, {"P": 1.0}, mac)[1])
        self.assertEqual(ask.judge({"points": [{"memory": True, "size": 16384}]}, good, {"P": 0.9}, {"P": 1.0}, mac), ([], []))
        self.assertTrue(ask.judge(q, good, {"P": 0.1}, {"P": 1.4}, mac)[0])
        self.assertTrue(ask.judge(q, {"P": {"points": [{"steady": False}] * 3 + [{"steady": True}]}}, {"P": 0.1}, {"P": 1.0}, mac)[0])

    def test_the_lowest_answer_two_rounds_agree_on_counts(self):
        self.assertFalse(ask.settle([[1, 1, 1, 1], [2, 2, 2, 2]])[1])
        self.assertEqual(ask.settle([[2] * 7, [1] * 7, [1] * 6 + [5], [1.5, 3, 4, 9]]), ([1] * 13 + [5], True))
        self.assertFalse(ask.settle([[1, 2, 3, 4], [1, 2, 3, 4]])[1])

    @unittest.skipUnless(ask.here(), "needs an Apple silicon Mac")
    def test_what_is_refused_says_why(self):
        for k, want in [({"code": ""}, "Give the instructions"), ({"code": "add x16, x1, x2"}, "x16 is taken"), ({"code": "str x1, [sp]"}, "sp is taken"), ({"code": "svc #0"}, "isn't allowed"),
                        ({"code": "add x4, x4, #{n}"}, "has no value"), ({"code": "nop", "sweep": "n=1,2"}, "changes nothing"), ({"code": "nop", "sweep": "n"}, "name=values"),
                        ({"code": "nop", "size": "16K..64K", "step": "128,256"}, "one thing at a time"), ({"code": "addd x4, x5, x6"}, "assembler said"), ({"code": "nop", "copies": "x"}, "whole number"),
                        ({"code": "nop", "size": "8G"}, "to 256M")]:
            with self.assertRaisesRegex(cli.Refused, want, msg=str(k)):
                cli.API["ask"](k)

    @unittest.skipUnless(ask.here(), "needs an Apple silicon Mac")
    def test_known_costs_come_out(self):
        """On any Apple core an add takes 1 cycle and a double-precision multiply 4 on performance cores. These hold on a busy Mac too."""
        got = cli.API["ask"]({"code": "add x4, x4, x5", "cores": "P", "anyway": True})
        self.assertAlmostEqual(got["cores"]["P"]["points"][0]["cycles"], 1, delta=0.05)
        self.assertEqual(got["kind"], "measured")
        got = cli.API["ask"]({"code": "fmul d0, d0, d1", "cores": "P", "anyway": True})
        self.assertAlmostEqual(got["cores"]["P"]["points"][0]["cycles"], 4, delta=0.2)
        got = cli.API["ask"]({"code": ".rept {n}\nadd x4, x4, x5\n.endr", "sweep": "n=10..30:10", "copies": 4, "cores": "P", "anyway": True})
        for p in got["cores"]["P"]["points"]:
            self.assertAlmostEqual(p["cycles"], p["x"], delta=0.05 * p["x"])
        with self.assertRaisesRegex(cli.Refused, "crashed"):
            cli.API["ask"]({"code": "ldr x4, [x5]", "cores": "P"})

    @unittest.skipUnless(ask.here(), "needs an Apple silicon Mac")
    def test_the_command_it_gives_asks_the_same(self):
        q = ask.question("add x4, x4, #{n}", "mov x4, #1", {"name": "n", "values": "0..64:8"}, None, None, 4, "P", {})
        import shlex
        words = shlex.split(ask.again(q))[3:]
        self.assertEqual(words, ["add x4, x4, #{n}", "--setup", "mov x4, #1", "--sweep", "n=0..64:8", "--copies", "4", "--cores", "P"])


class Terminal(unittest.TestCase):
    def run_it(self, *argv):
        r = subprocess.run([sys.executable, str(ROOT / "explorer.py"), *argv], capture_output=True, text=True)
        return r.returncode, r.stdout, r.stderr

    def test_chips(self):
        code, out, _ = self.run_it("chips", "--json")
        self.assertEqual((code, json.loads(out)["broken"]), (0, {}))
        first = json.loads(out)["chips"][0]["id"]
        self.assertIn("[", self.run_it("chips", first)[1])
        self.assertIn("There is no chip nothing_like_it", self.run_it("chips", "nothing_like_it")[2])


@unittest.skipUnless(Path(CHROME).exists() and shutil.which("node"), "needs Chrome and node")
class Page(unittest.TestCase):
    def test_the_page(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["KERNEL_EXPLORER_HOME"] = tmp + "/home"
            shutil.copy(Path(__file__).parent / "toy_one.json", tmp)
            Path(tmp, "die-toy.json").write_text(json.dumps({k: v for k, v in TOY.items() if k not in ("memory", "pipeline", "work", "cores", "die")} | {"id": "die-toy", "name": "Toy die"}))
            sys.path.insert(0, str(ROOT / "cpu"))
            import server
            server.chips.book.HERE = Path(tmp)
            http, _ = server.make(0)
            threading.Thread(target=http.serve_forever, daemon=True).start()
            try:
                shots = os.environ.get("PICTURES")
                r = subprocess.run(["node", str(Path(__file__).parent / "page.mjs"), CHROME, f"http://127.0.0.1:{http.server_port}", tmp, *([shots] if shots else [])], capture_output=True, text=True, timeout=240)
            finally:
                http.shutdown()
                http.server_close()
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr[-1500:])


if __name__ == "__main__":
    unittest.main()
