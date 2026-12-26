"""The Metal backend from saved AIR and made-up times, on any computer; the last class also asks this Mac's GPU, when there is one.

    python3 perf/backends/metal/tests/test_metal.py
"""
import re
import struct
import sys
import tempfile
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2]), str(HERE.parent)]
import metal_air as A  # noqa: E402
import metal_explain as explain  # noqa: E402
import metal_facts as facts  # noqa: E402
import metal_plan as plan  # noqa: E402
import metal_program as program  # noqa: E402
import metal_run as R  # noqa: E402
import record  # noqa: E402


def kernel(name):
    return A.Kernel((HERE / "saved" / f"{name}.ll").read_text())


def body(text, name):
    return re.search(rf"^define [^\n]*@{name}\(.*?^\}}", text, re.M | re.S)[0]


class Reads(unittest.TestCase):
    def test_lines_are_the_persons_own_even_inside_apples_headers(self):
        k = kernel("mixed")
        self.assertEqual({o.line for o in k.ops() if o.kind.startswith("air.fast_sin")}, {5})
        self.assertEqual({o.line for o in k.ops() if o.kind.startswith("air.fast_sqrt")}, {17})
        self.assertEqual({o.line for o in k.ops() if o.atomic}, {20})
        self.assertEqual({o.file for o in k.ops() if o.file}, {"/work/mixed.metal"})

    def test_accesses_and_their_buffers(self):
        k = kernel("mixed")
        got = sorted((k.base(o.pointer)["name"], "atomic" if o.atomic else o.kind) for o in k.sites)
        self.assertEqual(got, [("hits", "atomic"), ("next", "load"), ("next", "load"), ("y", "load"), ("y", "store")])

    def test_a_loop_that_ends_when_memory_says_so_is_known(self):
        self.assertTrue(kernel("mixed").tainted)
        self.assertFalse(kernel("rays").tainted)
        self.assertEqual(len(kernel("rays").loops), 1)

    def test_a_wrong_name_says_what_there_is(self):
        with self.assertRaisesRegex(A.Cant, "There are: march"):
            A.Kernel((HERE / "saved/rays.ll").read_text(), "marsh")

    def test_a_division_by_a_known_number_is_not_a_division(self):
        self.assertEqual(A.price(A.Op("  %a = udiv i32 %b, 10")), "mul")
        self.assertEqual(A.price(A.Op("  %a = urem i32 %b, 8")), "int")
        self.assertEqual(A.price(A.Op("  %a = urem i32 %b, %c, !dbg !5")), "idiv")
        self.assertEqual((A.price(A.Op("  %a = fmul fast <4 x float> %b, %c")), A.lanes(A.Op("  %a = fmul fast <4 x float> %b, %c"))), ("float", 4))

    def test_a_multiplication_joined_to_an_addition_counts_once(self):
        b = A.Block("x")
        b.ops = [A.Op("  %a = fmul fast float %b, %c"), A.Op("  %d = fadd fast float %a, %e")]
        self.assertEqual(A.merged(b), {"%a"})


