"""`explorer.py hardware NAME`: every claimed depth is backed by code and tests, and any name gets a real way in and no false claim."""
import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

PERF = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PERF))
import backends  # noqa: E402
import cli  # noqa: E402
import depths  # noqa: E402


class Claims(unittest.TestCase):
    def test_each_backend_says_no_more_than_its_code_and_tests_show(self):
        for name in backends.names():
            with self.subTest(name):
                self.assertTrue(depths.rows(backends.load(name)), f"{name} has no DEPTHS: perf/ADDING_HARDWARE.md says what to write")
                self.assertEqual(depths.unbacked(name), [])

    def test_a_claim_without_backing_is_found(self):
        good = depths.rows(backends.load("linux"))[0]
        mod = backends.load("linux")
        for change, said in (({"state": "measured"}, "no target of this backend is"), ({"state": "simulated"}, "says simulated"), ({"proof": ["perf/tests/test_depths.py::Claims.test_nothing"]}, "there is no test"),
                             ({"proof": []}, "no proof"), ({"cannot": ""}, "no cannot"), ({"depth": 6}, "depth is 1 to 5"), ({"names": "("}, "names"), ({"for": ()}, "names no processor"), ({"state": "sure"}, "state one of")):
            with unittest.mock.patch.object(mod, "DEPTHS", [{**good, **change}]):
                self.assertIn(said, " ".join(depths.unbacked("linux")), change)
        with unittest.mock.patch.object(mod, "SUFFIXES", ()):
            self.assertIn("neither", " ".join(depths.unbacked("linux")))

    def test_nothing_without_a_run_on_the_chip_is_called_measured(self):
        """What has run on real hardware here: this Mac's M3, its GPU, and NVIDIA's L4. Add to this only with a graded run on the chip."""
        self.assertEqual({(r["backend"], r["depth"]) for r in depths.claims() if r["state"] == "measured"}, {("cpu", 4), ("cuda", 4), ("metal", 4), ("metal", 1)})
        self.assertEqual({r["backend"] for n in ("M3", "NVIDIA L4") for r in depths.look(n)["ways"] if r["state"] == "measured"}, {"cpu", "cuda"})
        for n in ("M4", "M3 Max", "M4 GPU", "M3 Max GPU", "H100", "A100", "EPYC 9654", "Graviton4", "Power10", "MI300X", "Wormhole", "Raspberry Pi 5"):
            self.assertNotIn("measured", [w["state"] for w in depths.look(n)["ways"]], n)


class Names(unittest.TestCase):
    DEEPEST = {"EPYC 9654": 2, "EPYC 7763": 1, "Ryzen 9 7950X": 2, "Ryzen 5 7520U": 1, "Zen 3": 3, "Zen 4": 3, "Xeon Platinum 8490H": 2, "Xeon Platinum 8280": 1, "Core i9-14900K": 2, "Core(TM) i7-8700": 1, "Graviton4": 2,
               "Graviton2": 1, "NVIDIA Grace": 3, "SiFive P550": 1, "SiFive P670": 3, "IBM Power10": 1, "IBM z16": 1, "Loongson 3A6000": 1, "Snapdragon 8 Elite": 1, "Cortex-A710": 1, "Cortex-M7": 4, "Raspberry Pi 5": 4,
               "Apple M3": 4, "MacBook Air": 4, "H100": 4, "MI300X": 4, "Wormhole": 4, "Arc B580": None, "Arc A770": None, "TPU v7": None, "Groq LPU": None, "Cerebras WSE-3": None, "Trainium 2": None, "ESP32-S3": None, "iPhone 17": None,
               "M3 GPU": 4, "Hexagon NPU": None, "Intel": 1}

    def test_well_known_names(self):
        for name, deep in self.DEEPEST.items():
            d = depths.look(name)
            self.assertTrue(d["known"], name)
            self.assertEqual(d["depth"], deep, name)
            self.assertTrue(d["ways"] and d["next"] and d["says"], name)

    def test_a_chip_is_not_taken_for_another_makers(self):
        for name, wrong in (("Arc A770", "cuda"), ("Cortex-A710", "cuda"), ("Cortex-M3", "cpu"), ("Cortex-M4", "cpu"), ("NVIDIA Grace", "cuda"), ("M3 GPU", "cpu"), ("Ryzen AI 9 HX 370", "cuda")):
            self.assertNotIn(wrong, [w["backend"] for w in depths.look(name)["ways"]], name)

    def test_any_other_name_gets_the_three_general_ways_and_no_claim(self):
        for name in ("Zorblax Q9", "QX-Brainwave 7", "汉字", "x" * 5000, "(((", "$(rm -rf /)", "foo\nbar\x1b[2J", "--weird"):
            d = depths.look(name)
            self.assertFalse(d["known"], name)
            self.assertIsNone(d["depth"])
            self.assertEqual([w["depth"] for w in d["ways"]], [1, 2, 3])
            self.assertTrue(all(w["needs"] and w["do"] for w in d["ways"]))
            self.assertIn("nothing is claimed", d["says"])
            self.assertNotIn("\x1b", cli.depth_text(d))
        with self.assertRaises(ValueError):
            depths.look("  ")

    def test_every_kind_is_reached_and_says_something(self):
        for k in depths.kinds():
            re.compile(k["names"])
            self.assertLessEqual(set(k["gives"]), set(depths.GIVES))
            self.assertTrue(k["gives"] or k.get("tool") or k.get("note"), k["id"])

    def test_what_is_inside_counts_only_for_that_chip(self):
        self.assertIn("zen4", [c["id"] for c in depths.look("AMD Zen 4")["inside"]])
        self.assertEqual(depths.look("Zen 2")["inside"], [])
        self.assertNotIn("die-m4", [c["id"] for c in depths.look("M4 Max")["inside"]])

    def test_the_files_and_commands_it_names_exist(self):
        root = PERF.parent
        for d in [*depths.claims(), *depths.kinds()]:
            for text in (d.get("do", ""), d.get("next", ""), d.get("cannot", "")):
                for f in re.findall(r"(?<![\w/])((?:perf|docs|chips|embedded|cpu)/[\w./-]*\w)", text):
                    if f != "perf/tpu":                     # a branch
                        self.assertTrue((root / f).exists(), f)


class Commands(unittest.TestCase):
    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["hardware", *args]), 0)
        return out.getvalue()

    def test_by_name(self):
        said = self.cli("IBM", "z16")
        for part in ("depth 1 today", "never checked on the real hardware", "linux_record.sh", "To go deeper"):
            self.assertIn(part, said)
        self.assertEqual(json.loads(self.cli("--json", "z16"))["depth"], 1)

    def test_the_agents_tool_says_the_same(self):
        ask = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
               {"jsonrpc": "2.0", "method": "notifications/initialized"},
               {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "hardware", "arguments": {"name": "Zorblax Q9"}}}]
        with tempfile.TemporaryDirectory() as home:
            p = subprocess.Popen([sys.executable, str(PERF / "mcp.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env={"PATH": "/usr/bin:/bin", "KERNEL_EXPLORER_HOME": home})
            try:
                for a in ask:
                    p.stdin.write(json.dumps(a) + "\n")
                p.stdin.flush()
                for line in p.stdout:
                    got = json.loads(line)
                    if got.get("id") == 2:
                        break
            finally:
                p.kill()
                p.communicate()
        self.assertFalse(got["result"].get("isError"), got)
        text = json.loads(got["result"]["content"][0]["text"])
        self.assertEqual((text["known"], text["depth"], len(text["ways"])), (False, None, 3))


if __name__ == "__main__":
    unittest.main()
