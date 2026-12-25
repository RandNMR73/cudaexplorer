"""Runs a command and sees to it that nothing it started outlives it: guard.py SECONDS COMMAND...

SBY puts each solver in a process group of its own, so ending SBY from outside would leave Z3 working. All of them stay in this process's session, though. A
watcher outside of that session waits for this process to end, in whatever way, and then ends the rest. After SECONDS it ends them all, and also when whoever asked for this is gone."""
import os
import select
import signal
import subprocess
import sys
import time


def members(session) -> list:
    out = subprocess.run(["/bin/ps", "-axo", "pid="], capture_output=True, text=True, stdin=subprocess.DEVNULL).stdout.split()
    found = []
    for pid in map(int, out):
        try:
            if os.getsid(pid) == session and pid != os.getpid():
                found.append(pid)
        except OSError:
            pass
    return found


def there(pid) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


def sweep(session):
    for _ in range(50):                                                 # one that is just starting another is caught the next time round
        left = members(session)
        if not left:
            return
        for pid in left:
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


def main():
    seconds, cmd, asked = float(sys.argv[1]), sys.argv[2:], os.getppid()
    session = os.getsid(0)
    if session != os.getpid():                                          # not started in a session of its own: make one, or the sweep would reach the caller's
        if os.fork():
            os._exit(os.WEXITSTATUS(os.wait()[1]))
        os.setsid()
        session = os.getpid()
    ends, holds = os.pipe()
    if not os.fork():
        os.setsid()
        os.close(holds)
        quiet = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(quiet, fd)
        until = time.monotonic() + seconds
        while time.monotonic() < until and there(asked) and not select.select([ends], [], [], 0.5)[0]:
            pass
        sweep(session)
        os._exit(0)
    os.close(ends)
    code = subprocess.call(cmd, stdin=subprocess.DEVNULL)               # `holds` isn't passed on: it closes when this process ends
    sys.stdout.flush()
    os._exit(code & 255)


if __name__ == "__main__":
    main()