class Rewrites(unittest.TestCase):
    def check(self, text, name):
        """Every value is made once and every value used is made: what the compiler would refuse first."""
        whole = body(text, name)
        made = re.findall(r"^  (%[\w.$-]+) = ", whole, re.M)
        self.assertEqual(len(made), len(set(made)))
        head = whole.splitlines()[0]
        labels = {"%" + x for x in re.findall(r"^([\w.$-]+):", whole, re.M)}
        have = set(made) | labels | set(re.findall(r"%[\w.$-]+", head))
        used = set(re.findall(r"%[\w.$-]+", re.sub(r'%"[^"]*"|%struct[\w.$:]*', "", whole)))
        self.assertEqual(used - have, set())

    def test_counting(self):
        for name, fn in (("mixed", "mixed"), ("rays", "march"), ("relay", "smooth")):
            text, layout = kernel(name).counting()
            self.check(text, fn)
            self.assertEqual(layout["words"], 4 * len(layout["blocks"]) + 2 + len(layout["far"]))
            self.assertIn("kx_blown", body(text, fn))

    def test_switches(self):
        for how in ({}, {"atomics": False}, {"uniform": True}):
            self.check(kernel("rays").switches(**how), "march")
        k = kernel("mixed")
        self.assertIn("kx_f_", k.switches())        # its loop ends when memory says so, so it needs the guard
        self.assertNotIn("kx_f_", kernel("rays").switches())

    def test_atomics_become_plain(self):
        text = body(kernel("mixed").switches(atomics=False), "mixed")
        self.assertNotIn("@air.atomic", text)
        self.check(kernel("mixed").switches(atomics=False), "mixed")

    def test_barriers_go(self):
        k = kernel("relay")
        self.assertIn("@air.wg.barrier", body(k.switches(), "smooth"))
        self.assertNotIn("@air.wg.barrier", body(k.switches(barriers=False), "smooth"))

    def test_a_kernel_that_uses_the_extra_buffers_is_refused(self):
        text = (HERE / "saved/rays.ll").read_text().replace('!"air.location_index", i32 0', '!"air.location_index", i32 30')
        with self.assertRaisesRegex(A.Cant, "buffer 30"):
            A.Kernel(text).counting()


class Plans(unittest.TestCase):
    def test_what_is_made_up(self):
        p = plan.Plan(kernel("mixed"))
        self.assertEqual((p.dims, p.grid, p.most), (1, [1024, 1, 1], [1 << 20, 1, 1]))
        by = {a["name"]: a for a in p.k.arguments}
        self.assertEqual(struct.unpack("<I", p.value(by["n"])), (1024,))
        self.assertEqual((p.fill(by["next"])["fill"], p.fill(by["next"])["below"]), ("int32", 1024))
        self.assertEqual((p.fill(by["y"])["fill"], p.fill(by["hits"])["fill"]), ("float", "zero"))
        self.assertEqual(p.groups(), {"0": 4096})

    def test_what_the_person_said(self):
        p = plan.Plan(kernel("mixed"), {"n": 77, "y": 3000}, 64)
        by = {a["name"]: a for a in p.k.arguments}
        self.assertEqual(struct.unpack("<I", p.value(by["n"])), (77,))
        self.assertEqual((p.bytes_of(by["y"]), p.most), (16384, [64, 1, 1]))
        with self.assertRaisesRegex(plan.Refused, "no argument called m"):
            plan.Plan(kernel("mixed"), {"m": 1})

    def test_masks_keep_an_access_inside_its_buffer(self):
        p = plan.Plan(kernel("mixed"))
        b = p.bind({0: 4096})
        import base64
        masks = struct.unpack("<7Q", base64.b64decode(b[str(A.LIMITS)]["bytes"]))
        self.assertTrue(all(not (m + 1) & m for m in masks[:5]))
        self.assertEqual(masks[5:], (1, 1))
        self.assertEqual(masks[0], 4095)


PRICE = {"turn": 1.0, "float": 1.0, "half": 1.0, "int": 1.0, "mul": 1.0, "convert": 1.0, "idiv": 8.0, "fdiv": 4.0, "sqrt": 4.0, "rsqrt": 4.0, "sin": 8.0, "exp": 8.0, "exp2": 4.0, "log2": 4.0,
         "device": 0.1, "store": 0.1, "group": 0.1, "atomic": 1.0, "barrier": 1.0, "simd": 1.0}


def lab(name="rays", each=10, lanes=1.0, groups=(5,) * 64):
    """A lab whose blocks each ran `each` times, without a GPU."""
    k = kernel(name)
    ran = {b.name: (each, each / 32 / lanes) for b in k.blocks}
    return types.SimpleNamespace(k=k, ran=ran, work=list(groups), pipes={"own": {"width": 32, "most_threads": 1024}}, path=Path("/work") / f"{name}.metal")


def times(**ratios):
    return {k.replace("_", " "): [types.SimpleNamespace(gpu=v, ref=1.0)] * 5 for k, v in ratios.items()}


