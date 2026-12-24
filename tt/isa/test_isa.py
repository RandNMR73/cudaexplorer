"""The atlas's data, checked without ttsim, a card or a network. The last class reads the docs too, when `explorer.py tt-setup` has fetched them."""
import importlib.util
import json
import random
import re
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import build  # noqa: E402
import convert  # noqa: E402
import isa  # noqa: E402
import riscv  # noqa: E402
import rules  # noqa: E402
import ttcore  # noqa: E402
import words  # noqa: E402

FACTS = isa.facts()["instructions"]
CHIPS = ("wh", "bh")


def present():
    return [(c, n, x["chips"][c]) for c in CHIPS for n, x in FACTS.items() if x["chips"][c]]


class Encodings(unittest.TestCase):
    def test_every_form_goes_to_a_word_and_back(self):
        pick = random.Random(1)
        for chip, name, _ in present():
            for i, form in enumerate(isa.fields(chip, name)):
                free = [f for f in form["fields"] if "value" not in f]
                for values in ({}, {f["name"]: (1 << f["width"]) - 1 for f in free}, *({f["name"]: pick.randrange(1 << f["width"]) for f in free} for _ in range(20))):
                    word = isa.encode(chip, name, values, i)
                    self.assertIn((name, i, {f["name"]: values.get(f["name"], 0) for f in free}, 0), isa.decode(chip, word), (chip, name, hex(word)))

    def test_no_two_fields_share_a_bit(self):
        for chip, name, _ in present():
            for form in isa.fields(chip, name):
                self.assertEqual(sum(f["width"] for f in form["fields"]), bin(build.bits(form["fields"])).count("1"), (chip, form["name"]))
                self.assertLess(build.bits(form["fields"]), 1 << 24, (chip, form["name"]))

    def test_a_value_that_does_not_fit_is_refused(self):
        with self.assertRaisesRegex(ValueError, "VA takes 0 to 15"):
            isa.encode("bh", "SFPMAD", {"VA": 16})
        with self.assertRaisesRegex(ValueError, "has no VZ"):
            isa.encode("bh", "SFPMAD", {"VZ": 1})
        with self.assertRaisesRegex(ValueError, "wh has no SFPARECIP"):
            isa.encode("wh", "SFPARECIP", {})

    def test_the_three_sources_give_one_opcode(self):
        for chip, name, x in present():
            said = {f["opcode"] for f in x["encodings"]["docs"]} or set(x["opcodes"])
            self.assertEqual(said, set(x["opcodes"]), (chip, name))
            self.assertNotIn("opcodes differ", " ".join(x["disagree"]), (chip, name))

    def test_tt_metal_puts_its_arguments_where_ttsim_has_fields(self):
        for chip, name, x in present():
            starts = {f["low"] for f in x["encodings"]["ttsim"]}
            macro = {a["low"] for a in x["encodings"]["tt-metal"] or []}
            if starts and macro:
                self.assertLessEqual(starts - macro, {18}, (chip, name))       # tt-metal can't name another thread's address counters


