"""The core model on loops worked out by hand, on a small made-up core with round numbers:  python3 -m unittest core/tests/test_model.py

The toy: 4 instructions a cycle in, 32 places in the retire queue, 24 integer registers free, 8 loads and 6 stores in flight, a scheduler of 12 places in front of two adders and a
multiplier, one of 8 for loads and stores, one of 10 for a floating-point unit. An add takes 1 cycle, a multiply 3, a load 4, a store 1, a floating-point add 3, a divide 10 (one every 10).
"""
import importlib.util
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]


def mod(name):
    full = f"pipe_{name}"
    if full not in sys.modules:
        spec = importlib.util.spec_from_file_location(full, HERE / f"{name}.py")
        sys.modules[full] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules[full])
    return sys.modules[full]


model = mod("model")


def v(x):
    return {"value": x, "kind": "documented", "source": "made up"}


def part(id, kind_of, stage="back", **more):
    return {"id": id, "name": id, "core": "a", "kind_of": kind_of, "stage": stage, "about": "x", **{k: v(x) if k in ("size", "width", "count", "rate", "packs", "latency") else x for k, x in more.items()}}


TOY = {"work": [{"id": k, "core": "a", "name": k, "latency": v(n)} for k, n in (("int", 1), ("mul", 3), ("load", 4), ("store", 1), ("fp", 3), ("fdiv", 10), ("branch", 1), ("handover", 5))],
       "pipeline": [part("decode", "width", "front", width=4), part("jump", "rule", "front", width=1, takes=["jump"]), part("guess", "predictor", "front", latency=12),
                    part("rob", "queue", "middle", size=32, takes=["all"], held=["renamed", "retired"]), part("regs", "queue", "middle", size=24, file="int", held=["renamed", "retired"]),
                    part("loads", "queue", size=8, takes=["load"], held=["renamed", "retired"]), part("stores", "queue", size=6, takes=["store"], held=["renamed", "written"]),
                    part("sched", "queue", size=12, takes=["int", "mul", "branch"], held=["renamed", "issued"], next=["alu", "mulu", "br"]), part("lsq", "queue", size=8, takes=["load", "store"], held=["renamed", "issued"], next=["ls"]),
                    part("fpq", "queue", size=10, takes=["fp", "fdiv"], held=["renamed", "issued"], next=["fpu", "divu"]),
                    part("alu", "unit", count=2, takes=["int"]), part("mulu", "unit", takes=["mul"]), part("br", "unit", takes=["branch"]), part("ls", "unit", count=2, takes=["load", "store"]), part("fpu", "unit", takes=["fp"]),
                    part("divu", "unit", takes=["fdiv"], rate=0.1), part("retire", "width", "end", width=4)]}


def op(k, uses="", defs="", **more):
    return {"class": k, "uses": uses.split(), "defs": defs.split(), "text": k, **more}


JUMP = op("branch", taken=True)
SLOW = op("fdiv", "v1", "v1")                               # a chain: the next one waits 10 cycles


def go(program, turns=60, **more):
    return model.run(TOY, "a", [dict(x) for x in program], turns, **more)