class Accounts(unittest.TestCase):
    def setUp(self):
        self.cores, R.cores = R.cores, lambda: 10

    def tearDown(self):
        R.cores = self.cores

    def shares(self, lab_, got, price=None):
        _, shares, says, _ = explain.account(lab_, got, price)
        self.assertLessEqual(sum(shares.values()), 1.0000001)
        self.assertEqual(set(shares), set(says))
        return shares

    def test_memory_and_what_no_evidence_explains(self):
        s = self.shares(lab(), times(own=100, empty=1, copies=400, far=100, near=20, middle=30))
        self.assertAlmostEqual(s["memory"], 0.7)
        self.assertAlmostEqual(s["l1_miss"], 0.1)
        self.assertNotIn("compute", s)                  # nobody measured what arithmetic costs, so it isn't claimed

    def test_free_cores(self):
        got = times(own=100, empty=1, copies=100, far=100, near=100, middle=100)
        self.assertAlmostEqual(self.shares(lab(groups=[5]), got)["occupancy"], 0.75)
        self.assertAlmostEqual(self.shares(lab(groups=[5] * 63 + [5000]), got)["imbalance"], 0.75)

    def test_arithmetic_is_never_more_than_what_is_left(self):
        s = self.shares(lab(each=10 ** 6), times(own=100, empty=1, copies=400, far=100, near=40, middle=40), PRICE)
        self.assertAlmostEqual(s["memory"] + s["compute"], 1.0)
        s = self.shares(lab(each=1), times(own=100, empty=1, copies=400, far=100, near=100, middle=100), PRICE)
        self.assertLess(s["compute"], 0.3)

    def test_overlapping_experiments_are_scaled_to_the_time_there_is(self):
        s = self.shares(lab(), times(own=100, empty=60, copies=400, far=100, near=10, middle=10))
        self.assertAlmostEqual(sum(s.values()), 1.0)


class Doubts(unittest.TestCase):
    """An answer says itself when to trust it less: in its first lines, and why under what to keep in mind."""

    def setUp(self):
        self.kept = R.cores, R.version, R.clocks, facts.known
        R.cores, R.version, R.clocks, facts.known = lambda: 10, lambda: "toy", lambda: {}, lambda name: None

    def tearDown(self):
        R.cores, R.version, R.clocks, facts.known = self.kept

    def answer(self, seconds, groups=(5,) * 64, **ratios):
        """A whole record made from made-up times: `seconds` for the kernel as it is, and each experiment's time beside it."""
        import energy
        one = lab("rays", groups=groups)
        one.plan, one.chip, one.main, one.cant, one.group = plan.Plan(one.k), {"name": "Toy", "system": "0"}, "own", [], [1024, 1, 1]
        one.path = HERE.parent / "planted/rays.metal"
        got = {k: [types.SimpleNamespace(gpu=v / ratios["own"] * seconds, ref=seconds / ratios["own"], encode=1e-6, commit=1e-6, queue=1e-6, notify=1e-6)] * 5 for k, v in ratios.items()}
        rec = explain.record(one, got, energy.unknown("a meter"), 1.0)
        self.assertEqual(record.problems(rec), [])
        return rec

    def test_a_clear_answer_has_no_note(self):
        rec = self.answer(1e-3, own=100, empty=1, copies=400, far=100, near=20, middle=30)
        self.assertEqual(rec["causes"][0]["id"], "memory")
        self.assertNotIn("Less sure", rec["answer"])

    def test_causes_it_has_missed(self):
        rec = self.answer(1e-3, groups=[5] * 63 + [5000], own=100, empty=1, copies=100, far=100, near=100, middle=100)
        self.assertEqual(rec["causes"][0]["id"], "imbalance")
        for cause in ("sync", "imbalance", "divergence"):
            short, why = explain.doubts([{"id": cause, "share": 0.9}], 1e-3)
            self.assertIn(cause, short)
            self.assertIn(explain.LESS_SURE[cause], why[0])
        self.assertIn("Less sure: imbalance", rec["answer"])
        self.assertTrue(any(explain.LESS_SURE["imbalance"] in c for c in rec["caveats"]))

    def test_a_tie_names_both_and_keeps_the_order(self):
        rec = self.answer(1e-3, own=100, empty=1, copies=400, far=100, near=10, middle=52)
        first, second = rec["causes"][:2]
        self.assertEqual((first["id"], second["id"]), ("memory", "l1_miss"))
        self.assertLess(first["share"] - second["share"], explain.TIE)
        for part in (first["detail"], second["detail"], "too close to rank"):
            self.assertIn(part, rec["answer"])
        self.assertEqual(record.main_cause(rec), "memory")      # the largest share, tie or not
        apart = [{"id": "memory", "share": 0.5}, {"id": "l1_miss", "share": 0.39}]
        self.assertEqual((explain.tied(apart), explain.doubts(apart, 1e-3)), (False, ("", [])))

    def test_a_short_dispatch(self):
        rec = self.answer(9e-5, own=100, empty=1, copies=400, far=100, near=20, middle=30)
        self.assertIn("under 0.1 ms", rec["answer"])
        self.assertEqual(explain.doubts([], 1.1e-4), ("", []))

    def test_the_command_the_page_and_the_agents_all_get_it(self):
        sys.path.insert(0, str(HERE.parents[3] / "profiler"))
        import cli
        import mcp
        import profile_api as api
        rec = self.answer(9e-5, own=100, empty=1, copies=400, far=100, near=10, middle=52)
        k = {"id": "20261225-000000-0000", "when": "2026-12-25T00:00:00", "record": rec,
             "request": {"backend": "metal", "path": rec["subject"]["file"], "function": "march", "inputs": {}, "threads": None, "command": None, "target": None, "folder": None}}
        page = api.view.page(k, api.ATTEMPTS.plan(k), api.ATTEMPTS.closeups.command)
        said, agent = " ".join(cli.answer_text(k).split()), mcp.summary(k)
        for short in ("Less sure: ", "too close to rank", "a dispatch under 0.1 ms gives unsure shares"):
            for where in (said, page["answer"], agent["answer"]):
                self.assertIn(short, where)
        for why in ("so either may be the larger one: look at both.", "Ask again with more --threads."):
            self.assertIn(why, said)
            for where in (page["caveats"], agent["caveats"]):
                self.assertTrue(any(why in c for c in where), why)


