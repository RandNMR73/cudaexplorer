"""Where the time of a recorded GPU program went: each moment of each GPU gets one state, and an idle moment gets the one who was late.

A GPU is computing while any kernel runs that isn't a collective's; else in a collective; else copying; else idle. What ends an idle stretch is the next work, and the trace
links that work to the host's call that started it:

    the call had not begun yet            the GPU waited for the host, and the host's own events say what it did
    the call was still running            the cost of starting work
    the call had returned long before     the work was in the queue and didn't begin. A few microseconds of that are the GPU's own gap; the rest isn't known

`chain` goes back from the end of the run through what each thing had to wait for: the path that set the run's length. No part of the program can save more than its time on it.
"""
from __future__ import annotations

import bisect
import re
from collections import defaultdict, namedtuple
from functools import lru_cache

from ml_run import CALL, COPY, FILL, KERNEL, LABEL, OP, PYTHON, SYSTEM, TALK, Run, short, is_step

LAG = 10_000                    # ns from a call to its kernel, or between two kernels in the queue, that is normal. In the real traces read so far 99% were under 14,000
OURS = "this profiler"          # the name FORMAT.md gives the recorder's own time

# who was late. `what` is data, op, python, call, sync, system, label, unseen, queued, start, recorder or unlinked; `cause` is None when that doesn't tell the cause
Who = namedtuple("Who", "cause what name file line")
UNSEEN = Who(None, "unseen", "the host, doing something the file doesn't show", None, None)
QUEUED = Who(None, "queued", "work that was already started and didn't begin", None, None)
UNLINKED = Who(None, "unlinked", "work whose call isn't in the file", None, None)
START = Who("launch", "start", "from the call to the kernel's beginning", None, None)
RECORDER = Who("overhead", "recorder", OURS, None, None)

DATA = re.compile(r"enumerate\(DataLoader\)|DataLoaderIter|dataloader\.py\(|data_?load(er|ing)?\b|wait_for_batch|\b(get|next|fetch|load)_batch", re.I)
SYNC = re.compile(r"Synchronize|WaitEvents?$|(^|_)(cu|hip)?EventWait", re.I)
MEMORY_CALL = re.compile(r"memcpy", re.I)
FRAME = re.compile(r"^(.+?)\((\d+)\): (.+)$")
LIBRARY = re.compile(r"site-packages|dist-packages|(^|/)torch/|(^|/)lib/python3|^<|^(threading|contextlib|functools|queue|selectors|socket|importlib|runpy)\.py$")
BACKWARD = re.compile(r"run_backward")
# built-in functions and system calls in which a thread stands still
STILL = (("storage", re.compile(r"'(read|readinto|readline|write|flush)' of '_io|<built-in (function|method) (open|fsync|io\.open)|^(__)?(libc_)?(read|pread(64)?|write|pwrite(64)?|open(at)?(64)?|fsync|fdatasync|fread|fwrite|fopen(64)?|close)$")),
         ("network", re.compile(r"'(recv|recv_into|send|sendall|connect|accept)' of '_socket|^(__)?(recv|recvfrom|recvmsg|send|sendto|sendmsg|connect|accept4?)$")),
         ("sync", re.compile(r"'(acquire|__enter__)' of '_thread|method acquire of _thread|^(pthread_(mutex|rwlock|cond|join|barrier)|sem_(wait|timedwait|clockwait))|^futex")),
         ("waiting", re.compile(r"<built-in function sleep>|method (poll|select|control) of|'(poll|control)' of 'select|^(__)?(poll|ppoll|select|pselect|epoll_wait|nanosleep|clock_nanosleep|usleep|sleep|waitpid|wait4)$")))


# A trace has hundreds of thousands of events and a few thousand names, so what a name says is looked up once for each.
once = lru_cache(maxsize=1 << 16)


@once
def loads_data(name) -> bool:
    return bool(DATA.search(name))


@once
def runs_backward(name) -> bool:
    return bool(BACKWARD.search(name))


@once
def is_library(file) -> bool:
    return bool(LIBRARY.search(file))


@once
def stands_still(name):
    """The cause of a function in which a thread stands still, or None."""
    return next((cause for cause, says in STILL if says.search(name)), None)


@once
def framed(name):
    m = FRAME.match(name)
    return (m[1], int(m[2]), m[3]) if m else None


def frame(e):
    """(file, line, function) of a Python event, or None for a built-in one. The line is where the function begins, except for one that was already running."""
    return framed(e.name)


