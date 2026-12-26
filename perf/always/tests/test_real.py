"""Real programs on this Mac: the recorder's truth and cost, the guard, and the search through commits. python3 perf/always/tests/test_real.py
It takes some minutes. What must come out was written first: perf/always/planted/answers.json."""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
EXPLORER = ROOT.parent / "explorer.py"
PLANTED = ROOT / "always/planted"
SAID = json.loads((PLANTED / "answers.json").read_text())["real"]

APP = """// commit %(n)d
#include <stdio.h>
static volatile double sink;
__attribute__((noinline)) static void parse(void) { double x = sink; for (long i = 0; i < %(parse)dL; i++) x = x * 0.999999 + 1e-9; sink = x; }
__attribute__((noinline)) static void render(void) { double x = sink; for (long i = 0; i < 6000000L; i++) x = x * 0.999998 + 1e-9; sink = x; }
int main(void) { for (int i = 0; i < 4; i++) { parse(); render(); } puts("v%(n)d"); return 0; }
%(extra)s
"""


@unittest.skipUnless(sys.platform == "darwin" and os.uname().machine == "arm64", "the light recorder works on a Mac with an Apple chip")
class Real(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name).resolve()
        self.env = dict(os.environ, KERNEL_EXPLORER_HOME=str(self.tmp / "home"), GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")

    def ask(self, *args, cwd=None, **more):
        return subprocess.run([sys.executable, str(EXPLORER), *map(str, args)], cwd=cwd or self.tmp, env=self.env, capture_output=True, text=True, **more)

    def test_truth_and_cost(self):
        subprocess.run(["clang", "-O2", "-g", str(PLANTED / "split.c"), "-o", str(self.tmp / "split")], check=True)
        got = self.ask("record", "--version", "one", "--label", "size=8", "--run", "./split", "16000")          # some 600 looks, so chance moves a part by 0.02
        self.assertEqual((got.returncode, got.stdout), (0, "done\n"), got.stderr)
        rows = {f["name"]: f for f in json.loads(self.ask("history", "--top", "--json", "--program", "split").stdout)["functions"]}
        whole = rows["heavy"]["own"] + rows["light"]["own"]
        for f in ("heavy", "light"):
            self.assertAlmostEqual(rows[f]["own"] / whole, SAID["split.c"][f], delta=SAID["split.c"]["within"])
        self.assertGreater(whole / sum(f["own"] for f in rows.values()), 0.97, rows)          # all its time is in these two: nothing else may take a part
        said = re.search(r"used ([\d.]+)% of the program's processor time and ([\d.]+)% of its instructions", got.stderr)
        self.assertTrue(said, got.stderr)
        print(f"  the recorder's own part: {said[1]}% of the time, {said[2]}% of the instructions", file=sys.stderr)
        self.assertLessEqual(float(said[1]) / 100, SAID["recorder's cost"]["time at most"])
        self.assertLessEqual(float(said[2]) / 100, SAID["recorder's cost"]["instructions at most"])
        # one thread can't run and wait for more than the time there was, however busy the Mac is
        from always.store import Store
        with Store(self.tmp / "home/history.db") as s:
            facts = s.pieces()[0]["facts"]
        w = facts["whole"]
        self.assertLessEqual(w["user"] + w["system"] + w["ready"], 1.03 * facts["wall"], facts)
        run = json.loads(self.ask("history", "--runs", "--json").stdout)["versions"][0]
        self.assertEqual((run["program"], run["version"], run["labels"], run["runs"]), ("split", "one", {"size": "8"}, 1))

    def test_bursts(self):
        """A program that works for a moment and sleeps: its work belongs to the functions that did it, not to the sleep it was in when somebody looked."""
        want = SAID["bursts.c"]
        subprocess.run(["clang", "-O2", "-g", str(PLANTED / "bursts.c"), "-o", str(self.tmp / "bursts")], check=True)
        from always.store import Store
        for less, rounds in ((1, want["rounds"]), (4, 4 * want["rounds"])):
            with self.subTest(less=less):
                # one recording has some 100 looks at the work, so chance alone moves its answer by 0.08 or so: twelve at once are taken together, for 0.025
                jobs = [subprocess.Popen([sys.executable, str(EXPLORER), "record", "--version", f"{less}", "--run", "./bursts", str(rounds), str(less)], cwd=self.tmp, env=self.env,
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) for _ in range(12)]
                clocks = [list(map(int, p.communicate(timeout=120)[0].split())) for p in jobs]
                a, b = sum(c[0] for c in clocks), sum(c[1] for c in clocks)
                with Store(self.tmp / "home/history.db") as s:
                    rows = {r["name"]: r["own"] for r in s.functions(program="bursts", version=f"{less}")}
                total, both = sum(rows.values()), rows["first"] + rows["then"]
                asleep = sum(v for k, v in rows.items() if "wait" in k or "sleep" in k) / total
                print(f"  bursts/{less}: asleep {asleep:.3f}, first and then {both / total:.3f}, first of the two {rows['first'] / both:.3f}, by its own clock {a / (a + b):.3f}", file=sys.stderr)
                self.assertLess(asleep, want["asleep at most"])
                self.assertGreater(both / total, want["first and then together at least"])
                self.assertAlmostEqual(rows["first"] / both, a / (a + b), delta=want["within"])

    def test_freed_code(self):
        """Eight files work equally long, one after the other, and each one's code is freed before the next is made, which then often lies in the same place. Each must get its own eighth:
        its lines and what they call. Looks stand for gaps of random length, so 250 of them are worth 125 and chance moves one recording's eighth by 0.03. Six together have 0.012,
        and what a crowded Mac adds to one of them evens out."""
        for k in range(8):
            (self.tmp / f"part{k}.py").write_text("while clock() < until:\n    pass\n")
        (self.tmp / "all.py").write_text("""import time
for k in range(8):
    code = compile(open(f"part{k}.py").read(), f"part{k}.py", "exec")
    exec(code, {"until": time.thread_time() + 1, "clock": time.thread_time})
    del code
""")
        jobs = [subprocess.Popen([sys.executable, str(EXPLORER), "record", "--run", sys.executable, "all.py"], cwd=self.tmp, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for _ in range(6)]
        self.assertEqual([p.wait(timeout=240) for p in jobs], [0] * 6)
        from always.store import Store
        with Store(self.tmp / "home/history.db") as s:
            rows = s.functions(program="all.py")
        parts = {Path(r["file"]).name: r["all"] for r in rows if r.get("file") and Path(r["file"]).name.startswith("part")}
        self.assertEqual(sorted(parts), [f"part{k}.py" for k in range(8)], rows)
        print("  eighths:", *[f"{parts[k] / sum(parts.values()):.3f}" for k in sorted(parts)], file=sys.stderr)
        for k, v in parts.items():
            self.assertAlmostEqual(v / sum(parts.values()), 1 / 8, delta=0.08, msg=parts)

    def test_life(self):
        """It is in status while it runs, --stop ends the recording and not the program, and nothing is left."""
        (self.tmp / "loop.py").write_text("import time\nt = time.time()\ndef spin():\n    return sum(i * i for i in range(20000))\nwhile time.time() - t < 12:\n    spin()\nprint('end')\nraise SystemExit(5)\n")
        p = subprocess.Popen([sys.executable, str(EXPLORER), "record", "--run", sys.executable, "loop.py"], cwd=self.tmp, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        for _ in range(100):
            now = json.loads(self.ask("status", "--json").stdout)["recordings"]
            if now:
                break
            time.sleep(0.1)
        self.assertEqual([r["program"] for r in now], ["loop.py"])
        self.assertIn("record --stop", self.ask("status").stdout)
        time.sleep(3)
        self.assertIn("The program goes on", self.ask("record", "--stop", now[0]["id"]).stdout)
        self.assertEqual(json.loads(self.ask("status", "--json").stdout)["recordings"], [])
        out, err = p.communicate(timeout=60)
        self.assertEqual((p.returncode, out), (5, "end\n"), err)
        self.assertIn("spin", self.ask("history", "--top").stdout)
        self.assertEqual(list((self.tmp / "home/recordings").glob("*")), [])

    def test_killed(self):
        """The recorder is killed: its program ends by itself, and the next command that records finds what was left."""
        subprocess.run(["clang", "-O2", "-g", str(PLANTED / "split.c"), "-o", str(self.tmp / "split")], check=True)
        p = subprocess.Popen([sys.executable, str(EXPLORER), "record", "--run", "./split", "8000"], cwd=self.tmp, env=self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(300):                        # on a busy Mac it takes a while to begin
            if list((self.tmp / "home/recordings").glob("*/*.live")):
                break
            time.sleep(0.1)
        time.sleep(2)
        p.kill()
        p.wait()
        def runs(pid):
            try:
                return os.kill(pid, 0) is None
            except ProcessLookupError:
                return False
        left = [int(f.name.split("-")[0]) for f in (self.tmp / "home/recordings").glob("*/*.live")]        # a file keeps this name when its program ends by itself
        self.assertEqual(len(left), 1)
        for _ in range(600):
            if not runs(left[0]):
                break
            time.sleep(0.1)
        self.assertFalse(runs(left[0]))
        self.ask("record", "--run", "/usr/bin/true")
        self.assertIn("heavy", self.ask("history", "--top", "--program", "split").stdout)

    def test_refused_by_apple(self):
        got = self.ask("record", "--run", "/bin/sleep", "1.5")
        self.assertEqual(got.returncode, 0)
        self.assertIn("Only its totals were kept", got.stderr)

    # --- git ---

    def repository(self):
        want, repo = SAID["git"], self.tmp / "repo"
        repo.mkdir()

        def git(*args):
            return subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@localhost", *args], env=self.env, capture_output=True, text=True, check=True).stdout.strip()
        git("init", "-q", "-b", "main")
        (repo / "Makefile").write_text("app: app.c\n\tcc -O2 -g -o app app.c\n")
        (repo / ".gitignore").write_text("app\n")
        commits = []
        for n in range(want["commits"] + 1):
            slow = n >= want["bad"]
            extra = "this is not C" if n == want["doesn't build"] else f"// note {n}"
            (repo / "app.c").write_text(APP % {"n": n, "parse": 10_000_000 if slow else 9_040_000, "extra": extra})     # 16.0 against 15.04 million: 6.4% more
            git("add", "-A")
            git("commit", "-q", "-m", f"change {n}")
            commits.append(git("rev-parse", "HEAD"))
        return repo, git, commits

    def test_guard_and_bisect(self):
        want = SAID["git"]
        repo, git, commits = self.repository()
        (repo / "app.c").write_text((repo / "app.c").read_text() + "// not committed\n")
        before = git("status", "--porcelain"), git("rev-parse", "HEAD"), git("stash", "list"), git("worktree", "list")
        t = time.time()
        got = self.ask("bisect", "--good", commits[0][:10], "--build", "make", "--by", "instructions", "--json", "--run", "./app", cwd=repo)
        self.assertEqual(got.returncode, 0, got.stderr)
        r = json.loads(got.stdout)
        print(f"  {len(commits) - 1} commits searched in {time.time() - t:.0f} s: {r['answer']}", file=sys.stderr)
        self.assertEqual((r["commit"], r["confirmed"]), (commits[want["bad"]], True))
        self.assertEqual([f["name"] for f in r["change"]["functions"] if f["sure"]], [want["function"]])
        self.assertEqual((git("status", "--porcelain"), git("rev-parse", "HEAD"), git("stash", "list"), git("worktree", "list")), before)

        def guard(at, against):
            git("checkout", "-q", "-f", commits[at])
            return self.ask("guard", "--against", commits[against], "--limit", "3", "--build", "make", "--by", "instructions", "--json", "--run", "./app", cwd=repo)
        bad, good = guard(want["bad"], want["bad"] - 1), guard(want["bad"] + 1, want["bad"])
        self.assertEqual(bad.returncode, SAID["guard"]["bad commit against the one before"], bad.stderr)
        self.assertEqual(good.returncode, SAID["guard"]["good commit against the one before"], good.stderr)
        r = json.loads(bad.stdout)
        self.assertEqual(r["commits"]["likely"][0]["commit"], commits[want["bad"]])
        self.assertEqual([f["name"] for f in r["change"]["functions"] if f["sure"]], [want["function"]])

    def test_guard_refuses(self):
        repo, _, commits = self.repository()
        for args, said in ((("--against", "nothing", "--run", "./app"), "no commit nothing"), (("--against", "HEAD", "--run", "./app"), "the version you have now"),
                           (("--against", "HEAD~1", "--run", str(repo / "app")), "by its whole path"), (("--against", "HEAD~1", "--run", "./app"), "clean checkout")):
            got = self.ask("guard", *args, cwd=repo)
            self.assertEqual(got.returncode, 1, args)
            self.assertIn(said, " ".join(got.stderr.split()))
            self.assertNotIn("Traceback", got.stderr)


if __name__ == "__main__":
    unittest.main()
