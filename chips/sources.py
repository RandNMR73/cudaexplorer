#!/usr/bin/env python3
"""Looks for a chip file's numbers on the pages the file names as their sources.

    python3 chips/sources.py zen5                      the numbers that aren't on their page, and the pages that couldn't be read
    python3 chips/sources.py zen5 --show rob           also where each number whose place contains "rob" was found, to read it in its sentence
    python3 chips/sources.py --page URL WORD…          the page's own text around some words, for whoever fills in a file

It needs the network, so it isn't a test, and it keeps nothing: pages stay in memory until it ends. A number that is found may still be about something else,
because only its digits are looked for: read it with --show. One that isn't found may be written in another way, or decoded from what a chip answers: its note should say so."""
from __future__ import annotations

import argparse
import concurrent.futures
import html
import json
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORDS = "zero one two three four five six seven eight nine ten eleven twelve".split()
MOST = 64 << 20                         # bytes of one page


def address(url):
    """Where the text itself is: a file on GitHub is shown inside a page that loads it later."""
    m = re.match(r"https://github\.com/([^/]+/[^/]+)/blob/(.+)", url)
    return f"https://raw.githubusercontent.com/{m[1]}/{m[2]}" if m else url


def text_of(url):
    """(text, None) or (None, why it couldn't be read)."""
    try:
        ask = urllib.request.Request(address(url), headers={"User-Agent": "chip-sources/1"})
        with urllib.request.urlopen(ask, timeout=40) as got:
            raw, kind = got.read(MOST), got.headers.get("Content-Type", "")
    except (OSError, ValueError) as err:
        return None, f"{type(err).__name__}: {err}"
    if raw[:5] == b"%PDF-":
        tool = shutil.which("pdftotext")
        if not tool:
            return None, "a PDF, and pdftotext isn't installed"
        done = subprocess.run([tool, "-layout", "-", "-"], input=raw, capture_output=True, timeout=120)
        return (tidy(done.stdout.decode("utf-8", "replace")), None) if done.returncode == 0 and done.stdout.strip() else (None, "a PDF without text in it")
    text = raw.decode("utf-8", "replace")
    if "html" in kind or re.match(r"\s*<(!doctype|html)", text, re.I):
        text = re.sub(r"(?s)<(script|style)\b.*?</\1\s*>", " ", text)
        text = html.unescape(re.sub(r"(?s)<!--.*?-->|<[^>]+>", " ", text))
    return tidy(text), None


def tidy(text):
    return re.sub(r"[ \t\u00a0\u2009\u202f]+", " ", text)


def forms(value):
    """The ways people write a number: 8192, 8,192, 8K; and 6 as a word."""
    out = {f"{value:g}" if isinstance(value, float) else str(value)}
    if float(value).is_integer():
        n = int(value)
        out |= {str(n), f"{n:,}"}
        for unit in (1024, 1000):
            if n >= 1000 and n % (unit // 4) == 0:
                out |= {f"{n / unit:g}{gap}{k}" for k in "Kk" for gap in ("", " ")}
        if 0 < n < len(WORDS):
            out.add(WORDS[n])
    return out


def found(value, text):
    """Where the number stands by itself: each place as its sentence, more or less."""
    look = r"(?<![\w.,])(?:" + "|".join(sorted(map(re.escape, forms(value)), key=len, reverse=True)) + r")(?!\d|[.,]\d)"
    return [around(text, m) for m in re.finditer(look, text, re.I)]


def around(text, m, before=90, after=110):
    return " ".join(text[max(0, m.start() - before):m.end() + after].split())


def numbers(thing, at=""):
    """Every value of a chip file that names a page: (place, value, unit, note, page)."""
    if isinstance(thing, dict):
        value, page = thing.get("value"), re.search(r"https?://\S+", str(thing.get("source", "")))
        if page and isinstance(value, (int, float)) and not isinstance(value, bool):
            yield at, value, thing.get("unit") or "", thing.get("note") or "", page[0]
        for k, v in thing.items():
            yield from numbers(v, f"{at}.{k}" if at else k)
    elif isinstance(thing, list):
        for i, v in enumerate(thing):
            name = v.get("id", i) if isinstance(v, dict) else i
            yield from numbers(v, f"{at}.{name}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("what", nargs="*", metavar="CHIP", help="a chip's id, or a file")
    p.add_argument("--show", action="append", default=[], metavar="PLACE", help="also where the numbers whose place contains this were found")
    p.add_argument("--page", metavar="URL", help="print this page's text around the words given instead of chips")
    args = p.parse_args()
    if args.page:
        text, why = text_of(args.page)
        if text is None:
            print(f"{args.page}: {why}", file=sys.stderr)
            return 1
        print(f"{len(text):,} characters")
        for word in args.what:
            for m in re.finditer(word, text, re.I):
                print(f"[{word}] {around(text, m, 160, 260)}")
        return 0
    if not args.what:
        p.error("name a chip")
    bad = 0
    for name in args.what:
        file = Path(name) if name.endswith(".json") else HERE / f"{name}.json"
        rows = list(numbers(json.loads(file.read_text())))
        pages = sorted({r[4] for r in rows})
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            read = dict(zip(pages, pool.map(text_of, pages)))
        missing = unread = 0
        for place, value, unit, note, page in rows:
            text, _ = read[page]
            if text is None:
                unread += 1
                continue
            hits = found(value, text)
            if not hits:
                missing += 1
                print(f"not found  {place} = {value} {unit}  {page}" + (f"\n           {note}" if note else ""))
            elif any(s in place for s in args.show):
                print(f"{place} = {value} {unit}  {page}")
                for h in hits[:4]:
                    print(f"    … {h} …")
        for page in pages:
            if read[page][1]:
                print(f"not read   {page}: {read[page][1]}")
        print(f"{file.stem}: {len(rows)} numbers with a page, {len(rows) - missing - unread} found there, {missing} not found, {unread} on pages that couldn't be read")
        bad += missing + unread
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
