"""Check: Verilator reads the design and says what is wrong or suspicious, without running any of it."""
from chipsuite import Refused, verilator

TITLE = "Check"
ORDER = 20
TOOL = "Verilator"
SHOWS = "Every error and warning in the Verilog, at its line."
PROVES = "Verilator can read the design and build it as one piece, and none of its lint rules object beyond what is listed."
PROVES_NOT = "It doesn't show that the design does what you want, nor that every other tool accepts it."


def tools():
    return [verilator.tool()]


def run(job):
    d = job.design
    d.check()
    if not d.top:
        raise Refused("Say in chip.json which module is the top.")
    lint = [job.tool("verilator"), "--lint-only", "--timing", "-Wno-fatal"]
    job.say(f"Checking {d.top}…")
    code, said = job.call([*lint, "-Wall", *verilator.given(d)[0]], 300)
    found, last = verilator.messages(said), said
    if d.bench_top and not any(m["level"] == "error" for m in found):
        # The testbench is checked for errors and real warnings, not for style: loose habits are normal there
        job.say(f"Checking {d.bench_top}…")
        more, last = job.call([*lint, "-Wno-TIMESCALEMOD", *verilator.given(d, bench=True)[0]], 300)
        have = {(m["file"], m["line"], m["column"], m["code"]) for m in found}
        found += [m for m in verilator.messages(last) if (m["file"], m["line"], m["column"], m["code"]) not in have]
        code = code or more
    if code is None:
        raise Refused("Verilator took over 5 minutes and was stopped.")
    errors, warnings = (sum(m["level"] == x for m in found) for x in ("error", "warning"))
    if code and not errors:                                             # it stopped for a reason this can't read: show its own words
        return {"status": "fail", "answer": "Verilator stopped without naming a line.", "messages": [], "printed": last[-4000:]}
    count = lambda n, what: f"{n} {what}{'' if n == 1 else 's'}"        # noqa: E731
    says = " and ".join(count(n, w) for n, w in ((errors, "error"), (warnings, "warning")) if n)
    found.sort(key=lambda m: (m["level"] != "error", m["file"] or "", m["line"] or 0))
    return {"status": "fail" if errors else "pass", "answer": f"{says[0].upper() + says[1:]}." if says else "No errors and no warnings.", "messages": found,
            "caveats": ["Verilator may stop at the first errors, so there can be more behind them."] if errors else []}