class Programs(unittest.TestCase):
    def buffers(self):
        k = {"a": [1, 10]}
        return [{"commit": 1.0, "start": 1.5, "end": 3.0, "done": 3.25, "kernels": k, "copies": 0}, {"commit": 5.0, "start": 5.0, "end": 6.0, "done": 6.0, "kernels": {}, "copies": 2}]

    def test_every_moment_is_one_thing(self):
        p = program.account({"buffers": self.buffers()}, 0.0, 10.0)
        got = {k: program.length(v) for k, v in p.items()}
        self.assertEqual(got, {"kernels": 1.5, "copies": 1.0, "handed": 0.75, "own": 5.75, "before": 1.0})
        self.assertEqual(sum(got.values()), 10.0)

    def test_kernels_are_told_apart_only_when_they_can_be(self):
        def buffer(t, **k):
            return {"start": 0.0, "end": t, "kernels": {n: [v, v] for n, v in k.items()}}
        got = {tuple(r["names"]): r for r in program.by_kernel([buffer(5.0, a=1, b=1), buffer(7.0, a=2, b=1), buffer(8.0, a=1, b=2)])}
        self.assertAlmostEqual(got[("a",)]["seconds"], 8.0, places=2)
        self.assertEqual(got[("a",)]["source"], "modelled")
        together = program.by_kernel([buffer(5.0, a=1, b=1), buffer(10.0, a=2, b=2)])
        self.assertEqual([(r["names"], r["seconds"], r["source"]) for r in together], [(["a", "b"], 15.0, "measured")])
        mixes = program.by_kernel([buffer(5.0, a=1, b=1, c=3), buffer(9.0, a=2, b=1, c=1)])
        self.assertEqual({r["source"] for r in mixes}, {"measured"})
        self.assertAlmostEqual(sum(r["seconds"] for r in mixes), 14.0)

    def test_the_record_is_one(self):
        import energy
        d = {"begin": 0.0, "end": 10.0, "buffers": self.buffers(), "waits": [], "pipelines": [], "others": 0}
        for b in d["buffers"]:
            b["failed"] = 0
        request = types.SimpleNamespace(command=("python3", "x.py"), path=None, options={})
        rec = program.record(request, d, 10.5, 10.0, energy.unknown("a meter"), 1.0)
        self.assertEqual(record.problems(rec), [])
        self.assertEqual(record.main_cause(rec), "overhead")
        self.assertNotIn("Less sure", rec["answer"])

    def test_a_tie_in_a_program_names_both(self):
        import energy
        d = {"begin": 0.0, "end": 10.0, "buffers": [{**self.buffers()[0], "commit": 0.0, "start": 4.0, "end": 5.5, "done": 5.5, "failed": 0}], "waits": [], "pipelines": [], "others": 0}
        rec = program.record(types.SimpleNamespace(command=("python3", "x.py"), path=None, options={}), d, 10.0, 10.0, energy.unknown("a meter"), 1.0)
        self.assertEqual([c["id"] for c in rec["causes"]], ["overhead", "launch"])
        for part in (rec["causes"][0]["detail"], rec["causes"][1]["detail"], "too close to rank"):
            self.assertIn(part, rec["answer"])