class Claims(unittest.TestCase):
    def test_every_cycle_count_has_a_source(self):
        for name, x in FACTS.items():
            for t in x["timing"]:
                self.assertTrue(t["source"], name)
                self.assertTrue(t["cycles"] or t["per_cycle"], name)
                self.assertRegex(f"{t['cycles'] or 1} {t['per_cycle'] or 1}", r"^[≥≤\d./ or]+$", name)
        for *_, page in riscv.TIMING:
            self.assertTrue(page)

    def test_prose_leaves_cycles_to_the_rules(self):
        # A count in a description would have no source beside it. One cycle for a do-nothing is what the instruction is.
        for name, x in FACTS.items():
            for text in (x["does"] or "", *(n["but"] for n in x["near"])):
                self.assertNotRegex(text, r"\b(\d+|two|three|four|five) cycles", name)
            for r in x["rules"]:
                self.assertTrue(r["source"], name)

    def test_what_is_not_documented_says_so(self):
        for name in words.UNDOCUMENTED | words.QUASAR_ONLY:
            self.assertEqual((FACTS[name]["does"], FACTS[name]["page"], FACTS[name]["timing"]), (None, None, []), name)
        for name in words.WORDS:
            self.assertTrue(FACTS[name]["does"] and FACTS[name]["page"] and FACTS[name]["unit"], name)

    def test_every_instruction_of_ttsim_has_a_page_and_a_verdict(self):
        audit = ttcore.audit()["chips"]
        for chip in CHIPS:
            covered = {f"RMWCIB{i}" for i in range(4)} | {x["chips"][chip]["ttsim"]["as"] for x in FACTS.values() if x["chips"][chip]}
            self.assertEqual(set(audit[chip]), covered)
        for chip, name, x in present():
            self.assertEqual(x["ttsim"]["state"], audit[chip][x["ttsim"]["as"]]["state"], f"{chip} {name}: run tt/isa/build.py again")

    def test_the_rules_agree_with_the_hazard_checker(self):
        import hazards
        two = {c: {n for ops, on, effect, _, page, _ in rules.RULES if page == "SFPMAD" and c in on for n in ops.split() if set(ops.split()) >= {"SFPMAD", "SFPMUL"}} for c in CHIPS}
        self.assertEqual(two, {"wh": hazards.LATE, "bh": hazards.LATE_BLACKHOLE})

    def test_the_pins_are_the_explorers(self):
        self.assertEqual((isa.facts()["ttsim"], isa.facts()["docs"], isa.facts()["tt_metal"]), (ttcore.TTSIM, ttcore.DOCS, build.METAL))


class Shared(unittest.TestCase):
    """The same facts in the shared atlas's format."""
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("isa_engine", HERE.parents[1] / "isa/engine.py")
        cls.engine = sys.modules["isa_engine"] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.engine)
        cls.set = cls.engine.Set(json.loads((HERE / "tensix.isa.json").read_text()))
        cls.cores = cls.engine.Set(json.loads((HERE / "riscv.isa.json").read_text()))

    def test_the_files_are_what_the_facts_make(self):
        for s, made in ((self.set, convert.tensix(isa.facts())), (self.cores, convert.cores())):
            self.assertEqual({**s.head, "instructions": list(s.everything())}, json.loads(json.dumps(made)), f"{s.id}: run tt/isa/convert.py again")

    def test_nothing_is_wrong_with_them(self):
        for s in (self.set, self.cores):
            self.assertEqual(self.engine.check.check(s.head, s.everything())[0], [])

    def test_a_listed_word_opens_on_a_form_of_its_own_chip_that_reads_it_alike(self):
        pick = random.Random(2)
        for chip, name, x in present():
            title = ttcore.CHIPS[chip]["label"].lower()
            for i, form in enumerate(isa.fields(chip, name)):
                values = {f["name"]: pick.randrange(1 << f["width"]) for f in form["fields"] if "value" not in f}
                word = isa.encode(chip, name, values, i)
                at = ttcore.look_up(chip, x["ttsim"]["as"], word)
                self.assertRegex(at, rf"^/atlas/tt/{name}#f=[\w.]+&x=[0-9a-f]{{8}}$", (chip, name))
                id, code = re.search(r"f=(.*)&x=(.*)", at).groups()
                self.assertNotIn(title, self.set.form(id).get("absent", []))
                self.assertEqual(int.from_bytes(bytes.fromhex(code), "little"), word)
                got = self.set.read(code, id)
                self.assertEqual((got["id"], got["form"]), (name, id))
                if self.set.form(id)["by"] == "docs" and id.split(".")[0] == form["name"]:
                    self.assertEqual({f["name"]: f["value"] for f in got["fields"] if "fixed" not in f}, {k.removesuffix(" (signed)"): v for k, v in values.items()}, (chip, id))

    def test_a_macro_with_its_arguments_reads_as_tt_metal_builds_it(self):
        pick, tried = random.Random(3), 0
        for chip, name, x in present():
            args = x["encodings"]["tt-metal"] or []
            macro = next(iter(x["macros"]), None)
            if not args or self.set.resolve(f"TTI_{macro}") != name:
                continue
            first = next(f for f in self.set.kept[name]["forms"] if sum("fixed" not in y for y in f["fields"]) == len(args))
            if ttcore.CHIPS[chip]["label"].lower() in first.get("absent", []):
                continue                                                      # a line of text can't say which chip it is for
            tried += 1
            values = {f["low"]: pick.randrange(1 << f["width"]) for f in first["fields"] if "fixed" not in f}
            got = self.set.write(f"TTI_{macro}({', '.join(str(values[a['low']]) for a in args)})")
            self.assertEqual(int.from_bytes(bytes.fromhex(got["code"]), "little"), x["opcodes"][0] << 24 | sum(v << low for low, v in values.items()), (chip, name))
        self.assertGreater(tried, 100)

    def test_what_ttsim_and_the_docs_split_differently_stays_two_forms(self):
        self.assertEqual({f["by"] for f in self.set.kept["UNPACR"]["forms"]}, {"docs", "ttsim"})
        self.assertEqual([f["id"] for f in self.set.kept["SFPLOAD"]["forms"]], ["SFPLOAD.blackhole", "SFPLOAD.wormhole"])
        self.assertEqual(len(self.set.kept["SFPMAD"]["forms"]), 1)

    def test_the_words_of_the_tables_become_numbers(self):
        self.assertEqual([convert.number(t) for t in ("3 or 4", "≥ 15", "≤ 1/12", "0.5")], [(3, 4, None), (15, None, "least"), (1 / 12, None, "most"), (0.5, None, None)])
        every = {(t["value"], t.get("bound")) for t in self.set.kept["ATINCGET"]["times"] if t["what"] == "every"}
        self.assertEqual(every, {(12, "least")})

    def test_every_riscv_word_is_the_assemblers(self):
        mc = ttcore.core.LLVM / "llvm-mc"
        if not mc.exists():
            self.skipTest("needs Homebrew's llvm")
        text = "".join(x["forms"][0]["text"] + "\n" for x in self.cores.everything())
        out = subprocess.run([str(mc), "-triple=riscv32", "-mattr=+m,+zicsr,+zaamo,+zba,+zbb", "-show-encoding"], input=text, capture_output=True, text=True, timeout=30)
        self.assertEqual(["".join(b[2:] for b in m.split(",")) for m in re.findall(r"encoding: \[(.*?)\]", out.stdout)], [x["forms"][0]["code"] for x in self.cores.everything()], out.stderr)
        for x in self.cores.everything():
            self.assertEqual(self.cores.read(x["forms"][0]["code"])["id"], x["id"])


