"""The Linux backend: its reader against made-up recordings, and its script against a made-up /proc and a stand-in for perf. None of it met a real Linux machine.
Run: python3 -m unittest perf/backends/linux/tests/test_linux.py"""
import importlib.util
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE.parents[1]))
import backends  # noqa: E402
import record  # noqa: E402

backend = backends.load("linux")
from perf_backend_linux import explain, linuxlog  # noqa: E402

CASES = json.loads((HERE / "planted/cases.json").read_text())
SCRIPT = HERE / "linux_record.sh"


def why(path):
    return backends.why(backends.Request(path=Path(path)), "linux")


class Reader(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir)

    def text(self, text):
        f = self.dir / "x.linuxlog"
        f.write_bytes(text if isinstance(text, bytes) else text.encode())
        return f

    def test_planted_causes(self):
        for c in CASES:
            rec = why(HERE / "planted" / c["file"])
            self.assertEqual(record.main_cause(rec), c["cause"], c["file"])
            self.assertTrue(rec["answer"].startswith("This recording is made up"), c["file"])
            self.assertIn(explain.UNCHECKED, rec["caveats"])
            self.assertTrue(all(x["source"] == "recorded" for x in (rec["metric"], *rec["causes"], *rec["units"], *rec["lines"])))

    def test_the_planted_files_are_what_make_writes(self):
        spec = importlib.util.spec_from_file_location("linux_make", HERE / "planted/make.py")
        make = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(make)
        for name, text in make.CASES.items():
            self.assertEqual((HERE / "planted" / f"{name}.linuxlog").read_text(), text)

    def test_every_instruction_set_gets_an_answer(self):
        archs = {re.search(r"^arch (.+)$", (HERE / "planted" / c["file"]).read_text(), re.M)[1] for c in CASES}
        self.assertEqual(archs, {"x86_64", "aarch64", "riscv64", "ppc64le", "s390x"})

    def test_no_perf_leaves_the_core_unexplained_and_says_so(self):
        rec = why(HERE / "planted/ledger.linuxlog")
        self.assertGreater(rec["unexplained"], 0.1)
        self.assertTrue(any("Without perf" in c for c in rec["caveats"]))

    def test_waits_follow_the_other_thread(self):
        self.assertEqual(explain._wait(["futex_wait_queue", "inet_csk_accept"])[0], "network")
        self.assertEqual(explain._wait(["futex_wait_queue", "D:io_schedule"])[0], "storage")
        self.assertEqual(explain._wait(["0"])[0], None)

    def test_top_down_that_does_not_add_up_is_not_used(self):
        t = (HERE / "planted/solver.linuxlog").read_text().replace("74.0,%  tma_backend_bound", "4.0,%  tma_backend_bound")
        rec = why(self.text(t))
        self.assertGreater(rec["unexplained"], 0.9)
        self.assertTrue(any("add up to" in c for c in rec["caveats"]))

    def test_deeper_levels_name_the_cache(self):
        t = (HERE / "planted/graph.linuxlog").read_text().replace("functions cycles", ",,,,,2.0,%  tma_l1_bound\n,,,,,10.0,%  tma_l3_bound\n,,,,,60.0,%  tma_dram_bound\nfunctions cycles")
        shares = {c["id"]: c["share"] for c in why(self.text(t))["causes"]}
        self.assertGreater(shares["memory"], shares["l2_miss"])
        self.assertGreater(shares["l2_miss"], 0.05)

    def test_level_one_back_end_is_not_called_memory(self):
        rec = why(self.text(re.sub(r",,,,,.*(memory|core)_bound\n", "", (HERE / "planted/graph.linuxlog").read_text())))
        self.assertNotIn("memory", [c["id"] for c in rec["causes"]])
        self.assertGreater(rec["unexplained"], 0.8)

    def test_a_program_that_failed_says_so_first(self):
        t = (HERE / "planted/adder.linuxlog").read_text().replace("made_up", "#", 1)
        rec = why(self.text(t.replace("\nexit 0\n", "\nexit 139\n")))
        self.assertEqual(rec["failed"], {"code": 139, "said": ""})
        self.assertIn("The program failed: it ended with exit code 139.", rec["answer"])
        for odd in ("0", "0.5", "1e29", "-3", "nan", "x"):
            self.assertNotIn("failed", why(self.text(t.replace("\nexit 0\n", f"\nexit {odd}\n"))), odd)

    def test_energy(self):
        def of(line, seconds="4.00", state="yes"):
            t = (HERE / "planted/graph.linuxlog").read_text()
            t = re.sub(r"energy intel.*", line, t).replace("energy_state yes", f"energy_state {state}").replace("wall 4.00", f"wall {seconds}")
            return why(self.text(t))["energy"]
        self.assertAlmostEqual(of("energy z package-0 1000000 121000000 262143328850")["joules"], 120)
        self.assertAlmostEqual(of("energy z package-0 262143000000 60000000 262143328850")["joules"], 60.33, 1)        # it went round
        self.assertIn("every other program", of("energy z package-0 1 121000001 262143328850")["covers"])
        self.assertEqual(of("energy z package-0 9 1 0")["kind"], "unknown")
        self.assertEqual(of("energy z package-0 0 90000000000000 0")["kind"], "unknown")
        self.assertIn("administrator", of("", state="refused")["needs"])
        amd = (HERE / "planted/sorter.linuxlog").read_text().replace("energy_state refused", "energy_state yes\nenergy z package-0 0 80000000 65532610987")
        self.assertEqual(why(self.text(amd))["energy"]["kind"], "estimate")

    def test_folders_and_terminal_codes_do_not_get_through(self):
        t = (HERE / "planted/graph.linuxlog").read_text().replace("graph.c:12", "/home/ann/secret/graph.c:12").replace("[.] follow", "[.] fol\x1b[31mlow").replace("|graph|[", "|/home/ann/graph|[")
        said = json.dumps(why(self.text(t)))
        self.assertNotIn("ann", said)
        self.assertNotIn("\\u001b", said)

    def test_damaged_and_foreign_files(self):
        for bad in ("", "int main() {}", "linuxlog 2\n", "linuxlog 1\n", "linuxlog 1\nwall nan\nend\n", "linuxlog 1\nwall 1e999\n", "linuxlog 1\nwall -4\n", b"\x00\xff" * 500, b"PERFILE2" + bytes(200)):
            with self.assertRaises(ValueError, msg=bad[:30]):
                why(self.text(bad))
        with self.assertRaises(ValueError):
            why(self.text(b"linuxlog 1\n" + b"x" * (linuxlog.MOST + 1)))

    def test_cut_off_or_scrambled_is_an_answer_or_a_refusal_never_a_fault(self):
        rng = random.Random(7)
        for c in CASES:
            whole = (HERE / "planted" / c["file"]).read_text()
            tries = [whole[:k] for k in range(0, len(whole), 97)]
            for _ in range(30):
                rows = whole.split("\n")
                for _ in range(4):
                    i = rng.randrange(1, len(rows))
                    rows[i] = rng.choice((rows[i][::-1], re.sub(r"\d+", lambda m: rng.choice(("-1", "nan", "1e308", "0", "9" * 40, "inf")), rows[i]), rows[rng.randrange(1, len(rows))], rows[i] * 3))
                tries.append("\n".join(rows))
            for t in tries:
                f = self.text(t)
                try:
                    rec = backend.why(backends.Request(path=f))
                except ValueError:
                    continue
                self.assertEqual(record.problems(rec), [], t[:400])
        cut = why(self.text((HERE / "planted/graph.linuxlog").read_text().replace("\nend\n", "\n")))
        self.assertTrue(any("no last line" in c for c in cut["caveats"]))

    def test_nothing_in_a_recording_is_run_or_opened(self):
        mark = self.dir / "ran"
        t = (HERE / "planted/graph.linuxlog").read_text().replace("program graph", f"program $(touch {mark})").replace("graph.c:12", f"`touch {mark}`:12").replace("follow", f"; touch {mark}")
        why(self.text(t))
        self.assertFalse(mark.exists())
        source = (HERE / "explain.py").read_text() + (HERE / "linuxlog.py").read_text()
        for word in ("subprocess", "os.system", "eval(", "exec(", "pickle", "open("):
            self.assertNotIn(word, source)

    def test_a_command_is_refused_off_linux(self):
        if not sys.platform.startswith("linux"):
            with self.assertRaisesRegex(RuntimeError, "linux_record.sh"):
                backend.why(backends.Request(path=None, command=("true",)))


