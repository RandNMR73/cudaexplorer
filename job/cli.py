"""`explorer.py job`: one job on many devices, from a folder with a recording of each process or device (docs/PERF_JOB.md).

    python3 explorer.py job FOLDER                 join the recordings, save the answer, and open the page
    python3 explorer.py job FOLDER --text | --json the answer here, short
    python3 explorer.py job part FILE... --out DIR summarise recordings where they are, on every machine by itself; then join the small files
    python3 explorer.py job scale A.job B.job ...  the same job at several sizes: speedup, efficiency, and what limits it
    python3 explorer.py job file.job --ranks 0,7 --step 12    what those ranks did in one step
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import urllib.parse
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import job_file  # noqa: E402
import job_links  # noqa: E402
import job_merge as merge  # noqa: E402
import job_part  # noqa: E402
import job_view as view  # noqa: E402
from job_file import Job, Refused  # noqa: E402

SKIP = {".job", ".new", ".md", ".sh", ".py", ".log", ".err", ".out", ".csv"}


def recordings(folder) -> list:
    """What could be a recording: every file but notes, scripts and our own output. A file that isn't one is said in the answer."""
    return [p for p in sorted(folder.rglob("*")) if p.is_file() and not p.name.startswith(".") and p.suffix not in SKIP and p.name != "job.json" and not p.is_symlink()
            and "topology" not in p.relative_to(folder).parts and (p.suffix == ".jobpart" or "parts" not in p.relative_to(folder).parts[:-1])]


def join(what, jobs, say) -> Path:
    """FOLDER -> FOLDER/parts/NAME.job, with the part summaries beside it."""
    files = recordings(what)
    out = what / "parts"
    raw = [f for f in files if f.suffix != ".jobpart"]
    made_from = {f.name for f in raw}
    files = raw + [f for f in files if f.suffix == ".jobpart" and not any(f.name.startswith(n + ".") for n in made_from)]        # a summary of a recording that is here is found again by gather
    if not files:
        raise Refused(f"There is no recording in {what}.")
    extra = {}
    if (what / "job.json").is_file():
        try:
            extra = json.loads((what / "job.json").read_text(encoding="utf-8"))
            if not isinstance(extra, dict):
                raise ValueError("it must be an object")
        except ValueError as err:
            raise Refused(f"job.json can't be read: {err}") from None
    if "links" not in extra:                    # what capture.sh kept of the machine, in this folder or the one above
        extra["links"] = next((got for f in (what / "topology", what.resolve().parent / "topology") if f.is_dir() and (got := job_links.limits(f))), {})
    parts, bad = merge.gather(files, out, jobs, say)
    if not parts:
        raise Refused("None of these files is a recording of a part of a job. " + " ".join(bad[:4]))
    say(f"Joining {len(parts):,} parts")
    job = merge.merge(parts, extra, jobs)
    job["problems"] += bad[:20] + ([f"{len(bad) - 20:,} more files couldn't be read."] if len(bad) > 20 else [])
    out.mkdir(exist_ok=True)
    home = {Path(p).parent for p in parts}
    where = out if home == {out} or len(home) > 1 else home.pop()           # beside the summaries, so that a rank's timeline finds them
    return job_file.write(where / f"{what.resolve().name}.job", job)


def record(path) -> str | None:
    """Keep the answer in the history, like any other, so that `next` and the Profiler page have it."""
    spec = importlib.util.spec_from_file_location("job_history", ROOT / "perf/cli.py")
    sys.path.append(str(ROOT / "perf"))
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    try:
        return cli.explain(cli.choose(path, "job"), path)["id"]
    except cli.Refused as err:
        print(f"The answer wasn't saved in the history: {err}", file=sys.stderr)
        return None


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    argv = argv[1:] if argv[:1] == ["job"] else argv
    if argv[:1] == ["part"]:
        return job_part.main(argv[1:])
    ap = argparse.ArgumentParser(prog="explorer.py job", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", nargs="*", help="a folder of recordings, or a .job file made from one; nothing for the page's examples. After the word `scale`: two or more .job files")
    ap.add_argument("--text", action="store_true", help="print it instead of opening the page")
    ap.add_argument("--json", action="store_true", help="the same as data")
    ap.add_argument("--ranks", help="with --step: what these ranks did in it, such as 0,7")
    ap.add_argument("--step", type=int)
    ap.add_argument("--jobs", type=int, default=None, help="how many processes read at once (default: most of the cores)")
    ap.add_argument("--port", type=int, default=None)
    ap.add_argument("--no-browser", action="store_true", help="only print the page's address")
    a = ap.parse_args(argv)
    jobs = a.jobs or merge.cores()
    say = lambda s: print(s, file=sys.stderr, flush=True)           # noqa: E731
    try:
        if a.what[:1] == ["scale"]:
            c = view.curve([Job(f).doc for f in a.what[1:]])
            print(json.dumps(c) if a.json else view.show_curve(c))
            return 0
        if len(a.what) > 1:
            raise Refused("Give one folder, or one .job file.")
        path, kept = Path(a.what[0]) if a.what else None, None
        if path and path.is_dir():
            path = join(path, jobs, say)
            kept = record(path)
        elif path and not path.is_file():
            raise Refused(f"There is no {path}.")
        elif path and path.suffix != ".job":
            raise Refused(f"{path.name} is one recording. Give the folder that holds one for each process or device, or explain this one alone: python3 explorer.py why {path.name}")
        if a.ranks or a.step is not None:
            if not (path and a.ranks and a.step is not None):
                raise Refused("Give a job, --ranks and --step together.")
            job, step = Job(path), a.step
            loop = next((x for x, s in zip(job.doc["columns"]["loops"], job.doc["columns"]["steps"]) if s == step), None)
            print(json.dumps({"step": step, "ranks": [job.timeline(int(r), loop, step) for r in a.ranks.split(",")[:12]]}))
            return 0
        if a.text or a.json:
            if not path:
                raise Refused("Say which folder of recordings, or which .job file.")
            job = Job(path)
            print(json.dumps({**view.small(job.doc), "record": kept, "file": str(path.resolve())}) if a.json else view.show(job.doc, path.stem))
            return 0
    except (Refused, OSError, ValueError) as err:
        raise SystemExit(str(err)) from None
    sys.path.append(str(ROOT / "cpu"))
    import control
    port = control.ensure(a.port or control.PORT)["port"]
    url = f"http://127.0.0.1:{port}/job/" + (f"#path={urllib.parse.quote(str(path.resolve()))}" if path else "")
    print(url)
    if not a.no_browser:
        webbrowser.open(url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
