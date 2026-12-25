"""Prove's answers on small designs whose right answer is known. Each planted bug must be found where it is, and what is right must be proven.

    python3 chip/stages/prove/tests/test_prove.py            a few minutes; needs Yosys, SBY and Z3
    python3 chip/stages/prove/tests/test_prove.py Planted.test_versions     one of them. Each takes under a minute by itself, so where turns are short, run them one by one"""
import json
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT, PLANTED = HERE.parents[3], HERE / "planted"
HOME = tempfile.mkdtemp(prefix="prove-test-")
os.environ["KERNEL_EXPLORER_HOME"] = HOME                               # never the user's own state
sys.path.insert(0, str(ROOT / "chip"))
from chipsuite import folder, stages, verilator                                            # noqa: E402

PROVE = stages.find("prove")
HAVE = all(stages.program(n) for n in ("yosys", "sby", "z3"))
sva, solve = sys.modules["chip_stage_prove.sva"], sys.modules["chip_stage_prove.solve"]


def tearDownModule():
    shutil.rmtree(HOME, ignore_errors=True)


def command(folder, *options):
    return [sys.executable, str(ROOT / "explorer.py"), "chip", "prove", str(folder), *options, "--json"]


def ask(design, *options):
    got = subprocess.run(command(design, *options), capture_output=True, text=True, cwd=ROOT)
    return json.loads(got.stdout)


def lines(got, code):
    """The lines of the messages with this code."""
    return sorted(m["line"] for m in got["messages"] if m.get("code") == code)


class Made:
    """A design folder with the text given."""

    def design(self, text, **more):
        d = Path(tempfile.mkdtemp(dir=HOME))
        (d / "d.sv").write_text(text)
        for n, t in more.pop("files", {}).items():
            (d / n).write_text(t)
        (d / "chip.json").write_text(json.dumps({"files": ["d.sv"], "clock": "clk", "reset": "rst", **more}))
        return d

    def answers(self, got):
        self.assertIn("data", got, got)
        return {p["title"] + (f" in {p['where']}" if p["where"] else ""): (p["answer"], p["cycle"]) for p in got["data"]["properties"]}