PERF = r'''#!/bin/sh
# A stand-in for perf: it answers in perf's documented format, and starts the command as perf does.
echo "$*" >>"$FAKE/asked"
[ -e "$FAKE/broken" ] && { echo "perf_event_open(...) failed: Permission denied" >&2; exit 255; }
verb=$1; shift; out=; events=; metric=
while [ $# -gt 0 ]; do
  case $1 in -o) out=$2; shift 2 ;; -e) events=$2; shift 2 ;; -M) metric=$2; shift 2 ;; -x,|-q|-N) shift ;; -F) shift 2 ;; -i|-t|--percent-limit) shift 2 ;; --stdio) shift ;; --) shift; break ;; *) shift ;; esac
done
case $verb in
  report) case "$(tail -n 1 "$FAKE/asked")" in *srcline*) echo "88.10%|/home/ann/src/hot.c:7|[.] hot" ;; *) echo "88.10%|prog|/home/ann/prog|[.] hot"; echo "2.00%|perf|perf|[.] own" ;; esac; exit 0 ;;
  record) echo data >"$out" ;;
  stat)
    if [ -n "$metric" ]; then [ "$metric" = "$(cat "$FAKE/metric" 2>/dev/null)" ] || exit 129; fi
    { for e in $(echo "$events" | tr , ' '); do case $e in stalled*) echo "<not supported>,,$e,0,100.00,," ;; duration_time) echo "2000000000,ns,duration_time,2000000000,100.00,," ;; task-clock) echo "1990.00,msec,task-clock,1990000000,100.00,0.995,CPUs utilized" ;; *) echo "1000,,$e,1990000000,100.00,," ;; esac; done
      [ -n "$metric" ] && printf '5,,a,1,100.00,70.0,%%  retiring\n6,,b,1,100.00,10.0,%%  frontend_bound\n,,,,,5.0,%%  bad_speculation\n,,,,,15.0,%%  backend_bound\n'; } >"$out" ;;
esac
"$@"
'''
# It stands in for a program: it writes the /proc entries that Linux would have for it.
PROG = r'''#!/bin/sh
me="$LINUXLOG_ROOT/proc/$$/task/$$" up="$LINUXLOG_ROOT/proc/$PPID/task/$PPID"
mkdir -p "$me" "$up"
echo "$$ (my prog) x) S 1 1 1 0 -1 0 5 0 0 0 1 1 0 0 20 0 1 0 5 5 5" >"$me/stat"
printf futex_wait_queue >"$me/wchan"
echo "500000000 100000000 9" >"$me/schedstat"
: >"$me/children"
echo "$PPID (sh) S 1 1 1 0 -1 0 5 321 0 2 0 0 150 30 20 0 1 0 5 5 5" >"$LINUXLOG_ROOT/proc/$PPID/stat"
printf "$$ " >"$up/children"
sleep 1.5
echo "12.50 0" >"$LINUXLOG_ROOT/proc/uptime"
cat
echo "LC_ALL=${LC_ALL-unset} $(umask)"
exit "${1:-0}"
'''