def base(file):
    """A file without its folders, which say more about a person's computer than about the program."""
    return re.split(r"[/\\]", file)[-1]


def own_frame(e):
    """The innermost Python function around an event that isn't a library's: (file, line, function), or None."""
    for u in e.ups():
        if u.kind == PYTHON:
            f = frame(u)
            if f and not is_library(f[0]):
                return base(f[0]), f[1], f[2]
    if "Call stack" in e.args or e.up is not None:          # traces from before 2023 give operators their stack as text, the outermost first
        for u in e.ups():
            for part in reversed(str(u.args.get("Call stack", "")).split(";")):
                f = framed(part.strip())
                if f and not is_library(f[0]):
                    return base(f[0]), f[1], f[2]
    return None


class Host:
    """What the host's threads did, in words that a cause can be read from."""

    def __init__(self, run: Run):
        self.run, self.known = run, {}
        starts = defaultdict(int)
        for w in run.work:
            if w.call is not None:
                starts[w.call.thread.key] += 1
        labelled = {t.key for t in run.threads.values() if isinstance(t.key, (int, tuple)) and any(e.kind == LABEL and is_step(e) for e in t.events)} if run.steps else set()
        self.order = sorted(run.threads.values(), key=lambda t: (t.key not in labelled, -starts[t.key], str(t.key)))
        self.order = [t for t in self.order if t.key in labelled or starts[t.key]] or self.order[:1]
        self.main = self.order[0] if self.order else None

    def who(self, e) -> Who | None:
        """The one to name for the innermost event of a moment; None when that event doesn't say what the thread did."""
        if e is None:
            return None
        if id(e) not in self.known:
            self.known[id(e)] = self._who(e)
        return self.known[id(e)]

    def _who(self, e):
        ups = list(e.ups())
        at = own_frame(e)
        file, line = (at[0], at[1]) if at else (None, None)
        data = [u for u in ups if u.kind in (LABEL, PYTHON) and loads_data(u.name)]
        if data:
            top = data[-1].name
            if any("SingleProcess" in u.name for u in data):
                return Who("overhead", "data", "loading data in the training process itself", file, line)
            if any("MultiProcess" in u.name for u in data) or re.search("wait", top, re.I):
                return Who("waiting", "data", "the data loader's workers", None, None)
            return Who("overhead", "data", f"loading data ({top[:80]})", file, line)
        if e.kind == CALL:
            return Who("sync", "sync", f"standing in {e.name}", file, line) if SYNC.search(e.name) else Who("launch", "call", e.name, file, line)
        if e.kind in (SYSTEM, PYTHON):
            cause = stands_still(e.name)
            if cause:
                return Who(cause, "system", e.name if e.kind == SYSTEM else re.sub(r"^<(built-in )?(method|function) '?([\w.]+)'?.*$", r"Python's \3", e.name), file, line)
        if e.kind == PYTHON and any(runs_backward(u.name) for u in ups if u.kind == PYTHON):
            return None                             # it waits for the autograd engine's thread, which has the answer
        if e.kind == OP:
            return Who("overhead", "op", e.name.split("evaluate_function: ")[-1], file, line)
        if e.kind == SYSTEM:
            return Who("system", "system", e.name, file, line)
        if any(u.kind == PYTHON for u in ups):
            return Who("overhead", "python", f"Python in {at[2]}" if at else "Python in a library", file, line)
        label = next((u.name for u in ups if u.kind == LABEL and not is_step(u)), None)
        return Who(None, "label", f"the program's own part {label!r}, with nothing finer recorded", None, None) if label else None

    def late(self, thread, lo, hi):
        """[(start, end, Who)] for what `thread` did from lo to hi. Where it shows nothing, the other threads that start work are asked: forward and backward passes take turns."""
        rest = [t for t in self.order if t is not thread]
        for a, b, e in (thread or self.main).during(lo, hi) if (thread or self.main) else [(lo, hi, None)]:
            who = self.who(e)
            if who is not None and who.what != "label":
                yield a, b, who
                continue
            holes = [(a, b)]
            for t in rest:
                left = []
                for x, y in holes:
                    for p, q, f in t.during(x, y):
                        got = self.who(f)
                        if got is not None and got.what != "label":
                            yield p, q, got
                        else:
                            left.append((p, q))
                holes = left
            for x, y in holes:
                yield x, y, who or UNSEEN