@unittest.skipUnless(HAVE, "Needs Yosys, SBY and Z3.")
class Planted(unittest.TestCase, Made):
    def test_a_fifo_that_takes_one_too_many(self):
        got = ask(PLANTED / "fifo_wrong")
        self.assertEqual(got["status"], "fail")
        self.assertEqual(self.answers(got)["never takes a word when all 4 are full"], ("fails", 5))
        self.assertEqual(got["messages"][0]["cycle"], 5)
        self.assertTrue(got["views"][0]["href"].startswith("/rtl/#r="))

    def test_the_right_fifo(self):
        d = Path(tempfile.mkdtemp(dir=HOME)) / "fifo"
        shutil.copytree(PLANTED / "fifo_wrong", d)
        text = (d / "fifo.sv").read_text()
        (d / "fifo.sv").write_text(text.replace("count <= (A+1)'(DEPTH);", "count < (A+1)'(DEPTH);"))
        self.assertNotEqual(text, (d / "fifo.sv").read_text())
        got = ask(d)
        self.assertEqual((got["status"], set(self.answers(got).values())), ("pass", {("proven", None)}), got["answer"])

    def test_handshakes(self):
        self.assertEqual(ask(PLANTED / "stream")["status"], "pass")
        got = self.answers(ask(PLANTED / "stream", "block=changes"))
        self.assertEqual(got, {"valid stays up until ready": ("proven", None), "data stays as it is while valid waits for ready": ("fails", 3)})
        got = self.answers(ask(PLANTED / "stream", "block=gives_up"))
        self.assertEqual(got, {"valid stays up until ready": ("fails", 3), "data stays as it is while valid waits for ready": ("proven", None)})

    def test_assumptions_that_contradict_each_other(self):
        got = ask(PLANTED / "clash")
        self.assertEqual(got["status"], "unknown")
        self.assertIn("contradict", got["answer"])
        self.assertNotIn("pass", [got["status"]])
        self.assertEqual([p["answer"] for p in got["data"]["properties"] if p["kind"] == "assert"], ["unknown"])
        for n in (7, 8, 9):
            self.assertIn(f"clash.sv:{n}", got["messages"][0]["text"])

    def test_true_for_20_cycles_and_false_at_50(self):
        got = ask(PLANTED / "late")
        self.assertEqual((got["status"], self.answers(got)["small"]), ("unknown", ("held", None)))
        self.assertIn("not a proof", got["answer"])
        self.assertNotIn("Proven", " ".join(m["text"] for m in got["messages"]))
        p = got["data"]["properties"][0]
        self.assertLessEqual(int(p["state"]["n"]), 48)                  # the state that the proof began from obeys the rule, and the hint speaks of it
        self.assertIn("n", p["hint"])
        got = ask(PLANTED / "late", "cycles=60")
        self.assertEqual((got["status"], self.answers(got)["small"]), ("fail", ("fails", 50)))

    def test_a_rule_beside_it_changes_nothing(self):
        """Adding a rule sends the design through Yosys again, which numbers every bit anew: the design's own asserts were once checked on other bits, and came out proven."""
        for rule in ("range(n, 0, 200)", "always(1)", "onehot0(on)"):
            self.assertEqual(self.answers(ask(PLANTED / "late", "cycles=60", "rules=" + rule))["small"], ("fails", 50), rule)

    def test_versions(self):
        got = ask(PLANTED / "versions", "against=quick.sv")
        self.assertEqual(got["status"], "pass", got["answer"])
        got = ask(PLANTED / "versions", "against=wrong.sv")             # it differs for a single pair of inputs out of 2 to the 32nd
        self.assertEqual(got["status"], "fail")
        self.assertIn("a = 48879, b = 4660", got["messages"][0]["more"])
        got = ask(PLANTED / "versions", "block=average", "against=quick.sv")
        self.assertEqual(got["status"], "pass", got["answer"])
        got = ask(PLANTED / "versions", "block=average", "against=wrong.sv")
        self.assertEqual((got["status"], got["data"]["outputs"][0]["cycle"]), ("fail", 4))

    def test_every_form(self):
        """The planted file's labels say what is right: hN holds, fN fails in cycle N, cN comes up in cycle N, nN can't be read."""
        got = ask(PLANTED / "forms")
        text = (PLANTED / "forms" / "forms.sv").read_text().splitlines()
        at = {m[1]: n for n, t in enumerate(text, 1) if "define" not in t and (m := re.search(r"\b([hfcn]\d+|never|left_out)(?:: |, )", t))}
        have = self.answers(got)
        for label, line in at.items():
            if label[0] == "n" and label != "never":
                self.assertIn(line, lines(got, "not checked"), label)
                self.assertNotIn(label, [k for k, v in have.items() if v[0] == "proven"])
            elif label != "left_out":
                want = {"h": ("proven", None), "f": ("fails", int(label[1:] or 0) if label[1:].isdigit() else 0), "c": ("reached", int(label[1:]) if label[1:].isdigit() else 0), "n": ("never", None)}[label[0]]
                self.assertEqual(have[label], want, label)
        self.assertTrue(any(m["line"] == at["left_out"] for m in got["messages"]))
        self.assertEqual(len([m for m in got["messages"] if m.get("code") == "not checked" and m["level"] == "warning"]), 7)


COUNT = """module d (input logic clk, rst, on, input logic [3:0] pick, output logic [3:0] n);
  logic [3:0] unseen, twice;
  always_ff @(posedge clk) if (rst) begin n <= 0; unseen <= 0; end else begin n <= n + 4'(on); if (on) unseen <= unseen == 9 ? 0 : unseen + 1; end
  assign twice = unseen ^ 4'd8;
  %s
endmodule
"""