@unittest.skipUnless(shutil.which("sh") and shutil.which("awk"), "needs a shell")
class Script(unittest.TestCase):
    """linux_record.sh with a made-up /proc and /sys: this shows that the script works as written, not that a real kernel answers like this."""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir)
        for d in ("root/proc/sys/kernel", "root/sys/class/powercap/intel-rapl:0", "root/sys/class/powercap/intel-rapl-mmio:0", "bin", "fake", "work", "tmp"):
            (self.dir / d).mkdir(parents=True)
        proc = self.dir / "root/proc"
        (proc / "uptime").write_text("10.00 0\n")
        (proc / "loadavg").write_text("0.50 0 0 1/1 1\n")
        (proc / "cpuinfo").write_text("processor : 0\nmodel name\t: Made-up CPU\nvendor_id\t: GenuineIntel\nSerial\t: 12345678\n")
        (proc / "sys/kernel/perf_event_paranoid").write_text("2\n")
        for z in ("intel-rapl:0", "intel-rapl-mmio:0"):
            for name, text in (("name", "package-0"), ("energy_uj", "5000000"), ("max_energy_range_uj", "262143328850")):
                (self.dir / "root/sys/class/powercap" / z / name).write_text(text + "\n")
        self.put("work/prog", PROG)

    def put(self, name, text):
        f = self.dir / name
        f.write_text(text)
        f.chmod(0o755)

    def run_it(self, *args, shell="sh", perf=False, given=b"", **env):
        if perf:
            self.put("bin/perf", PERF)
            self.put("bin/timeout", '#!/bin/sh\nshift\nexec "$@"\n')
        return subprocess.run([shell, str(SCRIPT), *args], cwd=self.dir / "work", input=given, capture_output=True, timeout=120,
                              env={"PATH": f"{self.dir / 'bin'}:/usr/bin:/bin:/usr/sbin", "HOME": "/home/ann", "TOKEN": "hunter2", "TMPDIR": str(self.dir / "tmp"), "LINUXLOG_ROOT": str(self.dir / "root"), "FAKE": str(self.dir / "fake"), **env})

    def test_without_perf(self):
        for shell in filter(shutil.which, ("sh", "dash", "bash")):
            got = self.run_it("./prog", "0", "--password=hunter2", shell=shell, given=b"typed\n")
            self.assertEqual(got.returncode, 0, got.stderr)
            self.assertEqual(got.stdout.decode().split("\n")[0], "typed")              # its input and output are its own
            self.assertIn(f"LC_ALL=unset {subprocess.run([shell, '-c', 'umask'], capture_output=True, text=True).stdout.strip()}", got.stdout.decode())
            f = self.dir / "work/prog.linuxlog"
            text = f.read_text()
            for private in ("hunter2", "ann", "12345678", str(self.dir), os.uname().nodename):
                self.assertNotIn(private, text)
            self.assertIn("no_perf perf isn't installed", text)
            self.assertRegex(text, r"thread \d+ 0 500000000 100000000 my prog\) x")
            self.assertRegex(text, r"moment \d+ futex_wait_queue")
            rec = why(f)
            self.assertEqual(rec["metric"]["value"], 2500)
            self.assertIn("minor_faults 321", text)
            self.assertIn("user 1.50", text)
            self.assertEqual(record.main_cause(rec), "sync")
            self.assertEqual(text.count("energy intel-rapl"), 1)                       # the copy of the same counter is left out
            self.assertEqual(list((self.dir / "tmp").iterdir()), [])
            (self.dir / "root/proc/uptime").write_text("10.00 0\n")

    def test_with_perf(self):
        (self.dir / "fake/metric").write_text("PipelineL1,PipelineL2")
        got = self.run_it("-o", "a.linuxlog", "./prog", perf=True)
        self.assertEqual(got.returncode, 0, got.stderr)
        text = (self.dir / "work/a.linuxlog").read_text()
        log = linuxlog.load(self.dir / "work/a.linuxlog")
        self.assertEqual((log.functions, log.lines), ([(0.881, "prog", "prog", "hot")], [(0.881, "hot.c", 7, "hot")]))
        self.assertAlmostEqual(log.metrics["retiring"][0], 0.7)
        self.assertNotIn("ann", text)
        self.assertEqual(why(self.dir / "work/a.linuxlog")["metric"]["value"], 2000)
        asked = (self.dir / "fake/asked").read_text()
        self.assertEqual(asked.count("./prog"), 2)                                     # one start: record, with stat inside it
        self.assertEqual(len(re.findall(r"^record .*-- perf stat ", asked, re.M)), 1)

    def test_without_top_down_what_is_not_supported_is_left_out(self):
        self.assertEqual(self.run_it("./prog", perf=True).returncode, 0)
        log = linuxlog.load(self.dir / "work/prog.linuxlog")
        self.assertIn("cycles", log.counts)
        self.assertNotIn("stalled-cycles-frontend", log.counts)
        self.assertEqual(log.metrics, {})

    def test_perf_that_is_refused_still_gives_an_answer(self):
        (self.dir / "fake/broken").touch()
        self.assertEqual(self.run_it("./prog", perf=True).returncode, 0)
        text = (self.dir / "work/prog.linuxlog").read_text()
        self.assertIn("no_perf perf is here but didn't work: perf_event_open(...) failed: Permission denied", text)
        self.assertEqual(record.main_cause(why(self.dir / "work/prog.linuxlog")), "sync")

    def test_exit_code_check_and_refusals(self):
        self.assertEqual(self.run_it("./prog", "3").returncode, 3)
        self.assertIn("exit code 3", " ".join(why(self.dir / "work/prog.linuxlog")["caveats"]))
        got = self.run_it("--check")
        self.assertIn(b"perf isn't installed", got.stdout)
        (self.dir / "work/notes.txt").write_text("mine")
        self.assertEqual(self.run_it("-o", "notes.txt", "./prog").returncode, 1)
        self.assertEqual((self.dir / "work/notes.txt").read_text(), "mine")
        self.assertEqual(self.run_it("./nothing").returncode, 127)
        self.assertIn(b"isn't Linux", self.run_it("./prog", LINUXLOG_ROOT="/nowhere").stderr)

    def test_it_asks_for_nothing_it_should_not(self):
        code = "\n".join(re.sub(r"(^|\s)#.*", "", l) for l in SCRIPT.read_text().split("\n"))
        for word in ("sudo", "curl", "wget", "ssh", "nc ", "/dev/tcp", "apt", "sysctl -w", "hostname", "environ", "cmdline", "eval"):
            self.assertNotIn(word, code)



class Untested(unittest.TestCase):
    def test_a_recording_that_does_not_say_it_is_made_up_is_marked_untested_first(self):
        text = (HERE / "planted/graph.linuxlog").read_text()
        kept = "".join(line for line in text.splitlines(True) if "made_up" not in line)
        self.assertNotEqual(kept, text)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "real.linuxlog"
            p.write_text(kept)
            rec = why(p)
        self.assertTrue(rec["answer"].startswith("Untested: "), rec["answer"])
        self.assertTrue(any("on a real Linux machine" in c for c in rec["caveats"]), rec["caveats"])


if __name__ == "__main__":
    unittest.main()