def clipped(rows, lo, hi):
    """The parts of sorted, merged intervals inside [lo, hi)."""
    i = max(0, bisect.bisect_right(rows, (lo, float("inf"))) - 1)
    while i < len(rows) and rows[i][0] < hi:
        if rows[i][1] > lo:
            yield max(lo, rows[i][0]), min(hi, rows[i][1])
        i += 1


def merged(rows):
    out = []
    for a, b in sorted(rows):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        elif b > a:
            out.append((a, b))
    return out


def causes_of_idle(run, host, recorder, lo, hi, w):
    """[(start, end, Who)] for an idle stretch that the work `w` ended, or None when the run ended with it."""
    call = w.call if w is not None else None
    pieces = []
    if w is not None and call is None:
        pieces.append((lo, hi, UNLINKED))
    else:
        begun = hi if w is None else min(hi, max(lo, call.start))
        if begun > lo:
            pieces += host.late(call.thread if call else None, lo, begun)
        if hi > begun:
            back = min(hi, max(begun, call.end))            # inside the call
            if back > begun:
                pieces.append((begun, back, host.who(call)._replace(cause="launch", what="call", name=call.name)))
            normal = min(hi, back + LAG)
            if normal > back:
                pieces.append((back, normal, START))
            if hi > normal:
                pieces.append((normal, hi, QUEUED))
    for a, b, who in pieces:
        for x, y in clipped(recorder, a, b):
            if x > a:
                yield a, x, who
            yield x, y, RECORDER
            a = y
        if b > a:
            yield a, b, who


def timeline(run: Run, host: Host) -> dict:
    """gpu -> {pieces: [(start, end, state, what)], work: {id(work): ns}, talk, both, ready}. The pieces cover the run once. `state` is a kind of work or `idle`, `what` a list of the work
    that ran, or the Who. A moment's time goes to all the work that ran in it, in equal parts. `both` is the time in which a collective and a kernel ran together, and `ready` the time in
    which the GPU ran only a collective while its next kernel had already been started."""
    recorder, out = merged((a, b) for a, b, _ in run.recorder), {}
    by = defaultdict(list)
    for w in run.work:
        if w.end > run.begin and w.start < run.end and w.end > w.start:
            by[w.gpu].append(w)
    for gpu, works in sorted(by.items(), key=lambda x: (not isinstance(x[0], int), x[0] if isinstance(x[0], int) else 0, str(x[0]))):
        edges = sorted([(max(w.start, run.begin), 1, i) for i, w in enumerate(works)] + [(min(w.end, run.end), 0, i) for i, w in enumerate(works)])
        kernels = [w for w in works if w.kind == KERNEL]
        begins = [w.start for w in kernels]
        got = {"pieces": [], "work": defaultdict(float), "talk": 0, "both": 0, "ready": 0}
        live, count, now = {}, {KERNEL: 0, TALK: 0, COPY: 0, FILL: 0}, run.begin
        for t, begins_here, i in edges + [(run.end, 1, None)]:
            if t > now:
                if live:
                    state = KERNEL if count[KERNEL] else TALK if count[TALK] else COPY
                    got["pieces"].append((now, t, state, list(live.values())))
                    for w in live.values():
                        got["work"][id(w)] += (t - now) / len(live)
                    if count[TALK]:
                        got["talk"] += t - now
                        got["both"] += (t - now) * (count[KERNEL] > 0)
                    if state == TALK:
                        k = bisect.bisect_left(begins, t)
                        if k < len(kernels) and kernels[k].call is not None:
                            got["ready"] += max(0, t - max(now, kernels[k].call.start))
                else:
                    got["pieces"] += [(a, b, "idle", who) for a, b, who in causes_of_idle(run, host, recorder, now, t, works[i] if i is not None else None)]
                now = t
            if i is None:
                break
            if begins_here:
                live[i] = works[i]
                count[works[i].kind] += 1
            elif i in live:
                del live[i]
                count[works[i].kind] -= 1
        out[gpu] = got
    return out


