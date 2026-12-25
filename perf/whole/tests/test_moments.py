"""Labels, slow moments, locks and unlabelled functions, on small programs built here:  python3 perf/whole/tests/test_moments.py"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
import backends  # noqa: E402
import moments  # noqa: E402
import parts  # noqa: E402
import record  # noqa: E402
from whole import each, explain, locks  # noqa: E402
from whole import moments as W  # noqa: E402

backends.load("cpu")                # it puts the folders on the path that a whole program's advice needs
LABELS = HERE.parents[1] / "labels"
NVTX = r'''
// What NVIDIA's header does (nvtx3/nvtxDetail/nvtxInit.h), and no more: it loads the library that the variable names and lets it fill in its tables.
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
typedef struct { uint16_t version, size; uint32_t category; int32_t colorType; uint32_t color; int32_t payloadType, reserved; uint64_t payload; int32_t messageType; const void *message; } Event;
static void (*core[16])(void), (*core2[16])(void), (**tc[17])(void), (**tc2[17])(void);
static int table(int module, void (****out)(void), unsigned *n) { if (module == 1) { *out = tc; *n = 16; return 1; } if (module == 5) { *out = tc2; *n = 16; return 1; } return 0; }
static struct { size_t size; int (*get)(int, void (****)(void), unsigned *); } callbacks = {sizeof callbacks, table};
static const void *export(uint32_t id) { return id == 1 ? &callbacks : 0; }
int main(void) {
    for (int i = 0; i < 16; i++) { tc[i] = &core[i]; tc2[i] = &core2[i]; }
    void *l = dlopen(getenv("NVTX_INJECTION64_PATH"), RTLD_NOW);
    int (*init)(const void *(*)(uint32_t)) = l ? (int (*)(const void *(*)(uint32_t)))dlsym(l, "InitializeInjectionNvtx2") : 0;
    if (!init || !init(export)) return 3;
    for (int i = 0; i < 30; i++) {
        char s[32]; snprintf(s, sizeof s, "batch %d", i);
        ((int (*)(const char *))core[9])(s);                                    // nvtxRangePushA
        uint64_t r = ((uint64_t (*)(const char *))core[5])("load");              // nvtxRangeStartA
        usleep(300);
        ((void (*)(uint64_t))core[7])(r);                                       // nvtxRangeEnd
        ((void (*)(const char *))core[2])("mark");                              // nvtxMarkA
        ((int (*)(void))core[11])();                                            // nvtxRangePop
    }
    return 0;
}'''
TORCH = '''"""A stand-in with the one class that is wrapped, laid out as PyTorch's is. PyTorch itself isn't installed here."""
class record_function:
    def __init__(self, name, args=None):
        self.name = name
    def __enter__(self):
        return self
    def __exit__(self, kind, value, trace):
        pass
'''


def programs(tmp, name, text, *more):
    src, exe = Path(tmp) / name, Path(tmp) / Path(name).stem
    src.write_text(text)
    how = ["/usr/bin/clang++", "-std=c++17"] if src.suffix == ".cpp" else ["/usr/bin/clang"]
    subprocess.run([*how, "-O1", "-g", "-w", "-I", str(LABELS), *more, str(src), "-o", str(exe)], check=True)
    return str(exe)


def why(*command, function=None):
    rec = explain.why(backends.Request(path=None, command=tuple(command), target=None, function=function, options={"once": True}))
    rec.pop("flame", None)
    assert record.problems(rec) == [], record.problems(rec)
    return rec


class Programs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="perf-moments-test-")
        cls.at = cls.tmp.name

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def labels(self, rec):
        return {(l["name"], l["kind"]): l for l in rec.get("labels", [])}

    def test_the_boxes_are_the_same_in_c(self):
        """moments.h has its own box(): a tally written there must merge with everybody else's."""
        head = (HERE.parent / "moments.h").read_text()
        a = head.index("static", head.rindex("\n", 0, head.index(" box(")) + 1)
        body = head[a:head.index("\n}", a) + 2] if "\n" in head[a:head.index("}", a)] else head[a:head.index("}", a) + 1]
        exe = programs(self.at, "box.c", "#include <stdint.h>\n#include <stdio.h>\n#include <stdlib.h>\n" + re.search(r"#define BOXES \d+", head)[0] + "\n" + body + "\nint main(int c, char **v) { for (int i = 1; i < c; i++) printf(\"%d\\n\", (int)box(strtoull(v[i], 0, 10))); }")
        values = [0, 1, 15, 16, 17, 18, 31, 32, 33, 1000, 999_999, 10 ** 6, 10 ** 9, 2 ** 40, 3 ** 30]
        got = subprocess.run([exe, *map(str, values)], capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual([int(x) for x in got], [parts.bucket(v) for v in values])

    def test_every_macro(self):
        exe = programs(self.at, "all.c", '''#include "perf_label.h"
#include <pthread.h>
#include <unistd.h>
static void *other(void *p) { PERF_END_KEY("rpc", 7); return 0; }
int main(void) {
    for (int i = 0; i < 40; i++) { PERF_FRAME("frame"); PERF_STEP("train", i); PERF_BEGIN("part"); usleep(100); PERF_END("part"); PERF_EVENT("tick"); PERF_VALUE("queue", i); }
    PERF_BEGIN_KEY("rpc", 7); pthread_t t; pthread_create(&t, 0, other, 0); pthread_join(t, 0);
    PERF_END("never begun");
    return 0;
}''')
        rec = why(exe)
        got = self.labels(rec)
        self.assertEqual({k: v["count"] for k, v in got.items() if k[0] != "never begun"}, {("frame", "region"): 39, ("train", "region"): 40, ("part", "region"): 40, ("tick", "event"): 40, ("queue", "value"): 40, ("rpc", "region"): 1})
        self.assertEqual(got["queue", "value"]["value"], {"mean": 19.5, "least": 0.0, "most": 39.0})
        self.assertEqual([s["step"] for s in rec["steps"] if s["name"] == "train"], list(range(40)))
        self.assertEqual(got["tick", "event"]["time"]["count"], 39)              # the gaps between 40
        self.assertGreaterEqual(got["part", "region"]["waits"][0]["seconds"], 40 * 100e-6)
        self.assertTrue(any("ended that had not begun" in c for c in rec["caveats"]))

    def test_nvtx_as_it_is(self):
        rec = why(programs(self.at, "nvtx.c", NVTX))
        got = self.labels(rec)
        self.assertEqual({k: (v["count"], v["from"]) for k, v in got.items()}, {("batch", "region"): (30, "nvtx"), ("load", "region"): (30, "nvtx"), ("mark", "event"): (30, "nvtx")})
        self.assertEqual([s["step"] for s in rec["steps"] if s["name"] == "batch"], list(range(30)))

    def test_record_function(self):
        """With a stand-in for PyTorch: the wrapping, the number in the name, and a sitecustomize of the person's own."""
        d = Path(self.at) / "torchlike"
        (d / "torch/autograd").mkdir(parents=True)
        (d / "torch/__init__.py").write_text("")
        (d / "torch/autograd/__init__.py").write_text("")
        (d / "torch/autograd/profiler.py").write_text(TORCH)
        (d / "sitecustomize.py").write_text("import builtins\nbuiltins.mine = 5\n")
        (d / "run.py").write_text("import sys\nassert mine == 5\nfrom torch.autograd.profiler import record_function\nfor i in range(25):\n    with record_function(f'ProfilerStep#{i}'):\n        with record_function('forward'):\n            sum(range(1000))\n")
        had = os.environ.get("PYTHONPATH")
        os.environ["PYTHONPATH"] = str(d)
        try:
            rec = why(sys.executable, str(d / "run.py"))
        finally:
            os.environ.pop("PYTHONPATH") if had is None else os.environ.update(PYTHONPATH=had)
        got = self.labels(rec)
        self.assertEqual({k: (v["count"], v["from"]) for k, v in got.items()}, {("ProfilerStep", "region"): (25, "record_function"), ("forward", "region"): (25, "record_function")})
        self.assertEqual([s["step"] for s in rec["steps"]], list(range(25)))

    def test_tracy_zones(self):
        exe = programs(self.at, "zones.cpp", '''#include <tracy/Tracy.hpp>
static void draw() { ZoneScopedN("draw"); for (volatile int i = 0; i < 20000; i++) {} }
int main() { for (int i = 0; i < 25; i++) { ZoneScoped; draw(); FrameMark; } }''', "-I", str(LABELS / "tracy"))
        got = self.labels(why(exe))
        self.assertEqual(got["draw", "region"]["count"], 25)
        self.assertEqual(got["draw", "region"]["from"], "program")                # it was built with our own header

    def test_who_held_it_and_a_shared_mutex(self):
        exe = programs(self.at, "shared.cpp", '''#include <shared_mutex>
#include <thread>
#include <unistd.h>
#include <atomic>
std::shared_mutex table;
std::atomic<int> go;
void writer() { table.lock(); go = 1; usleep(20000); table.unlock(); }
void reader() { while (!go) {} std::shared_lock l(table); }
int main() { std::thread a(writer), b(reader); a.join(); b.join(); }''')
        rows = why(exe)["locks"]["rows"]
        r = next(r for r in rows if r["name"] == "table")
        self.assertEqual((r["kind"], r["waited"]["count"], r["held"]["count"]), ("read-write lock", 1, 2))
        self.assertGreater(r["held_by"][0]["seconds"], 0.01)
        self.assertEqual(r["held_by"][0]["line"], 7)
        self.assertIn("sleep", r["held_by"][0]["while"][0]["name"])
        self.assertEqual(r["waiters"][0]["line"], 8)

    def test_a_threads_first_act_is_a_wait(self):
        """Its wait is in the total, not only in the list of who waited; and threads that start at the same moment are kept apart."""
        rec = why(programs(self.at, "first.c", '''#include <pthread.h>
#include <unistd.h>
pthread_mutex_t door = PTHREAD_MUTEX_INITIALIZER;
static void *come(void *p) { pthread_mutex_lock(&door); pthread_mutex_unlock(&door); return 0; }
static void *start(void *p) { pthread_t t[24]; for (int i = 0; i < 24; i++) pthread_create(&t[i], 0, come, 0); for (int i = 0; i < 24; i++) pthread_join(t[i], 0); return 0; }
int main(void) { pthread_t t[8]; pthread_mutex_lock(&door); for (int i = 0; i < 8; i++) pthread_create(&t[i], 0, start, 0); usleep(200000); pthread_mutex_unlock(&door); for (int i = 0; i < 8; i++) pthread_join(t[i], 0); }'''))
        r = next(r for r in rec["locks"]["rows"] if r["name"] == "door")
        self.assertEqual((r["waited"]["count"], r["held"]["count"]), (192, 193))

    def test_the_command_takes_each(self):
        self.assertTrue(next(r for r in moments.cli.hardware() if r["name"] == "cpu")["each"])

    def test_orders_that_are_fine(self):
        """A third lock around both, a try, and two readers can't deadlock."""
        rec = why(programs(self.at, "fine.c", '''#include <pthread.h>
pthread_mutex_t a = PTHREAD_MUTEX_INITIALIZER, b = PTHREAD_MUTEX_INITIALIZER, gate = PTHREAD_MUTEX_INITIALIZER, c = PTHREAD_MUTEX_INITIALIZER, d = PTHREAD_MUTEX_INITIALIZER;
pthread_rwlock_t r = PTHREAD_RWLOCK_INITIALIZER, s = PTHREAD_RWLOCK_INITIALIZER;
#define L pthread_mutex_lock
#define U pthread_mutex_unlock
static void *one(void *p) { L(&gate); L(&a); L(&b); U(&b); U(&a); U(&gate); L(&c); L(&d); U(&d); U(&c); pthread_rwlock_rdlock(&r); pthread_rwlock_rdlock(&s); pthread_rwlock_unlock(&s); pthread_rwlock_unlock(&r); return 0; }
static void *two(void *p) { L(&gate); L(&b); L(&a); U(&a); U(&b); U(&gate); L(&d); if (!pthread_mutex_trylock(&c)) U(&c); U(&d); pthread_rwlock_rdlock(&s); pthread_rwlock_rdlock(&r); pthread_rwlock_unlock(&r); pthread_rwlock_unlock(&s); return 0; }
int main(void) { pthread_t t; pthread_create(&t, 0, one, 0); pthread_join(t, 0); pthread_create(&t, 0, two, 0); pthread_join(t, 0); }'''))
        self.assertEqual(rec["locks"]["orders"], [])

    def test_a_function_without_a_label(self):
        exe = programs(self.at, "each.c", '''#include <pthread.h>
#include <sys/wait.h>
#include <unistd.h>
__attribute__((noinline)) double serve(int i) { double x = i; for (int k = 0; k < 20000; k++) x = x * 1.0000001 + 0.5; if (i % 50 == 7) usleep(5000); return x; }
static void *more(void *p) { for (int i = 0; i < 100; i++) *(double *)p += serve(i); return 0; }
int main(void) { double x = 0; for (int i = 0; i < 300; i++) x += serve(i); pthread_t t; pthread_create(&t, 0, more, &x); pthread_join(t, 0); if (!fork()) { x += serve(3); _exit(9); } int s; wait(&s); return x < 0 || s != 9 << 8; }''')
        l = self.labels(why(exe, function="serve"))["serve", "region"]
        self.assertEqual((l["from"], l["line"]), ("function", 4))
        self.assertTrue(388 <= l["count"] <= 400, l["count"])                    # one that begins right after another ended can be missed
        slept = [g for g in l["slow"]["groups"] if "sleep" in g["reason"]]
        self.assertEqual((len(slept), slept[0]["line"]), (1, 4))
        self.assertTrue(7 <= slept[0]["count"] <= 8, slept[0]["count"])
        with self.assertRaisesRegex(Exception, "There is no function nowhere"):
            why(exe, function="nowhere")

    def test_nothing_is_claimed_where_there_is_nothing(self):
        rec = why(programs(self.at, "plain.c", "int main(void) { volatile double x = 1; for (int i = 0; i < 20000000; i++) x = x * 1.0000001; return 0; }"))
        self.assertNotIn("labels", rec)
        self.assertNotIn("steps", rec)
        self.assertNotIn("locks", rec)
        self.assertEqual(moments.found({"id": "x", "record": rec, "request": {}}), [])


class Sums(unittest.TestCase):
    def tally(self, *ns):
        t = None
        for v in ns:
            t = parts.add(t, v)
        return t

    def test_what_few_calls_can_tell(self):
        s = moments.spread(self.tally(*[1000] * 15))
        self.assertEqual((s["p90"], s["p99"]), (None, None))
        s = moments.spread(self.tally(*[1000] * 50))
        self.assertIsNotNone(s["p90"])
        self.assertIsNone(s["p99"])
        self.assertAlmostEqual(moments.spread(self.tally(*[1000] * 99, 10 ** 6))["longest"], 1e-3)

    def test_calls_from_a_trace(self):
        got = W.slow_calls([(i, i + (0.05 if i % 25 == 3 else 0.01), "GPU 0", i) for i in range(100)])
        self.assertEqual((got["count"], got["few"], got["groups"], sorted(e["number"] for e in got["examples"])), (4, False, [], [3, 28, 53, 78]))
        self.assertIsNone(W.slow_calls([(i, i + 0.01, None, None) for i in range(100)]))
        self.assertTrue(W.slow_calls([(0, 1, None, None), (1, 2, None, None), (2, 12, None, None)])["few"])

    def test_rings(self):
        self.assertEqual(locks.rings({1: {2}, 2: {1}}), [[1, 2]])
        self.assertEqual(locks.rings({1: {2}, 2: {3}, 3: {1}}), [[1, 2, 3]])
        self.assertEqual(locks.rings({1: {2, 3}, 2: {3}}), [])

    def test_names(self):
        for name, text, yes in (("work", "work", 1), ("work", "part::work(int, double)", 1), ("work", "void part::work<int>(int)", 1), ("work", "rework(int)", 0), ("work", "worker(int)", 0),
                                ("decodePicture", "main.decodePicture(Swift.Int) -> Swift.Double", 1), ("run", "app::run", 1), ("run", "app::run::closure", 0)):
            self.assertEqual(each.matches(name, text), bool(yes), text)

    def test_a_reader_of_a_record(self):
        """The words and the agent's answers, from a record made by hand."""
        t = self.tally(*[1000 * 1000] * 195, *[9 * 10 ** 6] * 5)
        slow = {"over": 1.5e-3, "count": 5, "looked_at": 5, "few": False, "extra": 0.04, "both": 0, "source": "measured", "examples": [{"start": 1.0, "end": 1.009, "number": 41, "unit": None, "parts": [], "reasons": []}], "ordinary": None, "groups": [
            {"count": 4, "reason": "waiting for a lock", "cause": "sync", "seconds": 8e-3, "part": 1.0, "file": "/x/a.c", "line": 9, "by": {"lock": "table", "thread": "a", "file": "/x/a.c", "line": 4, "seconds": .03}, "detail": None, "source": "measured"},
            {"count": 1, "reason": record.NO_CORE, "cause": "system", "seconds": 8e-3, "part": 1.0, "file": None, "line": None, "by": None, "detail": None, "source": "sampled"}]}
        rec = {"labels": [{"name": "request", "kind": "region", "from": "program", "file": "/x/a.c", "line": 7, "count": 200, "time": t, "waits": [], "slow": slow, "source": "measured"}], "spans": [], "metric": {"unit": "s", "value": 1.0}}
        k = {"id": "x", "record": rec, "request": {}}
        got = moments.found(k)
        self.assertEqual([(f["kind"], f["name"], f["line"]) for f in got], [("slow", "request", 4)])       # the line that held the lock, and nothing about other programs
        self.assertAlmostEqual(got[0]["seconds"], 32e-3)
        self.assertIn("table was held by a, which took it at a.c:4", moments.text(moments.answer(k, "request")))
        self.assertLess(len(json.dumps(moments.answer(k))), 1500)
        with self.assertRaisesRegex(moments.Refused, "It has: request"):
            moments.answer(k, "nothing")
        rec["labels"][0]["slow"] = {**slow, "few": True}
        bad = []
        record.moments(rec, lambda w, v, lo=0, hi=0: v, lambda w, d, *k_: True, lambda *a: None, bad)
        self.assertEqual(len(bad), 1)
        self.assertEqual(W.S_REGION, 1)


if __name__ == "__main__":
    unittest.main()