class Facts(unittest.TestCase):
    def test_every_operation_has_a_price(self):
        got = {n: [{"ratio": 4.0, "seconds": 1e-4, "ref": 1e-4, "hz": 1e9, "bytes": 1 << 28, "when": "2026-12-24"}] for n, _ in facts.jobs()}
        c = facts.costs({"chip": {"name": "Toy", "system": "0"}, "cores": 1, "got": got})
        self.assertLessEqual(set(PRICE), set(c["price"]))
        self.assertTrue(all(v >= 0 for v in c["price"].values()))

    def test_the_chips_file_is_one(self):
        sys.path.insert(0, str(HERE.parents[3] / "chips"))
        import check
        got = {n: [{"ratio": 4.0 + 1e-3 * i, "seconds": 1e-4, "ref": 1e-4, "hz": 1e9, "bytes": 1 << 28, "when": "2026-12-24", "encode": 1e-5, "queue": 1e-5, "notify": 1e-5} for i in range(3)] for n, _ in facts.jobs()}
        d = facts.chip({"chip": {"name": "Apple M3", "system": "0", "architecture": "toy", "group_memory": 32768}, "cores": 10, "clocks": {"P1": 338000000}, "got": got})
        self.assertEqual(check.check(d, "m3-gpu"), [])


class Here(unittest.TestCase):
    """This Mac's GPU, with a few thousand threads: counts whose right answer is known."""

    def test_counts_are_exact(self):
        try:
            for t in ("metal", "metallib", "clang"):
                R.find(t)
            host = R.Host()
        except (R.Unavailable, OSError) as err:
            self.skipTest(str(err))
        with host, tempfile.TemporaryDirectory() as tmp:
            try:
                host.ask("info")
            except R.Failed as err:
                self.skipTest(str(err))
            lab_ = explain.Lab(HERE.parent / "planted/rays.metal", None, {}, 4096, tmp, host)
            lab_.plan.grid = [4096, 1, 1]
            lab_.count()
            want, groups = 0, []
            for i in range(4096):
                x = i ^ i >> 16
                for _ in range(2):
                    x = x * 0x45D9F3B & 0xFFFFFFFF
                    x ^= x >> 16
                groups.append(1 + (x & 255))
                want += groups[-1]
            loop = next(iter(lab_.k.loops))
            self.assertEqual(lab_.ran[loop][0], want)
            # half of the lanes take each branch, 200 turns each: a compiler fault once put them all on one side
            both = explain.Lab(HERE.parent / "planted/checker.metal", None, {}, 4096, tmp, host)
            both.plan.grid = [4096, 1, 1]
            both.count()
            self.assertEqual([both.ran[x] for x in both.k.loops], [(4096 * 100, 128 * 200)] * 2)
            # a SIMD group goes on for as long as its longest lane
            self.assertEqual(lab_.ran[loop][1], sum(max(groups[i:i + 32]) for i in range(0, 4096, 32)))


if __name__ == "__main__":
    unittest.main()