def chain(run: Run, host: Host) -> list:
    """[(start, end, Work or Who, Event or None)] from the start of the run to its end without a hole: what each thing had to wait for."""
    works = [w for w in run.work if w.end > run.begin and w.start < run.end and w.end > w.start]
    ends = sorted(works, key=lambda w: w.end)
    end_times = [w.end for w in ends]
    streams, place, started = defaultdict(list), {}, {}
    for w in works:
        place[id(w)] = len(streams[w.gpu, w.stream])
        streams[w.gpu, w.stream].append(w)
        if w.call is not None:
            started[id(w.call)] = w
    begun = {k: [w.start for w in row] for k, row in streams.items()}
    waits = defaultdict(list)
    for gpu, stream, link, other, mark in run.waits:
        if link is not None and mark is not None:
            waits[gpu, stream].append((link, other, mark))
    out, t = [], run.end

    def add(a, what, e=None):
        nonlocal t
        a = max(a, run.begin)
        if a < t:
            out.append((a, t, what, e))
            t = a

    def last(until, after=None, not_=None):
        """The work that ended last by `until`, after `after`."""
        i = bisect.bisect_right(end_times, until) - 1
        while i >= 0 and ends[i] is not_:
            i -= 1
        return ends[i] if i >= 0 and (after is None or end_times[i] > after) else None

    def working(at):
        """The work that was still running at `at`, the one that ends last."""
        got = []
        for k, row in streams.items():
            i = bisect.bisect_left(begun[k], at) - 1
            if i >= 0 and row[i].end > at:
                got.append(row[i])
        return max(got, key=lambda x: x.end, default=None)

    def before(w):
        """The work that `w` had to wait for on the GPU: the one ahead of it in its stream, or in a stream it was told to wait for."""
        row, i = streams[w.gpu, w.stream], place[id(w)]
        pred = row[i - 1] if i else None
        for link, other, mark in waits.get((w.gpu, w.stream), ()):
            if w.link is not None and link < w.link and (pred is None or pred.link is None or pred.link < link):
                ahead = [x for x in streams.get((w.gpu, other), ()) if x.link is not None and x.link < mark]
                if ahead and (pred is None or ahead[-1].end > pred.end):
                    pred = ahead[-1]
        if pred is None or w.start - pred.end > LAG:            # the file may not record such waits: something else that ended just then
            other = last(w.start, not_=w)
            if other is not None and w.start - other.end <= LAG and other.start < w.start:
                pred = other
        return pred if pred is not None and pred.start < w.start else None
    w, thread = last(run.end), None
    if w is None or w.end < run.end:
        w, thread = None, host.main
    while t > run.begin:
        if w is not None:
            add(w.start, w)
            pred, call = before(w), w.call
            if pred is not None and (call is None or call.start <= pred.end):
                if t > pred.end:
                    add(pred.end, UNLINKED if call is None else host.who(call)._replace(cause="launch", what="call", name=call.name) if call.end > pred.end else START if t - pred.end <= LAG else QUEUED)
                w = pred
            elif call is None:
                add(run.begin, UNLINKED)
            else:
                add(call.end, START if t - call.end <= LAG else QUEUED)
                add(call.start, host.who(call)._replace(cause="launch", what="call", name=call.name), call)
                w, thread = None, call.thread
            continue
        if thread is None:
            add(run.begin, UNSEEN)
            break
        a, e = thread.before(t)
        if e is not None and e.kind == CALL:
            done = last(t, e.start) if SYNC.search(e.name) else started.get(id(e)) if MEMORY_CALL.search(e.name) else None
            if done is not None and e.start < done.end <= t:
                add(done.end, host.who(e), e)
                w = done
                continue
        who = host.who(e)
        if who is not None and who.what != "label":
            add(a, who, e)
            continue
        others = [(x, *x.before(t)) for x in host.order if x is not thread]
        busy = next((x for x, _, f in others if (host.who(f) or UNSEEN).what not in ("unseen", "label")), None)
        if busy is not None:
            thread = busy
            continue
        quiet = max([run.begin if a is None else a, *(b for _, b, _ in others if b is not None)])       # no thread shows anything from here to t
        done = working(t) or last(t, quiet)
        if done is not None:                                # the host stood still while the GPU worked: it is taken to have waited for it
            add(done.end, who or UNSEEN, e)
            w = done
            continue
        add(quiet, who or UNSEEN, e)
    return out[::-1]


def operator(call):
    """The outermost operator around a call, the program's own outermost label, and the innermost operator that has its inputs' shapes."""
    op = label = shaped = None
    for u in call.ups() if call is not None else ():
        if u.kind == OP:
            op = u
            shaped = shaped or (u if u.args.get("Input Dims") else None)
        elif u.kind == LABEL and not is_step(u):
            label = u
    return op, label, shaped


def path_of(w):
    """The names a stage goes by: the program's own label, the operator, the work."""
    op, label, _ = operator(w.call)
    name = short(w.name) if w.kind in (KERNEL, TALK) else w.name
    return tuple(x for x in (label.name if label else None, op.name.split("evaluate_function: ")[-1] if op else None, name) if x)
