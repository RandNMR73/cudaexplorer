"""The parts of whole-program profiling that can be right or wrong without a quiet machine: python3 perf/whole/tests/test_whole.py

Needs a Mac with an Apple chip and clang; skipped elsewhere. It uses no network and takes a few seconds.
"""
import dis
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
import backends  # noqa: E402
import energy  # noqa: E402
import record  # noqa: E402

READY = backends.load("cpu").ready().ok
if READY:
    from whole import explain, names
    from whole import path as P
    from whole import records as R

C = r"""
#include <pthread.h>
#include <unistd.h>
static pthread_mutex_t m = PTHREAD_MUTEX_INITIALIZER;
static void *work(void *p) {
    pthread_mutex_lock(&m);
    usleep(150000);
    pthread_mutex_unlock(&m);
    return p;
}
int main(int argc, char **argv) {
    pthread_t t;
    pthread_create(&t, 0, work, 0);
    usleep(20000);
    pthread_mutex_lock(&m);
    pthread_mutex_unlock(&m);
    pthread_join(t, 0);
    return argc > 1 ? 3 : 0;
}
"""

HOG = r"""
#include <arm_neon.h>
#include <stdlib.h>
int main(int argc, char **argv) {
    float32x4_t x[8];
    for (int i = 0; i < 8; i++) x[i] = vdupq_n_f32(0.3f + i * 0.05f);
    for (long n = atol(argv[1]) * 100000; n; n--)
        for (int i = 0; i < 8; i++) x[i] = vmulq_n_f32(vmulq_f32(x[i], vsubq_f32(vdupq_n_f32(1), x[i])), 3.99f);  /* hog */
    float s = 0;
    for (int i = 0; i < 8; i++) s += vaddvq_f32(x[i]);
    return s < 0;
}
"""


MODULES = r"""import time
for k in range(8):
    # each file's code is freed before the next is made, and then often lies where the last one was
    code = compile(open(f"{HERE}/part{k}.py").read(), f"{HERE}/part{k}.py", "exec")
    exec(code, {"until": time.perf_counter() + 0.06, "clock": time.perf_counter})
    del code
"""


