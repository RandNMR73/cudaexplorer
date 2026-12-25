"""When a proof doesn't go through: what is wrong with the state it got stuck in, in plain words, and a rule that would exclude it.

A proof by induction starts from any state in which the rules hold, also from one that the design can never get into. The way out is one more rule that such a
state breaks. This guesses rules of a few common kinds from the registers behind the property, throws out those that a real run breaks, and lets the solver prove
the rest. When the property then follows too, all of them are proven together."""
from __future__ import annotations

from dataclasses import dataclass

from .net import HIDDEN
from .proof import Item
from .rules import limit

MOST_REGISTERS, MOST_GUESSES = 14, 60


@dataclass
class Guess:
    text: str                       # as Verilog
    words: str                      # what kind of rule it is
    make: object                    # makes its bit in a net
    holds: object                   # says whether it holds for a cycle's values


def registers(net, item) -> dict:
    """Name -> bits of the registers behind an item, the nearest first. A ready-made rule's own count is one of them."""
    q = {tuple(c["connections"]["Q"]) for c in net.registers().values()}
    near = net.causes([item.a, item.en], 2)
    at = {b: n for n, b in enumerate(near)}
    out = {}
    names = sorted(net.names, key=lambda n: (bool(HIDDEN.search(n)), n.count("."), len(n)))
    seen = set()
    for n in names:
        w = tuple(net.names[n]["bits"])
        own = n.endswith(".level") and n.startswith("kx_rule")
        if w in q and w not in seen and w[0] in at and (own or not HIDDEN.search(n)) and len(w) <= 32:
            seen.add(w)
            out[n] = list(w)
    return dict(sorted(out.items(), key=lambda x: at[x[1][0]])[:MOST_REGISTERS])


def called(name) -> str:
    return "the number of words inside" if name.startswith("kx_rule") else name


def guesses(net, regs) -> list:
    out, cut = [], lambda x, n: x & (1 << n) - 1                        # noqa: E731
    const = lambda v, n: [str(v >> i & 1) for i in range(n)]            # noqa: E731

    def add(*g):
        out.append(Guess(*g))
    sizes = {limit(net, w) for w in regs.values()} | {int(m["parameters"]["SIZE"], 2) if isinstance(m["parameters"]["SIZE"], str) else m["parameters"]["SIZE"] for m in net.memories().values()}
    for n, w in regs.items():
        for top in sorted(x for x in sizes if x and 0 < x < (1 << len(w)) - 1):
            add(f"{n} <= {top}", "range", lambda t, w=w, top=top: t.gate("$le", w, const(top, len(w))), lambda v, n=n, top=top: v[n] <= top)
        if 3 <= len(w):
            add(f"$onehot({n})", "one-hot", lambda t, w=w: hot(t, w, False), lambda v, n=n: bin(v[n]).count("1") == 1)
            add(f"$onehot0({n})", "one-hot", lambda t, w=w: hot(t, w, True), lambda v, n=n: bin(v[n]).count("1") <= 1)
    names = list(regs)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            k = min(len(regs[a]), len(regs[b]))
            if k > 1:
                part = (lambda n: n if len(regs[n]) == k else f"{n}[{k - 1}:0]")            # noqa: B023,E731
                add(f"{part(a)} == {part(b)}", "relation", lambda t, a=a, b=b, k=k: t.gate("$eq", regs[a][:k], regs[b][:k]), lambda v, a=a, b=b, k=k: cut(v[a], k) == cut(v[b], k))
    for c in names:
        for a in names:
            for b in names:
                k = min(len(regs[x]) for x in (a, b, c))
                if len({a, b, c}) == 3 and k > 1 and len(regs[a]) == len(regs[b]):
                    part = (lambda n: n if len(regs[n]) == k else f"{n}[{k - 1}:0]")        # noqa: B023,E731
                    add(f"{part(c)} == {k}'({a} - {b})", "relation", lambda t, a=a, b=b, c=c, k=k: t.gate("$eq", regs[c][:k], minus(t, regs[a][:k], regs[b][:k])),
                        lambda v, a=a, b=b, c=c, k=k: cut(v[c], k) == cut(v[a] - v[b], k))
    return out


def minus(net, a, b) -> list:
    y = net.bits(len(a))
    net.cell(f"kx_g{net.last}", "$sub", {"A_SIGNED": 0, "B_SIGNED": 0, "A_WIDTH": len(a), "B_WIDTH": len(b), "Y_WIDTH": len(a)}, "iio", A=a, B=b, Y=y)
    return y


