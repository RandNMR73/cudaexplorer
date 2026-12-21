"""A whole cubin's pass from an nvdisasm whose setup is already done (core/native/nvdisasm_forkserver/nvhold.c, NVDISASM_HOLD)."""
from __future__ import annotations

import contextlib
import functools
import hashlib
import io
import itertools
import os
import secrets
import subprocess
import sys
import time
from typing import NamedTuple

from rsi_core import fdwait, serve_mode
from rsi_core import proc as _proc

from . import admission, daemon, nvbinary, process


# nvdisasm builds its decode tables after it has read the whole cubin and before it looks at an instruction, and that is
# 90 to 95 % of a small cubin's pass. A waiting process is a real nvdisasm on a real cubin that nvhold.c stopped just
# before its first read of a .text byte. For the next cubin it forks, and the fork reads that cubin's .text and prints the
# whole listing. nvhold.c serves a cubin only when its size and every byte outside .text are the waiting one's, so the
# process has read nothing that a plain run on the new cubin would have read otherwise (nvhold.c says why that holds).
# The process never sees a real instruction before a request: nvhold.c fills the .text it starts on with an illegal word.
#
# An answer is a fork's only when it exits 0 with an empty stderr, within _fork_limit. Everything else (a refusal, a cubin
# that does not fit, a busy, slow, stopped or killed process, one that printed something before it waited, a build that
# nobody compared, no shim, a sandbox that refuses a step, an error in this file) makes the caller run nvdisasm itself, so
# no refusal ever comes from a fork.
#
# A process keeps one waiting process, among its pipe daemons (daemon._pipes), so what ends those ends it: this process's
# exit, a replaced binary, and pipe_stop_other_arches(()) when a personal session ends. A forked child has none. Of all
# the processes that share a slot directory, which a person's serve has to itself, the newest waiting one stays: each
# writes its name into nvdisasm.hold there, and one that reads another's name leaves within 0.1 s. It also leaves after
# _HOLD_IDLE_S without a request. One that left is reaped, and its descriptors closed, by the next call that takes a daemon.
# A guest build's worker, which serves one stranger after another, never has one, because it holds the last one's cubin.
#
# The cubin goes in through a memfd, and the listing and stderr come back through pipes, as a plain run's do. So nothing
# here needs a path that the sandbox grants, no file holds a person's cubin, and no output can be cut off by a full disk
# or a file-size limit, which nvdisasm does not notice: it exits 0.

# The nvdisasm builds (Identity.version) whose waiting processes were compared with plain runs, because some of what
# nvhold.c relies on are a build's own habits (its head names them). Any other build runs plainly. The line names the
# compiler's build, so the same program from another package counts as compared. The README says how to compare a new
# one ("A new nvdisasm").
_HOLD_BUILDS = ("Build cuda_13.4.r13.4/compiler.38855100_0", "Build cuda_13.5.r13.5/compiler.39125733_0")


_HOLD_IDLE_S = 120


_HOLD_START_S = 5.0             # a start slower than this is given up: 0.2 to 0.4 s on a free box


_HOLD_MAX_BYTES = 4 << 20       # no larger cubin: its pass is mostly its listing, which a fork does not save


_MISS = object()                # _Waiting.ask: this cubin differs outside .text, so a new process has to read it


_REFUSED = object()             # _Waiting.ask: a fork refused this cubin, which is nvdisasm's own to do


class _Kept(NamedTuple):
    """What a waiting process keeps from its start beside its binary and flags: a scope's place in daemon._pipes's keys."""
    scope: object               # the rights its tools run under (daemon.set_pipe_scope)
    cap: int                    # its address-space cap in bytes, 0 for none
    shim: tuple                 # nvhold.so's path and stat key


class _Cancel(Exception):
    """The caller's cancel event was set while _Waiting.ask waited."""


def _fork_limit(size) -> float:
    """Seconds a fork may take: it took 10 to 30 ms on small cubins on a busy build machine."""
    return 1.0 + size / (1 << 20)


def _hold_shim():
    """nvhold.so's path and stat key when it is built from its current source and neither NVDISASM_HOLD nor
    NVDISASM_WARM turns it off, else None. In a process of several scopes NVDISASM_WARM speaks for its children
    alone (daemon.forkserver_dir)."""
    d = daemon.forkserver_dir()
    if (os.environ.get("NVDISASM_HOLD", "").strip().lower() in nvbinary._OFF or d is None
            or daemon._stale_build(d, ("nvhold.so",))):
        return None
    path = os.path.abspath(os.path.join(d, "nvhold.so"))
    return path, nvbinary._stat_key(os.stat(path))