@unittest.skipUnless(HAVE, "Needs Yosys, SBY and Z3.")
class Answers(unittest.TestCase, Made):
    def test_signals_that_no_output_uses(self):
        """Yosys drops their logic if it may; then a rule about them, and their values in a run, would be made up."""
        d = self.design(COUNT % "bad: assert property (@(posedge clk) disable iff (rst) n != 12);")
        got = self.answers(ask(d, "rules=range(unseen, 0, 9)"))
        self.assertEqual((got["bad"], got["unseen stays between 0 and 9"]), (("fails", 13), ("proven", None)))
        got = ask(d, "rules=range(unseen, 0, 8)")
        self.assertEqual(self.answers(got)["unseen stays between 0 and 8"], ("fails", 10))
        seen = {v["name"]: v["value"] for p in got["data"]["properties"] if p["title"].startswith("unseen") for v in p["values"]}
        self.assertEqual(seen["unseen"], "9")

    def test_a_low_asynchronous_reset(self):
        d = self.design("""module d (input logic clk, rst_n, on, output logic [6:0] n);
  always_ff @(posedge clk or negedge rst_n) if (!rst_n) n <= 0; else if (on && n != 100) n <= n + 1;
  small: assert property (@(posedge clk) disable iff (!rst_n) n <= 12);
  fine: assert property (@(posedge clk) disable iff (!rst_n) n <= 100);
endmodule""", reset="!rst_n")
        for rules in ((), ("rules=range(n, 0, 100)",)):
            got = self.answers(ask(d, *rules))
            self.assertEqual((got["small"], got["fine"]), (("fails", 14), ("proven", None)), rules)

    def test_the_other_rules(self):
        turn = """module d (input logic clk, rst, input logic [1:0] a, input logic we, re, input logic [7:0] w, output logic [7:0] r, output logic [3:0] one, two);
  logic [7:0] words[4]; logic [3:0] full;
  always_ff @(posedge clk) if (rst) one <= 1; else one <= {one[2:0], one[3]};
  always_ff @(posedge clk) if (rst) two <= 1; else two <= we ? {two[2:0], two[3]} : two | 4'(re);
  always_ff @(posedge clk) begin if (we) words[a] <= w; if (rst) full <= 0; else if (we) full[a] <= 1; end
  assign r = words[a];
  wire safe = re && full[a];
endmodule"""
        d = self.design(turn)
        got = self.answers(ask(d, "rules=onehot(one)"))
        self.assertEqual({v[0] for v in got.values()}, {"proven"}, got)
        got = self.answers(ask(d, "rules=onehot(two)"))
        self.assertEqual(list(got.values()), [("fails", 3)], got)
        got = self.answers(ask(d, "rules=written(words, re)"))
        self.assertEqual({v for v in got.values()}, {("fails", 1)}, got)
        got = ask(d, "rules=written(words, safe)")
        self.assertNotIn("fails", [v[0] for v in self.answers(got).values()], got["answer"])

    def test_words_out_of_order(self):
        text = """module d (input logic clk, rst, put, get, input logic [3:0] x, output logic [3:0] y, output logic full, empty);
  logic [3:0] a, b; logic [1:0] n;
  assign full = n == 2; assign empty = n == 0;
  assign y = %s;
  wire in = put && !full, out = get && !empty;
  always_ff @(posedge clk) if (rst) n <= 0; else n <= n + 2'(in) - 2'(out);
  always_ff @(posedge clk) begin if (in) a <= x; if (in) b <= a; end
endmodule"""
        rule = "rules=order(in, x, out, y, 2)"
        got = ask(self.design(text % "n == 2 ? b : a"), rule)           # right, but the proof would need a rule about what a and b hold: no failure, and not called proven
        self.assertEqual([(p["answer"], p["depth"]) for p in got["data"]["properties"]], [("held", 20)], got["answer"])
        self.assertEqual(got["status"], "unknown")
        got = ask(self.design(text % "a"), rule)                        # the last word in comes out first
        self.assertEqual(got["status"], "fail")

    def test_a_proof_names_the_assumptions_it_needs(self):
        d = self.design(COUNT % """same: assert property (@(posedge clk) disable iff (rst) n < 5);
  free: assert property (@(posedge clk) disable iff (rst) unseen < 10);
  calm: assume property (@(posedge clk) on |-> n < 4);
  other: assume property (@(posedge clk) pick != 3);""")
        got = ask(d)
        self.assertEqual(got["status"], "pass", got["answer"])
        used = {r[0]["text"] if isinstance(r[0], dict) else r[0]: r[1] for t in got["tables"] if t["title"] == "What was assumed" for r in t["rows"]}
        calm, other = (next(v for k, v in used.items() if n in k) for n in ("calm", "other"))
        self.assertIn("same", calm)
        self.assertNotIn("free", calm)
        self.assertEqual(other, "No proof")

    def test_a_condition_that_never_comes_up(self):
        got = ask(self.design(COUNT % "idle: assert property (@(posedge clk) disable iff (rst) unseen == 12 |-> n == 3);"))
        self.assertEqual(got["status"], "unknown")                      # true, but only because nothing puts it to the test
        self.assertIn("never", got["answer"])

    def test_two_clocks_are_refused(self):
        got = ask(self.design("module d (input logic clk, ck2, rst, output logic a, b); always_ff @(posedge clk) a <= !a; always_ff @(posedge ck2) b <= a; x: assert property (@(posedge clk) a |-> a); endmodule"))
        self.assertIn("one clock", json.dumps(got))
        self.assertNotIn('"proven"', json.dumps(got))

    def test_a_file_that_yosys_cannot_read(self):
        got = ask(self.design("module d (input logic clk, rst);\n  x: assert property (@(posedge clk) rst);\n  oops oops oops;\nendmodule"))
        self.assertEqual((got["status"], lines(got, "not checked")), ("unknown", [2]))

    def test_versions_under_an_assumption(self):
        d = self.design("module d (input logic [7:0] x, output logic [7:0] y); assign y = x < 100 ? x + 1 : 0; endmodule",
                        files={"plain.sv": "module d (input logic [7:0] x, output logic [7:0] y); assign y = x + 1; endmodule"}, clock=None, reset=None)
        (d / "chip.json").write_text('{"files": ["d.sv"]}')
        self.assertEqual(ask(d, "against=plain.sv")["status"], "fail")
        self.assertEqual(ask(d, "against=plain.sv", "rules=assume always(x < 100)")["status"], "pass")
        got = ask(d, "against=plain.sv", "rules=assume always(x < 101)")
        self.assertIn("x = 100", got["messages"][0]["more"])

    def test_random_machines(self):
        """Every state that a small machine can reach is found here by trying, and says what the right answer is."""
        r = random.Random(5)

        def term(d):
            k = r.randrange(6 if d else 4)
            if k < 3:
                return (("p", "p"), ("q", "q"), ("{1'b0,i}", "i"))[k]
            if k == 3:
                c = r.randrange(8)
                return f"3'd{c}", str(c)
            (a, x), (b, y), o = term(d - 1), term(d - 1), r.choice("+-&|^")
            return f"3'({a} {o} {b})", f"(({x} {o} {y})&7)"

        def cond():
            (a, x), (b, y), o = term(1), term(0), r.choice(["==", "!=", "<", "<=", ">"])
            return f"({a} {o} {b})", f"({x} {o} {y})"
        fn = lambda e: eval(f"lambda p, q, i: {e}")                     # noqa: E731,S307
        for _ in range(6):
            p, q, some, rule = term(3), term(3), [cond() for _ in range(3)], cond()
            text = "".join(f"  a{k}: assert property (@(posedge clk) disable iff (rst) {c[0]});\n" for k, c in enumerate(some))
            d = self.design(f"module d (input logic clk, rst, input logic [1:0] i, output logic [2:0] p, q);\n  always_ff @(posedge clk) if (rst) begin p <= 0; q <= 0; end else begin p <= {p[0]}; q <= {q[0]}; end\n{text}endmodule\n")
            checks, first, seen, todo = {**{f"a{k}": fn(c[1]) for k, c in enumerate(some)}, "rule": fn(rule[1])}, {}, {(0, 0): 1}, [(0, 0)]
            for s in todo:                                              # grows while it is gone through: breadth first
                for i in range(4):
                    for n, f in checks.items():
                        if not f(*s, i):
                            first.setdefault(n, seen[s])
                    t = (fn(p[1])(*s, i), fn(q[1])(*s, i))
                    if t not in seen:
                        seen[t] = seen[s] + 1
                        todo.append(t)
            for n, (answer, cycle) in self.answers(ask(d, "cycles=70", f"rules=always({rule[0]})")).items():
                right = first.get(n if n in checks else "rule")
                self.assertEqual((answer, cycle), ("proven", None) if right is None else ("fails", right), f"{n} in {d / 'd.sv'}")


