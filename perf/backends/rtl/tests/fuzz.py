"""Random programs for the tiny accelerator: the hardware's memory must end as the plain model says, and every cycle must be accounted for.

    python3 perf/backends/rtl/tests/fuzz.py [HOW_MANY] [SEED]
"""
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
import backends  # noqa: E402


def program(rng) -> str:
    """Straight runs and loops of every instruction, on both cores, each core in its own part of memory."""
    out = [".cores 2", ".data 0 512 random 5 -50 50", ".data 512 512 random 6 -2000000000 2000000000", ".func f", "core x9", "li x10, 0", "bne x9, x0, second",
           "li x11, 0", "li x12, 2048", "bne x12, x0, go", "second: li x11, 512", "li x12, 3072", "go: li x13, 32", "dma.in x10, x11, x13", "dma.wait"]

    def vector():
        v = lambda: f"v{rng.randrange(6)}"      # noqa: E731
        q = rng.choice(["", "", "?"])
        k = rng.randrange(13)
        if k < 7:
            op = rng.choice("vadd vsub vand vxor vmax vmin vlt vsel vmul vmac vdiv vmul vmac vadd".split())
            return f"{op}{q} {v()}, {v()}, {v()}"
        return [f"vshr{q} {v()}, {v()}, {rng.randrange(8)}", f"vmov{q} {v()}, x{rng.randrange(5)}", f"vld{q} {v()}, {rng.randrange(32)}(x10)",
                f"vst{q} {v()}, {rng.randrange(300)}(x10)", f"mld{q} {v()}, {rng.randrange(64)}(x11)", rng.choice([f"mst{q} {v()}, {rng.randrange(64)}(x12)", f"vmask {v()}"])][k - 7]

    def scalar():
        r = lambda: f"x{rng.randrange(1, 5)}"      # noqa: E731
        return rng.choice([f"li {r()}, {rng.randrange(-99, 99)}", f"addi {r()}, {r()}, {rng.randrange(-9, 9)}", f"add {r()}, {r()}, {r()}", f"vred {r()}, v{rng.randrange(6)}", "nop"])
    label = 0
    for _ in range(rng.randrange(2, 7)):
        body = [vector() if rng.random() < 0.75 else scalar() for _ in range(rng.randrange(1, 9))]
        k = rng.randrange(6)
        n = rng.randrange(0, 6)
        if k == 0:
            out += [f"li x5, {n}", "loop x5", *body, "endloop"]
        elif k == 1:
            out += [f"li x5, {n}", "loop x5", *body, f"li x6, {rng.randrange(0, 4)}", "loop x6", *[vector() for _ in range(rng.randrange(1, 4))], "endloop", vector(), "endloop"]
        elif k == 2:
            label += 1
            out += [f"li x7, {n + 1}", f"again{label}: addi x7, x7, -1", *body, f"bne x7, x0, again{label}"]
        elif k == 3:
            out += [*body, "li x8, 64", "add x8, x8, x12", f"li x14, {rng.randrange(0, 30)}", "dma.out x8, x10, x14", *[vector() for _ in range(4)][:0], "dma.wait"]
        elif k == 4:
            out += [*body, "barrier"]
        else:
            out += ["li x8, 256", "li x14, 40", "dma.in x8, x11, x14", *[f"vld v{rng.randrange(6)}, {rng.randrange(32) + rng.choice([0, 32])}(x10)" for _ in range(6)], "dma.wait", *body]
    out += [f"mst v{i}, {100 + i}(x12)" for i in range(6)]
    out += [f"vmov v0, x{i}\nmst v0, {110 + i}(x12)" for i in range(1, 9)]
    return "\n".join(out) + "\n"


def main(count=200, seed=1):
    ran = instructions = 0
    backends.load("rtl")
    from perf_backend_rtl import explain, trace
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "random.tva"
        for i in range(count):
            file.write_text(program(random.Random(seed * 100003 + i)))
            note = explain.run(file)
            assert note["done"] and not note["wrong"], f"program {i} of seed {seed}: {note['wrong'] or 'never ended'}\n{file.read_text()}"
            a = explain.accounted(note)
            for u in a.issuers:
                covered = sum(x[1] - x[0] for x in u["segments"]) + len(u["issues"])
                assert covered == note["cycles"], (i, covered, note["cycles"])
                assert not any(x[3] == trace.UNKNOWN for x in u["segments"]), (i, [x for x in u["segments"] if x[3] == trace.UNKNOWN][:3])
            got = explain.split(note, a)
            assert abs(sum(sum(c.values()) for c in got["causes"].values()) - got["whole"]) < 1e-6, i
            ran += 1
            instructions += sum(len(u["issues"]) for u in a.issuers)
    print(f"{ran} random programs, {instructions} instructions: every result matches the model and every cycle has a reason.")


if __name__ == "__main__":
    main(*map(int, sys.argv[1:]))