class Slots(unittest.TestCase):
    def whole(self, got):
        self.assertEqual(sum(got["slots"].values()), got["slot_total"])
        return got

    def test_as_wide_as_it_goes(self):
        got = self.whole(go([op("int", "x9", "x1"), op("int", "x9", "x2"), op("fp", "v9", "v2"), op("load", "x9", "x3")]))
        self.assertAlmostEqual(got["cycles"], 1, 1)
        self.assertGreater(got["slots"]["used"] / got["slot_total"], .98)

    def test_a_chain(self):
        got = self.whole(go([op("mul", "x1", "x1")], 200))
        self.assertAlmostEqual(got["cycles"], 3, 2)
        self.assertEqual((got["first"]["queue"], got["because"][0]["kind"]), ("sched", "result"))
        self.assertAlmostEqual(got["slots"]["used"] / got["slot_total"], 1 / 12, 2)          # one of 4 x 3 slots

    def test_a_full_unit(self):
        got = self.whole(go([op("mul", "x9", "x1"), op("mul", "x9", "x2")], 100))
        self.assertAlmostEqual(got["cycles"], 2, 2)
        self.assertEqual((got["because"][0]["cause"], got["because"][0]["kind"], got["because"][0]["what"]), ("back:sched", "unit", "mul"))

    def test_a_taken_jump_ends_the_group(self):
        got = self.whole(go([op("int", "x9", "x1"), JUMP], 100))
        self.assertAlmostEqual(got["cycles"], 1, 2)
        self.assertAlmostEqual(got["slots"]["front:jump"] / got["slot_total"], .5, 1)

    def test_a_wrong_guess(self):
        """Every tenth: renamed at c, issued at c + 1, done at c + 2, and the first right instruction is renamed 12 cycles after that."""
        got = self.whole(go([op("int", "x9", "x1"), op("branch", taken=True, wrong=10)], 200))
        self.assertAlmostEqual(got["cycles"], (9 + 1 + 2 + 11) / 10, 1)
        self.assertGreater(got["slots"]["guess"], got["slots"]["front:jump"])

    def test_a_store_read_back(self):
        got = go([op("load", "x9", "x1", place=("a", 0, 8)), op("int", "x1", "x1"), op("store", "x1 x9", "", place=("a", 0, 8))])
        self.assertAlmostEqual(got["cycles"], 5 + 1 + 1, 1)         # handed over, added, stored
        self.assertIn("store", {w["kind"] for s in got["life"] for w in s["waits"]})
        apart = go([op("load", "x9", "x1", place=("a", 0, 8), moves=8), op("int", "x1", "x1"), op("store", "x1 x9", "", place=("a", 0, 8), moves=8)])
        self.assertLess(apart["cycles"], 2)


class Queues(unittest.TestCase):
    """One loop for each queue: a slow chain, and enough of one kind behind it to fill that queue and no other."""

    def fills(self, queue, others, held):
        got = go([dict(SLOW), *others], 40)
        self.assertEqual(sum(got["slots"].values()), got["slot_total"])
        self.assertEqual(got["first"]["queue"], queue)
        q = next(q for q in got["queues"] if q["id"] == queue)
        self.assertEqual(q["most"], held)
        worst = max((k for k in got["slots"] if k.startswith("back:")), key=lambda k: got["slots"][k])
        self.assertEqual(worst, "back:" + queue)
        self.assertEqual(next(b["op"] for b in got["because"] if b["cause"] == worst), 0)       # and it is the divide that everything waits for
        self.assertAlmostEqual(got["cycles"], 10, 0)
        return got

    def test_retire_queue(self):
        self.fills("rob", [op("store", "x9 x9")] + [op("int", "x9") for _ in range(13)] + [op("fp", "v9", "v2")], 32)

    def test_registers(self):
        self.fills("regs", [op("int", "x9", "x2") for _ in range(12)], 24)

    def test_loads(self):
        self.fills("loads", [op("load", "x9", "x2") for _ in range(4)] + [op("int", "x9")], 8)

    def test_stores(self):
        self.fills("stores", [op("store", "x9 x9") for _ in range(3)] + [op("int", "x9")], 6)

    def test_integer_scheduler(self):
        self.fills("sched", [op("int", "x5", "x6") for _ in range(0)] + [op("int", "v1", "x5"), *[op("int", "x5", "x6") for _ in range(7)]], 12)

    def test_load_scheduler(self):
        self.fills("lsq", [op("int", "v1", "x5"), *[op("load", "x5", "x6") for _ in range(3)], *[op("store", "x5 x9") for _ in range(2)]], 8)

    def test_vector_scheduler(self):
        self.fills("fpq", [op("fp", "v1", "v2") for _ in range(5)], 10)