@unittest.skipUnless(HAVE and shutil.which("verilator", path="/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", "")), "Needs Yosys, SBY, Z3 and Verilator.")
class ByWayOfVerilator(unittest.TestCase, Made):
    """Designs that Yosys's own reader refuses, here for an import in a module's header."""
    PACKAGES = PLANTED / "packages"

    def changed(self, was, now, file="chip.sv"):
        d = Path(tempfile.mkdtemp(dir=HOME)) / "d"
        shutil.copytree(self.PACKAGES, d)
        text = (d / file).read_text()
        self.assertEqual(text.count(was), 1)
        (d / file).write_text(text.replace(was, now))
        return d

    def line(self, words, file="chip.sv"):
        return next(n for n, t in enumerate((self.PACKAGES / file).read_text().splitlines(), 1) if words in t)

    def test_what_holds(self):
        got = ask(self.PACKAGES)
        have = self.answers(got)
        self.assertEqual({k for k, v in have.items() if v[0] != "proven"}, {"finishes"})
        self.assertEqual(have["finishes"][0], "reached")
        self.assertEqual(len([k for k in have if re.fullmatch(r"in_step, turn \d of 4 in u_many", k)]), 4)        # each unit of each of the two sizes
        self.assertEqual(len([k for k in have if re.fullmatch(r"in_step, turn \d of 3 in u_few", k)]), 3)
        self.assertIn("Verilator read", " ".join(got["caveats"]))
        self.assertIn("chip.sv:4", " ".join(got["caveats"]))
        self.assertIn("plain.v", [o["file"] for o in got["outputs"]])

    def test_what_is_lost_is_told(self):
        got = ask(self.PACKAGES)
        self.assertEqual(got["status"], "unknown")                      # two can't be checked, so it never passes
        lost = {(Path(m["file"]).name, m["line"]) for m in got["messages"] if m.get("code") == "not checked" and m["level"] == "warning"}
        self.assertEqual(lost, {("chip.sv", self.line("in_function:")), ("checks.svh", 1)})
        never = [m["line"] for m in got["messages"] if m.get("code") == "not checked" and m["level"] == "info"]
        self.assertEqual(never, [self.line("never_built:"), self.line("not_taken:")])

    def test_a_unit_that_takes_from_the_wrong_neighbour(self):
        got = ask(self.changed("i == 0 ? in : out[i-1]", "i == 0 ? in : i == 3 ? out[1] : out[i-1]"))
        self.assertEqual({k: v for k, v in self.answers(got).items() if v[0] == "fails"}, {"in_step, turn 4 of 4 in u_many": ("fails", 5)})
        m = got["messages"][0]
        self.assertEqual((got["status"], Path(m["file"]).name, m["line"]), ("fail", "chip.sv", self.line("in_step:")))
        self.assertTrue(got["views"][0]["href"].startswith("/rtl/#r="))

    def test_macros_from_an_included_file(self):
        first = (self.PACKAGES / "chip.sv").read_text().splitlines()[:2]
        d = self.changed("\n".join(first), '`include "macros.svh"\n')
        (d / "macros.svh").write_text("\n".join(first) + "\n")
        have = self.answers(ask(d))
        self.assertEqual((have["in_range"], have["idle_is_empty"], have["assert (small_enough(count))"]), (("proven", None),) * 3)

    def test_a_count_too_far(self):
        got = ask(self.changed("if (count == 4) state", "if (count == 5) state"))
        self.assertEqual({(m["line"], m["cycle"]) for m in got["messages"] if m["level"] == "error"}, {(self.line("in_range,"), 7), (self.line("`NOW(small"), 7)})

    def test_versions(self):
        d = self.changed("i == 0 ? in : out[i-1]", "i == 0 ? in : i == 3 ? out[1] : out[i-1]")        # no output shows it
        self.assertEqual(ask(self.PACKAGES, f"against={d}")["status"], "pass")
        d = self.changed("if (!many_moving) state", "if (!few_moving) state")
        self.assertEqual(ask(self.PACKAGES, f"against={d}")["status"], "fail")

    def same(self, name):
        one, two = (ask(PLANTED / name, f"reader={r}") for r in ("yosys", "verilator"))
        self.assertEqual(self.answers(one), self.answers(two), name)
        key = lambda g: sorted((m["level"], m["line"] or 0, m["code"], m.get("cycle", 0)) for m in g["messages"])        # noqa: E731
        self.assertEqual(key(one), key(two), name)

    def test_the_same_answers_as_yosys_for_forms(self):
        self.same("forms")

    def test_the_same_answers_as_yosys_for_late(self):
        self.same("late")

    def test_the_same_answers_as_yosys_for_clash(self):
        self.same("clash")

    def test_the_same_answers_as_yosys_for_the_wrong_fifo(self):
        self.same("fifo_wrong")

    def test_a_mistake_is_at_its_line(self):
        got = ask(self.changed("assign busy = state != IDLE;", "assign busy = stat != IDLE;"))
        self.assertEqual(got["status"], "unknown")
        self.assertIn(self.line("assign busy"), [m["line"] for m in got["messages"] if m["level"] == "error"])
        self.assertNotIn("proven", json.dumps(got["data"]["properties"]))

    def test_a_net_that_was_never_declared(self):
        got = ask(self.changed(".moving(few_moving));", ".moving(few_movin));"))
        self.assertIn(self.line(".moving(few_moving));"), [m["line"] for m in got["messages"] if "implicitly declared" in m["text"]])
        self.assertNotEqual(got["status"], "pass")

    def test_without_verilator(self):
        with mock.patch.object(verilator, "tool", lambda: types.SimpleNamespace(name="verilator", path=None)), mock.patch.dict(stages._tools, clear=True):
            got = stages.run("prove", folder.Folder(self.PACKAGES))
        self.assertEqual(got["status"], "unknown")
        self.assertIn("brew install verilator", got["answer"])
        self.assertIn(4, [m["line"] for m in got["messages"] if m["level"] == "error"])

    def test_the_way_on_is_a_block_that_can_be_read(self):
        """Abacus's top looks into another module by name, which can't become plain Verilog. Its chip can be read."""
        abacus = ROOT / "perf" / "backends" / "rtl" / "designs" / "abacus"
        got = ask(abacus, "block=abacus")
        self.assertEqual((got["status"], got["data"]["readable"]), ("unknown", "chip"))
        self.assertEqual(got["messages"][0]["help"]["value"], "chip")
        got = ask(abacus)                                               # its chip.json names that block. Its counts are loaded from commands, so there is no range to suggest
        self.assertNotIn("can't be read", got["answer"])
        self.assertEqual((got["data"]["fitting"], got["data"]["broken"], [m["level"] for m in got["messages"]]), ([], [], ["info"]))
        self.assertIn("Nothing in it suggests", got["answer"])
        (d := Path(tempfile.mkdtemp(dir=HOME)) / "d", shutil.copytree(abacus, d))
        file, text = d / Path(got["messages"][0]["file"]).name, got["data"]["example"]
        self.assertIn("(posedge clk) disable iff (rst)", text)          # what it shows can be put there as it is
        was = file.read_text().rstrip()
        file.write_text(was[:was.rindex("endmodule")] + text + "\nendmodule\n")
        self.assertEqual([x["title"] for x in ask(d, "cycles=3")["data"]["properties"]], ["my_rule"])

    def in_abacus(self, fault):
        text = "\n  kept: assert property (@(posedge clk) disable iff (rst) step |=> wave[0]);\n  crossed: assert property (@(posedge clk) disable iff (rst) moving == (wave != 0));\nendmodule"
        d = Path(tempfile.mkdtemp(dir=HOME)) / "d"
        shutil.copytree(ROOT / "perf" / "backends" / "rtl" / "designs" / "abacus", d)
        grid = (d / "grid.sv").read_text().rstrip()
        self.assertTrue(grid.endswith("endmodule"))
        grid = grid[:-len("\nendmodule")] + text + "\n"
        if fault:
            self.assertEqual(grid.count("{wave[2*GRID-3:0], step}"), 1)
            grid = grid.replace("{wave[2*GRID-3:0], step}", "{wave[2*GRID-3:0], step && !last}")
        (d / "grid.sv").write_text(grid)
        line = next(n for n, t in enumerate(grid.splitlines(), 1) if "kept:" in t)
        got = ask(d, "block=grid")
        want = {"kept": ("fails", 2), "crossed": ("proven", None)} if fault else {"kept": ("proven", None), "crossed": ("proven", None)}
        self.assertEqual(self.answers(got), want, got["answer"])
        self.assertEqual([(Path(m["file"]).name, m["line"]) for m in got["messages"] if m["level"] == "error"], [("grid.sv", line)] if fault else [])

    def test_two_properties_that_hold_in_abacus(self):
        self.in_abacus(False)

    def test_a_planted_fault_in_abacus(self):
        self.in_abacus(True)


