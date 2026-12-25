"""Every command our answers print works when it is pasted, from any folder: python3 perf/tests/test_paste.py

A C++17 program in a folder with a space in its name, with a header of its own, is explained in each way there is. Every command found in the answers is then given
to a shell in another folder and must succeed. Needs a Mac with an Apple chip and clang; skipped elsewhere. It takes some minutes, and the times it sees don't matter.
"""
import ast
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "perf"))
import backends  # noqa: E402
import cli  # noqa: E402

READY = backends.load("cpu").ready().ok
HEADER = "#pragma once\ninline double tax(double x) { return x * 1.1; }\n"
SHOP = '''#include "tax.h"
#include <optional>
#include <vector>
std::optional<double> none() { return {}; }
double price_a(const double *p, int n) {
    double s = 0;
    for (int i = 0; i < n; i++)
        s += tax(p[i]) / 3.7;
    return s;
}
int main() {
    std::vector<double> v(20000, 1.5);
    double s = none().value_or(0);
    if (auto n = (int)v.size(); n > 0)
        for (int i = 0; i < 4000; i++) { v[i % n] += 1; s += price_a(v.data(), n); }
    return s < 0;
}
'''
READER = '''#include <stdio.h>
int main(void) {
    FILE *f = fopen("prices.txt", "r");
    if (!f) { fprintf(stderr, "no prices\\n"); return 3; }
    double x, s = 0;
    for (int i = 0; i < 3000000; i++) { if (i % 1000 == 0) rewind(f); if (fscanf(f, "%lf", &x) == 1) s += x; }
    printf("%f\\n", s);
    return 0;
}
'''
BEGINS = ("python3 ", "cd ")


def commands(text):
    """The lines of a text that are a command, as a person would copy them."""
    return [x.strip() for x in text.splitlines() if x.strip().startswith(BEGINS)]


class Written(unittest.TestCase):
    def test_every_command_in_our_texts_names_a_script_and_a_verb_that_exist(self):
        """A quick look at every string in the profiler's code, for the answers no test here can get, such as those about hardware this computer hasn't got."""
        verbs = set(re.findall(r"explorer\.py (\w+)", (ROOT / "explorer.py").read_text())) | set(re.findall(r'"(\w+)": "', (ROOT / "explorer.py").read_text())) | {"PROG"}
        for f in [*(ROOT / "perf").rglob("*.py"), *(ROOT / "profiler").glob("*.py")]:
            if "tests" in f.parts:
                continue
            for node in ast.walk(ast.parse(f.read_text())):
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    for script, verb in re.findall(r"python3 ((?:[\w]+/)*[\w]+\.py)(?: ([a-z]\w*))?", node.value):
                        if script == "explorer.py" and verb:
                            self.assertIn(verb, verbs, f"{f}:{node.lineno}")
                        elif "/" in script:
                            self.assertTrue((ROOT / script).is_file(), f"{f}:{node.lineno}: {script}")


@unittest.skipUnless(READY, "needs a Mac with an Apple chip and clang")
class Pasted(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.shop, self.other = self.tmp / "my shop", self.tmp / "elsewhere"
        self.shop.mkdir()
        self.other.mkdir()
        for name, text in (("tax.h", HEADER), ("shop.cpp", SHOP), ("reader.c", READER), ("prices.txt", "1.5\n" * 1000)):
            (self.shop / name).write_text(text)
        self.env = {**os.environ, "KERNEL_EXPLORER_HOME": str(self.tmp / "state")}
        self.done = set()

    def ask(self, *words, folder=None, code=0):
        got = subprocess.run([sys.executable, ROOT / "explorer.py", *map(str, words)], cwd=folder or self.other, env=self.env, capture_output=True, text=True, timeout=600)
        self.assertEqual(got.returncode, code, f"{words}\n{got.stdout}\n{got.stderr}")
        return got.stdout + got.stderr

    def paste(self, text, least=1):
        """Give each command in the text to a shell, once."""
        found = [c for c in commands(text) if c not in self.done]
        self.assertGreaterEqual(len(found), least, text)
        for c in found:
            self.done.add(c)
            with self.subTest(c):
                got = subprocess.run(["/bin/zsh", "-fc", c], cwd=self.other, env=self.env, capture_output=True, text=True, timeout=600)
                self.assertEqual(got.returncode, 0, f"{c}\n{got.stdout[-1500:]}\n{got.stderr[-1500:]}")

    def test_a_function(self):
        self.assertIn("price_a", self.ask("why", f"{self.shop / 'shop.cpp'}:price_a"))
        self.paste(self.ask("next"), 2)

    def test_a_whole_program(self):
        subprocess.run(["clang++", "-std=c++17", "-g", "-O2", "shop.cpp", "-o", "shop"], cwd=self.shop, check=True)
        self.paste(self.ask("why", "--on", "cpu", "--run", "./shop", folder=self.shop))
        self.paste(self.ask("next"), 0)

    def test_a_program_that_needs_its_data(self):
        said = self.ask("why", self.shop / "reader.c", code=1)
        self.assertIn("code 3", said)
        self.assertIn("no prices", said)
        self.assertIn("prices.txt", " ".join(said.split()))
        self.paste(said)

    def test_the_way_the_page_asks_again(self):
        sys.path.insert(0, str(ROOT / "profiler"))
        import profile_view
        self.ask("why", "--flags=-O2 -std=c++17", "--set", "n=5000", f"{self.shop / 'shop.cpp'}:price_a")
        newest = max((self.tmp / "state").rglob("*.json"), key=lambda p: p.stat().st_mtime)
        again = profile_view.again(cli.read(newest))
        self.assertIn("--flags=-O2 -std=c++17", again)
        self.paste(again)


if __name__ == "__main__":
    unittest.main()
