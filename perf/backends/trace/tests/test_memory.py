"""PyTorch's memory snapshot, and the reader of plain pickles: python3 perf/backends/trace/tests/test_memory.py

The snapshots are made up by planted/memory_make.py; planted/memory_answers.json was written first. No real snapshot was read.
"""
import json
import os
import pickle
import random
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLANTED = HERE.parent / "planted"
sys.path[:0] = [str(HERE.parent), str(HERE.parents[2]), str(PLANTED)]
import backends  # noqa: E402
import flame  # noqa: E402
import memory_make  # noqa: E402
import ml_memory  # noqa: E402
import plain_pickle  # noqa: E402
import record  # noqa: E402

ANSWERS = {k: v for k, v in json.loads((PLANTED / "memory_answers.json").read_text()).items() if k != "about"}
MiB = 1 << 20


def why(path):
    return backends.why(backends.Request(path=Path(path)), "trace")


class Planted(unittest.TestCase):
    def test_the_files_are_what_their_maker_writes(self):
        for name, data in memory_make.files().items():
            self.assertEqual(plain_pickle.loads(data), plain_pickle.loads((PLANTED / name).read_bytes()), name)

    def test_every_answer_written_down_first_is_found(self):
        for name, want in ANSWERS.items():
            with self.subTest(name):
                (c,) = ml_memory.read((PLANTED / name).read_bytes())
                a = ml_memory.account(c)
                for k in ("peak", "end", "reserved", "in_pieces", "largest_piece", "asked", "card_free"):
                    self.assertEqual(a[k], None if want[k] is None else want[k] * MiB, k)
                self.assertEqual(a["verdict"], want["verdict"])
                file, line, held = want["holder"]
                self.assertEqual(max((v, f[1], f[2]) for f, v in a["peak_by"].items()), (held * MiB, file, line))
                self.assertEqual([[f[1], f[2]] for f, *_ in a["grows"]], [want["grows"]] if want["grows"] else [])

    def test_the_record_and_its_flame_are_sound(self):
        for name, want in ANSWERS.items():
            with self.subTest(name):
                rec = why(PLANTED / name)
                f = rec.pop("flame")
                self.assertEqual((record.problems(rec), flame.problems(f)), ([], []))
                self.assertEqual((flame.width(f, "peak")["total"], flame.width(f, "end")["total"]), (want["peak"] * MiB, want["end"] * MiB))
                self.assertEqual(max(m["total"] for m in f["moments"]), want["peak"] * MiB)
                self.assertEqual("Memory ran out" in rec["answer"], want["asked"] is not None)
                self.assertEqual("grows" in rec["answer"], want["grows"] is not None)
                self.assertNotIn("/work", json.dumps([rec, f]))
                self.assertEqual("expandable_segments" in json.dumps(rec["advice"]), want["verdict"] == "pieces")


class History(unittest.TestCase):
    def test_what_came_after_the_memory_ran_out_is_taken_back(self):
        """A program that catches the error frees much before it takes the snapshot."""
        c = memory_make.Card()
        got = [c.take(50, memory_make.frames("cache.py", 5, "fill")) for _ in range(4)]
        c.free(got[1])
        c.note("oom", 80, memory_make.frames("model.py", 30, "head"), device_free=40 * MiB)
        for at in (got[0], got[2], got[3]):
            c.free(at)
        a = ml_memory.account(ml_memory.read(pickle.dumps(c.snapshot()))[0])
        self.assertEqual((a["at_oom"], a["in_pieces"], a["largest_piece"], a["exact"], a["verdict"]), (150 * MiB, 50 * MiB, 50 * MiB, False, "pieces"))

    def test_a_single_forward_pass_is_not_a_leak(self):
        c = memory_make.Card()
        for _ in range(30):
            t = c.take(40, memory_make.frames("model.py", 8, "scores"))
            c.take(40, memory_make.frames("model.py", 20, "forward"))
            c.free(t)
        self.assertEqual(ml_memory.read(pickle.dumps(c.snapshot()))[0].grows(), [])

    def test_many_moments_in_one_pass_are_the_same_as_one_by_one(self):
        c = ml_memory.read((PLANTED / "mem_grows.pickle").read_bytes())[0]
        for i, by in c.moments(range(c.count + 1)):
            self.assertEqual(by, dict(c.at(i)))
            self.assertEqual(sum(by.values()), c.total[i])

    def test_without_a_history_and_on_two_cards(self):
        s = memory_make.fine()
        s["device_traces"] = [[], []]
        s["segments"].append({**s["segments"][0], "device": 1, "blocks": s["segments"][0]["blocks"] * 2})
        cards = ml_memory.read(pickle.dumps(s))
        self.assertEqual([c.number for c in cards], [0, 1])
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "x.pkl"
            f.write_bytes(pickle.dumps(s))
            self.assertTrue(any("no history" in c for c in why(f)["caveats"]))

    def test_the_backward_pass_is_put_on_its_forward_line(self):
        got = ml_memory.Paths().of({"frames": [{"filename": "??", "line": 0, "name": "torch::autograd::Engine"}], "forward_frames": ['  File "/work/model.py", line 21, in forward\n    x = f(x)\n']})
        self.assertEqual(ml_memory.own(got), ("forward", "model.py", 21, "own"))