TWO_C = r"""#include <fcntl.h>
#include <unistd.h>
#define N __attribute__((noinline))
static int out; static char some[4000]; volatile int z;
N void three(int n) { write(out, some, n); z++; }
N void two(int n) { three(n); z++; }
N void one(int n) { two(n); z++; }
int main(void) {
    out = open("/dev/null", O_WRONLY);
    for (int i = 0; i < 300; i++) {
        one(1000);
        one(2000);
    }
    return 0;
}
"""
TWO_PY = r"""import os, lib
out = os.open("/dev/null", os.O_WRONLY)
a, b = bytes(1000), bytes(2000)
for i in range(300):
    lib.high(out, a)
    lib.high(out, b)
"""
WRITES = r"""import os, sys, threading
out = os.open("/dev/null", os.O_WRONLY)
def go(first):
    for turn in range(60):
        for k in range(first, 8, 2):
            # the same code but for the size, so that all of it can lie where the last file's lay
            code = compile("for _ in range(5): write(out, some)\n", f"/x/part{k}.py", "exec")
            exec(code, {"write": os.write, "out": out, "some": bytes(1000 + k)})
            del code
both = [threading.Thread(target=go, args=(i,)) for i in (0, 1)]
[t.start() for t in both]
[t.join() for t in both]
"""
IDLE_C = r"""#include <pthread.h>
#include <string.h>
#include <sys/time.h>
#include <time.h>
#include <unistd.h>
static pthread_mutex_t m = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t c = PTHREAD_COND_INITIALIZER;
static volatile int stop;
static void *signal_(void *x) {
    pthread_mutex_lock(&m);
    while (!stop) {
        struct timeval n;
        gettimeofday(&n, 0);
        long at = n.tv_usec * 1000l + 10000000;
        struct timespec t = {n.tv_sec + at / 1000000000, at % 1000000000};
        pthread_cond_timedwait(&c, &m, &t);
    }
    pthread_mutex_unlock(&m);
    return x;
}
static void *sleep_(void *x) { while (!stop) usleep(10000); return x; }
static void *worker(void *x) {      /* asks for work every 2 ms, and is told once that there is some */
    pthread_mutex_lock(&m);
    while (!stop) {
        struct timeval n;
        gettimeofday(&n, 0);
        long at = n.tv_usec * 1000l + 2000000;
        struct timespec t = {n.tv_sec + at / 1000000000, at % 1000000000};
        pthread_cond_timedwait(&c, &m, &t);
    }
    pthread_mutex_unlock(&m);
    return x;
}
static void *ticks(void *x) { for (int i = 0; i < 12; i++) usleep(50000); return x; }
int main(int n, char **v) {
    if (n < 2) return 2;
    pthread_t t;
    int few = !strcmp(v[1], "ticks"), woken = !strcmp(v[1], "woken");
    pthread_create(&t, 0, few ? ticks : woken ? worker : !strcmp(v[1], "sleep") ? sleep_ : signal_, 0);
    struct timespec a, b;
    clock_gettime(CLOCK_THREAD_CPUTIME_ID, &a);
    double s = 0, enough = few ? 0.08 : woken ? 0.03 : 0.5;
    if (woken) for (int i = 0; i < 6; i++) usleep(50000);      /* an event loop with nothing to do, and then some work */
    do {
        for (int i = 0; i < 1000000; i++) s = s * 0.999 + i;
        clock_gettime(CLOCK_THREAD_CPUTIME_ID, &b);
    } while (b.tv_sec - a.tv_sec + (b.tv_nsec - a.tv_nsec) * 1e-9 < enough);
    pthread_mutex_lock(&m);
    stop = 1;
    if (woken) pthread_cond_signal(&c);
    pthread_mutex_unlock(&m);
    pthread_join(t, 0);
    return s < 0;
}
"""


