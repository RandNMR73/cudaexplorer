"""Every form a program takes on its way to the hardware, as text.

    python3 explorer.py lower FILE                          the forms, by name
    python3 explorer.py lower FILE --list                   the forms and every pass, with its number
    python3 explorer.py lower FILE --form ID                one form
    python3 explorer.py lower FILE --form ID --pass N       the function as it stood after that pass (a number from --list, or a name)
    python3 explorer.py lower FILE --form ID --pass N --diff    what that pass changed; without --pass, what each pass changed
    python3 explorer.py lower FILE --json                   the whole document (lower/FORMAT.md)

--lines 1:200 prints a part. --target chooses the hardware; each kind of hardware may add options, shown by lower FILE --help.
"""
from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import providers  # noqa: E402
from providers import Refused  # noqa: E402

TEXT = "The text of this pass wasn't kept. The document's missing list says why."


def stood(doc, form, at) -> str:
    """The form as it was after its pass number `at`, counted from 0: what the last pass that changed something left."""
    steps = [s for s in doc["steps"] if s["form"] == form]
    for s in reversed(steps[:at + 1]):
        if s["changed"]:
            if s["after"] is None:
                raise Refused(TEXT)
            return s["after"]
    later = next((s for s in steps[at + 1:] if s["changed"]), None)
    if later is None:                           # no pass changed anything, so it is what it was
        return next(f["text"] for f in doc["forms"] if f["id"] == form)
    if later["before"] is None:
        raise Refused("This form wasn't made yet at that pass." if later["after"] is not None else TEXT)
    return later["before"]


def difference(step) -> str:
    if not step["changed"]:
        return f"{step['name']} changed nothing.\n"
    if step["after"] is None:
        raise Refused(TEXT)
    if step["before"] is None:
        return f"{step['name']} made this form, so there is nothing before it. Leave --diff out to read it.\n"
    lines = difflib.unified_diff(step["before"].splitlines(), step["after"].splitlines(), "before", "after: " + step["name"], lineterm="")
    return "\n".join(lines) + "\n"


def find_form(doc, want):
    ids = [f["id"] for f in doc["forms"]]
    if want not in ids:
        gone = next((m for m in doc["missing"] if want.lower() in m["title"].lower()), None)
        raise Refused(f"{gone['title']} can't be shown. {gone['why']} {gone['how']}".strip() if gone else f"There is no form {want}. There is {', '.join(ids)}.")
    return next(f for f in doc["forms"] if f["id"] == want)


def find_pass(steps, want, form) -> int:
    """A pass by its number in --list, counted from 1, or by name when one fits."""
    if not steps:
        raise Refused(f"No passes are known for {form}. See --list.")
    if want.isdigit():
        if not 1 <= int(want) <= len(steps):
            raise Refused(f"{form} has passes 1 to {len(steps)}. See --list.")
        return int(want) - 1
    fits = [i for i, s in enumerate(steps) if s["name"].lower() == want.lower()] or [i for i, s in enumerate(steps) if want.lower() in s["name"].lower()]
    changed = [i for i in fits if steps[i]["changed"]]
    if not fits:
        raise Refused(f"{form} has no pass called {want}. See --list.")
    if len(changed or fits) > 1:
        raise Refused(f"More than one pass fits {want}. Give its number: " + ", ".join(f"{i + 1} ({steps[i]['name']})" for i in (changed or fits)[:20]) + ".")
    return (changed or fits)[0]


def outline(doc, passes=True) -> dict:
    """The document without its text."""
    forms = []
    for f in doc["forms"]:
        steps = [s for s in doc["steps"] if s["form"] == f["id"]]
        row = {k: f[k] for k in ("id", "title", "kind", "from", "tool", "command", "origin", "note")} | {
            "lines": len(f["text"].splitlines()), "passes": len(steps), "changed": sum(s["changed"] for s in steps)}
        if passes:
            row["steps"] = [{"number": i, "name": s["name"], "changed": s["changed"]} for i, s in enumerate(steps, 1)]
        forms.append(row)
    return {"target": doc["target"], "subject": doc["subject"], "forms": forms, "missing": doc["missing"]}


def show_outline(doc, passes) -> str:
    got = outline(doc)
    wide = max(len(f["id"]) for f in got["forms"])
    out = [f"{got['subject']['file']} for {got['target']['name']}  ({got['target']['detail']})", ""]
    ours, theirs = [f for f in got["forms"] if f["origin"] != "published"], [f for f in got["forms"] if f["origin"] == "published"]
    for f in [*ours, None, *theirs] if theirs else ours:
        if f is None:
            out += ["", "The vendor's example, not your program:"]
            continue
        more = f", {f['changed']} of {f['passes']} passes changed it" if f["passes"] else ""
        out.append(f"  {f['id']:<{wide}}  {f['title']}: {f['lines']:,} lines, {f['origin']}{more}")
        if passes:
            out += [f"  {'':<{wide}}  {s['number']:>5}  {'changed' if s['changed'] else '      -'}  {s['name']}" for s in f["steps"]]
        if f["origin"] == "published":
            out.append(f"  {'':<{wide}}  {f['note']}")
    if got["missing"]:
        out += ["", "Can't be shown:"] + [f"  {m['title']}. {m['why']} Instead: {m['how']}" if m["how"] else f"  {m['title']}. {m['why']}" for m in got["missing"]]
    if not passes:
        out += ["", "Add --form ID to read one, --list for the passes, and --form ID --pass N for the form after a pass."]
    return "\n".join(out) + "\n"


