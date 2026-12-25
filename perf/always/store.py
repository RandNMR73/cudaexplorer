"""The profiler's history over time: one SQLite file beside the saved answers. Standard library only, Python 3.9.

What is kept, from fine to coarse:

    piece     one run, or one hour of a run that lasts longer: its counts and the lines its time went to. The unit all statistics count
    bucket    all pieces of one program and version in a minute, later an hour, later a day, with every path of calls. A path is kept once, as a branch of one tree
    answer    where the saved answers of `why` are found by program, version, function and time

`thin` keeps the file under a limit: old minutes become hours, hours become days, then small paths join their callers, then the oldest go. All amounts are whole numbers.

Several computers: everything belongs to the store that first wrote it, its owner, and every write raises the owner's number. `take` keeps, for each owner, the copy with the highest
number, so files can come in any order, twice, or by way of a third computer, and the result is the same."""
from __future__ import annotations

import contextlib
import gzip
import json
import os
import re
import secrets
import sqlite3
import time
from collections import defaultdict
from pathlib import Path

import parts

FORMAT = 1
LEVELS = (60, 3600, 86400)              # seconds
KEEP = (3 * 3600, 14 * 86400)           # how long minutes stay minutes, and hours hours
PIECE = 3600
LINES = 80                              # lines kept for each piece; the rest are added up
SMALL = 0.002                           # of a day: paths under this join their caller when room is needed
LIMIT = int(os.environ.get("KERNEL_EXPLORER_HISTORY_MB", 200)) << 20
LEAST = 1 << 20                        # under this the empty tables alone would push everything out
REST = ("smaller parts, added up", "", 0, "part")

