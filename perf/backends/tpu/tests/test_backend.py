"""How a capture's time is split, on made-up captures whose answer is known. No TPU is needed, and none of these numbers is a measurement."""
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import backends  # noqa: E402
import record  # noqa: E402

tpu = backends.load("tpu")
E, L, P = tpu.xplane.Event, tpu.xplane.Line, tpu.xplane.Plane
PEAK = {"device_type_string": "Made-up TPU", "peak_teraflops_per_second": 100.0, "peak_hbm_bw_gigabytes_per_second": 1000.0}


def main_memory(size):
    """MemoryAccessed {operation: read, space: HBM, bytes: size} as XProf writes it."""
    number = b""
    while size > 127:
        number, size = number + bytes([size & 127 | 128]), size >> 7
    inner = b"\x08\x01\x10\x01\x18" + number + bytes([size])
    return b"\n" + bytes([len(inner)]) + inner


def op(kind, start, seconds, flops=0, hbm=0, text="f32[256,256]", line=7):
    return E(text, start, seconds, {"hlo_category": kind, "flops": flops, "memory_access_breakdown": main_memory(hbm), "source": f"/x/model.py:{line}", "shown": kind})


def capture(ops, mods=None, host=(), chips=1):
    out = [P(f"/device:TPU:{i}", [L("XLA Modules", mods or [E("jit_step(1)", 0.0, 1.0, {})]), L("XLA Ops", ops)], dict(PEAK)) for i in range(chips)]
    return out + [P("/host:CPU", [L("main", list(host))])]


def shares(planes):
    rec = tpu.explain(planes, "x.pb", b"x")
    assert record.problems(rec) == [], record.problems(rec)
    return rec, {c["id"]: round(c["share"], 3) for c in rec["causes"]}


class Split(unittest.TestCase):
    def test_busy_matrix_unit(self):
        self.assertEqual(shares(capture([op("convolution fusion", 0, 1, flops=80e12)]))[1], {"compute": 1.0})

    def test_main_memory(self):
        rec, got = shares(capture([op("loop fusion", 0, 1, flops=1e9, hbm=int(900e9))]))
        self.assertEqual(got, {"memory": 1.0})
        self.assertAlmostEqual(rec["moves"][0]["bytes"], 900e9)

    def test_a_loop_is_not_counted_twice(self):
        ops = [op("while", 0, 1, flops=80e12, hbm=int(900e9)), op("convolution fusion", 0.0, 0.6, flops=48e12), op("all-reduce", 0.6, 0.4)]
        rec, got = shares(capture(ops))
        self.assertEqual(got, {"compute": 0.6, "transfer": 0.4})
        self.assertEqual(rec["moves"][0]["bytes"], 0)

    def test_an_idle_chip_and_what_the_host_did(self):
        mods = [E("a(1)", 0.0, 0.2, {}), E("a(1)", 0.8, 0.2, {})]
        ops = [op("convolution fusion", 0, 0.2, flops=16e12), op("convolution fusion", 0.8, 0.2, flops=16e12)]
        host = [E("PjRt Compile", 0.2, 0.3, {}), E("Compile again", 0.3, 0.2, {}), E("TransferToDevice", 0.45, 0.15, {})]
        self.assertEqual(shares(capture(ops, mods, host))[1], {"compute": 0.4, "overhead": 0.3, "launch": 0.2, "transfer": 0.1})

    def test_unknown_time_stays_unexplained(self):
        rec, got = shares(capture([op("sort", 0, 0.5), op("convolution fusion", 0.5, 0.3, flops=24e12)]))
        self.assertEqual(got, {"compute": 0.3})
        self.assertAlmostEqual(rec["unexplained"], 0.7)

    def test_chips_and_lines(self):
        rec, got = shares(capture([op("all-gather", 0, 0.75, line=3), op("convolution fusion", 0.75, 0.25, flops=20e12, line=9)], chips=4))
        self.assertEqual(got, {"transfer": 0.75, "compute": 0.25})
        self.assertEqual([(x["line"], round(x["share"], 2)) for x in rec["lines"]], [(3, 0.75), (9, 0.25)])
        self.assertEqual(sum(u["kind"] == "chip" for u in rec["units"]), 4)


class Files(unittest.TestCase):
    def test_no_tpu_in_it(self):
        with self.assertRaisesRegex(ValueError, "no program on a TPU"):
            tpu.explain([P("/host:CPU")], "x.pb", b"")

    def test_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            z = Path(tmp, "c.zip")
            with zipfile.ZipFile(z, "w") as f:
                for n in ("a", "b"):
                    f.writestr(f"tpu_capture/{n}/trace.xplane.pb", b"")
            for asked, said in ((None, "2 programs"), ("c", "no program called c")):
                with self.assertRaisesRegex(LookupError, said):
                    tpu._open(z, asked)

    def test_a_program_nobody_captured(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "x.py").write_text("x = 1\n")
            with self.assertRaisesRegex(RuntimeError, "No saved TPU capture"):
                tpu.why(backends.Request(Path(tmp, "x.py")))


if __name__ == "__main__":
    unittest.main()