def part(doc, form, want, diff) -> dict:
    """One form, the form after a pass, or what passes changed."""
    if form is None:                            # a pass by name alone: the one form that has it
        fits = [f["id"] for f in doc["forms"] if any((want or "").lower() in s["name"].lower() for s in doc["steps"] if s["form"] == f["id"])]
        if want is None or want.isdigit() or len(fits) != 1:
            raise Refused("Say which form with --form ID" + (f": {', '.join(fits)}." if want and not want.isdigit() and fits else ". See --list."))
        form = fits[0]
    f = find_form(doc, form)
    steps = [s for s in doc["steps"] if s["form"] == form]
    if want is None and not diff:
        return {"form": form, "pass": None, "origin": f["origin"], "text": f["text"]}
    if want is None:
        changed = [(i, s) for i, s in enumerate(steps, 1) if s["changed"] and s["before"] is not None]
        return {"form": form, "pass": None, "origin": f["origin"], "text": "\n".join(f"# {i}: {s['name']}\n{difference(s)}" for i, s in changed) or "No pass changed it.\n"}
    at = find_pass(steps, want, form)
    return {"form": form, "pass": {"number": at + 1, "name": steps[at]["name"], "changed": steps[at]["changed"]}, "origin": f["origin"],
            "text": difference(steps[at]) if diff else stood(doc, form, at)}


ALONE = ("--list", "--diff", "--json", "--help", "-h")      # the options that take no value


def tidy(argv):
    """The arguments with each value joined to its option, so that `--flags -O0` isn't read as two options; and the first file named."""
    out, first, i = [], None, 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            return out + argv[i:], first or next(iter(argv[i + 1:]), None)
        if a.startswith("--") and "=" not in a and a not in ALONE and i + 1 < len(argv):
            i += 1
            a += "=" + argv[i]
        elif i and not a.startswith("-"):       # the first word is `lower`
            first = first or a
        out.append(a)
        i += 1
    return out, first


def main(argv=None):
    argv, first = tidy(list(sys.argv[1:] if argv is None else argv))
    named = re.fullmatch(r"(.+?):{1,2}(\w+)", first or "")
    if named and not Path(first).exists() and Path(named[1]).is_file():         # FILE:FUNCTION
        argv[argv.index(first)], first = named[1], named[1]
        argv.append("--function=" + named[2])
    p = argparse.ArgumentParser(prog="python3 explorer.py lower", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False)
    p.add_argument("verb", choices=["lower"], help=argparse.SUPPRESS)
    p.add_argument("file", help="the source file")
    p.add_argument("--on", help="the kind of hardware, when more than one takes the file")
    p.add_argument("--target", help="what to build for")
    p.add_argument("--list", action="store_true", help="name every form and pass")
    p.add_argument("--form", metavar="ID", help="print this form")
    p.add_argument("--pass", dest="step", metavar="N", help="as it stood after this pass: a number from --list, or a name")
    p.add_argument("--diff", action="store_true", help="what the pass changed, instead of the whole function")
    p.add_argument("--lines", metavar="A:B", help="only these lines of what is printed")
    p.add_argument("--json", action="store_true", help="the document, or the part asked for, as JSON")
    try:
        options = {}
        if first:                               # the options of whoever takes the file
            on = next((a[5:] for a in argv if a.startswith("--on=")), None)
            mod = providers.load(providers.choose(first, on))
            options = mod.OPTIONS
            for k, about in options.items():
                p.add_argument("--" + k, dest="option_" + k, metavar=k.upper(), help=about)
            p.epilog = f"Targets for this file: {', '.join(mod.targets(Path(first).suffix.lower()))}"
        args = p.parse_args(argv)
        doc = providers.lower(args.file, args.on, args.target, {k: v for k in options if (v := getattr(args, "option_" + k)) is not None})
        if args.form or args.step or args.diff:
            got = part(doc, args.form, args.step, args.diff)
        elif args.list or not args.json:
            got = outline(doc) | {"text": show_outline(doc, args.list)}
        else:
            got = doc
        if args.lines:
            a, _, b = args.lines.partition(":")
            if "text" not in got or not (a or "1").isdigit() or not (b or "1").isdigit():
                raise Refused("--lines takes two numbers, such as 1:200, and goes with --form or --list.")
            lines = got["text"].splitlines()
            got["total_lines"], got["text"] = len(lines), "\n".join(lines[max(int(a or 1), 1) - 1:int(b) if b else None]) + "\n"
        if args.json:
            if "text" in got and "subject" in got and "steps" not in got:
                got.pop("text")                 # the outline says it in fields
            print(json.dumps(got, ensure_ascii=False))
        else:
            sys.stdout.write(got["text"])
            sys.stdout.flush()
    except Refused as err:
        raise SystemExit(str(err)) from err
    except BrokenPipeError:                     # `| head` has read enough
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