def _own(opens, *args) -> int:
    """The descriptor that the C function ``opens(*args)`` makes, in daemon._pipe_fds before any fork can copy it, in the
    way and for the reason that daemon._pipe_ends gives."""
    with daemon._pipe_fds_lock:
        return next(itertools.filterfalse(daemon._pipe_fds.add, itertools.starmap(opens, (args,))))


class _Waiting(daemon._PipeDaemon):
    """One nvdisasm that read the cubin ``first`` and waits before its first instruction (nvhold.c)."""

    def __init__(self, key, ident, first):
        super().__init__(key[0], key[1], ident)
        self.kept, self.first = key[2], first
        self.cubin = self.out = self.err = None     # the cubin's memfd, and this end of its stdout and stderr

    def _start(self) -> None:
        name, its = secrets.token_hex(8), []        # its: the descriptors that this process needs for the start alone
        try:
            self.cubin = _own(os.memfd_create, "nvhold")
            self._put(self.first)
            # the newest process stays, and the others leave. A person can write this directory: neither a FIFO nor a link
            # there may mislead these opens (_flock_any), and the process itself gets no right to write there
            path, safely = os.path.join(admission.slot_dir(), "nvdisasm.hold"), os.O_NONBLOCK | os.O_NOFOLLOW
            its.append(_own(os.open, path, os.O_CREAT | os.O_WRONLY | safely, 0o600))
            process._write_all(its[0], name.encode())
            turn = _own(os.open, path, os.O_RDONLY | safely)
            its.append(turn)
            request, self.qw = daemon._pipe_ends()
            its.append(request)
            self.rr, reply = daemon._pipe_ends()
            its.append(reply)
            self.out, out = daemon._pipe_ends()
            its.append(out)
            self.err, err = daemon._pipe_ends()
            its.append(err)
            for f in (self.out, self.err):
                os.set_blocking(f, False)
            fds = (self.cubin, request, reply, turn)
            env = dict(os.environ, LD_PRELOAD=self.kept.shim[0],
                       NVHOLD=",".join(str(x) for x in (*fds, _HOLD_IDLE_S, name)))
            argv = [self.binp, *self.flags, f"/proc/self/fd/{self.cubin}"]
            self.proc = subprocess.Popen(_proc.capped_argv(argv, self.kept.cap), env=env, pass_fds=fds,
                                         stdin=subprocess.DEVNULL, stdout=out, stderr=err, process_group=0)
        finally:
            for f in its:                           # the ends that it keeps are closed by close()
                daemon._pipe_end_close(f)

    def close(self, wait=True) -> None:
        try:
            super().close(wait)
        finally:
            self.first = None
            for f in (self.cubin, self.out, self.err):
                if f is not None:
                    daemon._pipe_end_close(f)
            self.cubin = self.out = self.err = None

    def forked(self) -> None:
        super().forked()
        self.cubin = self.out = self.err = None

    def _put(self, data) -> None:
        os.ftruncate(self.cubin, 0)
        os.lseek(self.cubin, 0, os.SEEK_SET)
        process._write_all(self.cubin, data)

    def _reply(self, limit) -> tuple:
        """(the next reply line, what was printed on stdout before it, and on stderr). The line is b"" when none came
        within ``limit`` seconds, or when the process left."""
        cancel = getattr(admission._cancel, "event", None)
        deadline = _proc.Deadline(limit)
        said = {self.rr: bytearray(), self.out: bytearray(), self.err: bytearray()}
        while not said[self.rr].endswith(b"\n"):
            if cancel is not None and cancel.is_set():
                raise _Cancel
            if deadline.expired():
                return b"", b"", b""
            wait = deadline.slice(admission._CANCEL_POLL_S if cancel is not None else _proc.WAIT_SLICE_S)
            for fd in fdwait.ready(said, fdwait.READ, wait):
                chunk = os.read(fd, 1 << 16)
                if not chunk:
                    return b"", b"", b""
                said[fd] += chunk
        for fd in (self.out, self.err):     # whoever printed has ended or waits by now, so this is all the rest
            with contextlib.suppress(BlockingIOError):
                while chunk := os.read(fd, 1 << 16):
                    said[fd] += chunk
        return tuple(bytes(said[fd]) for fd in (self.rr, self.out, self.err))

    def _runs_the_binary(self) -> bool:
        """Whether the process runs the file that ``ident`` was read from. The path may have named another one for the
        moment between that look and the start, and it may name the first one again at every later look."""
        try:
            running = nvbinary._stat_key(os.stat(f"/proc/{self.proc.pid}/exe"))
        except OSError:
            return False
        return running == self.ident[:len(running)]     # what follows there is the links to it (nvbinary._bin_key)

    def ask(self, data, deadline):
        """nvdisasm's stdout for ``data`` from a fork; _REFUSED; _MISS; daemon._CANCELLED once the caller's cancel event
        is set; or None when no fork answered. The caller holds ``lock`` and a slot. A process that fails, or is
        cancelled, is stopped with its fork."""
        self.used = time.monotonic()

        def within(limit):
            left = deadline.left()
            return limit if left is None else min(limit, left)
        try:
            if self.first is not None:              # it was started for this very cubin
                said, out, err = self._reply(within(_HOLD_START_S))
                # what it printed before it waits would be missing from every fork's output: a plain run says it whole
                if not said.startswith(b"HOLD ") or out or err or not self._runs_the_binary():
                    self.close()
                    return None
                self.first = None
            self._put(data)                         # nvhold.c took the instructions out of the file it started on
            process._write_all(self.qw, b"%d\n" % len(data))
            said, out, err = self._reply(within(_fork_limit(len(data))))
            if said.startswith(b"MISS "):
                return _MISS
            if not said or int(said) < 0:           # int() refuses "FAILED ...", which ends the process below
                self.close()                        # its fork may still be decoding: this kills the group
                return None
            self.served = True
            os.ftruncate(self.cubin, 0)
            if int(said) != 0 or b"nvdisasm error" in out or b"nvdisasm error" in err:
                return _REFUSED
            if err:
                return None                         # it listed the cubin and complained: a run of its own judges that
            # decoded as subprocess decodes a plain run's stdout (process.spawn: text=True, errors="replace")
            return io.TextIOWrapper(io.BytesIO(out), errors="replace").read()
        except BaseException as e:
            self.close()                            # an answer left unread would be taken for the next one's
            if isinstance(e, (OSError, ValueError)):
                return None
            if isinstance(e, _Cancel):
                return daemon._CANCELLED
            raise


