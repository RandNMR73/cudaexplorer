"""The critical path of a recorded run, and what every second on it was.

Walk back from the end. While a thread ran, the time is its own. Where it waited for another thread or process, go to whoever ended the wait, at
the moment they did, and carry on from there. Where it waited for a clock, a disk or another machine, the wait itself is the time. A thread that
only looks again and again whether it is to stop isn't followed back past the moment somebody began to wait for it: see `idle`. The steps
cover the run from end to start without a gap or an overlap, so they add up to the wall time.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict

from . import records as R

FILES = {"read", "write", "pread", "pwrite", "readv", "writev", "sendfile"}
LOOKUPS = {"open", "close", "stat", "access", "unlink", "rename", "mkdir", "readdir", "truncate", "lseek", "flock", "fcntl", "ioctl"}
FORCED = {"fsync", "fullfsync", "barrierfsync", "msync"}
LOCKS = {"mutex": "waiting for a lock", "rwlock": "waiting for a lock", "unfair_lock": "waiting for a lock", "cond": "waiting for another thread's signal",
         "semaphore": "waiting for another thread's signal", "group": "waiting for a group of tasks", "address_wait": "waiting for another thread's signal",
         "join": "waiting for a thread to finish"}
MEMORY = {"mmap", "munmap", "madvise", "mprotect"}
MANY_THINGS = {"poll", "select", "kevent"}
SLOP = 5e-6
GIL = "waiting for the interpreter's lock"
OUTSIDE = "something from outside, or another part of the program"
# what a thread waits in, by the innermost function, for a wait that was cut off by the edge of a window and so has no record of its own
STOPPED_IN = {"__psynch_cvwait": "cond", "__psynch_mutexwait": "mutex", "__psynch_rw_rdlock": "rwlock", "__psynch_rw_wrlock": "rwlock", "__ulock_wait": "address_wait", "__ulock_wait2": "address_wait",
              "semaphore_wait_trap": "semaphore", "semaphore_timedwait_trap": "semaphore", "__semwait_signal": "sleep", "__semwait_signal_nocancel": "sleep", "mach_wait_until": "sleep", "clock_nanosleep_trap": "sleep",
              "kevent": "kevent", "kevent64": "kevent", "kevent_id": "kevent", "kevent_qos": "kevent", "__select": "select", "__pselect": "select", "select": "select", "poll": "poll", "read": "read", "__read_nocancel": "read",
              "readv": "readv", "write": "write", "__write_nocancel": "write", "recvfrom": "recv", "__recvfrom": "recv", "__recvfrom_nocancel": "recv", "recvmsg": "recv", "__sendto": "send", "__accept": "accept", "accept": "accept",
              "connect": "connect", "__connect": "connect", "__wait4": "waitpid", "wait4": "waitpid", "__wait4_nocancel": "waitpid", "mach_msg_trap": "message", "mach_msg2_trap": "message", "fsync": "fsync"}
STOPPED_IN = {k.lstrip("_"): v for k, v in STOPPED_IN.items()}               # names.py drops the underscores
IDLE = {"workq_kernreturn"}                 # a thread macOS keeps for later work: it waits for nothing


class Clock:
    """A thread's processor time at any moment, from the readings at the end of its calls and from the samples."""

    def __init__(self, calls, samples):
        rows = []
        for c in calls:
            rows.append((c.t0, c.cpu))
            rows.append((c.t1, c.cpu))
        rows += [(s.t, s.user + s.system) for s in samples]
        rows.sort()
        self.t, self.v, top = [], [], 0.0
        for t, v in rows:                       # a reading a little out of order can't go back
            top = max(top, v)
            self.t.append(t)
            self.v.append(top)

    def at(self, t):
        i = bisect_right(self.t, t)
        if not i:
            return self.v[0] if self.v else 0.0
        if i == len(self.t):
            return self.v[-1] + min(t - self.t[-1], 0.0021)      # after the last look: it was running, and was not seen again
        a, b = self.t[i - 1], self.t[i]
        return self.v[i - 1] + (self.v[i] - self.v[i - 1]) * ((t - a) / (b - a) if b > a else 0)