@unittest.skipUnless(READY, "needs a Mac with an Apple chip and clang")
class Whole(unittest.TestCase):
    def test_a_function_that_two_lines_call_is_two_places(self):
        here = Path(self.tmp.name).resolve() / "two"
        here.mkdir()
        (here / "two.c").write_text(TWO_C)
        subprocess.run(["/usr/bin/clang", "-g", "-O1", str(here / "two.c"), "-o", str(here / "two")], check=True)
        (here / "lib.py").write_text("import os\ndef low(out, some): os.write(out, some)\ndef high(out, some): low(out, some)\n")
        (here / "two.py").write_text(TWO_PY)
        starter, library = explain.build()
        for name, command, lines in (("c", [here / "two"], (11, 12)), ("python", [sys.executable, here / "two.py"], (5, 6))):
            logs = here / f"logs-{name}"
            logs.mkdir()
            explain.run([starter, "plain", str(here / name), *map(str, command)], dict(explain.watching(logs), PERF_WHOLE_ADD=str(library)))
            seen = Counter()
            for p in R.folder(logs):
                n = names.Names(p)
                rows = [m for r in [*p.many.values(), *p.calls.values()] for m in r if p.kinds.get(m.kind) == "write" and m.stack in p.stacks]
                for m in rows:
                    n.add(p.stacks[m.stack])
                names.Names.resolve([n])
                for m in rows:
                    native, python = p.stacks[m.stack]
                    at = [names.python_line(p.codes[c], o) for c, o in python] if name == "python" else [f[2] for pc in native for f in n.known.get(pc, ()) if f[1].endswith("two.c")]
                    if at:
                        times = getattr(m, "n", 1)
                        seen[at[-1], m.bytes / times] += times
            self.assertEqual(seen, {(lines[0], 1000.0): 300, (lines[1], 2000.0): 300}, name)

    def test_every_call_has_its_own_file_while_code_comes_and_goes(self):
        here = Path(self.tmp.name).resolve() / "writes"
        here.mkdir()
        (here / "all.py").write_text(WRITES)
        got = subprocess.run([sys.executable, "-c", """if True:
            import sys
            from collections import Counter
            from pathlib import Path
            sys.path.insert(0, sys.argv[1])
            import backends
            backends.load("cpu")
            from whole import explain, records
            starter, library = explain.build()
            logs = Path(sys.argv[2]) / "logs"
            logs.mkdir()
            explain.run([starter, "plain", str(logs.parent / "c"), sys.executable, sys.argv[3]], dict(explain.watching(logs), PERF_WHOLE_ADD=str(library)))
            seen = Counter()
            for p in records.folder(logs):
                for rows in [*p.many.values(), *p.calls.values()]:
                    for m in rows:
                        n = getattr(m, "n", 1)
                        if p.kinds.get(m.kind) == "write" and m.stack in p.stacks and p.stacks[m.stack][1] and "/x/part" in p.codes[p.stacks[m.stack][1][0][0]][0]:
                            seen[Path(p.codes[p.stacks[m.stack][1][0][0]][0]).name, m.bytes / n] += n
            print(sorted(seen.items()))
            """, str(HERE.parents[1]), str(here), str(here / "all.py")], capture_output=True, text=True, timeout=60)
        self.assertEqual(got.stdout.strip(), str([((f"part{k}.py", 1000.0 + k), 300) for k in range(8)]), got.stderr[-600:])

    def test_python_code_in_the_place_of_freed_code_keeps_its_own_name(self):
        here = Path(self.tmp.name).resolve() / "parts"
        here.mkdir()
        for k in range(8):
            (here / f"part{k}.py").write_text("while clock() < until:\n    pass\n")
        (here / "all.py").write_text(MODULES.replace("{HERE}", str(here)))
        got = subprocess.run([sys.executable, "-c", """if True:
            import sys
            from pathlib import Path
            sys.path.insert(0, sys.argv[1])
            import backends
            backends.load("cpu")
            from whole import explain, records
            starter, library = explain.build()
            logs = Path(sys.argv[2]) / "logs"
            logs.mkdir()
            explain.run([starter, "plain", str(logs.parent / "c"), sys.executable, sys.argv[3]], dict(explain.watching(logs), PERF_WHOLE_ADD=str(library)))
            names = {Path(c[0]).name for p in records.folder(logs) for c in p.codes.values()}
            print(*sorted(n for n in names if n.startswith("part")))
            """, str(HERE.parents[1]), str(here), str(here / "all.py")], capture_output=True, text=True, timeout=60)
        self.assertEqual(got.stdout.split(), [f"part{k}.py" for k in range(8)], got.stderr[-600:])

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.exe = Path(cls.tmp.name) / "lock"
        (Path(cls.tmp.name) / "lock.c").write_text(C)
        subprocess.run(["/usr/bin/clang", "-g", "-O1", str(Path(cls.tmp.name) / "lock.c"), "-o", str(cls.exe)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def why(self, *command, **more):
        return backends.why(backends.Request(path=None, command=tuple(map(str, command)), **more), "cpu")

    def test_once_starts_it_one_time(self):
        for options, target, times in (({"once": True}, None, 1), ({}, None, 2), ({"once": True}, "recorded", 0)):
            f = Path(self.tmp.name) / f"count{times}"
            command = [sys.executable, "-c", f"open({str(f)!r}, 'a').write('x')"]
            if times:
                rec = self.why(*command, options=options)
                self.assertEqual("once" in rec["caveats"][0], times == 1)
                self.assertEqual(rec["metric"]["name"] == "wall time while watched", times == 1 and bool(rec["causes"]) and bool(rec["units"]))
            else:
                with self.assertRaisesRegex(Exception, "Nothing was run"):
                    self.why(*command, options=options, target=target)
            self.assertEqual(f.read_text() if f.exists() else "", "x" * times)

    def test_energy_adds_up_and_doubles_with_the_work(self):
        exe = Path(self.tmp.name) / "hog"
        exe.with_suffix(".c").write_text(HOG)
        subprocess.run(["/usr/bin/clang", "-g", "-O2", str(exe.with_suffix(".c")), "-o", str(exe)], check=True)
        pairs = [[self.why(exe, n)["energy"] for n in (300, 600)] for _ in range(3)]          # other programs change which cores it gets, so the middle of three
        for e in (e for pair in pairs for e in pair):
            self.assertEqual(energy.kind(e), "estimate")
            self.assertAlmostEqual(sum(c["joules"] for c in e["causes"]) + e["unexplained"], e["joules"], delta=e["joules"] * 0.005)
            self.assertLess(e["unexplained"], 0.3 * e["joules"])
            self.assertEqual((Path(e["lines"][0]["file"]).name, e["lines"][0]["line"]), ("hog.c", HOG[:HOG.index("/* hog */")].count("\n") + 1))
        one, two = (statistics.median(pair[i]["joules"] for pair in pairs) for i in (0, 1))
        self.assertTrue(1.6 < two / one < 2.5, [[e["joules"] for e in pair] for pair in pairs])

    def test_once_explains_a_program_that_fails(self):
        rec = self.why(self.exe, "fail", options={"once": True})
        self.assertIn("code 3", " ".join(rec["caveats"]))
        self.assertTrue(rec["answer"].startswith("lock failed: it ended with an error, code 3."), rec["answer"])
        self.assertEqual(rec["failed"]["code"], 3)
        with self.assertRaisesRegex(explain.Failed, "lock failed.*code 3.*--once --run"):
            self.why(self.exe, "fail")

    @unittest.skipUnless(shutil.which("node"), "needs Node")
    def test_a_wait_in_javascript_has_the_line_that_asked(self):
        f = Path(self.tmp.name) / "wait.js"
        f.write_text("function rest(ms) {\n  return new Promise(r =>\n    setTimeout(r, ms));\n}\n(async () => {\n  await rest(200);\n})();\n")
        o = max(self.why("node", f)["operations"], key=lambda o: o["blocking"] or 0)
        self.assertEqual((o["cause"], Path(o["file"] or "").name, o["line"]), ("waiting", "wait.js", 3))

    def test_a_thread_that_only_looks_whether_to_stop_holds_nobody_up(self):
        """The program computes, and then waits for a helper that wakes up every 10 ms to see whether it is to stop. The path must not follow the helper's naps back to the start."""
        c, exe = Path(self.tmp.name) / "idle.c", Path(self.tmp.name) / "idle"
        c.write_text(IDLE_C)
        subprocess.run(["/usr/bin/clang", "-g", "-O1", str(c), "-o", str(exe)], check=True)
        subprocess.run([exe, "ticks"], check=True)                          # macOS looks at a new program for a while when it first starts
        for how in ("signal", "sleep"):
            r = self.why(exe, how, options={"once": True})
            shares = {x["id"]: x["share"] for x in r["causes"]}
            self.assertGreater(shares["compute"], 10 * shares.get("waiting", 0), how)     # a busy Mac adds waits for a core to both, which is another cause
            self.assertGreater(shares["compute"] * r["metric"]["value"], 0.35, how)       # seconds: the program computes for 0.5
        shares = {x["id"]: x["share"] for x in self.why(exe, "ticks", options={"once": True})["causes"]}        # here the naps do set the time: main is done long before
        self.assertGreater(shares["waiting"], 5 * shares["compute"])
        r = self.why(exe, "woken", options={"once": True})                  # the main thread sleeps, works and wakes a helper that naps: the time is the main thread's sleep
        top = max(r["operations"], key=lambda o: o["blocking"] or 0)
        self.assertEqual((top["name"], top["line"]), ("a timer: sleep", 1 + next(i for i, l in enumerate(IDLE_C.splitlines()) if "an event loop with nothing" in l)))

    @unittest.skipUnless(shutil.which("go"), "needs Go")
    def test_a_wait_in_go_has_the_line_that_asked(self):
        f, exe = Path(self.tmp.name) / "wait.go", Path(self.tmp.name) / "waitgo"
        f.write_text('package main\n\nimport "time"\n\nfunc rest() {\n\ttime.Sleep(200 * time.Millisecond)\n}\n\nfunc main() {\n\trest()\n}\n')
        subprocess.run(["go", "build", "-o", str(exe), str(f)], check=True, env=dict(os.environ, GO111MODULE="off"))
        o = max(self.why(exe)["operations"], key=lambda o: o["blocking"] or 0)
        self.assertEqual((o["cause"], Path(o["file"] or "").name, o["line"]), ("waiting", "wait.go", 6))
        subprocess.run(["go", "build", "-ldflags=-s -w", "-o", str(exe), str(f)], check=True, env=dict(os.environ, GO111MODULE="off"))
        self.assertGreater(self.why(exe)["causes"][0]["share"], 0.8)        # stripped: no lines, and still an answer

    def test_an_instruction_without_a_line_stays_in_its_function(self):
        c = Path(self.tmp.name) / "walk.c"
        c.write_text("double chain(const double *a, int n) {\n    double s = 0;\n    for (int i = 0; i < n; i++)\n        s = s * 0.999 + a[i];\n    return s;\n}\nint main(void) {\n    static double a[4000];\n"
                     "    double s = 0;\n    for (int t = 0; t < 60000; t++) { a[t % 4000] += 1; s += chain(a, 4000); }\n    return s < 0;\n}\n")
        exe = c.with_suffix("")
        subprocess.run(["/usr/bin/clang", "-g", "-O2", "-fno-inline", str(c), "-o", str(exe)], check=True)
        got = names.Names._atos(str(exe), [4 * i for i in range(0x4000)])
        none = [x for x, f in got.items() if f and f[0][0] == "chain" and f[0][1] and not f[0][2]]
        self.assertTrue(none)                                               # the compiler made some up: else this tests nothing
        names.Names._no_line(str(exe), got)
        for x in none:
            self.assertEqual(got[x][0][0], "chain")
            self.assertIn(got[x][0][2], range(1, 6))
        shares = {}
        for l in self.why(exe, options={"once": True})["lines"]:
            shares[l.get("function")] = shares.get(l.get("function"), 0) + l["share"]
        self.assertGreater(shares["chain"], 10 * shares.get("main", 0))

    def test_a_lock_is_followed_to_what_its_holder_waited_for(self):
        rec = self.why(self.exe)
        self.assertEqual(record.main_cause(rec), "waiting")
        self.assertLess({c["id"]: c["share"] for c in rec["causes"]}.get("sync", 0), 0.05)
        lock = next(o for o in rec["operations"] if o["name"] == "waiting for a lock")
        self.assertGreater(lock["seconds"]["longest"], 0.08)
        self.assertLess(lock["blocking"], 0.05)
        self.assertEqual((Path(lock["file"]).name, lock["line"]), ("lock.c", 15))

    def test_every_overhead_says_whether_it_was_seen(self):
        rec = self.why(self.exe)
        for o in rec["overheads"]:
            self.assertIn(o["seen"], ("seen", "estimated", "unseen"))
            self.assertTrue(o["seen"] != "unseen" or o["why"], o["name"])
        self.assertIn("this profiler", [o["name"] for o in rec["overheads"]])

    def test_threads_that_start_at_the_same_moment_are_kept_apart(self):
        """8 threads start 24 more each, all at once. Every one waits for the same lock, so every one must be there, with its own stack."""
        src, exe = Path(self.tmp.name) / "crowd.c", Path(self.tmp.name) / "crowd"
        src.write_text('''#include <pthread.h>
#include <unistd.h>
static pthread_mutex_t door = PTHREAD_MUTEX_INITIALIZER;
static void *come(void *p) { pthread_mutex_lock(&door); pthread_mutex_unlock(&door); return 0; }
static void *start(void *p) { pthread_t t[24]; for (int i = 0; i < 24; i++) pthread_create(&t[i], 0, come, 0); for (int i = 0; i < 24; i++) pthread_join(t[i], 0); return 0; }
int main(void) { pthread_t t[8]; pthread_mutex_lock(&door); for (int i = 0; i < 8; i++) pthread_create(&t[i], 0, start, 0); usleep(300000); pthread_mutex_unlock(&door); for (int i = 0; i < 8; i++) pthread_join(t[i], 0); }''')
        subprocess.run(["/usr/bin/clang", "-g", "-O1", str(src), "-o", str(exe)], check=True)
        starter, library = explain.build()
        for turn in range(3):                                   # one time in three they miss each other
            logs = Path(self.tmp.name) / f"crowd-{turn}"
            logs.mkdir()
            subprocess.run([str(starter), "watched", str(logs / "start"), str(library), str(exe)], env=explain.watching(logs), check=True)
            p, = R.folder(logs)
            waited = {tid for tid, calls in p.calls.items() for c in calls if p.kinds[c.kind] == "mutex" and c.t1 - c.t0 > 0.05 and p.stacks[c.stack][0]}
            self.assertEqual(len(waited - {0}), 192)

    def test_a_thread_seen_only_inside_the_kernel(self):
        p, clock = R.Process("none"), SimpleNamespace(at=lambda t: t)
        p.samples[7] = [SimpleNamespace(t=t, user=0.0, system=t, state=R.RUNNING, stack=1) for t in (0.0, 0.5, 1.0)]
        work = explain.Work(SimpleNamespace(clocks={(p, 7): clock}, states=None), {p: None})
        work.in_call = work.faults = lambda *_: 0
        work.thread(p, 7, [SimpleNamespace(a=0.0, b=1.0)])
        self.assertEqual([(round(t, 6), cause, item) for t, cause, item, *_ in work.parts if t], [(1.0, "system", "other work in the kernel")])

    def test_the_path_covers_the_whole_run_once(self):
        starter, library = explain.build()
        logs = Path(self.tmp.name) / "logs"
        logs.mkdir()
        subprocess.run([str(starter), "watched", str(logs / "start"), str(library), str(self.exe)], env=dict(os.environ, PERF_WHOLE_DIR=str(logs)), check=True)
        begun = next(int(x.split()[1]) for x in (logs / "start").read_text().splitlines() if x.startswith("exec")) * R.TICK
        run = P.Run(R.folder(logs), begun)
        steps = run.walk()
        self.assertAlmostEqual(sum(s.b - s.a for s in steps), run.end - run.start, 6)
        for a, b in zip(steps, steps[1:]):
            self.assertAlmostEqual(a.b, b.a, 6)

    def test_a_program_that_fails_is_an_error(self):
        with self.assertRaisesRegex(Exception, "code 3"):
            self.why(self.exe, "fail")

    def test_a_program_of_apples_own_says_what_it_cannot_show(self):
        rec = self.why("/bin/sleep", "0.2")
        self.assertGreater(rec["unexplained"], 0.5)
        self.assertTrue(any(o["seen"] == "unseen" for o in rec["overheads"]))

    def test_python_lines_agree_with_python(self):
        def some(x):
            y = [
                x,
                x + 1]
            for z in y:

                x += z
            return x
        code = some.__code__
        table = code.co_linetable if sys.version_info >= (3, 11) else code.co_lnotab if sys.version_info < (3, 10) else None
        if table is None:
            self.skipTest("Python 3.10 has a table of its own kind")
        mine = (code.co_filename, "some", code.co_firstlineno, table, sys.version_info[1])
        for offset, line in dis.findlinestarts(code):
            if line is not None:
                self.assertEqual(names.python_line(mine, offset), line, offset)


if __name__ == "__main__":
    unittest.main()