@unittest.skipUnless(build.PAGES.exists(), "the docs aren't here: python3 explorer.py tt-setup")
class AgainstTheDocs(unittest.TestCase):
    # What the docs' models call state, and what words.py calls it. Handing over a bank is a write to SrcA there.
    NAMES = {"Dst16b": "Dst", "Dst32b": "Dst", "DstBits": "Dst", "DstRowValid": "Dst row flags", "LReg": "LReg", "LaneFlags": "LaneFlags", "FlagStack": "flag stack", "GPRs": "GPRs",
             "RWCs": "RWCs", "ADCs": "ADCs", "LoadMacroConfig": "LoadMacroConfig", "Semaphores": "semaphores", "SrcA": "Src", "SrcB": "Src"}

    def test_the_state_lists_leave_out_nothing_the_models_use(self):
        for name in words.WORDS:
            if FACTS[name]["page"] != name:
                continue
            page = build.text(name)
            model = page[page.find("## Functional model"):]
            model = model[:model.find("\n## ", 5)]
            code = re.sub(r"//[^\n]*", "", "\n".join(re.findall(r"```c\n(.*?)```", model, re.S)))
            mine = " ".join(s["name"] for s in FACTS[name]["state"])
            for token, ours in self.NAMES.items():
                if re.search(rf"\b{token}\b", code) and name != "INCRWC" and name != "SFPLOADMACRO":      # INCRWC's Src is Quasar's
                    self.assertIn(ours, mine, name)

    def test_the_descriptions_are_ours(self):
        for name in words.WORDS:
            theirs = re.sub(r"\W+", " ", build.text(FACTS[name]["page"])).lower()
            mine = re.sub(r"\W+", " ", " ".join([FACTS[name]["does"], *(r["rule"] for r in FACTS[name]["rules"])])).lower().split()
            for i in range(len(mine) - 9):
                self.assertNotIn(" " + " ".join(mine[i:i + 10]) + " ", theirs, name)


if __name__ == "__main__":
    unittest.main()
