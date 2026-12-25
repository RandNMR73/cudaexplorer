"""Whether the netlist after routing still computes what the Gates stage's did. The layout tool makes cells stronger, adds buffers and builds the clock's tree, and none of that may
change the logic. Yosys compares the two with a solver: registers, ports and wires are matched by name, and each must get the same value.

The inputs of a logic cell aren't matched. OpenROAD may swap two that do the same, such as the A and B of an AND, for the faster one, and what the cell gives is compared all the same."""
import re

LIMIT = 1800


def compare(job, routed, gates, process, record, cells) -> dict:
    """{"status": pass, fail or unknown, "compared", "open": names, "why"}"""
    out, q = job.out, cells.quoted
    models = [f"read_liberty -overwrite -ignore_miss_func -ignore_miss_dir -ignore_miss_data_latch {q(f)}" for f in process.library.unzipped(out)]
    kit = process.kit
    inputs = " ".join(f"{c.name}/i:*" for c in process.library.cells.values() if c.kind == "logic")
    idle = " ".join(f"t:{c}" for c in (*kit.fill, kit.env["TAP_CELL_NAME"]))

    def side(name, file):
        return ["design -reset", f"read_verilog {q(file)}", f"delete */{idle.replace(' ', ' */')}", *models, f"setattr -set may_swap 1 {inputs}",
                f"hierarchy -top {record['top']}", "flatten -separator /", "rename -hide a:may_swap", "opt_clean", f"rename -top {name}", f"design -stash {name}"]
    script = out / "logic.ys"
    script.write_text("\n".join([*side("gold", gates / "gates.v"), *side("gate", routed / "route.v"), "design -copy-from gold gold", "design -copy-from gate gate", "async2sync",
                                 "equiv_make gold gate both", "hierarchy -top both", "opt_clean", "equiv_simple -undef -short", "equiv_simple -undef", "equiv_induct -undef", "equiv_status"]) + "\n")
    code, said = job.call([process.yosys, "-Q", "-T", "-s", script], LIMIT)
    script.unlink()
    for f in process.library.unzipped(out):
        if f.parent == out:
            f.unlink()
    if code is None:
        return {"status": "unknown", "compared": 0, "open": [], "why": f"Yosys took over {LIMIT // 60} minutes"}
    got = re.findall(r"Found (\d+) \$equiv cells in both:\s*\n\s*Of those cells (\d+) are proven and (\d+) are unproven", said)
    if not got:
        return {"status": "unknown", "compared": 0, "open": [], "why": next(iter(re.findall(r"ERROR: ([^\n]*)", said)), "Yosys stopped")[:300]}
    total, proven, _ = map(int, got[-1])
    names = sorted({x.replace("\\", "").replace("_gold", "") for x in re.findall(r"Unproven \$equiv \S+: (\S+(?: \[\d+\])?) ", said)})
    return {"status": "pass" if total and proven == total else "fail" if total else "unknown", "compared": total, "open": names[:200], "why": "" if total else "no signal has the same name in both"}
