"""The page's view of the forms (lower/web), in a real browser, with a made-up chip: python3 -m unittest lower/tests/test_page.py

One source becomes four programs that run side by side, each with a hundred passes, beside a form that can't be shown and an example a
vendor published. Nothing in it is a CPU, so nothing in the view may depend on one. Needs Chrome or a relative, with a profile of its own.

    python3 lower/tests/test_page.py FOLDER     writes the page there to look at
"""
import http.server
import json
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lower"))
import lowering  # noqa: E402

BROWSER = next((p for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
                            shutil.which("google-chrome") or "", shutil.which("chromium") or "") if p and Path(p).exists()), None)
CORES = ("Reader", "Unpack", "Math", "Pack")


def toy():
    """A document the size of a real one for a chip with several cores: about half a megabyte."""
    how = {"tool": "loomc 1", "command": "loomc weave.loom", "origin": "emitted", "note": ""}
    source = "".join(f"thread {i}\n" for i in range(1, 41))
    forms = [{"id": "src", "title": "Loom source", "kind": "source", "language": "loom", "from": None, "text": source, **how}]
    steps, links = [], []
    for c, core in enumerate(CORES):
        text = [f"  %{i} = {core.lower()}.op {i % 7}, %{max(i - 1, 0)}" for i in range(80)]
        for n in range(100):
            before = "\n".join(text) + "\n"
            if n % 6 == c:                      # 17 or 16 of them each, about 65 in all
                text[n % 80] += f" !{n}"
                text.insert(n % 60, f"  %x{n} = {core.lower()}.new {n}")
                del text[(n * 7) % 80]
                steps.append({"form": f"ir{c}", "name": f"weave-{n}", "changed": True, "before": before, "after": "\n".join(text) + "\n", "seconds": 0.001 * n})
            else:
                steps.append({"form": f"ir{c}", "name": f"weave-{n}", "changed": False, "before": None, "after": None, "seconds": None})
        final = "\n".join(text) + "\n"
        words = "".join(f"{i:04x}: {i * 7919:08x}\n" for i in range(3000 if c else 160))
        forms += [{"id": f"ir{c}", "title": f"{core} WeftIR", "kind": "ir", "language": "weft", "from": "src", "text": final, **how},
                  {"id": f"hex{c}", "title": f"{core} microcode", "kind": "microcode", "language": "hex", "from": f"ir{c}", "text": words, **how, "origin": "decoded"}]
        links += [{"from": "src", "to": f"ir{c}", "origin": "emitted", "pairs": [[[i, i], [2 * i - 1, 2 * i]] for i in range(1, 41)]},
                  {"from": f"ir{c}", "to": f"hex{c}", "origin": "matched", "pairs": [[[i, i], [2 * i - 1, 2 * i]] for i in range(1, 81)]}]
    note = {**how, "origin": "published", "command": "", "note": "loom-docs, examples/plain.mlir at 4f1c2aa"}
    forms += [{"id": "ex", "title": "Example graph", "kind": "graph", "language": "mlir", "from": None, "text": "graph {\n}\n", **note},
              {"id": "ex2", "title": "Example tiles", "kind": "ir", "language": "mlir", "from": "ex", "text": "tiles <b>{</b>\n}\n", **note}]
    return {"format": 1, "target": {"name": "Loom L1", "detail": "four cores"}, "subject": {"file": "weave.loom", "function": "weave", "digest": "0"},
            "forms": forms, "steps": steps, "links": links, "missing": [{"title": "Shuttle signals", "why": "The maker doesn't publish them.", "how": "Ask the maker."},
                                                                      {"title": "Loom tokens", "why": "The maker's compiler keeps them.", "how": "", "after": forms[0]["id"]}]}