TABLES = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT) WITHOUT ROWID;
CREATE TABLE owner(id INTEGER PRIMARY KEY, name TEXT UNIQUE, rev INTEGER);
CREATE TABLE frame(id INTEGER PRIMARY KEY, name TEXT, file TEXT, line INTEGER, kind TEXT, UNIQUE(name, file, line, kind));
CREATE TABLE node(id INTEGER PRIMARY KEY, parent INTEGER, frame INTEGER, UNIQUE(parent, frame));
CREATE TABLE series(id INTEGER PRIMARY KEY, program TEXT, version TEXT, labels TEXT, UNIQUE(program, version, labels));
CREATE TABLE bucket(id INTEGER PRIMARY KEY, owner INTEGER, series INTEGER, level INTEGER, slot INTEGER, looks INTEGER, folded INTEGER DEFAULT 0, UNIQUE(owner, series, level, slot));
CREATE TABLE weight(bucket INTEGER, node INTEGER, user INTEGER, system INTEGER, samples INTEGER, PRIMARY KEY(bucket, node)) WITHOUT ROWID;
CREATE TABLE piece(owner INTEGER, run TEXT, slot INTEGER, series INTEGER, start INTEGER, amounts TEXT, facts TEXT, PRIMARY KEY(owner, run, slot)) WITHOUT ROWID;
CREATE INDEX piece_when ON piece(start);
CREATE TABLE spot(owner INTEGER, run TEXT, slot INTEGER, frame INTEGER, ns INTEGER, PRIMARY KEY(owner, run, slot, frame)) WITHOUT ROWID;
CREATE TABLE seen(key TEXT PRIMARY KEY, at INTEGER) WITHOUT ROWID;
CREATE TABLE answer(id TEXT PRIMARY KEY, at INTEGER, program TEXT, file TEXT, version TEXT, functions TEXT) WITHOUT ROWID;
"""


class Refused(Exception):
    """Something the person can act on."""


def home() -> Path:
    return Path(os.environ.get("KERNEL_EXPLORER_HOME", Path.home() / ".cache/kernel-explorer"))


def label_text(labels) -> str:
    return json.dumps({str(k): str(v) for k, v in (labels or {}).items()}, sort_keys=True, separators=(",", ":"))


class Store:
    def __init__(self, path=None, limit=LIMIT):
        self.path, self.limit = Path(path) if path else home() / "history.db", max(LEAST, limit)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.path.exists()
        self.db = sqlite3.connect(str(self.path), timeout=60, isolation_level=None)
        if new:
            os.chmod(self.path, 0o600)                      # paths and arguments of the person's programs
        with self.writing():
            if not self.db.execute("SELECT 1 FROM sqlite_master WHERE name = 'meta'").fetchone():
                for s in TABLES.split(";\n"):
                    if s.strip():
                        self.db.execute(s)
                name = secrets.token_hex(8)                 # says nothing about the computer
                self.db.execute("INSERT INTO meta VALUES ('format', ?), ('owner', ?)", (str(FORMAT), name))
                self.db.execute("INSERT INTO owner VALUES (1, ?, 0)", (name,))
        have = self.db.execute("SELECT value FROM meta WHERE key = 'format'").fetchone()[0]
        if int(have) != FORMAT:
            raise Refused(f"{self.path} was written by another version of the profiler (format {have}, not {FORMAT}).")
        self.me = self.db.execute("SELECT o.id FROM owner o JOIN meta m ON m.key = 'owner' AND m.value = o.name").fetchone()[0]
        self.forget()

    def forget(self):
        self.frames, self.nodes = {}, {}

    def close(self):
        self.db.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    @contextlib.contextmanager
    def writing(self):
        """All of it or nothing, and one writer at a time over every process."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            self.forget()                                   # numbers given out in here don't exist
            raise
        self.db.execute("COMMIT")

    # --- putting in ---

    def frame(self, f) -> int:
        f = (f[0], f[1] or "", int(f[2] or 0), f[3])
        if f not in self.frames:
            self.db.execute("INSERT OR IGNORE INTO frame(name, file, line, kind) VALUES (?, ?, ?, ?)", f)
            self.frames[f] = self.db.execute("SELECT id FROM frame WHERE name = ? AND file = ? AND line = ? AND kind = ?", f).fetchone()[0]
        return self.frames[f]

    def branch(self, parent, frame) -> int:
        k = parent, frame
        if k not in self.nodes:
            self.db.execute("INSERT OR IGNORE INTO node(parent, frame) VALUES (?, ?)", k)
            self.nodes[k] = self.db.execute("SELECT id FROM node WHERE parent = ? AND frame = ?", k).fetchone()[0]
        return self.nodes[k]

    def node(self, frames) -> int:
        at = 0
        for f in frames:
            at = self.branch(at, self.frame(f))
        return at

    def series(self, program, version, labels) -> int:
        k = (program, version or "", labels if isinstance(labels, str) else label_text(labels))
        self.db.execute("INSERT OR IGNORE INTO series(program, version, labels) VALUES (?, ?, ?)", k)
        return self.db.execute("SELECT id FROM series WHERE program = ? AND version = ? AND labels = ?", k).fetchone()[0]

    def bucket(self, owner, series, level, slot, looks=0) -> int:
        self.db.execute("INSERT OR IGNORE INTO bucket(owner, series, level, slot, looks) VALUES (?, ?, ?, ?, 0)", (owner, series, level, slot))
        self.db.execute("UPDATE bucket SET looks = looks + ? WHERE owner = ? AND series = ? AND level = ? AND slot = ?", (looks, owner, series, level, slot))
        return self.db.execute("SELECT id FROM bucket WHERE owner = ? AND series = ? AND level = ? AND slot = ?", (owner, series, level, slot)).fetchone()[0]

    def weigh(self, bucket, rows):
        self.db.executemany("INSERT INTO weight VALUES (?, ?, ?, ?, ?) ON CONFLICT(bucket, node) DO UPDATE SET user = user + excluded.user, system = system + excluded.system, "
                            "samples = samples + excluded.samples", ((bucket, *r) for r in rows))

    def put(self, run, start, program, version="", labels=None, amounts=None, facts=None, paths=(), spots=None, tallies=None, key=None) -> bool:
        """Adds what one run did, or a further part of it. Any profiler's record can come in here, also one of a job on many devices.

        run: its name, the same for every part. start: unix seconds of this part. amounts: whole numbers that add up over parts ({"seconds": ns, "instructions": ...}). facts: what
        doesn't add up; the later word stands. paths: [(user ns, system ns, samples, [(name, file, line, kind), ...])], the outermost call first. spots: {(name, file, line, kind): ns}.
        tallies: {name: a tally of parts.py}. key: what this part is called, to add it once however often it comes. False when it was there already."""
        amounts, start = dict(amounts or {}), int(start)
        bad = [k for k, v in amounts.items() if not isinstance(v, int) or isinstance(v, bool) or v < 0]
        if bad:
            raise ValueError(f"amounts must be whole numbers from 0: {', '.join(bad)}")
        with self.writing():
            if key is not None:
                if self.db.execute("SELECT 1 FROM seen WHERE key = ?", (key,)).fetchone():
                    return False
                self.db.execute("INSERT INTO seen VALUES (?, ?)", (key, int(time.time())))
            s, first = self.series(program, version, labels), self.db.execute("SELECT min(start) FROM piece WHERE owner = ? AND run = ?", (self.me, run)).fetchone()[0]
            slot = max(0, start - (start if first is None else first)) // PIECE
            had = self.db.execute("SELECT amounts, facts FROM piece WHERE owner = ? AND run = ? AND slot = ?", (self.me, run, slot)).fetchone()
            old, said = (json.loads(had[0]), json.loads(had[1])) if had else ({}, {})
            for k, v in amounts.items():
                old[k] = old.get(k, 0) + v
            said.update(facts or {})
            if tallies:
                said["tallies"] = parts.merge(said["tallies"], tallies) if said.get("tallies") else dict(tallies)
            self.db.execute("INSERT INTO piece VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT(owner, run, slot) DO UPDATE SET amounts = excluded.amounts, facts = excluded.facts",
                            (self.me, run, slot, s, start, json.dumps(old, separators=(",", ":"), sort_keys=True), json.dumps(said, separators=(",", ":"), sort_keys=True)))
            if spots:
                self.spots(run, slot, spots)
            if paths:
                b = self.bucket(self.me, s, 0, start // LEVELS[0], sum(p[2] for p in paths))
                rows = defaultdict(lambda: [0, 0, 0])
                for user, system, n, frames in paths:
                    r = rows[self.node(frames)]
                    r[0] += user
                    r[1] += system
                    r[2] += n
                self.weigh(b, [(k, *v) for k, v in rows.items()])
            self.touched()
        return True

    def spots(self, run, slot, spots):
        now = {self.frame(f): v for f, v in spots.items()}
        for f, v in self.db.execute("SELECT frame, ns FROM spot WHERE owner = ? AND run = ? AND slot = ?", (self.me, run, slot)):
            now[f] = now.get(f, 0) + v
        rest = self.frame(REST)
        left = sorted((f for f in now if f != rest), key=lambda f: (-now[f], f))
        more = now.get(rest, 0) + sum(now[f] for f in left[LINES:])
        self.db.execute("DELETE FROM spot WHERE owner = ? AND run = ? AND slot = ?", (self.me, run, slot))
        self.db.executemany("INSERT INTO spot VALUES (?, ?, ?, ?, ?)", [(self.me, run, slot, f, now[f]) for f in left[:LINES]] + ([(self.me, run, slot, rest, more)] if more else []))

    def touched(self):
        self.db.execute("UPDATE owner SET rev = rev + 1 WHERE id = ?", (self.me,))

    # --- keeping it small ---

    def size(self) -> int:
        """What is in use; the file itself shrinks when `thin` ends."""
        pages, free, each = (self.db.execute(f"PRAGMA {x}").fetchone()[0] for x in ("page_count", "freelist_count", "page_size"))
        return (pages - free) * each

    def coarser(self, b, level):
        """Move a bucket into the next wider one."""
        owner, series, slot, looks = self.db.execute("SELECT owner, series, slot, looks FROM bucket WHERE id = ?", (b,)).fetchone()
        to = self.bucket(owner, series, level + 1, slot * LEVELS[level] // LEVELS[level + 1], looks)
        self.weigh(to, self.db.execute("SELECT node, user, system, samples FROM weight WHERE bucket = ?", (b,)).fetchall())
        self.drop(b)

    def drop(self, b):
        self.db.execute("DELETE FROM weight WHERE bucket = ?", (b,))
        self.db.execute("DELETE FROM bucket WHERE id = ?", (b,))

    def fold(self, b):
        """Paths under SMALL of the bucket join their callers. The sum stays."""
        rows = {n: [u, s, k] for n, u, s, k in self.db.execute("SELECT node, user, system, samples FROM weight WHERE bucket = ?", (b,))}
        least = SMALL * sum(u + s for u, s, _ in rows.values())
        parent, todo = {}, set(rows)
        while todo:
            some = list(todo)[:500]
            todo.difference_update(some)
            for n, p in self.db.execute(f"SELECT id, parent FROM node WHERE id IN ({','.join('?' * len(some))})", some):
                parent[n] = p
                if p and p not in parent:
                    todo.add(p)
        for n in sorted(rows.keys() | parent.keys(), reverse=True):         # a call has a higher number than its caller
            r = rows.get(n)
            if r and r[0] + r[1] < least and parent.get(n):
                q = rows.setdefault(parent[n], [0, 0, 0])
                for i in range(3):
                    q[i] += r[i]
                del rows[n]
        self.db.execute("DELETE FROM weight WHERE bucket = ?", (b,))
        self.db.executemany("INSERT INTO weight VALUES (?, ?, ?, ?, ?)", ((b, n, *r) for n, r in rows.items()))
        self.db.execute("UPDATE bucket SET folded = 1 WHERE id = ?", (b,))

    def thin(self, now=None) -> dict:
        """Merge what is old enough, then, only if the file is over its limit, thin the oldest detail first. Returns what was given up."""
        now = time.time() if now is None else now
        gone = defaultdict(int)
        with self.writing():
            for level, keep in enumerate(KEEP):
                wide = LEVELS[level + 1]
                closed = int(now - keep) // wide * wide // LEVELS[level]          # only whole hours and days, so that a later piece finds its bucket gone and opens a new one
                for (b,) in self.db.execute("SELECT id FROM bucket WHERE level = ? AND slot < ? AND owner = ?", (level, closed, self.me)).fetchall():
                    self.coarser(b, level)
                    gone[f"{('minutes', 'hours')[level]} merged"] += 1
            self.db.execute("DELETE FROM seen WHERE at < ?", (now - 30 * 86400,))
            if gone:
                self.touched()
        goal = self.limit if self.size() <= self.limit else self.limit * 0.9            # a little below, so as not to begin again at once
        while self.size() > goal:
            with self.writing():
                if not self.squeeze(gone):
                    break
                self.sweep()
                self.touched()
        with self.writing():
            self.sweep()
        if self.db.execute("PRAGMA freelist_count").fetchone()[0] * 4 > self.db.execute("PRAGMA page_count").fetchone()[0]:
            self.db.execute("VACUUM")
        self.forget()
        return dict(gone)

    def squeeze(self, gone) -> bool:
        """One step: the oldest part of the finest thing that can still be given up. False when nothing is left."""
        steps = (("SELECT id FROM bucket WHERE level = 0 ORDER BY slot LIMIT max(1, (SELECT count(*) / 4 FROM bucket WHERE level = 0))", lambda b: self.coarser(b, 0), "minutes merged"),
                 ("SELECT id FROM bucket WHERE level = 1 ORDER BY slot LIMIT max(1, (SELECT count(*) / 4 FROM bucket WHERE level = 1))", lambda b: self.coarser(b, 1), "hours merged"),
                 ("SELECT id FROM bucket WHERE level = 2 AND folded = 0 ORDER BY slot LIMIT max(1, (SELECT count(*) / 4 FROM bucket WHERE level = 2 AND folded = 0))", self.fold, "days made coarser"),
                 ("SELECT id FROM bucket ORDER BY slot LIMIT (SELECT count(*) / 10 FROM bucket)", self.drop, "days of call paths dropped"))
        for sql, act, name in steps:
            rows = self.db.execute(sql).fetchall()
            for (b,) in rows:
                act(b)
                gone[name] += 1
            if rows:
                return True
        old = self.db.execute("SELECT owner, run, slot FROM piece p WHERE EXISTS (SELECT 1 FROM spot s WHERE s.owner = p.owner AND s.run = p.run AND s.slot = p.slot) ORDER BY start LIMIT "
                              "max(1, (SELECT count(*) / 10 FROM piece))").fetchall()
        if old:
            self.db.executemany("DELETE FROM spot WHERE owner = ? AND run = ? AND slot = ?", old)
            gone["runs without their lines"] += len(old)
            return True
        old = self.db.execute("SELECT owner, run, slot FROM piece ORDER BY start LIMIT (SELECT count(*) / 10 FROM piece)").fetchall()
        self.db.executemany("DELETE FROM piece WHERE owner = ? AND run = ? AND slot = ?", old)
        gone["runs dropped"] += len(old)
        return bool(old)

    def sweep(self):
        """Paths, frames and series that nothing names any more."""
        while self.db.execute("DELETE FROM node WHERE id NOT IN (SELECT node FROM weight) AND id NOT IN (SELECT parent FROM node)").rowcount:
            pass
        self.db.execute("DELETE FROM frame WHERE id NOT IN (SELECT frame FROM node) AND id NOT IN (SELECT frame FROM spot)")
        self.db.execute("DELETE FROM series WHERE id NOT IN (SELECT series FROM bucket) AND id NOT IN (SELECT series FROM piece)")
        self.forget()

    # --- looking ---

    @staticmethod
    def which(program=None, version=None, labels=None, since=None, until=None, run=None, exact=False) -> tuple:
        """The WHERE of a search, over series s and a time t. A program matches by any part of its name, a version by its beginning; with exact, both only as they are."""
        out, args = ["1"], []
        if exact:
            for sql, v in (("s.program = ?", program), ("s.version = ?", version)):
                if v is not None:
                    out.append(sql)
                    args.append(v)
            program = version = None
        for sql, v in (("instr(lower(s.program), lower(?))", program), ("substr(s.version, 1, length(?1)) = ?1".replace("?1", "?"), version)):
            if v:
                out.append(sql)
                args += [v] * sql.count("?")
        for k, v in (labels or {}).items():
            out.append("instr(s.labels, ?)")
            args.append(label_text({k: v})[1:-1])
        if since is not None:
            out.append("t.end > ?")
            args.append(since)
        if until is not None:
            out.append("t.start < ?")
            args.append(until)
        if run is not None:
            out.append("t.run = ?")
            args.append(run)
        return " AND ".join(out), args

    def pieces(self, function=None, limit=None, **how) -> list:
        """Runs, or hours of long runs, the oldest first: {run, slot, start, program, version, labels, amounts, facts, owner}."""
        where, args = self.which(**how)
        more = ""
        if function:
            self.on_the_way(function)
            more = (" AND (EXISTS (SELECT 1 FROM spot x JOIN frame f ON f.id = x.frame WHERE x.owner = t.owner AND x.run = t.run AND x.slot = t.slot AND f.name = ?) "
                    "OR EXISTS (SELECT 1 FROM temp.near n WHERE n.owner = t.owner AND n.series = t.series AND t.start >= n.start AND t.start < n.stop))")
            args = [*args, function]
        sql = (f"SELECT * FROM (SELECT t.owner, t.run, t.slot, t.start, s.program, s.version, s.labels, t.amounts, t.facts FROM (SELECT *, start + 1 AS end FROM piece) t JOIN series s ON s.id = t.series "
               f"WHERE {where}{more} ORDER BY t.start DESC, t.run DESC, t.slot DESC{' LIMIT ' + str(int(limit)) if limit else ''}) ORDER BY start, run, slot")
        return [{"owner": o, "run": r, "slot": i, "start": t, "program": p, "version": v, "labels": json.loads(x), "amounts": json.loads(a), "facts": json.loads(f)}
                for o, r, i, t, p, v, x, a, f in self.db.execute(sql, args)]

    def on_the_way(self, function):
        """temp.near: when each series had this function anywhere in its paths, also as a caller. Paths are kept by the minute, hour or day and not by run, so a run beside one that used it is found too."""
        self.db.execute("CREATE TEMP TABLE IF NOT EXISTS near(owner, series, start, stop)")
        self.db.execute("DELETE FROM temp.near")
        wide = f"(CASE b.level WHEN 0 THEN {LEVELS[0]} WHEN 1 THEN {LEVELS[1]} ELSE {LEVELS[2]} END)"
        self.db.execute(f"WITH RECURSIVE below(id) AS (SELECT id FROM node WHERE frame IN (SELECT id FROM frame WHERE name = ?) UNION SELECT node.id FROM node JOIN below ON node.parent = below.id) "
                        f"INSERT INTO temp.near SELECT DISTINCT b.owner, b.series, b.slot * {wide}, (b.slot + 1) * {wide} FROM weight w JOIN below ON below.id = w.node JOIN bucket b ON b.id = w.bucket", (function,))

    def lines(self, pieces) -> list:
        """For each piece {(name, file, line, kind): ns}; None where the lines were given up to save room."""
        frames, out = {}, []
        for p in pieces:
            rows = self.db.execute("SELECT frame, ns FROM spot WHERE owner = ? AND run = ? AND slot = ?", (p["owner"], p["run"], p["slot"])).fetchall()
            for f, _ in rows:
                if f not in frames:
                    frames[f] = self.db.execute("SELECT name, file, line, kind FROM frame WHERE id = ?", (f,)).fetchone()
            out.append({frames[f]: v for f, v in rows} if rows else None)
        return out

    def tree(self, **how) -> dict:
        """{path as a tuple of frames: [user, system, samples]} over all buckets that touch the time asked for."""
        ids = [b for b, in self.buckets(**how)]
        total, frames, nodes = defaultdict(lambda: [0, 0, 0]), {}, {}
        for i in range(0, len(ids), 500):
            some = ids[i:i + 500]
            for n, u, s, k in self.db.execute(f"SELECT node, sum(user), sum(system), sum(samples) FROM weight WHERE bucket IN ({','.join('?' * len(some))}) GROUP BY node", some):
                r = total[n]
                r[0] += u
                r[1] += s
                r[2] += k

        def path(n):
            if n not in nodes:
                up, f = self.db.execute("SELECT parent, frame FROM node WHERE id = ?", (n,)).fetchone()
                if f not in frames:
                    frames[f] = self.db.execute("SELECT name, file, line, kind FROM frame WHERE id = ?", (f,)).fetchone()
                nodes[n] = (*(path(up) if up else ()), frames[f])
            return nodes[n]
        return {path(n): v for n, v in total.items()}

    def buckets(self, columns="t.id", **how) -> list:
        where, args = self.which(**how)
        wide = f"(CASE t0.level WHEN 0 THEN {LEVELS[0]} WHEN 1 THEN {LEVELS[1]} ELSE {LEVELS[2]} END)"
        return self.db.execute(f"SELECT {columns} FROM (SELECT t0.*, t0.slot * {wide} AS start, (t0.slot + 1) * {wide} AS end FROM bucket t0) t JOIN series s ON s.id = t.series WHERE {where}", args).fetchall()

    def functions(self, function=None, **how) -> list:
        """[{name, file, own ns, all ns, samples}], the most first. `all` is with what it called, a function that calls itself counted once."""
        own, every, seen = defaultdict(int), defaultdict(int), defaultdict(int)
        for path, (u, s, k) in self.tree(**how).items():
            keys = [(f[0], f[1]) for f in path]
            own[keys[-1]] += u + s
            for x in set(keys):
                every[x] += u + s
                seen[x] += k
        rows = [{"name": n, "file": f, "own": own.get((n, f), 0), "all": v, "samples": seen[n, f]} for (n, f), v in every.items() if not function or n == function or function.lower() in n.lower()]
        return sorted(rows, key=lambda r: (-r["own"], -r["all"], r["name"]))

    def series_list(self, **how) -> list:
        """What is in here: each program and version, with how many runs and from when to when."""
        where, args = self.which(**how)
        rows = self.db.execute(f"SELECT s.program, s.version, s.labels, count(DISTINCT t.owner || t.run), min(t.start), max(t.start) FROM (SELECT *, start + 1 AS end FROM piece) t JOIN series s ON s.id = t.series "
                               f"WHERE {where} GROUP BY s.id ORDER BY max(t.start) DESC", args)
        return [{"program": p, "version": v, "labels": json.loads(x), "runs": n, "first": a, "last": b} for p, v, x, n, a, b in rows]

    # --- other computers ---

    def give(self, path):
        """Everything in here, for another store's `take`."""
        with contextlib.ExitStack() as done:
            self.db.execute("BEGIN")                        # one moment, however long the writing takes
            done.callback(lambda: self.db.execute("COMMIT"))
            tmp = Path(f"{path}.{os.getpid()}.new")
            with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as f:
                def out(kind, sql, *args):
                    for r in self.db.execute(sql, args):
                        f.write(json.dumps([kind, *r], separators=(",", ":")) + "\n")
                f.write(json.dumps({"perf history": FORMAT}) + "\n")
                out("f", "SELECT id, name, file, line, kind FROM frame")
                out("n", "SELECT id, parent, frame FROM node ORDER BY id")
                out("s", "SELECT id, program, version, labels FROM series")
                for i, name, rev in self.db.execute("SELECT id, name, rev FROM owner ORDER BY name").fetchall():
                    f.write(json.dumps(["o", name, rev]) + "\n")
                    out("b", "SELECT id, series, level, slot, looks, folded FROM bucket WHERE owner = ?", i)
                    out("w", "SELECT w.* FROM weight w JOIN bucket b ON b.id = w.bucket WHERE b.owner = ?", i)
                    out("p", "SELECT run, slot, series, start, amounts, facts FROM piece WHERE owner = ?", i)
                    out("t", "SELECT run, slot, frame, ns FROM spot WHERE owner = ?", i)
                f.write('["end"]\n')
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)

    def take(self, path) -> dict:
        """Merge what another store gave. The order of files doesn't matter, nor does taking one twice."""
        news = {"new": 0, "newer": 0, "known": 0}
        try:
            with gzip.open(path, "rt", encoding="utf-8") as f, self.writing():
                if json.loads(next(f, "null")) != {"perf history": FORMAT}:
                    raise Refused(f"{path} isn't a history this version can read.")
                raw, frames, nodes, series, buckets = {}, {}, {0: 0}, {}, {}
                owner, whole = None, False
                for line in f:
                    kind, *r = json.loads(line)
                    if kind == "f":
                        raw[r[0]] = tuple(r[1:])
                    elif kind == "n":
                        frames[r[2]] = frames.get(r[2]) or self.frame(raw[r[2]])
                        nodes[r[0]] = self.branch(nodes[r[1]], frames[r[2]])
                    elif kind == "s":
                        series[r[0]] = self.series(*r[1:])
                    elif kind == "o":
                        owner = self.replace(*r, news)
                    elif kind == "end":
                        whole = True
                    elif owner is None:
                        continue
                    elif kind == "b":
                        buckets[r[0]] = self.bucket(owner, series[r[1]], *r[2:5])
                        self.db.execute("UPDATE bucket SET folded = ? WHERE id = ?", (r[5], buckets[r[0]]))
                    elif kind == "w":
                        self.db.execute("INSERT INTO weight VALUES (?, ?, ?, ?, ?)", (buckets[r[0]], nodes[r[1]], *r[2:]))
                    elif kind == "p":
                        self.db.execute("INSERT INTO piece VALUES (?, ?, ?, ?, ?, ?, ?)", (owner, r[0], r[1], series[r[2]], *r[3:]))
                    elif kind == "t":
                        frames[r[2]] = frames.get(r[2]) or self.frame(raw[r[2]])
                        self.db.execute("INSERT INTO spot VALUES (?, ?, ?, ?, ?)", (owner, r[0], r[1], frames[r[2]], r[3]))
                if not whole:
                    raise Refused(f"{path} ends in the middle. Nothing was taken from it.")
        except (OSError, EOFError, ValueError, KeyError, IndexError, TypeError) as err:
            raise Refused(f"{path} can't be read: {err}. Nothing was taken from it.") from err
        self.thin()
        return news

    def replace(self, name, rev, news):
        """The owner's number here, emptied for the newer copy that follows; None when what is here is as new."""
        had = self.db.execute("SELECT id, rev FROM owner WHERE name = ?", (name,)).fetchone()
        if had and (had[0] == self.me or had[1] >= rev):
            news["known"] += 1
            return None
        news["newer" if had else "new"] += 1
        if not had:
            return self.db.execute("INSERT INTO owner(name, rev) VALUES (?, ?)", (name, rev)).lastrowid
        i = had[0]
        self.db.execute("DELETE FROM weight WHERE bucket IN (SELECT id FROM bucket WHERE owner = ?)", (i,))
        for t in ("bucket", "piece", "spot"):
            self.db.execute(f"DELETE FROM {t} WHERE owner = ?", (i,))
        self.db.execute("UPDATE owner SET rev = ? WHERE id = ?", (rev, i))
        return i

    # --- the saved answers of `why` ---

    def answers(self, load, folder, **how) -> list:
        """The ids of saved answers that fit, the newest first. `load(path)` reads one; each is read once, then found here."""
        have = {i for i, in self.db.execute("SELECT id FROM answer")}
        files = {f.stem: f for f in Path(folder).glob("*.json")}
        new, gone = files.keys() - have, have - files.keys()
        if new or gone:
            with self.writing():
                self.db.executemany("DELETE FROM answer WHERE id = ?", ((i,) for i in gone))
                for i in new:
                    k = load(files[i])
                    if k:
                        self.db.execute("INSERT OR REPLACE INTO answer VALUES (?, ?, ?, ?, ?, ?)", (i, *facts_of(k)))
        sql, args = "SELECT id FROM answer WHERE 1", []
        for test, v in (("instr(lower(program), lower(?))", how.get("program")), ("file = ?", how.get("file")), ("substr(version, 1, length(?)) = ?", how.get("version")),
                        ("instr(functions, ?)", f"\n{how['function']}\n" if how.get("function") else None), ("at >= ?", how.get("since")), ("at < ?", how.get("until"))):
            if v is not None and v != "":
                sql += f" AND {test}"
                args += [v] * test.count("?")
        return [i for i, in self.db.execute(sql + " ORDER BY at DESC, id DESC", args)]


def facts_of(k) -> tuple:
    """(when, program, file, version, functions) of a saved answer."""
    q, r = k["request"], k["record"]
    names = {r["subject"]["function"], *(x.get("function") for x in r["lines"])} - {None, ""}
    return int(k["when"]), program_of(q["command"]) if q.get("command") else Path(str(q.get("file") or r["subject"]["file"])).name, q.get("file") or r["subject"]["file"], q.get("version") or "", "\n" + "\n".join(sorted(names)) + "\n"


RUNNERS = re.compile(r"^(python[\d.]*t?|node|ruby|perl|php|bash|zsh|sh|deno|bun|Rscript|lua|julia|java|uv|env)$")


def program_of(command) -> str:
    """What a person calls the program: the script, when something runs one."""
    name = os.path.basename(command[0])
    if RUNNERS.match(name):
        if "-m" in command[1:-1]:
            return command[command.index("-m") + 1]
        return next((os.path.basename(x) for x in command[1:] if not x.startswith("-") and re.search(r"\.\w+$", x)), name)
    return name