class Attack:
    def __init__(self, path):
        self.path = path

    def __reduce__(self):
        return os.system, (f"touch {self.path}",)


class Pickles(unittest.TestCase):
    def test_plain_data_comes_back_as_it_was(self):
        random.seed(4)
        shared = [1, "a"]
        data = {"a": [1, -1, 255, 256, 65536, -2 ** 31, 2 ** 40, -2 ** 70, 1.5, None, True, False], "long": "é" * 300, "none": [], "t": ((), (1,), (1, 2), (1, 2, 3), tuple(range(9))), "s": [shared, shared], 5: {"x": {}},
                "many": [{"k": random.randrange(1 << 50), "v": str(i)} for i in range(3000)]}
        for protocol in (2, 3, 4, 5):
            got = plain_pickle.loads(pickle.dumps(data, protocol))
            self.assertEqual(got, data)
            self.assertIs(got["s"][0], got["s"][1])

    def test_a_malicious_file_does_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            mark, f = Path(d) / "ran", Path(d) / "x.pickle"
            snapshot = memory_make.fine()
            for protocol in (2, 3, 4, 5):
                for bad in (Attack(mark), {**snapshot, "extra": Attack(mark)}):
                    f.write_bytes(pickle.dumps(bad, protocol))
                    with self.assertRaisesRegex(Exception, "can run code. It was not carried out"):
                        why(f)
                    self.assertFalse(mark.exists())
            pickle.loads(f.read_bytes())                    # the same file does run its command with Python's own reader, so the test tests something
            self.assertTrue(mark.exists())

    def test_every_other_instruction_is_refused(self):
        plain = set(b"hj\x94qrKMJ\x8a\x8cX\x8d(}])useat\x85\x86\x87N\x88\x89G\x95\x80.")
        for op in range(256):
            if op not in plain:
                with self.assertRaises(plain_pickle.NotPlain):
                    plain_pickle.loads(b"\x80\x04N" + bytes((op,)) + b"os\nsystem\n.")
        self.assertTrue(set(b"cRbioPQ\x81\x82\x83\x84\x92\x93").isdisjoint(plain))

    def test_the_reader_has_nothing_that_could_run_code(self):
        source = (HERE.parent / "plain_pickle.py").read_text()
        for word in ("import pickle", "from pickle", "__import__", "importlib", "eval(", "exec(", "getattr("):
            self.assertNotIn(word, source)

    def test_damaged_files_are_refused_in_words(self):
        whole = pickle.dumps(memory_make.pieces(), 4)
        random.seed(7)
        for i in range(400):
            data = bytearray(whole[:4000] if i % 2 else whole[:random.randrange(3, 4000)])
            for _ in range(i % 5):
                data[random.randrange(2, len(data))] = random.randrange(256)
            try:
                plain_pickle.loads(bytes(data))
            except plain_pickle.NotPlain:
                pass
        for bad in (b"\x80\x04.", b"\x80\x04(.", b"\x80\x04K\x01K\x02s.", b"\x80\x04K\x01a.", b"\x80\x04\x8a\xff" + b"\x01" * 255 + b".", b"\x80\x04X\xff\xff\xff\x7fabc.", b"\x80\x04}K\x01)\x85K\x01s."):
            with self.assertRaises(plain_pickle.NotPlain):
                plain_pickle.loads(bad)

    def test_a_list_named_many_times_is_not_walked_for_ever(self):
        block = [{"address": 1, "size": 1, "state": "inactive"}] * 10000
        with self.assertRaisesRegex(ml_memory.NotASnapshot, "over 5,000,000"):
            ml_memory.read(pickle.dumps({"segments": [{"device": 0, "blocks": block}] * 10000, "device_traces": []}))

    def test_the_timeline_says_where_a_snapshot_goes(self):
        import trace_read
        with self.assertRaisesRegex(trace_read.NotATrace, "explorer.py why mem_fine.pickle"):
            trace_read.read(PLANTED / "mem_fine.pickle")

    def test_another_pickle_says_what_it_isnt(self):
        with self.assertRaisesRegex(ml_memory.NotASnapshot, "not a memory snapshot"):
            ml_memory.read(pickle.dumps([1, 2]))


if __name__ == "__main__":
    unittest.main()