CHECKS = r"""
const $$ = (q) => [...document.querySelectorAll(q)], $1 = (q) => document.querySelector(q), text = (q) => $1(q)?.textContent ?? null, out = {};
const tick = () => new Promise((r) => setTimeout(r, 30));
const key = (el, k) => { el.dispatchEvent(new KeyboardEvent("keydown", { key: k, bubbles: true, cancelable: true })); return tick(); };
const form = (id) => $1(`[data-form="${id}"]`);
const beside = (id) => { const s = $1(".lw-beside select"); s.value = id; s.dispatchEvent(new Event("change")); return tick(); };
const shown = () => $$(".lw-lines .l").length;
const place = () => new URLSearchParams(last);
let last = "", saved = [], copied = "";
const go = async () => {
  KX.store.set("lower.Loom L1", null); KX.store.set("lower.only", true);
  Object.defineProperty(navigator, "clipboard", { value: { writeText: async (t) => { copied = t; } } });
  URL.createObjectURL = (b) => { saved.push(b); return "blob:x"; }; HTMLAnchorElement.prototype.click = function () { saved.push(this.download); };
  const view = KXLower.mount($1("#host"), { onPlace: (p) => { last = KXLower.query(p); } });
  let t = performance.now(); view.show(DOC, null); out.first_ms = performance.now() - t; await tick();
  out.titles = $$(".lw-item.form b").map((x) => x.textContent); out.off = $$(".lw-item.off").map((x) => x.textContent); out.groups = $$(".lw-part").map((x) => x.textContent);
  out.indent = ["src", "ir0", "hex0", "ir3", "ex"].map((f) => form(f).style.getPropertyValue("--d"));
  out.start = last; out.one_pane = $$(".pane").length; out.wide = $1(".pane").clientWidth / $1(".lw-right").clientWidth;
  form("hex2").click(); await tick(); out.alone = [last, text(".pane h3"), $$(".pane").length, shown()];
  const box = $1(".lw-lines"); box.focus(); await key(box, "End"); out.end = $$(".lw-lines .l").at(-1).textContent; out.few = shown();
  form("missing-1").click(); await tick(); out.missing = [last, text(".pane")];
  form("ex2").click(); await tick(); out.example = [text(".pane .lw-theirs"), text(".pane .strip"), text(".lw-lines .l span:last-child")];
  form("ir2").click(); await tick(); out.passes = $$(".lw-item.pass").length;
  $1(".lw-only input").click(); await tick(); out.all_passes = $$(".lw-item.pass").length;
  $1('[data-pass="1"]').click(); await tick(); out.still = text(".pane .empty"); $1(".lw-only input").click(); await tick();
  form("ir2").click(); await tick(); form("ir2").focus(); await key(document.activeElement, "ArrowDown"); out.step1 = [last, document.activeElement.dataset.pass]; await key(document.activeElement, "ArrowDown"); out.step2 = last;
  out.diff = [$$(".l.add").length, $$(".l.del").length, text(".pane .strip")];
  await key(document.activeElement, "ArrowRight"); await key(document.activeElement, "ArrowRight"); out.step3 = last; await key(document.activeElement, "ArrowLeft"); out.step4 = last;
  $$(".lw-seg button")[1].click(); await tick(); out.whole = [last, $$(".l.add").length]; $$(".head .btn").find((b) => b.textContent === "Copy").click(); await tick(); out.copied = copied === DOC.steps.filter((s) => s.form === "ir2")[8].after;
  $$(".head .btn").find((b) => b.textContent === "Save").click(); await tick(); out.saved = [await saved[0].text() === copied, saved[1]];
  form("src").click(); await tick(); await beside("hex1"); out.both = [last, $$(".pane").length];
  const src = $$(".lw-lines")[0]; src.focus(); await key(src, "Home"); await key(src, "ArrowDown"); await key(src, "ArrowDown");
  out.lit = $$(".pane:nth-child(2) .hit").map((x) => +x.querySelector(".g").textContent); out.said = text(".lw-said"); out.said_origin = $1(".lw-said .origin")?.className;
  await beside("ex"); const s2 = $$(".lw-lines")[0]; s2.focus(); await key(s2, "Home"); out.unlinked = text(".lw-said"); out.closed = $$(".lw-beside option:disabled").map((x) => x.textContent); out.optgroup = $1(".lw-beside optgroup").label;
  t = performance.now(); let n = 0; form("ir3").click(); $1(".lw-item.pass").click(); while (!$$(".lw-step button")[1].disabled) { $$(".lw-step button")[1].click(); n++; } out.each_ms = (performance.now() - t) / n; out.stepped = n;
  const names = view.commands().map((c) => c[0]); out.commands = names.slice(0, 13); view.commands().find((c) => c[0] === "Show Math WeftIR")[1](); await tick(); out.commanded = last;
  view.show(DOC, null); await tick(); out.remembered = last; view.show(DOC, KXLower.place(new URLSearchParams("form=ir1&pass=2&view=text&beside=src"))); await tick(); out.linked = last;
  const other = structuredClone(DOC); other.steps.splice(other.steps.findIndex((s) => s.form === "ir1"), 1); view.show(DOC, { form: "ir1", pass: 8 }); view.show(other, null); await tick(); out.renumbered = last;
  view.show(DOC, { form: "gone", pass: 4 }); await tick(); out.unknown = [last, text(".lw-said")];
  view.fail("line 3: error"); out.failed = text(".lw-panes"); out.no_commands = view.commands().length;
  const words = (s) => s.split("").join("\n") + "\n", D = KXLower.difference; let rnd = 7; const pick = (k) => (rnd = (rnd * 16807) % 2147483647) % k; out.diffs = true;
  for (let i = 0; i < 400; i++) {
    const a = Array.from({ length: pick(30) }, () => "abc"[pick(3)]), b = Array.from({ length: pick(30) }, () => "abc"[pick(3)]), d = D(a.join("\n"), b.join("\n"));
    const A = d.all.filter((o) => o[0] !== "add").map((o) => o[1]), B = d.all.filter((o) => o[0] !== "del").map((o) => o[2]);
    if (A.some((x, j) => x !== j) || B.some((x, j) => x !== j) || A.length !== d.a.length || B.length !== d.b.length || d.all.some((o) => o[0] === "same" && d.a[o[1]] !== d.b[o[2]])) out.diffs = [a, b];
  }
  out.short = [D(words("abcabba"), words("cbabac")).added, D(words("abcabba"), words("cbabac")).removed];
};
const put = (o) => fetch("/result", { method: "POST", body: JSON.stringify(o) });
go().then(() => put(out), (e) => put({ ...out, broke: e.stack }));
"""