@unittest.skipUnless(HAVE, "Needs Yosys, SBY and Z3.")
class Suggestions(unittest.TestCase, Made):
    """What the stage offers by itself: only what the design seems to promise, and never told as a fault."""
    COUNTER = "module d(input logic clk, rst, on, input logic [3:0] by, output logic [3:0] n);\n  always_ff @(posedge clk) if (rst) n <= 0; else if (on) n <= %s;\nendmodule\n"

    def ways(self, got, part="fitting"):
        return [w["rule"] for w in got["data"][part]]

    def test_the_fifo_keeps_its_own(self):
        got = ask(ROOT / "chip" / "designs" / "fifo")
        into, out = "in_valid && in_ready", "out_valid && out_ready"
        self.assertEqual(self.ways(got), ["assume handshake(in_valid, in_ready, in_data)", "guess handshake(out_valid, out_ready, out_data)", f"guess fifo({into}, {out}, 8, count)",
                                          f"guess order({into}, in_data, {out}, out_data, 8)", "guess written(words, out_valid)", "guess range(count, 0, 8)"])
        self.assertEqual(self.ways(got, "broken"), [])
        self.assertLess(got["data"]["tried_seconds"], 30)

    def test_a_fifo_with_a_fault(self):
        """What breaks when it is tried isn't hidden: here it is the fault. The cycles are the same as when the rules are checked in the whole design."""
        got = ask(PLANTED / "fifo_wrong", "cycles=8")
        broken = {w["rule"]: w["cycle"] for w in got["data"]["broken"]}
        self.assertEqual(broken["guess fifo(in_valid && in_ready, out_valid && out_ready, 4, count)"], 5)
        self.assertEqual(broken["guess range(count, 0, 4)"], 6)
        self.assertFalse(set(broken) & set(self.ways(got)))

    def test_which_counters_get_a_range(self):
        for becomes, want in (("n == 9 ? 0 : n + 1", ["guess range(n, 0, 9)"]), ("n < 9 ? n + 1 : n", ["guess range(n, 0, 9)"]), ("n >= 9 ? 0 : n + 1", ["guess range(n, 0, 9)"]), ("n == 0 ? 12 : n - 1", ["guess range(n, 0, 12)"]),
                              ("n + 1", []), ("by", []), ("n == 9 ? by : n + 1", []), ("n == 9 ? 0 : n + by", []), ("by < 7 ? by : n", [])):
            got = ask(self.design(self.COUNTER % becomes))
            self.assertEqual((self.ways(got), self.ways(got, "broken")), (want, []), becomes)

    def test_a_counter_that_goes_one_too_far(self):
        d = self.design(self.COUNTER % "n > 9 ? 0 : n + 1")             # meant to go from 0 to 9
        got = ask(d)
        self.assertEqual(self.ways(got, "broken"), ["guess range(n, 0, 9)"])
        self.assertIn("n = 10", got["data"]["broken"][0]["how"])
        cycle = got["data"]["broken"][0]["cycle"]
        got = ask(d, "rules=range(n, 0, 9)")                            # somebody means it: then it is a fault
        self.assertEqual((got["status"], got["messages"][0]["level"], got["messages"][0]["cycle"]), ("fail", "error", cycle))
        got = ask(d, "rules=guess range(n, 0, 9)")                      # nobody has said so
        self.assertEqual((got["status"], [m["level"] for m in got["messages"]], got["messages"][0]["cycle"]), ("unknown", ["info"], cycle))
        self.assertIn("guess", got["answer"])
        self.assertTrue(got["views"])
        got = ask(d, "rules=guess range(n, 0, 9); range(n, 0, 10)")     # one that holds doesn't make the other pass
        self.assertEqual(got["status"], "unknown")
        self.assertEqual(ask(d, "rules=guess range(n, 0, 10)")["status"], "pass")

    def test_a_fault_beside_a_wrong_guess(self):
        d = self.design((self.COUNTER % "n > 9 ? 0 : n + 1").replace("endmodule", "  low: assert property (@(posedge clk) disable iff (rst) n <= 5);\nendmodule"))
        got = ask(d, "rules=guess range(n, 0, 9)")
        self.assertEqual((got["status"], [m["level"] for m in got["messages"]]), ("fail", ["error", "info"]))
        self.assertIn("1 of 1 fails: low", got["answer"])


