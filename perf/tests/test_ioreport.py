import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ioreport  # noqa: E402

K, S = ("Energy Model", "", "GPU Energy"), ("GPU Stats", "", "GPUPH")


def snap(at, **channels):
    return {"at": at, "took": 0, "channels": {{"e": K, "s": S}[k]: v for k, v in channels.items()}}


class Since(unittest.TestCase):
    def test_joules_beside_the_raw_value(self):
        got = ioreport.since(snap(0, e={"unit": "nJ", "value": 5}), snap(1, e={"unit": "nJ", "value": 2_000_000_005}))[K]
        self.assertEqual((got["value"], got["unit"]), (2_000_000_000, "nJ"))
        self.assertAlmostEqual(got["joules"], 2.0)

    def test_an_unknown_unit_gets_no_joules(self):
        self.assertNotIn("joules", ioreport.since(snap(0, e={"unit": "events", "value": 5}), snap(1, e={"unit": "events", "value": 9}))[K])

    def test_states(self):
        got = ioreport.since(snap(0, s={"unit": "t", "states": {"OFF": 3, "P1": 1}}), snap(1, s={"unit": "t", "states": {"OFF": 4, "P1": 9}}))
        self.assertEqual(got[S]["states"], {"OFF": 1, "P1": 8})

    def test_a_reset_counter_is_left_out(self):
        self.assertEqual(ioreport.since(snap(0, e={"unit": "mJ", "value": 5}), snap(1, e={"unit": "mJ", "value": 4})), {})


class Here(unittest.TestCase):
    def test_this_mac(self):
        try:
            r = ioreport.Reader(("Energy Model",))
        except ioreport.Unavailable as err:
            self.skipTest(str(err))
        with r:
            a, b = r.read(), r.read()
        self.assertGreater(b["at"], a["at"])
        self.assertTrue(any("joules" in v for v in ioreport.since(a, b).values()))
        with self.assertRaises(ioreport.Unavailable):
            r.read()

    @unittest.skipUnless(sys.platform == "darwin", "macOS only")
    def test_a_group_that_does_not_exist(self):
        with self.assertRaises(ioreport.Unavailable):
            ioreport.Reader(("No Such Group",))


if __name__ == "__main__":
    unittest.main()