def _take(key, ident, data):
    """This process's waiting process for ``key`` and the binary ``ident``, its lock held, or a new one for ``data`` in
    its place; None while it is busy or has no room. One for another key or binary and one that left are stopped."""
    found, drop = None, []
    with daemon._pipes_lock:
        old = next((k for k in daemon._pipes if isinstance(k[2], _Kept)), None)
        if old is not None:
            x = daemon._pipes[old][0]
            left = x.exited()
            if not x.lock.acquire(blocking=False):
                return None
            if old == key and x.ident == ident and not x.dead and not left:
                found = x
            else:
                x.lock.release()
                del daemon._pipes[old]
                drop.append(x)
        if found is None and daemon._pipe_room(key, drop):
            found = _Waiting(key, ident, data)
            found.lock.acquire()
            daemon._pipes[key] = [found]
    try:
        daemon._pipe_drop(drop)
    except BaseException:
        if found is not None:
            found.lock.release()
        raise
    return found


def _from_fork(key, ident, data, limit):
    """_Waiting.ask's answer from this process's waiting process, or from a new one when the cubin does not fit it."""
    deadline = _proc.Deadline(limit)                # one for both tries
    for _ in range(2):
        d = _take(key, ident, data)
        if d is None:
            return None
        try:
            text = d.ask(data, deadline) if d.start() else None
            if text is _MISS:
                d.close(wait=False)                 # the next _take reaps it
                continue
        except BaseException:
            d.close()
            raise
        finally:
            d.lock.release()
        with daemon._pipes_lock:
            if d.dead and daemon._pipes.get(key) == [d]:
                del daemon._pipes[key]
            if d.served:                            # two starts in a row that never answered stop this shape here
                daemon._pipe_fails.pop(key[:2], None)
            elif d.proc is not None and text is not daemon._CANCELLED:
                daemon._pipe_fails[key[:2]] = daemon._pipe_fails.get(key[:2], 0) + 1
        return text
    return None


