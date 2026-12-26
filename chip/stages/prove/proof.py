"""What is asked of the solver, in which order, and what each answer means. The words for the answers are kept apart here, once:

    proven      holds in every run of any length: it held in the first cycles (looked at one by one) and it follows from having held (induction)
    held        no failure in the first `depth` cycles. This is not a proof
    fails       with the shortest run that breaks it
    reached     a cover came up, in cycle `cycle` at the earliest;  unreached: not in the first `depth` cycles;  never: proven that it can't
    unknown     nothing can be said, and `because` says why"""
from __future__ import annotations

from dataclasses import dataclass, field

from .trace import Run


@dataclass
class Item:
    name: str
    kind: str                       # assert, assume or cover
    title: str
    a: object                       # the bit that must be 1, and the bit that says when it counts
    en: object
    origin: str = "design"          # design, rule, equal, start (the reset, which the stage assumes) or helper (its own, never reported as a failure)
    text: str = ""
    file: str | None = None
    line: int | None = None
    where: str = ""                 # the block inside the design, when the module isn't the top
    note: str = ""
    why: str = ""                   # what its failure means
    guess: bool = False             # the stage suggested it, so that it breaks says nothing about the design unless somebody meant it
    answer: str = "unknown"
    because: str = ""
    cycle: int | None = None
    depth: int = 0
    run: object = None              # the Run that shows it
    empty: bool | None = None       # its condition never came up in the cycles that were looked at
    start: object = None            # when induction fails: the Run that begins in a state nobody has shown to be possible
    helped: list = field(default_factory=list)      # the stage's own rules that the proof needs. They are proven with it
    rests: list | None = None       # the assumptions that the proof needs; None when that wasn't worked out


