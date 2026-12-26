"""Two versions of one program, run in turns until it is clear whether the later one is slower; and the search through commits for the one that made it so.

The person's checkout is never touched: every version that isn't the folder itself is checked out in a temporary git worktree, which goes away at the end."""
from __future__ import annotations

import contextlib
import math
import os
import random
import shlex
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from . import changed, recorder, stats
from .recorder import git
from .store import Refused, Store, program_of

STEPS = (10, 20, 40)                # pairs of runs after which it is judged; the chance of a false word is shared out over them
NAMING = 120                        # s: how much longer it may run the versions to find out which function changed, once it is known that the whole did
NOTHING = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "filter.lfs.smudge=cat", "-c", "filter.lfs.required=false", "-c", "submodule.recurse=false")


# --- versions, each in a folder of its own ---

class Trees:
    """Temporary worktrees of one repository. `at(commit)` gives the folder that stands for the one the person is in."""

    def __init__(self, folder, build=None, most=600, say=lambda s: None):
        self.folder, self.build, self.most, self.say = Path(folder).resolve(), build, most, say
        root = git(self.folder, "rev-parse", "--show-toplevel")
        if not root:
            raise Refused(f"{self.folder} isn't in a git repository, so there is no earlier version to run against.")
        self.root = Path(root).resolve()
        self.inner = self.folder.relative_to(self.root)
        self.tmp, self.made, self.failed = Path(tempfile.mkdtemp(prefix="perf-trees-")).resolve(), {}, {}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        for tree in list(self.made.values()):
            self.drop(tree)
        shutil.rmtree(self.tmp, ignore_errors=True)         # no `worktree prune`: it would also forget worktrees of the person's on a disk that isn't there now

    def drop(self, tree):
        git(self.root, *NOTHING, "worktree", "remove", "--force", str(tree))

    def commit(self, name) -> str:
        if name.startswith("-"):
            raise Refused(f"{name} isn't a commit's name.")
        got = git(self.root, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{name}^{{commit}}")
        if not got:
            raise Refused(f"There is no commit {name} in {self.root}.")
        return got

    def now(self) -> tuple:
        """(a commit that holds the folder as it is, the last real commit, whether they differ). `git stash create` makes one from uncommitted changes without touching any file or the stash."""
        head = self.commit("HEAD")
        made = git(self.root, "-c", "user.name=perf", "-c", "user.email=perf@localhost", "stash", "create")
        return made or head, head, bool(made)

    def at(self, commit) -> Path:
        if commit in self.failed:
            raise Refused(self.failed[commit])
        if commit not in self.made:
            tree = self.tmp / commit[:12]
            got = subprocess.run(["git", "-C", str(self.root), *NOTHING, "worktree", "add", "--detach", "--quiet", str(tree), commit], capture_output=True, text=True, stdin=subprocess.DEVNULL)
            if got.returncode:
                raise Refused(f"git couldn't check out {commit[:12]}: {' '.join(got.stderr.split())[-400:]}")
            self.made[commit] = tree
            if self.build:
                self.say(f"Building {commit[:12]}...")
                if not (tree / self.inner).is_dir():
                    self.failed[commit] = f"{commit[:12]} has no folder {self.inner}."
                else:
                    try:
                        got = subprocess.run(self.build, cwd=tree / self.inner, capture_output=True, text=True, errors="replace", timeout=self.most, stdin=subprocess.DEVNULL)
                        if got.returncode:
                            self.failed[commit] = f"{shlex.join(self.build)} failed at {commit[:12]} with code {got.returncode}: {' '.join((got.stdout + got.stderr).split())[-600:]}"
                    except (OSError, subprocess.TimeoutExpired) as err:
                        self.failed[commit] = f"{shlex.join(self.build)} failed at {commit[:12]}: {err}"
                if commit in self.failed:
                    raise Refused(self.failed[commit])
        return self.made[commit] / self.inner

    def theirs(self, piece, commit) -> dict:
        """The piece with its files named as in the person's own checkout, so that both versions' lines are of the same files."""
        tree = str(self.made[commit]) + "/"
        if piece["lines"]:
            out = {}
            for (name, file, line, kind), ns in piece["lines"].items():
                k = (name, str(self.root / file[len(tree):]) if file.startswith(tree) else file, line, kind)
                out[k] = out.get(k, 0) + ns
            piece["lines"] = out
        return piece


def check(command, trees):
    """A command that names the checkout by its whole path would run the same files for every version."""
    inside = str(trees.root) + "/"
    bad = next((w for w in command if inside in w), None)
    if bad:
        raise Refused(f"{bad} lies in the checkout by its whole path, so every version would run the same file. Name it from the folder you are in, such as ./{os.path.basename(bad)}.")


# --- running in turns ---

class Pairs:
    """Runs two versions next to each other, each pair in random order."""

    def __init__(self, trees, command, most, order=None, light=True):
        self.trees, self.command, self.most, self.light = trees, command, most, light
        self.order, self.warm = order or random.Random(), set()

    def run(self, commit) -> dict:
        folder = self.trees.at(commit)
        try:
            if commit not in self.warm:             # the first start of a new file is slower: macOS checks it, and nothing is in memory yet
                recorder.once(self.command, folder, self.most, self.light)
                self.warm.add(commit)
            return self.trees.theirs(recorder.once(self.command, folder, self.most, self.light), commit)
        except Refused as err:
            raise Refused(f"At {commit[:12]}: {err} It ran in a clean checkout, without files that git doesn't have; --build COMMAND can make them.") from None

    def more(self, a, b, one, two, n, until=None):
        """Add n pairs to the lists one (of a) and two (of b)."""
        for _ in range(n):
            if until and time.time() > until and one:
                return False
            first = self.order.random() < 0.5
            x = self.run(a if first else b)
            y = self.run(b if first else a)
            x, y = (x, y) if first else (y, x)
            for p, c in ((x, a), (y, b)):
                p["facts"].update(pair=len(one), commit=c, repo=str(self.trees.root))
            one.append(x)
            two.append(y)
        return True


def decided(d, limit, by) -> str | None:
    """'over', 'under' or None: whether the cost went up by more than the limit. By itself it goes by time where the times can be trusted, else by instructions."""
    t, w = d["time"], d["work"]
    if by != "instructions" and t and not d["conditions"] and t["beyond"] is not None:
        return "over" if t["beyond"] else "under"
    if by != "time" and w and w["beyond"] is not None:
        return "over" if w["beyond"] else "under"
    return None


def named(d, rows) -> bool:
    """Whether more runs would tell nothing more about which function changed: one is sure, or these runs say nothing about functions."""
    return any(f["sure"] for f in d["functions"]) or not any(p.get("lines") for p in rows)


def guard(command, against, folder=".", limit=0.03, build=None, by="auto", minutes=10.0, one_run=300.0, keep=True, say=lambda s: None, light=True, order=None) -> dict:
    """Is the folder as it is now slower than `against` by more than `limit`? {verdict: slower | ok | can't tell, reason, ...}"""
    until = time.time() + minutes * 60
    with Trees(folder, build, say=say) as trees:
        check(command, trees)
        new, head, dirty = trees.now()
        old = trees.commit(against)
        if new == old:
            raise Refused(f"{against} is the version you have now, and nothing is changed. Name an earlier one, such as HEAD~1 or main.")
        pairs, one, two, got, looks, late = Pairs(trees, command, one_run, order, light), [], [], None, 0, None
        for n in STEPS:
            say(f"Running each version {n - len(one)} times in turns...")
            whole = pairs.more(old, new, one, two, n - len(one), late or until)
            looks += 1
            got = changed.compare(one, two, limit, stats.SURE / len(STEPS))
            side = decided(got, limit, by)
            if side:                                # known. When it is slower but no function is sure yet, short runs need more of them
                late = min(until, late or time.time() + NAMING)
            if not whole or side and (side == "under" or named(got, two)) or late and time.time() > late:
                break
        side = decided(got, limit, by)
        used = "instructions" if side and (by == "instructions" or got["conditions"] or not got["time"] or got["time"]["beyond"] is None) else "time"
        rare = got["rare"] if got["rare"] and got["rare"]["verdict"] == "slower" and not got["conditions"] and by != "instructions" else None
        verdict = "slower" if side == "over" or rare else "ok" if side == "under" else stats.UNSURE
        for p in two:
            p["facts"]["changed"] = dirty
            p["facts"]["commit"] = head
        why = changed.commits(got, one, two, str(trees.root), old, head)
        if keep:
            put(one, two, old, head + ("+changes" if dirty else ""), command, folder)
    x = got["time" if used == "time" else "work"]
    r = (x or {}).get("ratio") or {}
    at = f"{r['value']:.3f} times the {'time' if used == 'time' else 'instructions'}, between {r['low']:.3f} and {r['high']:.3f}" if r.get("low") else ""
    if verdict == "slower" and side != "over":
        said, used = got["why"], "rare"
    elif verdict == "slower":
        said = f"It takes {at} of {against}: over the limit of {1 + limit:.3g}."
    elif verdict == "ok":
        said = f"It takes {at} of {against}: within the limit of {1 + limit:.3g}."
    else:
        said = f"Can't tell whether it is over the limit of {1 + limit:.3g}" + (f": it takes {at} of {against}." if at else ".") + (f" The times can't be trusted: {'; '.join(got['conditions'])}." if got["conditions"] else "")
    return {"verdict": verdict, "reason": said, "by": used, "limit": limit, "against": old, "now": head, "uncommitted": dirty, "pairs": len(one), "change": got, "commits": why}


def put(one, two, old, new, command, folder):
    """The runs into the history, so that they can be found and compared later."""
    now = time.time()
    with contextlib.closing(Store()) as store:
        for rows, version in ((one, old), (two, new)):
            for i, p in enumerate(rows):
                store.put(f"guard-{int(now)}-{version[:12]}-{i}", now, program_of(command), version[:12] + ("+" if version.endswith("+changes") else ""), {"from": "guard"}, {},
                          {**p["facts"], "command": list(command), "folder": str(folder), "pair": None}, (), p["lines"])
        store.thin()


# --- which commit ---

def bisect(command, good, bad="HEAD", folder=".", build=None, by="auto", one_run=300.0, limit=None, say=lambda s: None, light=True, order=None) -> dict:
    """The first commit, along the first parents, from which on the program is slower. Every step runs the commit in turns with the good one."""
    with Trees(folder, build, say=say) as trees:
        check(command, trees)
        a, b = trees.commit(good), trees.commit(bad)
        line = (git(trees.root, "rev-list", "--first-parent", "--reverse", f"{a}..{b}") or "").split()
        if not line or git(trees.root, "merge-base", a, b) != a:
            raise Refused(f"{good} doesn't come before {bad}.")
        pairs, said, tried = Pairs(trees, command, one_run, order, light), {}, []

        def against(c, base, settle, name=False):
            """The comparison of c with base, after as many pairs as it takes for `settle` to give an answer, and with `name` for a function to be sure, for as long as NAMING allows."""
            one, two, d, x, late = [], [], None, None, None
            for n in STEPS:
                pairs.more(base, c, one, two, n - len(one), late)
                d = changed.compare(one, two, limit or 0.0, stats.SURE / len(STEPS))
                x = settle(d)
                if x is not None:
                    late = late or time.time() + NAMING
                    if not name or named(d, two) or time.time() > late:
                        break
            return d, x

        def slower(d):
            """Which measure shows it: instructions when they explain at least half of the time's change, because no busy moment is in them."""
            t, w = d["time"], d["work"]
            more = w and w["verdict"] == "slower"
            time_ok = t and t["verdict"] == "slower" and not d["conditions"]
            if by != "time" and more and (by == "instructions" or not time_ok or math.log(w["ratio"]["value"]) >= math.log(t["ratio"]["value"]) / 2):
                return "work"
            if by != "instructions" and time_ok:
                return "time"
            return None
        say(f"First whether {bad} is slower than {good} at all: {len(line)} commits lie between.")
        ends, measure = against(b, a, slower)
        if measure is None:
            raise Refused(f"{bad} isn't measurably slower than {good}, so there is nothing to look for. {changed.sentence(ends)}")
        middle = math.sqrt(ends[measure]["ratio"]["value"])

        def side(d):
            r = d[measure]["ratio"] if d[measure] else None
            if not r or r["low"] is None:
                return None
            return "slow" if r["low"] > middle else "fast" if r["high"] < middle else None
        low, high, skipped, unsure = -1, len(line) - 1, {}, None        # line[low] is fast (-1: the good one), line[high] is slow
        while True:
            open_ = [i for i in range(low + 1, high) if i not in skipped]
            if not open_:
                break
            i = min(open_, key=lambda j: abs(j - (low + high) / 2))
            say(f"{line[i][:12]}: {high - low - 1} commits left.")
            try:
                d, x = against(line[i], a, side)
            except Refused as err:
                skipped[i] = str(err)
                continue
            r = d[measure]["ratio"] if d[measure] else {"value": None}
            tried.append({"commit": line[i], "ratio": r["value"], "side": x or stats.UNSURE})
            if x is None:
                skipped[i] = "its runs lie between fast and slow, too noisy to say which"
                unsure = line[i]
                continue
            low, high = (low, i) if x == "slow" else (i, high)
            for c in list(trees.made):                      # only the ones still needed
                if c not in (a, line[high], line[low] if low >= 0 else a):
                    trees.drop(trees.made.pop(c))
        left = line[low + 1:high + 1]
        before = line[low] if low >= 0 else a
        out = {"measure": "instructions" if measure == "work" else "time", "good": a, "bad": b, "ends": ends[measure]["ratio"], "tried": tried,
               "skipped": [{"commit": line[i], "why": w} for i, w in sorted(skipped.items())], "commit": None, "candidates": left, "confirmed": False, "change": None, "noisy": unsure}
        if len(left) == 1:
            c = left[0]
            d, x = against(c, before, slower, name=True)
            why = changed.commits(d, [{"facts": {}}], [{"facts": {}}], str(trees.root), before, c)
            out.update(commit=c, subject=git(trees.root, "log", "-1", "--format=%s", c) or "", confirmed=x is not None, change=d, commits=why)
            parents = (git(trees.root, "rev-list", "--parents", "-n", "1", c) or "").split()[2:]
            if parents:
                out["merged"] = [{"commit": s, "subject": git(trees.root, "log", "-1", "--format=%s", s) or ""} for s in (git(trees.root, "rev-list", "--max-count=50", f"{before}..{parents[0]}") or "").split()]
    return out


def bisect_sentence(got) -> str:
    if got["commit"]:
        s = f"{got['commit'][:12]} made it slower: {got['subject']}."
        s += " Run against the commit before it, that shows again." if got["confirmed"] else " But run against the commit before it, the difference didn't show, so don't rely on this."
        return s + (f" It is a merge of {len(got['merged'])} commits; one of those is the cause." if got.get("merged") else "")
    return f"It is one of {len(got['candidates'])} commits, from {got['candidates'][0][:12]} to {got['candidates'][-1][:12]}: the others among them couldn't be built, run or told apart."