@unittest.skipUnless(HAVE, "Needs Yosys, SBY and Z3.")
class Leftovers(unittest.TestCase, Made):
    HARD = """module d (input logic clk, rst, input logic [31:0] a, b, output logic [63:0] p, q);
  always_ff @(posedge clk) if (rst) begin p <= 0; q <= 0; end else begin p <= a * b; q <= (a + 64'd1) * b - b; end
  same: assert property (@(posedge clk) disable iff (rst) p == q || p[63:3] * q[61:0] != 64'd12345678910111);
endmodule"""

    def mine(self, pid):
        """Every process below this one."""
        rows = [list(map(int, s.split())) for s in subprocess.run(["/bin/ps", "-axo", "pid=,ppid="], capture_output=True, text=True).stdout.splitlines()]
        out, todo = set(), [pid]
        while todo:
            at = todo.pop()
            for p, parent in rows:
                if parent == at and p not in out:
                    out.add(p)
                    todo.append(p)
        return out

    def gone(self, some):
        for _ in range(100):
            left = []
            for p in some:
                try:
                    os.kill(p, 0)
                    left.append(p)
                except OSError:
                    pass
            if not left:
                return []
            time.sleep(0.1)
        return left

    def test_whoever_asked_is_gone(self):
        """A command that would go on for a minute ends soon after the program that started its guard was killed, with nobody left to stop it."""
        guard = str(HERE.parent / "guard.py")
        code = f"import subprocess, sys, time; subprocess.Popen([sys.executable, {guard!r}, '60', '/bin/sh', '-c', 'sleep 61 & sleep 62'], start_new_session=True); time.sleep(60)"
        run = subprocess.Popen([sys.executable, "-c", code])
        time.sleep(2)
        below = self.mine(run.pid)
        self.assertGreaterEqual(len(below), 4)
        run.kill()
        run.wait()
        self.assertEqual(self.gone(below), [])

    def test_out_of_time(self):
        d = self.design(self.HARD)
        run = subprocess.Popen(command(d, "seconds=6"), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, cwd=ROOT)
        seen = set()
        while run.poll() is None:
            seen |= self.mine(run.pid)
            time.sleep(0.1)
        got = json.loads(run.stdout.read())
        run.stdout.close()
        self.assertEqual(got["status"], "unknown", got["answer"])
        self.assertNotIn("proven", [p["answer"] for p in got["data"]["properties"]])
        self.assertGreater(len(seen), 3)
        self.assertEqual(self.gone(seen), [])

    def test_killed(self):
        for how in (signal.SIGINT, signal.SIGKILL):
            run = subprocess.Popen(command(self.design(self.HARD), "seconds=100"), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=ROOT)
            below, solving, ends = set(), False, time.monotonic() + 90
            try:
                while not solving and run.poll() is None and time.monotonic() < ends:
                    below = self.mine(run.pid)
                    solving = bool(below) and "z3 -smt2" in subprocess.run(["/bin/ps", "-o", "command=", "-p", ",".join(map(str, below))], capture_output=True, text=True).stdout
                    time.sleep(0.05)
                self.assertTrue(solving, "Z3 never started, so there was nothing to look at")
            finally:
                run.send_signal(how)
                run.wait(20)
                left = self.gone(below)
                for p in left:                                          # the test fails, but leaves nothing behind either
                    os.kill(p, signal.SIGKILL)
            self.assertEqual(left, [], how)