def _held(binp, flags, size, read, budget, run, known):
    """The pass's stdout from a fork, _REFUSED, or None when no fork answered."""
    if size > _HOLD_MAX_BYTES or serve_mode.guest_worker():
        return None
    shim = _hold_shim()
    if (shim is None or any(daemon._options_file(f) for f in flags)
            or daemon._pipe_fails.get((binp, flags), 0) >= daemon._PIPE_FAILS):
        return None
    ident, build = known or nvbinary._identity(binp)
    data = read()
    if build.version not in _HOLD_BUILDS or len(data) != size:
        return None
    if admission._cancelled():                      # a call that will not run stops no process that waits
        raise nvbinary.Cancelled(f"nvdisasm {' '.join(flags)} cancelled before it ran")
    scope, pin = (None, contextlib.nullcontext) if daemon._scope_of is None else daemon._scope_of()
    cap = run.get("mem_cap")
    key = (binp, flags, _Kept(scope, _proc.mem_cap_bytes() if cap is None else cap, shim))
    with pin(), admission._slot(budget.left()):
        if not nvbinary._same_binary(ident, binp):  # replaced since that look, or while this call waited for the slot
            return None
        limit = min((x for x in (budget.left(), run.get("run_timeout")) if x is not None), default=None)
        text = _from_fork(key, ident, data, limit)
    if text is not None:
        admission._ran()
    if text is daemon._CANCELLED:
        raise nvbinary.Cancelled(f"nvdisasm {' '.join(flags)} cancelled: killed")
    return text


def listing(binp, flags, size, read, run, check=False, known=None) -> tuple:
    """(stdout, run): the pass over the ``size`` bytes that ``read()`` gives, from a fork of a waiting process, or None
    when the caller has to run nvdisasm itself, and then ``run`` with the time that is left. ``known`` is the
    nvbinary._identity that the caller keeps the listing under, and no process of another binary answers. ``check``
    compares the fork's answer with a run of nvdisasm itself, whose answer then counts (_beside_a_run). Raises
    Cancelled, and Timeout once the budget is spent, as a run does."""
    budget = _proc.Deadline(run.get("timeout"))
    read = functools.cache(read)                    # once, for the fork and for the run beside it
    try:
        text = _held(binp, flags, size, read, budget, run, known)
    except nvbinary.Error:                          # cancelled, or no slot in time: a run would say the same
        raise
    except Exception:                               # noqa: BLE001 - whatever went wrong here, nvdisasm still answers
        text = None
    left = budget.left()
    if left is not None:
        run = dict(run, timeout=left)
    if check and text is not None:
        return _beside_a_run(binp, flags, read(), run, text), run
    if isinstance(text, str):
        return text, run
    if left == 0:
        admission._ran()
        raise nvbinary.Timeout(f"nvdisasm {' '.join(flags)} ran past its {budget.timeout} s budget on a waiting process "
                               "that could not answer", cmd=[binp, *flags], timeout=budget.timeout)
    return None, run


def _beside_a_run(binp, flags, data, run, text) -> str:
    """nvdisasm's own pass over ``data``, whose answer or failure is the call's, beside a fork's ``text`` (or _REFUSED).
    On stderr it says "HOLD-CHECK same" when both gave the same listing or both refused, "CHECK DIFFERENCE hold" when
    not, and "CHECK NOT RUN hold" when nvdisasm could not start, ran out of time or was killed, which proves nothing."""
    name = f"{hashlib.sha256(data).hexdigest()[:16]} {' '.join(flags)}"

    def say(what):
        print(what, name, file=sys.stderr, flush=True)
    try:
        own = daemon._run_bytes(binp, flags, data, None, run)[0]
    except nvbinary.Cancelled:
        raise
    except nvbinary.Error as e:
        if e.returncode not in (0, 1):              # nvdisasm's own exits: the shell that starts it has 126 and 127
            say(f"CHECK NOT RUN hold ({e.tag})")
        else:
            say("HOLD-CHECK same" if text is _REFUSED else "CHECK DIFFERENCE hold")
        raise
    say("HOLD-CHECK same" if own == text else "CHECK DIFFERENCE hold")
    return own