class Proof:
    """One design with everything to check in it. `after` is how many cycles it is held in reset, and `cycles` how many are looked at after that."""

    def __init__(self, net, items, solver, say, cycles, induction, after, age, live):
        self.net, self.solver, self.say = net, solver, say
        self.cycles, self.after, self.whole = cycles, after, cycles + after
        self.induction, self.conflict, self.conflicting, self.unsure = min(induction, cycles), None, [], ""
        self.asserts = [i for i in items if i.kind == "assert"]
        self.assumes = [i for i in items if i.kind == "assume"]
        self.covers = [i for i in items if i.kind == "cover"]
        self.last = age[self.whole - 2] if self.whole > 1 else "1"      # 1 in the last cycle that is looked at
        self.live, self.extra = live, []                                # the bit that is 1 once the reset is over, and the stage's own rules that were proven and used
        self.based = 0                                                  # cycles after the reset that were looked at for every assert to be proven

    def ask(self, mode, depth, asserts=(), covers=(), assumes=None, seconds=None):
        some = [(i.name, "assume", i.a, i.en) for i in (self.assumes if assumes is None else assumes)]
        some += [(i.name, "assert", i.a, i.en) for i in asserts] + [(n, "cover", a, en) for n, a, en in covers]
        return self.solver.ask(self.net.plus(some), mode, depth, seconds)

    def go(self):
        share = self.solver.left()
        self.first_cycles(share * 0.3)
        self.reach(share * 0.25)
        if self.conflict is not None:
            self.contradiction()
            return
        self.induct()
        self.deeper()

    def first_cycles(self, seconds):
        """Does anything fail in the first cycles? Asked cycle by cycle, so the first failure found is the shortest run there is. Only as many as a proof needs to begin from:
        what is then proven needs no more, and `deeper` looks at the rest."""
        if not self.asserts:
            return
        few = min(self.induction, self.cycles)
        self.say(f"Looking for a failing run of up to {few} cycles…")
        got = self.ask("bmc", self.after + few, self.asserts, seconds=seconds)
        self.conflict = got.conflict
        clear = got.done if got.conflict is None else got.conflict
        self.based = max(0, clear - self.after)
        for i in self.asserts:
            if i.name in got.failed:
                i.answer, i.cycle = "fails", got.failed[i.name]
                if i.name in got.traces and got.traces[i.name].exists():
                    i.run = Run(got.traces[i.name])
            elif clear > self.after:
                i.answer, i.depth = "held", self.based
            else:
                i.because = {"time": "Time ran out before the first cycle was done.", "solver": "The solver gave up.", "tool": "Yosys or SBY stopped with an error."}.get(got.stuck, "")
        if got.stuck == "tool":
            self.unsure = got.said

    def reach(self, seconds):
        """Which covers can come up, whether each assert's condition ever does, and whether any run at all keeps to the assumptions."""
        alive = [("kx_alive", self.last, "1")] if self.assumes else []
        when = [(i.name + "_on", i.en, "1") for i in self.asserts if i.origin != "helper" and i.answer == "held" and i.en != "1"]
        if not (alive or when or self.covers):
            return
        self.say("Looking whether each condition can come up at all…")
        got = self.ask("cover", self.whole, covers=[*alive, *when, *((i.name, i.a, i.en) for i in self.covers)], seconds=seconds)
        whole = got.done >= self.whole and not got.stuck
        if alive and "kx_alive" not in got.failed:
            if whole and self.conflict is None:                         # there was no assert to notice it: find the cycle
                self.conflict = self.ask("bmc", self.whole, [Item("kx_none", "assert", "", "1", "1")]).conflict
                if self.conflict is None:
                    self.conflict = self.whole - 1
            elif not whole and self.conflict is None:
                self.unsure = self.unsure or "assumptions"
        for i in self.asserts:
            if (i.name + "_on", i.en, "1") in when:
                i.empty = False if i.name + "_on" in got.failed else True if whole else None
        for i in self.covers:
            i.depth = max(0, got.done - self.after)
            if i.name in got.failed:
                i.answer, i.cycle = "reached", got.failed[i.name]
                if i.name in got.traces and got.traces[i.name].exists():
                    i.run = Run(got.traces[i.name])
            elif i.depth:
                i.answer = "unreached"
            else:
                i.because = "Time ran out."

    def contradiction(self):
        """No run keeps to all the assumptions for this long. Whatever holds then holds because nothing is left that could break it, so it isn't good news."""
        self.say("The assumptions contradict each other. Looking for which…")
        need = list(self.assumes)
        for i in sorted(self.assumes, key=lambda i: i.origin == "start"):
            if len(need) < 2 or len(self.assumes) > 24:
                break
            fewer = [j for j in need if j is not i]
            got = self.ask("cover", self.whole, covers=[("kx_alive", self.last, "1")], assumes=fewer, seconds=30)
            if "kx_alive" not in got.failed and got.done >= self.whole and not got.stuck:
                need = fewer
        self.conflicting = need
        for i in [*self.asserts, *self.covers]:
            if i.answer not in ("fails", "reached"):
                i.answer, i.because = "unknown", f"The assumptions contradict each other: no run gets past cycle {self.conflict - 1}." if self.conflict else "The assumptions contradict each other: no run can even begin."

    def settle(self, asserts, assumes=None) -> tuple:
        """The largest part of these that follows from having held for some cycles: (proven, why it stopped). Those that don't are taken out one after another, with the
        run that shows why, until the rest carries itself. What is left has been proven together: each may lean on the others, and all of them hold."""
        rest, why = list(asserts), ""
        k = min(self.induction, self.based)
        while rest and k > 0:
            got = self.ask("induct", k, rest, assumes=assumes, seconds=max(10, self.solver.left() * 0.5))
            if got.proven:
                return rest, ""
            out = [i for i in rest if i.name in got.failed]
            if not out:
                if got.stuck == "time" and len(rest) > 1 and self.solver.left() > 20:
                    alone = [i for i in rest if i.origin != "helper"]
                    each = self.solver.left() * 0.5 / max(1, len(alone))
                    done = [i for i in alone if self.ask("induct", k, [i], assumes=assumes, seconds=each).proven]
                    return done, "time ran out"
                return [], {"time": "time ran out", "solver": "the solver gave up"}.get(got.stuck, "the solver stopped")
            for i in out:
                if assumes is None and i.name in got.traces and got.traces[i.name].exists():
                    i.start = Run(got.traces[i.name])
            rest = [i for i in rest if i.name not in got.failed]
        return rest if k > 0 else [], why

    def induct(self):
        held = [i for i in self.asserts if i.answer == "held"]
        if not held or not self.based:
            return
        self.say("Trying to prove what held for runs of any length…")
        proven, why = self.settle(held)
        for i in held:
            if i in proven:
                i.answer = "proven"
            elif not i.start:
                i.because = i.because or f"the proof wasn't finished: {why or 'it needs more cycles'}"

    def deeper(self):
        """What isn't proven is looked at for as many cycles as were asked for: first together, then each by itself, since one that is hard holds the others back."""
        def look(some, seconds):
            got = self.ask("bmc", self.whole, some, seconds=seconds)
            for i in some:
                if i.name in got.failed:
                    i.answer, i.cycle, i.because = "fails", got.failed[i.name], ""
                    if i.name in got.traces and got.traces[i.name].exists():
                        i.run = Run(got.traces[i.name])
                elif got.done - self.after >= i.depth and got.done > self.after:
                    i.answer, i.depth = "held", got.done - self.after
                    i.because = "" if i.depth >= self.cycles else {"time": "time ran out", "solver": "the solver gave up"}.get(got.stuck, "")
        left = lambda: [i for i in self.asserts if i.answer in ("held", "unknown") and i.origin != "helper" and i.depth < self.cycles]    # noqa: E731
        if left():
            self.say(f"Looking for a failing run of up to {self.cycles} cycles…")
            look(left(), self.solver.left() * 0.4)
        some = left()
        for n, i in enumerate(some if len(some) > 1 else []):
            if self.solver.left() > 8:
                look([i], self.solver.left() * 0.5 / (len(some) - n))

    def nothing_reaches(self):
        """A cover that didn't come up: can it ever?"""
        if self.based < 1:
            done = [i.depth for i in self.covers if i.answer == "unreached"]
            self.based = min(done) if done and not any(i.kind == "assert" for i in self.asserts) else self.based
        some = [i for i in self.covers if i.answer == "unreached" and i.depth >= min(self.induction, self.based)]
        if not some or not self.based:
            return
        self.say("Trying to prove that what didn't come up never can…")
        nots = {i.name + "_not": i for i in some}
        carry = [i for i in [*self.asserts, *self.extra] if i.answer == "proven"]
        proven, _ = self.settle([*carry, *(Item(n, "assert", "", self.net.no(self.net.both(i.a, i.en)), "1", "helper") for n, i in nots.items())])
        for p in proven:
            if p.name in nots:
                nots[p.name].answer = "never"

    def what_it_rests_on(self):
        """Which assumptions the proofs really need: the proofs are tried again with fewer."""
        proven = [i for i in [*self.asserts, *self.extra] if i.answer == "proven"]
        mine = [i for i in self.assumes if i.origin != "start"]
        if not proven:
            return
        if not mine:
            for i in proven:
                i.rests = []
            return
        self.say("Finding out which assumptions the proofs need…")
        start, k = [i for i in self.assumes if i.origin == "start"], min(self.induction, self.based)

        def holds(some, assumes):
            """The part of `some` that is proven with only these."""
            got = self.ask("bmc", self.after + k, some, assumes=[*start, *assumes], seconds=max(5, self.solver.left() * 0.2))
            if got.stuck or got.done < self.after + k:
                return None
            return self.settle([i for i in some if i.name not in got.failed], [*start, *assumes])[0]
        free = holds(proven, []) if self.solver.left() > 15 else None
        for i in free or []:
            i.rests = []
        rest = [i for i in proven if i.rests is None]
        if free is None or not rest:
            return
        need = list(mine)
        for a in mine if len(mine) <= 12 else []:
            fewer = [j for j in need if j is not a]
            got = holds(proven, fewer) if fewer and self.solver.left() > 15 else None
            if got is not None and len(got) == len(proven):
                need = fewer
        for i in rest:
            i.rests = need