def page(folder, checks=True):
    """The view on a page of its own, with the toy document. Returns the page."""
    folder = Path(folder)
    for f in ("cpu/web/shell.js", "cpu/web/shell.css", "lower/web/lower.js", "lower/web/lower.css", "studio/kernelscope/webui/studio_tokens.css"):
        shutil.copy(ROOT / f, folder)
    (folder / "doc.js").write_text("const DOC = " + json.dumps(toy()) + ";")
    (folder / "go.js").write_text(CHECKS if checks else "KXLower.mount(document.querySelector('#host'), { onPlace: (p) => history.replaceState(null, '', '#' + KXLower.query(p)) })"
                                                        ".show(DOC, KXLower.place(new URLSearchParams(location.hash.slice(1))));")
    (folder / "index.html").write_text("""<!DOCTYPE html><html lang="en" data-theme="dark"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="studio_tokens.css"><link rel="stylesheet" href="shell.css"><link rel="stylesheet" href="lower.css"><title>Toy</title>
<body><header class="top"><h1>Toy</h1></header><main id="host"></main><script src="shell.js"></script><script src="lower.js"></script><script src="doc.js"></script><script src="go.js"></script></body></html>""")
    return folder / "index.html"


def visit(folder) -> dict:
    """Open the page in a browser of its own and wait for what it reports."""
    said = queue.Queue()

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a):
            super().__init__(*a, directory=folder)

        def do_POST(self):
            said.put(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(204)
            self.end_headers()

        def log_message(self, *_):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    browser = subprocess.Popen([BROWSER, "--headless=new", f"--user-data-dir={folder}/profile", "--no-first-run", "--disable-extensions", "--window-size=1400,900",
                                f"http://127.0.0.1:{server.server_port}/"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    keeper = subprocess.Popen([str(ROOT / "isa/tests/keep.sh"), f"{folder}/profile"], stdin=subprocess.PIPE, start_new_session=True)      # ends the browser even when this test is killed
    try:
        return said.get(timeout=90)
    finally:
        keeper.stdin.close()
        browser.terminate()
        browser.wait(20)
        keeper.wait(20)
        server.shutdown()
        server.server_close()


@unittest.skipUnless(BROWSER, "needs Chrome or a relative")
class PageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.doc = toy()
        tmp = tempfile.mkdtemp()
        cls.addClassCleanup(shutil.rmtree, tmp, ignore_errors=True)
        page(tmp)
        cls.got = visit(tmp)

    def test_the_document_is_a_valid_one_of_real_size(self):
        self.assertEqual(lowering.problems(self.doc), [])
        self.assertGreater(len(json.dumps(self.doc)), 300_000)
        self.assertNotIn("broke", self.got, self.got.get("broke"))

    def test_the_picker_names_every_form(self):
        g = self.got
        own = [f["title"] for f in self.doc["forms"]]
        self.assertEqual(g["titles"], [own[0], "Loom tokens", *own[1:], "Shuttle signals"])     # one has its place, the other's isn't known
        self.assertEqual(g["off"], ["Loom tokensCan't be shown. The maker's compiler keeps them.", "Shuttle signalsCan't be shown. The maker doesn't publish them."])
        self.assertEqual(g["groups"], ["The vendor's example, not your program", "Can't be shown"])
        self.assertEqual(g["indent"], ["0", "1", "1", "1", "0"])
        self.assertEqual(g["missing"][0], "form=missing-1")
        self.assertIn("The maker doesn't publish them.Ask the maker.", g["missing"][1])
        self.assertEqual(g["example"][0], "The vendor's example, not your program.")
        self.assertIn("loom-docs, examples/plain.mlir at 4f1c2aa", g["example"][1])
        self.assertEqual(g["example"][2], "tiles <b>{</b>")
        self.assertEqual(g["closed"], ["Shuttle signals (can't be shown)", "Loom tokens (can't be shown)"])
        self.assertEqual(g["optgroup"], "The vendor's example, not your program")

    def test_one_form_alone_is_the_default(self):
        g = self.got
        self.assertEqual((g["start"], g["one_pane"], g["wide"]), ("form=ir0", 1, 1))
        self.assertEqual(g["alone"][:3], ["form=hex2", "Math microcode", 1])
        self.assertTrue(g["end"].startswith("3000"), g["end"])
        self.assertLess(max(g["few"], g["alone"][3]), 120)          # 3,000 lines, and only what fits exists

    def test_passes(self):
        g = self.got
        self.assertEqual((g["passes"], g["all_passes"]), (17, 100))
        self.assertIn("changed nothing", g["still"])
        self.assertEqual((g["step1"], g["step2"]), (["form=ir2&pass=3&view=diff", "3"], "form=ir2&pass=9&view=diff"))
        self.assertEqual((g["step3"], g["step4"]), ("form=ir2&pass=15&view=diff", "form=ir2&pass=9&view=diff"))
        self.assertEqual(g["diff"][:2], [2, 2])
        self.assertIn("After weave-8", g["diff"][2])
        self.assertEqual(g["whole"], ["form=ir2&pass=9&view=text", 0])
        self.assertEqual((g["copied"], g["saved"]), (True, [True, "weave.ir2.after-9.txt"]))
        self.assertEqual((g["diffs"], g["short"]), (True, [2, 3]))

    def test_lines_across_forms(self):
        g = self.got
        self.assertEqual(g["both"][1], 2)
        self.assertEqual(g["lit"], [9, 10, 11, 12])
        self.assertIn("Line 3 goes with 4 lines of Unpack microcode", g["said"])
        self.assertEqual(g["said_origin"], "origin matched")        # as sure as the least sure link on the way
        self.assertEqual(g["unlinked"], "Nothing links these two forms.")

    def test_places_and_commands(self):
        g = self.got
        self.assertIn("Show Math WeftIR", g["commands"])
        self.assertIn("Show Example graph (the vendor's example)", g["commands"])
        self.assertIn("Why Shuttle signals can't be shown", g["commands"])
        self.assertEqual(g["commanded"], "form=ir2&beside=ex")
        self.assertEqual(g["remembered"], g["commanded"])
        self.assertEqual(g["linked"], "form=ir1&pass=2&view=text&beside=src")
        self.assertEqual(g["renumbered"], "form=ir1&pass=7&view=diff")
        self.assertIn("There is no form called gone here", g["unknown"][1])
        self.assertEqual((g["failed"], g["no_commands"]), ("line 3: error", 0))


if __name__ == "__main__":
    if len(sys.argv) == 2 and Path(sys.argv[1]).is_dir():
        print(page(sys.argv[1], checks=False))
    else:
        unittest.main()