class Rules(unittest.TestCase):
    def test_several_schedulers(self):
        """Two of 6 places, each with an adder of its own: an instruction goes into the emptier one, takes a place in that one alone, and only that one's adder can run it."""
        two = [part(f"s{i}", "queue", size=6, takes=["int"], held=["renamed", "issued"], next=[f"a{i}"]) for i in (1, 2)] + [part(f"a{i}", "unit", takes=["int"]) for i in (1, 2)]
        rest = [{**p, "takes": ["mul", "branch"]} if p["id"] == "sched" else p for p in TOY["pipeline"] if p["id"] != "alu"]
        chip = {**TOY, "pipeline": rest + two}
        run = lambda ops: model.run(chip, "a", ops, 60)  # noqa: E731
        got = run([op("int", defs=f"x{i}") for i in range(4)])
        self.assertAlmostEqual(got["cycles"], 2, delta=.05)                     # four adds, two adders
        most = {q["id"]: q["most"] for q in got["queues"]}
        self.assertEqual((most["s1"], most["s2"]), (6, 6))
        self.assertTrue(set(got["slots"]) & {"back:s1", "back:s2"}, got["slots"])
        # 12 adds that wait for one slow chain fill both schedulers and no more: one place each, not one in both
        fits, full = (run([dict(SLOW)] + [op("int", "v1", f"x{i}") for i in range(n)]) for n in (6, 14))
        self.assertEqual({q["id"]: q["most"] for q in fits["queues"] if q["id"] in ("s1", "s2")}, {"s1": 6, "s2": 6})
        self.assertGreater(full["cycles"], fits["cycles"])

    def test_a_class_that_keeps_its_unit(self):
        """`holds` in the class or in the entry, and the unit's own rate without it, on an out-of-order core and on one that starts in order."""
        slow = {**TOY, "work": [{**w, "holds": v(5)} if w["id"] == "mul" else w for w in TOY["work"]]}
        for order in (None, "in"):
            ways = [({**c, "cores": [{"id": "a", "order": order}]}, ops, want) for c, ops, want in (
                (TOY, [op("mul", defs="x1")], 1), (slow, [op("mul", defs="x1")], 5), (slow, [op("mul", defs="x1", holds=2)], 2), (TOY, [op("fp", defs="v1", holds=4), op("fp", defs="v2")], 5))]
            for chip, ops, want in ways:
                self.assertAlmostEqual(model.run(chip, "a", [dict(x) for x in ops], 60)["cycles"], want, delta=.1)
                self.assertEqual(max(x["cycles"] for x in model.least(chip, "a", ops)), want)

    def test_an_unknown_number_of_units_is_said(self):
        says = lambda got: [t for t in got["left_out"] if "how many there are isn't known" in t]  # noqa: E731
        self.assertEqual(len(says(go([op("mul", defs=f"x{i}") for i in range(3)]))), 1)
        self.assertTrue(says(go([op("mul", defs=f"x{i}") for i in range(3)]))[0].startswith("mulu:"))
        self.assertEqual(says(go([op("mul", "x1", "x1")])), [])                 # a chain: nothing waits for the unit
        known = {**TOY, "pipeline": [{**p, "count": v(1)} if p["id"] == "mulu" else p for p in TOY["pipeline"]]}
        self.assertEqual(says(model.run(known, "a", [op("mul", defs=f"x{i}") for i in range(3)], 60)), [])
        inorder = {**TOY, "cores": [{"id": "a", "order": "in"}]}
        self.assertEqual(len(says(model.run(inorder, "a", [op("mul", defs=f"x{i}") for i in range(3)], 60))), 1)

    def test_a_late_adder(self):
        """An add may start with the add it needs, in a second adder a cycle later down the pipe, and then its own result is a cycle later too."""
        feeds = {"int": [{"to": ["int"], "latency": v(0), "later": v(1)}], "load": [{"to": ["int"], "latency": v(1), "later": v(1)}]}
        work = [{**w, **({"feeds": feeds[w["id"]]} if w["id"] in feeds else {}), **({"latency": v(2)} if w["id"] == "load" else {})} for w in TOY["work"]]
        chip = {**TOY, "work": work, "cores": [{"id": "a", "order": "in"}], "pipeline": [{**p, "width": v(2)} if p["id"] == "decode" else p for p in TOY["pipeline"] if p["id"] not in ("sched", "lsq", "fpq")]}
        run = lambda *ops, **more: model.run(chip, "a", [dict(x) for x in ops], 60, **more)  # noqa: E731
        starts = lambda got: [x["issued"] - got["life"][0]["issued"] for x in got["life"]]  # noqa: E731
        a, b, c, d = op("int", "x9", "x1"), op("int", "x1", "x2"), op("int", "x2", "x3"), op("int", "x3", "x4")
        self.assertEqual(starts(run(a, b, c, d, keep=(0, 1))), [0, 0, 1, 2])   # b is late, so c gets b's result a cycle later, and is late in its turn
        self.assertAlmostEqual(run(a, b)["cycles"], 1, delta=.05)              # one pair still starts together
        self.assertAlmostEqual(run(op("int", "x1 x2", "x0"), op("int", "x2 x0", "x1"))["cycles"], 2, delta=.05)
        self.assertAlmostEqual(run(op("int", "x1 x2 flags", "x0 flags"), op("int", "x4 x5 flags", "x3 flags"))["cycles"], 2, delta=.05)
        self.assertAlmostEqual(run(op("load", "x0", "x1"), op("int", "x0 x1", "x0"))["cycles"], 3, delta=.05)
        idle = op("int", "x9", "x8")                                           # late enough to have b's operand the ordinary way: nothing is added
        self.assertEqual(starts(run(a, idle, b, c, keep=(0, 1))), [0, 0, 1, 1])

    def test_removed_and_joined(self):
        """A copy takes a slot and no unit, and its reader waits for the copied. A joined branch takes neither."""
        got = go([op("int", "x1", "x1"), op("move", "x1", "x2", removed=True), op("int", "x2", "x1"), op("branch", taken=True, joined=True)], 100)
        self.assertAlmostEqual(got["cycles"], 2, 1)
        self.assertEqual([s["how"] for s in got["life"][:4]], ["run", "removed", "run", "joined"])

    def test_groups(self):
        """Seven to a place: 32 places hold 224 instructions that write nothing, but only 32 loads."""
        big = {**TOY, "pipeline": [({**p, "packs": v(7)} if p["id"] == "rob" else {**p, "size": v(500)} if p["id"] in ("loads", "sched", "lsq") else p) for p in TOY["pipeline"]]}
        nops = model.run(big, "a", [dict(SLOW, latency=200, rate=1)] + [op("nop", removed=True) for _ in range(600)], 6)
        self.assertEqual(nops["first"]["queue"], "rob")
        self.assertLess(abs(nops["first"]["cycle"] - 224 / 4), 6)
        loads = model.run(big, "a", [dict(SLOW, latency=200, rate=1)] + [op("load", "x9") for _ in range(100)], 6)
        self.assertLess(abs(loads["first"]["cycle"] - 32 / 4), 4)

    def test_a_queue_on_the_way_to_a_unit(self):
        """Behind a load of 100 cycles, others go in and wait in their scheduler once the load queue is full: the core takes in the queue and the scheduler together."""
        toy = {**TOY, "pipeline": [{**p, "held": ["issued", "retired"]} if p["id"] == "loads" else {**p, "size": v(200)} if p["id"] in ("rob", "regs") else p for p in TOY["pipeline"]]}
        prog = [op("load", "x1", "x2", level=("memory", 100)), *[op("load", "x1", "x3")] * 40]
        got = model.run(toy, "a", [dict(x) for x in prog], 20)
        q = {x["id"]: x for x in got["queues"]}
        self.assertEqual((q["loads"]["most"], q["lsq"]["most"]), (8, 8))
        self.assertGreater(got["slots"]["back:lsq"], got["slot_total"] / 2)
        self.assertGreater(got["cycles"], 100)

    def test_jumps_in_a_group(self):
        """A group that may run across one jump only: a loop of 2 on a core of 4 takes a cycle each turn, and less without the limit."""
        def cycles(limit):
            chip = {**TOY, "pipeline": [{**p, **({"jumps": v(limit)} if limit else {})} if p["id"] == "decode" else p for p in TOY["pipeline"] if p["id"] != "jump"]}
            return model.run(chip, "a", [op("nop", removed=True), dict(JUMP)], 200)["cycles"]
        self.assertAlmostEqual(cycles(1), 1, 1)
        self.assertLessEqual(cycles(None), 1)

    def test_in_order(self):
        """An in-order core: a rewritten register holds nothing up unless the chip says so, and a result may reach some users sooner."""
        def core(more, feeds):
            work = [{"id": k, "core": "a", "name": k, "latency": v(n), **({"feeds": feeds} if k == "int" else {})} for k, n in (("int", 1), ("load", 3), ("store", 1))]
            return {"id": "toy", "name": "Toy", "cores": [{"id": "a", "name": "Core", "order": "in", **more}], "work": work, "curves": [],
                    "pipeline": [part("start", "width", "middle", width=2), part("alu", "unit", count=2, takes=["int"]), part("ls", "unit", takes=["load", "store"])]}
        def cycles(ops, more={}, feeds=[]):
            return model.run(core(more, feeds), "a", ops, 200)["cycles"]
        load = [{"class": "load", "uses": ["x1"], "defs": ["x0"]}]
        self.assertAlmostEqual(cycles(load), 1, 1)
        self.assertAlmostEqual(cycles(load, {"rewrite": "waits"}), 3, 1)
        ring = [{"class": "int", "uses": ["x3"], "defs": ["x0"]}, {"class": "load", "uses": ["x0"], "defs": ["x3"]}]
        feeds = lambda way: [{"to": ["load"], "as": way, "latency": v(0)}]  # noqa: E731
        self.assertAlmostEqual(cycles(ring), 4, 1)                                     # 1 for the add, 3 for the load
        self.assertAlmostEqual(cycles(ring, {}, feeds("address")), 3, 1)               # the load starts beside its add
        self.assertAlmostEqual(cycles(ring, {}, feeds("data")), 4, 1)                  # what it reads is an address

    def test_a_branch_that_changes_its_way(self):
        """Fetching rests as long as the rule says, unless something else takes longer anyway."""
        chip = {**TOY, "pipeline": [*TOY["pipeline"], part("a_change", "rule", "front", latency=1, size=10)]}
        slow = [op("mul", "x0", "x0"), JUMP]
        for prog, steady, turned in (([JUMP], 1, 2), (slow, 3, 3)):
            late = [*prog[:-1], {**JUMP, "turned": True}]
            self.assertAlmostEqual(model.run(chip, "a", prog, 200)["cycles"], steady, 1)
            self.assertAlmostEqual(model.run(chip, "a", late, 200)["cycles"], turned, 1)
            self.assertAlmostEqual(model.run(TOY, "a", late, 200)["cycles"], steady, 1)            # a chip without the rule

    def test_life(self):
        got = go([op("int", "x9", "x1"), op("mul", "x1", "x2"), op("int", "x2", "x3")], 30, keep=(0, 1))
        a, b, c = got["life"]
        self.assertEqual([s["renamed"] for s in (a, b, c)], [a["renamed"]] * 3)
        self.assertEqual((b["issued"], c["issued"]), (a["done"], b["done"]))
        self.assertEqual((c["waits"][0]["kind"], c["waits"][0]["op"], c["waits"][0]["cycles"]), ("result", 1, 4))
        self.assertEqual([a["retired"], b["retired"], c["retired"]], [a["done"], b["done"], c["done"]])

    def test_a_latency_that_is_not_whole(self):
        self.assertAlmostEqual(go([op("int", "x1", "x1", latency=2.667)], 300)["cycles"], 2.667, 1)

    def test_what_is_not_known_is_said(self):
        less = {**TOY, "pipeline": [({**p, "size": {"value": None, "kind": "unknown", "source": "x", "note": "y"}} if p["id"] == "loads" else p) for p in TOY["pipeline"]]}
        got = model.run(less, "a", [op("load", "x9", "x1")], 40)
        self.assertTrue(any("loads" in x for x in got["left_out"]))


if __name__ == "__main__":
    unittest.main()
