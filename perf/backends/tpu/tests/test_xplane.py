"""The reader, on captures made up here byte by byte from the published layout. None of the numbers came from a TPU."""
import struct
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import xplane  # noqa: E402


def varint(n):
    n &= (1 << 64) - 1
    out = b""
    while n > 127:
        out, n = out + bytes([n & 127 | 128]), n >> 7
    return out + bytes([n])


def msg(*pairs):
    """A message from (field number, value) pairs: whole numbers, floats, text or other messages."""
    out = b""
    for n, v in pairs:
        if isinstance(v, int):
            out += varint(n << 3) + varint(v)
        elif isinstance(v, float):
            out += varint(n << 3 | 1) + struct.pack("<d", v)
        else:
            v = v.encode() if isinstance(v, str) else v
            out += varint(n << 3 | 2) + varint(len(v)) + v
    return out


NAMES = [msg((1, i), (2, msg((1, i), (2, n)))) for i, n in enumerate(("", "flops", "source", "kept.py:7", "peak", "delay")) if i]
KIND = msg((1, 9), (2, msg((1, 9), (2, "%dot.1"), (4, "dot.1"), (5, msg((1, 1), (3, 300))), (5, msg((1, 2), (7, 3))))))
EVENT = msg((1, 9), (2, 2_000_000), (3, 500_000), (4, msg((1, 5), (4, -4))))
GOOD = msg((1, msg((2, "/device:TPU:0"), *[(5, n) for n in NAMES], (4, KIND), (6, msg((1, 4), (2, 197.5))),
                   (3, msg((2, "XLA Ops"), (3, 1_000_000_000), (4, EVENT), (4, msg((1, 9), (2, 3_000_000), (3, 250_000))))))), (4, "host"))


class ReaderTest(unittest.TestCase):
    def test_it_reads_what_was_written(self):
        plane, = xplane.read(GOOD)
        self.assertEqual((plane.name, plane.stats), ("/device:TPU:0", {"peak": 197.5}))
        a, b = plane.line("XLA Ops").events
        self.assertEqual((a.name, a.stats), ("%dot.1", {"flops": 300, "source": "kept.py:7", "shown": "dot.1", "delay": -4}))
        self.assertAlmostEqual(a.start, 1.000002, places=9)
        self.assertAlmostEqual(a.seconds, 5e-7, places=15)
        self.assertNotIn("delay", b.stats)
        self.assertIsNone(plane.line("Steps"))

    def test_unknown_fields_are_passed_over(self):
        self.assertEqual(xplane.read(GOOD + msg((99, "later"), (98, 5)))[0].name, "/device:TPU:0")

    def test_a_damaged_file_is_refused_in_words(self):
        for bad in (b"", b"PK\x03\x04 a zip", GOOD[:-20], b"\xff" * 40, GOOD[: len(GOOD) // 2]):
            with self.assertRaises(ValueError):
                xplane.read(bad)


if __name__ == "__main__":
    unittest.main()
