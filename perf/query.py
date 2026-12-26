"""One question in SQL about a saved answer or a timeline file. It only reads.

    python3 explorer.py query                                      the tables of the newest answer, with how many rows each has
    python3 explorer.py query 'SELECT name, sum(blocking) FROM operations GROUP BY name ORDER BY 2 DESC'
    python3 explorer.py query --id ID SQL                          another answer
    python3 explorer.py query --timeline FILE SQL                     a timeline another tool saved (docs/PERF_TRACE.md)

The rows are put in a database in memory that lasts for this one question. Its values are the record's own (perf/FORMAT.md): times are seconds from the start of the
run, shares are of the whole cost, and `source` says how a number is known. SQLite itself refuses anything but reading, so a question can't change the answer, open
another file or load code. It is stopped after SECONDS, and gives at most ROWS rows, each text cut to CELL characters.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import time
from pathlib import Path

import backends
import cli
from cli import Refused

SECONDS, ROWS, CELL, BIGGEST = 5.0, 200, 500, 400 << 20
LONGEST = 1_000_000                             # characters in any value that SQL makes
READING = (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, 33)         # 33: SQLITE_RECURSIVE, which sqlite3 gives no name

# table: (columns, what a row is). A column is taken from the item's field of that name.
LISTS = {
    "causes": ("id share source evidence detail", "a reason for the cost, with its share of the whole"),
    "units": ("id kind parent busy share source", "a part that ran in parallel, such as a thread or a core"),
    "moves": ("from to bytes busy limit source", "data moved between two units"),
    "spans": ("unit name start end cause source by with", "what a unit did when; cause is null while it worked"),
    "stages": ("name parent share bytes source", "a named part of the run"),
    "lines": ("file line function share source", "a line of source, all its causes together"),
    "advice": ("cause try why at_most", "something to try"),
    "operations": ("name unit with cause count failed blocking bytes file line source", "one kind of request, read, lock or the like, from one line; blocking is its share of the run"),
    "overheads": ("name seen count seconds blocking bytes file line source why", "something the system costs; never added to causes or operations"),
}
WHOLE = {"seconds": ("total", "median", "p99", "longest")}           # an operation's seconds hold four numbers


def quoted(name) -> str:
    return '"' + name.replace('"', '""') + '"'


def plain(v):
    return v if v is None or isinstance(v, (int, float, str)) else json.dumps(v)


class Tables:
    def __init__(self):
        if sys.version_info < (3, 11):
            raise Refused(f"query needs Python 3.11 or later, which can limit what a question uses. This is {sys.version.split()[0]}.")
        self.db, self.about = sqlite3.connect(":memory:", isolation_level=None), []

    def add(self, name, columns, rows, about):
        rows = [tuple(map(plain, r)) for r in rows]
        self.db.execute(f"CREATE TABLE {quoted(name)} ({', '.join(map(quoted, columns))})")
        self.db.executemany(f"INSERT INTO {quoted(name)} VALUES ({', '.join('?' * len(columns))})", rows)
        self.about.append({"table": name, "columns": list(columns), "rows": len(rows), "about": about})

    def ask(self, sql, most=ROWS, seconds=SECONDS) -> dict:
        """{columns, rows, more, cut}. Raises Refused in words for anything but one question that ends in time."""
        db, late = self.db, time.monotonic() + seconds
        db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, LONGEST)
        db.setlimit(sqlite3.SQLITE_LIMIT_SQL_LENGTH, 20_000)
        db.setlimit(sqlite3.SQLITE_LIMIT_LIKE_PATTERN_LENGTH, 200)
        db.execute("PRAGMA query_only = 1")
        refused = []

        def allow(action, a, b, *_):
            ok = action in READING and not (action == sqlite3.SQLITE_FUNCTION and str(b).lower() == "load_extension")
            if not ok:
                refused.append(1)
            return sqlite3.SQLITE_OK if ok else sqlite3.SQLITE_DENY
        db.set_authorizer(allow)
        db.set_progress_handler(lambda: time.monotonic() > late, 5000)
        cut = 0
        try:
            got = db.execute(sql)
            columns = [c[0] for c in got.description or ()]
            rows = got.fetchmany(most + 1)
        except (sqlite3.Error, sqlite3.Warning, ValueError, OverflowError) as err:
            if refused:
                raise Refused("A query only reads: one SELECT, or WITH ... SELECT, over the tables here.") from None
            if "interrupted" in str(err):
                raise Refused(f"The query was stopped after {seconds:g} seconds. Ask for less: a join without ON pairs every row with every other.") from None
            raise Refused(f"SQL: {err}. {self.names()}") from None
        finally:
            db.set_progress_handler(None, 0)
            db.set_authorizer(None)
        if not columns:
            raise Refused("There is no question in that. " + self.names())
        out = []
        for r in rows[:most]:
            r = [f"{len(v)} bytes" if isinstance(v, bytes) else v for v in r]
            cut += sum(isinstance(v, str) and len(v) > CELL for v in r)
            out.append([v[:CELL] + "…" if isinstance(v, str) and len(v) > CELL else v for v in r])
        return {"columns": columns, "rows": out, "more": len(rows) > most, "cut": cut}

    def names(self) -> str:
        return "The tables: " + "; ".join(f"{t['table']} ({', '.join(t['columns'])})" for t in self.about) + "."


def of_record(k) -> Tables:
    rec, t = k["record"], Tables()
    facts = {"id": k["id"], "when": k["when"], **{x: rec[x] for x in ("backend", "answer", "unexplained")}}
    for part in ("target", "subject", "workload", "metric", "limit", "energy", "failed"):
        facts.update({f"{part}.{n}": v for n, v in (rec.get(part) or {}).items()})
    t.add("facts", ("name", "value"), facts.items(), "single values: the cost (metric.value), its unit, the target, what is unexplained")
    t.add("caveats", ("text",), [(c,) for c in rec["caveats"]], "what to keep in mind about this answer")
    for name, (columns, about) in LISTS.items():
        columns, rows = columns.split(), rec.get(name) or []
        head = list(columns)
        if name == "operations":
            head += [f"seconds_{x}" for x in WHOLE["seconds"]]
            rows = [{**o, **{f"seconds_{x}": (o.get("seconds") or {}).get(x) for x in WHOLE["seconds"]}} for o in rows]
        t.add(name, head, [[r.get(c) for c in head] for r in rows], about)
    t.add("line_causes", ("file", "line", "cause", "share"), [(r["file"], r["line"], c["id"], c["share"]) for r in rec["lines"] for c in r["causes"]], "a line's share by cause")
    t.add("unit_causes", ("unit", "cause", "share"), [(u["id"], c["id"], c["share"]) for u in rec["units"] for c in u["causes"]], "a unit's time by cause")
    if k["id"] and cli.flame_file(k["id"]).is_file():
        f = cli.flame_of(k)
        t.add("frames", ("stack", "depth", "name", "file", "line", "kind"), [(s, d, *f["frames"][i]) for s, path in enumerate(f["stacks"]) for d, i in enumerate(path)],
              "the calls of each path, depth 0 the outermost; kind is own, library, system or part")
        t.add("amounts", ("stack", "width", "amount", "error", "unit", "source"), [(s, w["id"], v, e, w["unit"], w["source"]) for w in f["widths"] for s, v, e in w["values"]],
              "what each path took: width is peak, end, bytes, count, time or busy; the true amount is within error 19 times in 20")
    return t


def of_trace(path) -> tuple[Tables, list]:
    path = Path(path).resolve()
    if not path.is_file():
        raise Refused(f"There is no file {path}.")
    if path.stat().st_size > BIGGEST:
        raise Refused(f"{path.name} is over {BIGGEST >> 20} MB, too large for this.")
    backends.load("trace")
    import trace_read                             # beside backends/trace/backend.py, whose folder load() has put on the path
    try:
        x = trace_read.read(path)
    except trace_read.NotATrace as err:
        raise Refused(str(err)) from None
    t = Tables()
    t.add("facts", ("name", "value"), [("tool", x.tool), ("machine", x.machine), ("seconds", x.length), ("one clock", int(x.aligned)), ("complete", int(x.complete))], "single values; `one clock`: whether times on two units can be compared")
    t.add("caveats", ("text",), [(c,) for c in x.caveats], "what to keep in mind about this file")
    t.add("units", ("id", "kind", "place"), [(w, x.kind, p) for w, p in x.workers.items()], f"a {x.kind}, and the {x.place} it ran on")
    t.add("spans", ("unit", "name", "start", "end", "seconds", "state"), [(w, n, a, b, b - a, s) for w, n, a, b, s in x.spans], "what a unit did when, in seconds from the first event; state is work, wait or gap. Spans can lie inside others on the same unit, so their sum can be more than the run")
    return t, x.caveats


def answer(sql=None, ident="last", trace=None, most=ROWS) -> dict:
    if trace:
        t, caveats = of_trace(trace)
        of = {"trace": str(Path(trace).resolve())}
    else:
        k = cli.find(ident)
        t, caveats, of = of_record(k), k["record"]["caveats"], {"id": k["id"]}
    try:
        if not sql:
            return {**of, "tables": t.about, "ask": "Give sql: one SELECT over these tables."}
        got = t.ask(sql, most)
    finally:
        t.db.close()
    return {**of, **got, "note": " ".join(["Times are seconds and shares are of the whole cost."] + [f"Only the first {most} rows are here: add LIMIT, or add up in SQL."] * got["more"]
                                          + [f"{got['cut']} long texts were cut."] * bool(got["cut"])), "caveats": len(caveats)}


# --- the command ---

def add(sub):
    p = sub.add_parser("query", help="one question in SQL about a saved answer or a timeline file. Only reads")
    p.add_argument("sql", nargs="?", metavar="SQL", help="one SELECT. Without it: the tables")
    p.add_argument("--id", default="last", help="a saved answer; the newest when left out")
    p.add_argument("--timeline", metavar="FILE", help="a timeline another tool saved, instead of an answer")
    p.add_argument("--limit", type=int, default=ROWS, help=f"the most rows, up to 2000 ({ROWS})")
    p.add_argument("--json", action="store_true")


def main(args, bold) -> int:
    got = answer(args.sql, args.id, args.timeline, max(1, min(2000, args.limit)))
    if args.json:
        print(json.dumps(got))
    elif "tables" in got:
        for t in got["tables"]:
            print("\n".join([bold(f"{t['table']}: {t['rows']:,} rows"), *cli.wrap(f"{t['about']}.", "  "), *cli.wrap(", ".join(t["columns"]), "  ")]))
    else:
        def cell(v):
            return "-" if v is None else cli.text(f"{v:.6g}" if isinstance(v, float) else str(v))
        print("\n".join(cli.columns([list(map(cell, r)) for r in [got["columns"], *got["rows"]]]) + ["", *cli.wrap(got["note"])]))
    return 0
