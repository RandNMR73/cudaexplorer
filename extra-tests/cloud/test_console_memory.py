import html.parser
import json
import shutil
import subprocess
from pathlib import Path

import pytest

CONSOLE = Path(__file__).resolve().parents[2] / "studio/cloud/console.html"
needs_node = pytest.mark.skipif(not shutil.which("node"), reason="needs node to run the page's script")


def _console_dom() -> dict:
    """Parse console.html form fields, labels, inputs, and adjacent hints."""
    class Parser(html.parser.HTMLParser):
        def __init__(self):
            super().__init__()
            self.labels: dict = {}
            self.inputs: dict = {}
            self.hints: dict = {}
            self._cur_label: str | None = None
            self._last_for: str | None = None
            self._in_hint = False
            self._buf: list[str] = []

        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            if tag == "label" and "for" in a:
                self._cur_label = a["for"]
                self._buf = []
            elif tag == "input" and "id" in a:
                self.inputs[a["id"]] = a
                self._last_for = a["id"]
            elif tag == "p" and "hint" in (a.get("class") or "").split() and self._last_for \
                    and self._last_for not in self.hints:
                self._in_hint = True
                self._buf = []

        def handle_endtag(self, tag):
            if tag == "label" and self._cur_label is not None:
                self.labels[self._cur_label] = "".join(self._buf).strip()
                self._cur_label = None
            elif tag == "p" and self._in_hint and self._last_for is not None:
                self.hints[self._last_for] = "".join(self._buf).strip()
                self._in_hint = False

        def handle_data(self, data):
            if self._cur_label is not None or self._in_hint:
                self._buf.append(data)

    p = Parser()
    p.feed(CONSOLE.read_text())
    return {"labels": p.labels, "inputs": p.inputs, "hints": p.hints}

HARNESS = r"""
const els = {};
function mk(id) { return {id, value: "", textContent: "", hidden: false, disabled: false, checked: false,
  className: "", dataset: {}, kids: [], append(...xs) { this.kids.push(...xs); }}; }
globalThis.document = {getElementById: id => els[id] || (els[id] = mk(id)), querySelector: () => null,
  querySelectorAll: () => [], createElement: () => mk("")};
const noStore = {getItem: () => null, setItem() {}, removeItem() {}};
globalThis.localStorage = noStore; globalThis.sessionStorage = noStore;
globalThis.location = {origin: "https://x"}; globalThis.window = {open() {}};
const calls = [];
globalThis.fetch = async (url, opts) => { calls.push({url, opts});
  return {status: 200, ok: true, text: async () => JSON.stringify(REPLY)}; };
"""

PROBE = r"""
(async () => {
  const out = {};
  const field = () => ({value: String($("memreq").value), disabled: $("memreq").disabled,
                        min: String($("memreq").min), max: String($("memreq").max)});
  const rows = () => { const k = $("dl").kids, o = {}; for (let i = 0; i < k.length; i += 2) o[k[i].textContent] = k[i + 1].textContent; return o; };
  show(STATUS, {});
  out.field = field(); out.row = rows()["Memory"]; out.restore = rows()["Restore"];
  $("ws").value = "ws"; $("app").value = "app"; $("tok").value = "t".repeat(30);
  $("memreq").value = "16";
  await saveSettings();
  out.body = JSON.parse(calls[calls.length - 1].opts.body);
  out.msg = $("m-save").textContent;
  process.stdout.write(JSON.stringify(out));
})().catch(e => { process.stderr.write(String(e.stack)); process.exit(1); });
"""


def _script() -> str:
    src = CONSOLE.read_text()
    return src[src.index("<script>") + len("<script>"):src.index("</script>")]


def _run(status, reply=None) -> dict:
    js = (f"const STATUS = {json.dumps(status)}, REPLY = {json.dumps(reply or status)};\n"
          + HARNESS + _script() + PROBE)
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-3000:]
    return json.loads(r.stdout)


SETTINGS = {"warm_minutes": 5, "nonpreemptible": False, "persist_mode": "essentials",
            "persist_cap_mb": 1024, "kbox_router": "scale-to-zero", "kbox_router_idle_min": 5}


def _status(**kw):
    st = {"settings": dict(SETTINGS, memory_request_gib=8), "settings_rev": 3,
          "container": {"web_function": "Web", "boot": {}}, "volume": {},
          "memory": {"request_gib": 8, "limit_gib": 32, "setting_gib": 8},
          "limits": {"memory_request_gib": [4, 32]}}
    st.update(kw)
    return st


@needs_node
def test_the_restore_row_reports_just_the_time_studio_waited_for_the_read():
    status = _status()
    boot = status["container"]["boot"]
    assert "restore" not in _run(status)
    boot.update(packed_files=4286, archive_bytes=9947696, archive_read_s=0.46,
                archive_wait_s=0.17, archive_verify_s=0.01, archive_decode_s=0.10)
    assert _run(status)["restore"] == (
        "The archive held 4,286 files in 9.5 MiB. Reading took 0.46 s. Studio waited 0.17 s "
        "for the read, then verified the archive in 0.01 s and unpacked it in 0.10 s."
    )
    boot.update(packed_files=1, archive_bytes=1024, archive_wait_s=0)
    tiny = _run(status)["restore"]
    assert "1 file in 1.0 KiB" in tiny and "waited under 0.01 s" in tiny
    boot["archive_wait_s"] = None
    assert "restore" not in _run(status)