def hot(net, w, none) -> int:
    """At most one bit, and at least one unless `none`: x & (x - 1) == 0."""
    low = net.bits(len(w))
    size = {"A_SIGNED": 0, "B_SIGNED": 0, "A_WIDTH": len(w), "B_WIDTH": len(w), "Y_WIDTH": len(w)}
    net.cell(f"kx_g{net.last}", "$and", size, "iio", A=w, B=minus(net, w, ["1", *["0"] * (len(w) - 1)]), Y=low)
    one = net.gate("$logic_not", low)
    return one if none else net.both(one, net.gate("$reduce_bool", w))


def state(run, regs, cycle=0) -> dict:
    return {n: run.value(n, cycle) for n in regs}


def help_out(proof, stuck, say) -> dict:
    """Try to find what each stuck item needs. Those that then follow are marked proven, with the rules that helped. Returns {name of an item: a sentence} for the others."""
    said, made = {}, 0
    for item in stuck:
        if item.answer != "held" or not item.start:
            continue
        regs = registers(proof.net, item)
        begin = state(item.start, regs)
        known = {n: w for n, w in regs.items() if begin[n] is not None}
        some = [g for g in guesses(proof.net, known) if not g.holds(begin)]
        some.sort(key=lambda g: ("range", "one-hot", "relation").index(g.words))
        some = some[:MOST_GUESSES]
        if not some or proof.solver.left() < 15:
            said[item.name] = plainly(item, begin, [], proof)
            continue
        say(f"{item.title}: looking for a rule that the proof is missing…")
        helpers = {}
        for g in some:
            made += 1
            helpers[f"kx_h{made}"] = (g, Item(f"kx_h{made}", "assert", g.text, g.make(proof.net), proof.live, "helper"))
        got = proof.ask("bmc", proof.after + proof.based, [h for _, h in helpers.values()], seconds=proof.solver.left() * 0.3)
        real = {n: x for n, x in helpers.items() if n not in got.failed}
        if got.stuck or got.done < proof.after + proof.based and len(got.failed) < len(helpers):
            real = {}                                                   # not looked at to the end, so none of them may be used
        done = [i for i in proof.asserts if i.answer == "proven"]
        others = [i for i in stuck if i.answer == "held"]
        proven = []
        if real:
            was = {i.name: i.start for i in others}
            proven, _ = proof.settle([*done, *(h for _, h in real.values()), *others])
            for i in others:
                i.start = was[i.name]                                   # the state to show is the first one, from before there were helpers
        if item in proven:
            used = fewest(proof, [*done, item], [h for _, h in real.values() if h in proven])
            item.answer, item.because = "proven", ""
            item.helped = [h.title for h in used]
            for h in used:
                h.answer = "proven"
            proof.extra += [h for h in used if h not in proof.extra]
        else:
            said[item.name] = plainly(item, begin, [g for g, _ in real.values()], proof)
    return said


def fewest(proof, items, helpers) -> list:
    """A small part of the helpers with which the proof still goes through."""
    need = list(helpers)
    k = min(proof.induction, proof.based)
    for size in (len(helpers) // 2, 1):
        for h in range(0, len(helpers), max(1, size)):
            fewer = [x for x in need if x not in helpers[h:h + max(1, size)]]
            if len(fewer) < len(need) and proof.solver.left() > 10 and proof.ask("induct", k, [*items, *fewer], seconds=15).proven:
                need = fewer
    return need


def plainly(item, begin, real, proof) -> str:
    """What kind of rule would exclude the state that the proof started from."""
    odd = [(n, v, limit(proof.net, proof.net.names[n]["bits"])) for n, v in begin.items() if v is not None]
    over = [(n, v, top) for n, v, top in odd if top and v > top]
    if real:
        g = real[0]
        kind = {"range": "keeps a register in its range", "one-hot": "says that only one bit is set", "relation": "ties registers to each other"}[g.words]
        return f"A rule that {kind} would exclude it. For one, {g.text.replace('kx_rule', 'rule')} held in the first {proof.based} cycles of every run, and is false in this state. It wasn't enough for a proof by itself."
    if over:
        n, v, top = over[0]
        return f"{called(n)} is {v} there, and the design never compares it with more than {top}. A rule that keeps it in its range would exclude this: range({n}, 0, {top}), if that is what you mean."
    if len(odd) > 1:
        return f"A rule that ties {', '.join(called(n) for n, _, _ in odd[:4])} to each other would exclude it, if these values can't occur together. Say which values belong together."
    if odd:
        return f"A rule that says which values {called(odd[0][0])} can have would exclude it, if it can't be {odd[0][1]}."
    return "A rule about the memory's contents or the earlier inputs would exclude it, if it can't happen. More cycles of induction can help too."
