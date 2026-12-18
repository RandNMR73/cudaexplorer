"""A child the serve starts as ``python -m MODULE`` ends without the interpreter's teardown (cli.end_child), after its
background work, and a run of the same code any other way exits as before."""
import json
import subprocess
import sys
import threading

import pytest

from lineinfo_split import cli
from lineinfo_split.serve import background_work

MODULE = "lineinfo_split.starting_kernels"


def test_a_child_started_as_its_module_reports_and_exits_zero():
    """Run as ``python -m``, the child's entry finds end_child (a relative import in __main__) and exits 0 after its
    whole report. It cannot tell the hard exit from the interpreter's, which the tests below cover in-process."""
    r = subprocess.run([sys.executable, "-m", MODULE, "list"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-2000:]
    assert isinstance(json.loads(r.stdout), list)


@pytest.mark.parametrize("host", [["-m", "pytest"], ["-", "-m", MODULE], ["-cimport runpy", "-m", MODULE],
                                  ["-ucimport runpy", "-m", MODULE], ["-X", "dev", "-m", "pytest", "-m", MODULE]],
                         ids=["pytest", "stdin-script", "attached-command", "grouped-command", "later-module"])
def test_end_child_run_in_process_exits_as_before(monkeypatch, host):
    """Run in-process (runpy, a test, or a script or command that names the module after it), the hard exit never ends
    the host: it is a plain SystemExit."""
    monkeypatch.setattr(sys, "orig_argv", [sys.executable, *host])
    monkeypatch.setattr(cli, "_exit_now", lambda rc: pytest.fail("the hard exit ran in-process"))
    with pytest.raises(SystemExit) as e:
        cli.end_child(MODULE, lambda: 3)
    assert e.value.code == 3


@pytest.mark.parametrize("argv", [["-m", MODULE], ["-X", "dev", "-u", "-m", MODULE], ["-uX", "dev", "-m" + MODULE]],
                         ids=["plain", "options", "grouped"])
def test_the_child_is_known_by_its_module_after_any_interpreter_options(monkeypatch, argv):
    monkeypatch.setattr(sys, "orig_argv", [sys.executable, *argv, "install"])
    assert cli._console_process(MODULE) and not cli._console_process()


def test_a_console_script_after_a_double_dash_is_known(monkeypatch):
    """``python -- .../kernelscope ktime``: "--" ends the interpreter's options, and the console script follows it."""
    monkeypatch.setattr(sys, "orig_argv", ["python", "--", "/venv/bin/kernelscope", "ktime"])
    assert cli._console_process()


def started_as_the_child(monkeypatch) -> list:
    """This process taken for the child, with the hard exit recorded rather than run -> (exit code, holds out then)
    for each hard exit."""
    monkeypatch.setattr(sys, "orig_argv", [sys.executable, "-m", MODULE, "install"])
    monkeypatch.setattr(background_work, "COUNT", background_work.Counter())
    monkeypatch.setattr(cli, "_late_lines_to_stderr", lambda: True)     # leaves this process's stdout alone
    seen = []
    monkeypatch.setattr(cli, "_exit_now", lambda rc: seen.append((rc, background_work.status()[0])))
    return seen


def test_end_child_waits_for_background_work_before_the_hard_exit(monkeypatch):
    """A hold still out (a deferred tail's mode diff) is given back before the process ends."""
    seen = started_as_the_child(monkeypatch)
    hold = background_work.Hold()
    threading.Timer(0.3, hold.give_back).start()
    with pytest.raises(SystemExit):
        cli.end_child(MODULE, lambda: 0)
    assert seen == [(0, 0)]


def test_end_child_ends_a_failed_main_hard_with_the_interpreters_words(monkeypatch, capsys):
    """An exception out of main prints its traceback, and sys.exit("why") prints why; both end with exit code 1 at
    once, without the wait, whose late lines would come after those words."""
    seen = started_as_the_child(monkeypatch)
    monkeypatch.setattr(background_work, "wait_for_holds", lambda s: pytest.fail("a failed child waited"))
    hold = background_work.Hold()       # still out at the end: a failed child does not wait for it

    def raises():
        raise RuntimeError("the store went away")

    def says_why():
        sys.exit("refused: no arch")

    for main in (raises, says_why):
        with pytest.raises(SystemExit):
            cli.end_child(MODULE, main)
    hold.give_back()
    err = capsys.readouterr().err
    assert seen == [(1, 1), (1, 1)]
    assert "RuntimeError: the store went away" in err and err.rstrip().endswith("refused: no arch")


def _child_process(main_src: str, **kw) -> subprocess.CompletedProcess:
    """A real process taken for the child (its orig_argv says ``-m MODULE``) that ends through end_child, its main()
    being ``main_src``."""
    code = (f"import sys\nfrom lineinfo_split import cli\nsys.orig_argv = [sys.executable, '-m', {MODULE!r}]\n"
            f"def main():\n    {main_src}\ncli.end_child({MODULE!r}, main)\n")
    return subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, **kw)


@pytest.mark.parametrize("code, status", [(257, 1), (2**31 + 2, 2), (-(2**31) - 2, 254)])
def test_a_child_exits_with_the_low_byte_of_any_int_code(code, status):
    """An int too large for os._exit's C int raised there, and the child ended 1 with a traceback. Its status is the
    code's low byte, as a normal exit gives it."""
    r = _child_process(f"raise SystemExit({code})")
    assert r.returncode == status, r.stderr[-2000:]
    assert r.stderr == ""


def test_a_child_without_stderr_keeps_its_exit_message_off_stdout():
    """With descriptor 2 closed at start sys.stderr is None, and print(file=None) writes to stdout, which is the
    child's report: sys.exit("why") then says nothing, as the interpreter does, and exits 1."""
    import os
    r = _child_process("sys.exit('refused: no arch')", preexec_fn=lambda: os.close(2))
    assert r.returncode == 1
    assert r.stdout == ""