def test_the_field_and_its_hint_are_in_the_page():
    # the page's HTML parsed with the standard library, so it needs no node: a box without node still
    # catches a dropped min="4"
    dom = _console_dom()
    assert dom["labels"].get("memreq") == "Memory request (GiB)"
    inp = dom["inputs"].get("memreq", {})
    assert (inp.get("type"), inp.get("min"), inp.get("max"), inp.get("step")) == ("number", "4", "32", "1")
    hint = dom["hints"].get("memreq", "")
    for words in ("Modal can stop a studio using more than its reservation", "4 to 32 GiB",
                  "More memory increases the cost", "After saving, rerun uv run deploy.py in this environment"):
        assert words in hint, words


@needs_node
def test_the_memory_row_shows_a_note_as_text_never_as_html():
    xss = '<img src=x onerror="alert(1)">'
    st = _status(memory={"request_gib": 8, "limit_gib": 32, "setting_gib": 16, "note": xss})
    probe = r"""
    (() => {
      const html = [];
      const trap = el => {
        if (!el.trapped) {
          el.trapped = true;
          for (const p of ["innerHTML", "outerHTML"])
            Object.defineProperty(el, p, {get: () => "", set: v => html.push(p + " = " + v)});
          el.insertAdjacentHTML = (_, v) => html.push("insertAdjacentHTML " + v);
        }
        return el;
      };
      const byId = document.getElementById, make = document.createElement;
      document.getElementById = id => trap(byId(id));
      document.createElement = tag => trap(make(tag));
      show(STATUS, {});
      const k = $("dl").kids, rows = {};
      for (let i = 0; i < k.length; i += 2) rows[k[i].textContent] = k[i + 1].textContent;
      process.stdout.write(JSON.stringify({row: rows["Memory"], html}));
    })();
    """
    r = subprocess.run(["node", "-e", f"const STATUS = {json.dumps(st)}, REPLY = STATUS;\n" + HARNESS + _script() + probe],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr[-3000:]
    got = json.loads(r.stdout)
    assert got["html"] == [] and xss in got["row"]


def test_the_console_source_sets_no_html_anywhere():
    """A source pin kept beside the run above: that run traps HTML
    writes only during one show() call, and needs node, so `el.innerHTML = reply.error` in connect() would pass it,
    and so would anything on a box with no node. The page writes no HTML anywhere."""
    src = CONSOLE.read_text()
    show = src[src.index("function show(st, c)"):src.index("async function connect()")]
    assert "innerHTML" not in src and "dd.textContent = val" in show


@needs_node
def test_the_field_shows_the_setting_and_the_save_sends_it():
    nested = _status()
    out = _run(nested, reply=_status(settings=dict(SETTINGS, memory_request_gib=16),
                                     memory={"request_gib": 8, "limit_gib": 32, "setting_gib": 16,
                                             "note": "the setting (16 GiB) applies at the next update"}))
    assert out["field"] == {"value": "8", "disabled": False, "min": "4", "max": "32"}
    assert out["row"] == "request 8 GiB (limit 32 GiB)"
    assert out["body"]["memory_request_gib"] == 16 and out["body"]["if_rev"] == 3
    assert "the setting (16 GiB) applies at the next update" in out["msg"]


@needs_node
def test_an_older_studio_gets_no_memory_request():
    st = _status(settings=dict(SETTINGS), limits={})
    st.pop("memory")
    out = _run(st)
    assert out["field"]["disabled"] is True
    assert "memory_request_gib" not in out["body"], "an older studio refuses unknown settings"
    assert out["row"] == "not reported by this studio (an older one)"


@needs_node
@pytest.mark.parametrize("m, want", [
    (None, "not reported by this studio (an older one)"),
    ({"request_gib": 4, "limit_gib": 32, "setting_gib": 4}, "request 4 GiB (limit 32 GiB)"),
    ({"request_gib": 4, "limit_gib": 32, "setting_gib": 16, "note": "the setting (16 GiB) applies"},
     "request 4 GiB (limit 32 GiB) — the setting (16 GiB) applies"),
    ({"limit_gib": 32}, "request ? GiB (limit 32 GiB)"),
    ("garbage", "not reported by this studio (an older one)"),
])
def test_the_status_row_is_one_plain_line(m, want):
    r = subprocess.run(["node", "-e", HARNESS + _script() + f"\nprocess.stdout.write(memoryRow({json.dumps(m)}));\n"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert r.stdout == want


def test_the_written_default_is_app_pys(monkeypatch):
    modal = pytest.importorskip("modal")
    monkeypatch.setattr(modal, "is_local", lambda: False)      # no image build at import
    import app
    d = app.MEMORY_REQUEST_DEFAULT_GIB
    assert f"reserves {d} GiB by default. Choose 4 to 32 GiB." in _console_dom()["hints"]["memreq"]


@needs_node
def test_the_status_says_where_the_studio_runs():
    status = _status()
    status["container"].update(region="eu-west", cloud="aws", requests_enter="us-east",
                               placement_note="requests enter Modal in us-east")
    assert _run(status)["row"], "the whole status is still shown"
    r = subprocess.run(["node", "-e", HARNESS + _script() + "\nprocess.stdout.write(placementRow("
                        + json.dumps(status["container"]) + "));\n"], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    assert r.stdout == "eu-west (aws) — requests enter Modal in us-east"