class Reading(unittest.TestCase):
    """What needs no solver."""

    def test_lines_stay_where_they_are(self):
        text = (PLANTED / "forms" / "forms.sv").read_text()
        copies, props = sva.read({"forms.sv": text})
        self.assertEqual(copies["forms.sv"].count("\n"), text.count("\n"))
        self.assertEqual(len(props), len([p for p in props if p.line]))
        self.assertEqual({p.label for p in props if p.why_not}, {f"n{k}" for k in range(1, 8)})

    def test_words_that_mean_nothing_good(self):
        """Output that isn't understood, or that is cut short, is never a proof."""
        for said in ("", "SBY engine_0: ##   0:00:01  Trying induction in step 8..\n", "SBY DONE (PASS, rc=0)\n", "Traceback\nDONE (ERROR, rc=16)\n"):
            got = solve.heard("induct", said, Path("."))
            self.assertFalse(got.proven, said)
            self.assertTrue(got.stuck, said)
        got = solve.heard("bmc", "##  Checking assertions in step 0..\n##  Checking assertions in step 1..\n", Path("."))
        self.assertEqual((got.done, bool(got.stuck)), (1, True))        # the last one that began doesn't count

    def test_the_stage_describes_itself(self):
        got = subprocess.run([sys.executable, str(ROOT / "explorer.py"), "chip", "stages", "--check"], capture_output=True, text=True, env={**os.environ, "PATH": "/usr/bin:/bin"})
        self.assertEqual(got.returncode, 0, got.stdout + got.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