class States:
    """What the scheduler did with each thread, from the recorder: [(start, end, state)] for each thread."""

    def __init__(self, rows):
        self.rows, self.starts = rows, {k: [x[0] for x in v] for k, v in rows.items()}

    def split(self, tid, a, b):
        """Seconds in each state between two times, or None when the recorder has nothing for at least nine tenths of it."""
        rows = self.rows.get(tid)
        if not rows or b <= a:
            return None
        out, i = defaultdict(float), max(0, bisect_right(self.starts[tid], a) - 1)
        while i < len(rows) and rows[i][0] < b:
            d = min(b, rows[i][1]) - max(a, rows[i][0])
            if d > 0:
                out[rows[i][2]] += d
            i += 1
        return out if sum(out.values()) >= 0.9 * (b - a) else None


class Step:
    """A piece of the critical path. `call` is the call it was in, if any."""
    __slots__ = ("a", "b", "process", "tid", "cause", "item", "call", "other", "source", "running")

    def __init__(self, a, b, process, tid, cause, item, call=None, other=None, source="measured", running=False):
        self.a, self.b, self.process, self.tid, self.cause, self.item = a, b, process, tid, cause, item
        self.call, self.other, self.source, self.running = call, other, source, running


class Run:
    def __init__(self, processes, start, states=None, trivial=0.003, names=None, end=None):
        """`end`: when only a window of the run was recorded, where it ends. The program was under way before it and may go on after it."""
        self.all, self.start, self.states, self.trivial, self.names, self.window = processes, start, states, trivial, names or {}, end is not None
        self.by_pid = defaultdict(list)
        for p in processes:
            self.by_pid[p.pid].append(p)
        self.root = processes[0]
        self.last_image = self.by_pid[self.root.pid][-1]
        self.end = min(x for x in (self.last_image.ended or self.last_image.last, end) if x)
        self.waits, self.wait_ends, self.clocks = {}, {}, {}
        self.writes = defaultdict(list)
        self.dead_end = 0
        self.asked = []                         # who the path left while they waited for another thread, the last one last: (process, thread, since when, stacks of timers met since, or None for a sleeper that was woken)
        for p in processes:
            for tid in p.threads():
                calls = p.calls.get(tid, [])
                if self.window:
                    calls = self.cut_off(p, tid, calls)
                self.waits[p, tid] = calls
                self.wait_ends[p, tid] = [c.t1 for c in calls]
                self.clocks[p, tid] = Clock(calls, p.samples.get(tid, []))
                for c in calls:
                    if p.kinds[c.kind] in ("write", "writev", "send", "close"):
                        fd = p.fds.get(c.a)
                        if fd and fd[0] in "pu" and fd[3]:
                            self.writes[fd[3]].append((c.t0, id(c), p, tid))
        for rows in self.writes.values():
            rows.sort(key=lambda x: x[:2])

    def cut_off(self, p, tid, calls):
        """The calls of a thread, with the waits that began before the window or hadn't ended at its end. The library writes a call when it returns, so those are known from the samples only:
        a thread that stood still, and the function it stood in."""
        rows, n = p.samples.get(tid, []), self.names.get(p)
        if not rows or not n:
            return calls
        begin, end = max(self.start, p.loaded), min(self.end, p.stops.get(tid) or self.end)
        used = [s.user + s.system for s in rows]

        def stood(i, a, b):
            f = n.functions(p.stacks[rows[i].stack]) if rows[i].stack in p.stacks else []
            if rows[i].state == R.RUNNING or b - a < 0.003 or not f or f[0].lstrip("_") in IDLE:
                return []
            c = R.Call()
            c.t0, c.t1, c.why, c.errno, c.a, c.b, c.bytes, c.cpu, c.stack, c.tid, c.open = a, b, R.OTHER, 0, 0, 0, 0, used[i], rows[i].stack, tid, True
            c.kind = STOPPED_IN.get(f[0].lstrip("_"), "a call")
            p.kinds.setdefault(c.kind, c.kind)
            return [c]
        # stopping a thread to look at it costs it some microseconds: a thread that stands in the same place with no more than that hasn't moved
        moved = [i for i in range(1, len(rows)) if used[i] - used[i - 1] > (2e-4 if rows[i].stack == rows[i - 1].stack else 0)]
        first = rows[moved[0]].t if moved else end
        first = min(first, calls[0].t0 if calls else end)
        out = stood(0, begin, first) if rows[0].t - begin < 0.02 else []                # else it began inside the window
        if out and out[0].t1 >= end:
            return out
        since = max(rows[moved[-1]].t if moved else begin, calls[-1].t1 if calls else begin)
        return out + calls + (stood(len(rows) - 1, since, end) if end - since > 0 and not (out and since < out[0].t1) else [])

    def busiest(self, p, tid, a, b):
        """The thread, of any process, that computed most between two times and isn't in a wait of its own at the end of it. None when they all rested."""
        best, who = 0.02 * (b - a), None         # on a busy Mac a thread that wants to work all the time gets little
        for (q, x), clock in self.clocks.items():
            if (q, x) == (p, tid):
                continue
            ran = clock.at(b) - clock.at(a) if q.loaded < b else 0
            if ran > best:
                i = bisect_left(self.wait_ends[q, x], b)
                calls = self.waits[q, x]
                if not (i < len(calls) and calls[i].t0 < b and calls[i].open):
                    best, who = ran, (q, x)
        return who

    # --- what one call waited for ---

    def fd(self, p, c):
        return p.fds.get(c.a) if c.why == R.READY else None

    def look_up(self, p, c):
        """True when the call was part of finding a machine's address."""
        n = self.names.get(p)
        return bool(n and c.stack in p.stacks and any("res_9_" in f or "getaddrinfo" in f or f.startswith("res_n") for f in n.functions(p.stacks[c.stack])))

    def meaning(self, p, c):
        """(cause, item, the other side, who) for a call. `who` says how to find who ended it: '' for nobody in this run."""
        if c.open:
            if c.kind in LOCKS:
                return "sync", LOCKS[c.kind], None, "open"
            return "waiting", "a timer: sleep" if c.kind == "sleep" else "another program" if c.kind == "waitpid" else OUTSIDE, None, "" if c.kind == "sleep" else "open"
        k = p.kinds[c.kind]
        if k == "getaddrinfo":
            return "network", "finding the name", None, ""
        fd = self.fd(p, c)
        what, where = (fd[0], fd[1]) if fd else ("", "")
        if k in LOCKS:
            n = self.names.get(p)
            if k == "cond" and n and c.stack in p.stacks and any(f in ("take_gil", "PyEval_AcquireThread") for f in n.functions(p.stacks[c.stack])[:4]):
                return "sync", GIL, None, "thread"
            if c.why == R.TIMEOUT:
                return "waiting", "a timer: gave up waiting for a signal", None, ""
            return "sync", LOCKS[k], None, "thread"
        if k == "sleep":
            return "waiting", "a timer: sleep", None, "timer"
        if k in MANY_THINGS:
            if c.why in (R.TIMEOUT, R.TIMER):
                return "waiting", "a timer: nothing came before the time was up", None, ""
            if c.why == R.USER:
                return "sync", LOCKS["cond"], None, "thread"
            if c.why == R.PROC:
                return "waiting", "another program", None, "child"
            if c.why in (R.PORT, R.OTHER) or not fd:
                return "waiting", "another process, by a message", None, ""
        if k == "waitpid":
            return "waiting", "another program", None, "child"
        if what == "s":
            if k == "accept":
                return "network", "waiting for somebody to connect", where, ""
            if k == "connect":
                return "network", "connecting", where, ""
            if k in ("send", "write", "writev"):
                return "network", "sending", where, ""
            if self.look_up(p, c):
                return "network", "finding the name", where, ""
            if k in FILES | MANY_THINGS | {"recv"}:
                return "network", "waiting for the answer", where, ""
        if what in ("p", "u") and k in FILES | MANY_THINGS | {"recv"}:
            return "waiting", "another process, through a pipe", None, "pipe"
        if what == "t" and k in ("read", "poll", "select", "kevent"):
            return "waiting", "a person at the terminal", None, ""
        if k in FORCED:
            return "storage", "a forced write to the disk", where or None, ""
        if k in FILES:
            return "storage", "reading a file" if "read" in k else "writing a file", where or None, ""
        if k in LOOKUPS:
            return "storage", "opening and looking up files", None, ""
        if k in MEMORY:
            return "system", f"system call: {k}", None, ""
        if k in ("spawn", "fork", "exec"):
            return "launch", "starting a process", None, ""
        if k == "thread_create":
            return "launch", "starting a thread", None, ""
        if k == "os_log":
            return "overhead", "logging", None, ""
        return "system", f"system call: {k}", where or None, ""

    def waker(self, p, tid, c, who):
        """(time, process, thread) of whoever ended the wait, or None when it can't be seen."""
        k = p.kinds[c.kind]
        if who == "thread":
            if k == "join":
                rows = [x for x in p.handles.get(c.a, ()) if x[0] <= c.t1]
                stop = p.stops.get(rows[-1][1]) if rows else None
                if stop and stop >= c.t0:       # else it had long ended, and the call was only a look
                    return min(stop, c.t1), p, rows[-1][1]
                return None
            got = p.woke(c.a, c.t1, c.t0 - SLOP, tid)
            if k == "cond":                     # signalled while the lock was held: free to go on only once it was let go
                then = p.woke(c.b, c.t1, c.t0 - SLOP, tid)
                if got and then and then[0] > got[0] and then[1] == got[1]:
                    got = then
            return (max(got[0], c.t0), p, got[1]) if got else None
        if who == "pipe":
            rows = self.writes.get(p.fds[c.a][2], ())
            i = bisect_right(rows, (c.t1, 1 << 63)) if rows else 0
            while i and rows[i - 1][0] >= c.t0:
                i -= 1
                if (rows[i][2], rows[i][3]) != (p, tid):
                    return rows[i][0], rows[i][2], rows[i][3]
            done = [(q.ended, q) for q in self.all if q is not p and q.ended and c.t0 <= q.ended <= c.t1]
            if done:
                t, q = max(done, key=lambda x: x[0])
                return t, q, q.last_thread()
        return None

    def holder(self, p, tid, a, b):
        """Python gives up a wait for its lock every 5 ms to ask for it, and waits again. Nobody ended such a wait: the thread that ran meanwhile had
        the lock. None when no single thread clearly did."""
        ran = [(self.clocks[p, x].at(b) - self.clocks[p, x].at(a), x) for x in p.threads() if x != tid]
        most, who = max(ran, default=(0, None))
        if most < (b - a) / 2:
            return None
        i = bisect_left(self.wait_ends[p, who], b)      # inside a call of its own then, it would lead back here
        calls = self.waits[p, who]
        return None if i < len(calls) and calls[i].t0 < b else who

    def timer(self, p, c):
        """True for a wait that ended because its time was up."""
        cause, item, _, who = self.meaning(p, c)
        return cause == "waiting" and item.startswith("a timer") and who in ("", "timer")

    def signalled(self, p, tid, a, b):
        """Seconds between two times that a thread waited for others to wake it."""
        calls, i, out = self.waits[p, tid], bisect_left(self.wait_ends[p, tid], a), 0.0
        while i < len(calls) and calls[i].t0 < b:
            if self.meaning(p, calls[i])[3] in ("thread", "pipe"):
                out += max(0.0, min(b, calls[i].t1) - max(a, calls[i].t0))
            i += 1
        return out

    def slept(self, p, tid, c):
        """The last time before this wait that the thread waited at the same place until its time was up, or None. Only its last few waits count."""
        calls, i = self.waits[p, tid], bisect_left(self.wait_ends[p, tid], c.t1)
        return next((x for x in reversed(calls[max(0, i - 4):i]) if x is not c and x.stack == c.stack and x.kind == c.kind and self.timer(p, x)), None)

    def idle(self, p, tid, c):
        """A thread that wakes up every so often to see whether there is something to do, such as whether to stop. Somebody waited for it in the end, and got its answer the next
        time it looked. What it did before they waited held nobody up: until then they were busy themselves, and the path is theirs. It is such a thread when this is the last time
        it slept there, it had begun before they waited, and it had just slept at the same place before. Whoever waited must not have been waiting for some other thread's signal
        until then: such a worker had nothing to do either, and an event loop that wakes up early looks like this too. Nor may it be a sleeper of this kind itself, woken early. And
        the sleep must have lasted until they waited, or nearly: a thread that then worked for longer than it had slept wasn't idle. Returns (process, thread, since when) of
        whoever waited, or None."""
        if not self.asked or not self.timer(p, c):
            return None
        q, other, since, met = self.asked[-1]
        if met is None:
            return None
        last = c.stack not in met
        met.add(c.stack)
        if not last or c.t0 > since or since - c.t1 > c.t1 - c.t0:
            return None
        before = self.slept(p, tid, c)
        if not before or self.signalled(q, other, before.t0, min(since, c.t1)) > (min(since, c.t1) - before.t0) / 2:
            return None
        self.asked.pop()
        return q, other, since

    # --- the walk ---

    def walk(self):
        """The steps, from the first to the last."""
        out, p, tid, t = [], self.last_image, self.last_image.main if self.window else self.last_image.last_thread(), self.end
        same = 0
        for _ in range(5_000_000):
            same = same + 1 if t == getattr(self, "_t", None) else 0
            self._t, self.stuck = t, same > 8                  # two threads that point at each other
            if t <= self.start + 1e-9:
                break
            floor = self.begins(p, tid)
            if self.window and floor - self.start < 0.02:       # it was there before the window
                floor = self.start
            i = bisect_left(self.wait_ends[p, tid], t)
            calls = self.waits[p, tid]
            c = calls[i] if i < len(calls) and calls[i].t0 < t else calls[i - 1] if i else None
            if c is None or c.t1 <= floor:
                if t > floor:
                    out.append(Step(floor, t, p, tid, None, "", running=True))
                if floor <= self.start:
                    break
                p, tid, t = self.before(out, p, tid, min(t, floor))
                continue
            if c.t1 < t:
                a = max(c.t1, floor)
                out.append(Step(a, t, p, tid, None, "", running=True))
                t = a
                continue
            p, tid, t = self.through(out, p, tid, t, c)
        out = [s for s in out if s.b - s.a > 0]
        out.reverse()
        return out

    def begins(self, p, tid):
        return p.starts[tid][0] if tid in p.starts else p.loaded if tid == p.main else self.first_seen(p, tid)

    def first_seen(self, p, tid):
        rows = [x[0].t0 for x in (p.calls.get(tid), p.many.get(tid)) if x] + [x[0].t for x in (p.samples.get(tid),) if x]
        return max(min(rows, default=p.loaded), p.loaded)

    def before(self, out, p, tid, t):
        """Where the path goes from the first moment of a thread."""
        if tid in p.starts:
            number = p.starts[tid][1]
            for q_tid, calls in p.calls.items():
                for c in calls:
                    if p.kinds[c.kind] == "thread_create" and c.a == number:
                        out.append(Step(min(c.t0, t), t, p, tid, "launch", "starting a thread", c))
                        return p, q_tid, min(c.t0, t)
        if tid != p.main:                       # made by the system for the program, such as a dispatch queue's: who asked for the work isn't seen
            self.dead_end += 1
            return p, p.main, t - 1e-9
        images = self.by_pid[p.pid]
        i = images.index(p)
        for q in self.all:                      # forked or spawned
            for a, b, pid, how, name, by in q.children:
                if pid == p.pid and how != 3 and i == 0:
                    a = min(a, t)
                    out.append(Step(a, t, p, tid, "launch", "starting a process", next((c for c in q.calls[by] if c.a == pid and c.t0 >= a - SLOP), None), q))
                    return q, by, a
        if i:
            q = images[i - 1]
            t2 = min(max([x[0] for x in q.children if x[3] == 3], default=q.last), t)
            out.append(Step(t2, t, p, tid, "launch", "starting a process"))
            return q, q.main, t2
        out.append(Step(self.start, t, p, tid, "launch", "starting a process"))
        return p, tid, self.start

    def through(self, out, p, tid, t, c):
        """Account for a call the path is inside of, up to time t."""
        cause, item, other, who = self.meaning(p, c)
        if who == "open":                       # it hadn't ended when the window did, or had begun before: go to whoever was working meanwhile
            got = None if self.stuck else self.busiest(p, tid, max(c.t0, self.start), t)
            if got:
                return got[0], got[1], t
            out.append(Step(max(c.t0, self.start), t, p, tid, cause, item, c, source="sampled"))
            return p, tid, max(c.t0, self.start)
        back = self.idle(p, tid, c)
        if back:
            since = min(back[2], t)
            out.append(Step(since, t, p, tid, cause, item, c))
            return back[0], back[1], since
        late = self.states.split(tid, c.t0, t) if self.states else None
        if who == "timer" and c.b and t == c.t1:
            due = min(c.t0 + c.b * 1e-9, t)
            out.append(Step(due, t, p, tid, "system", "a timer that came late", c))
            out.append(Step(c.t0, due, p, tid, cause, item, c))
            return p, tid, c.t0
        if who in ("thread", "pipe"):
            got = self.waker(p, tid, c, who)
            if got and got[0] <= t and not (got[1] is p and got[2] == tid):
                out.append(Step(got[0], t, p, tid, "system", "wake-up delay", c))
                self.asked = [x for x in self.asked if x[:2] not in ((p, tid), (got[1], got[2]))] + [(p, tid, c.t0, None if self.slept(p, tid, c) else set())]
                return got[1], got[2], got[0]
            holder = self.holder(p, tid, c.t0, t) if item == GIL else None
            if holder:
                return p, holder, t
            out.append(Step(c.t0, t, p, tid, cause, item, c))
            return p, tid, c.t0
        if who == "child" and c.a:
            return self.child(out, p, tid, t, c)
        if late:                                # the answer had come, and the thread stood in line for a core
            ready = min(late.get("Runnable", 0) + late.get("Preempted", 0), t - c.t0)
            ran = min(late.get("Running", 0) + late.get("Interrupted", 0), t - c.t0 - ready) if cause == "storage" else 0
            if ready > 0:
                out.append(Step(t - ready, t, p, tid, "system", "ready, but no core was free", c))
            if ran > 0:
                out.append(Step(t - ready - ran, t - ready, p, tid, "system", "work in the kernel for files", c))
            t = t - ready - ran
        out.append(Step(c.t0, t, p, tid, cause, item, c, other))
        return p, tid, c.t0

    def child(self, out, p, tid, t, c):
        began = [x for q in self.all for x in q.children if x[2] == c.a and x[3] != 3]
        images = self.by_pid.get(c.a)
        name = began[-1][4] if began else ""
        if images:
            q = images[-1]
            became = [x for x in q.children if x[3] == 3]
            if became:                          # it turned into a program that refuses the library
                since = min(became[-1][0], t)
                self.unseen(out, p, tid, since, t, c, became[-1][4])
                return q, q.main, since
            end = min(q.ended or q.last, t)
            out.append(Step(end, t, p, tid, "launch", "ending a process", c))
            return q, q.last_thread(), end
        if began:
            since = min(began[-1][1], t)
            self.unseen(out, p, tid, max(since, self.start), t, c, name)
            call = next((x for x in self.waits.get((p, began[-1][5]), ()) if x.a == c.a and p.kinds[x.kind] in ("spawn", "fork")), None)
            if call and began[-1][0] < since:
                out.append(Step(began[-1][0], since, p, began[-1][5], "launch", "starting a process", call))
                since = began[-1][0]
            return p, began[-1][5], since
        out.append(Step(c.t0, t, p, tid, "waiting", "another program", c))
        return p, tid, c.t0

    def unseen(self, out, p, tid, a, b, c, name):
        """The life of a program we can't look into. What a program that does nothing takes here is the start; the rest is its own."""
        if b <= a:
            return
        start = min(b - a, self.trivial)
        out.append(Step(a + start, b, p, tid, "waiting", "another program", c, name or None))
        out.append(Step(a, a + start, p, tid, "launch", "starting a process", c, name or None, source="recorded"))
