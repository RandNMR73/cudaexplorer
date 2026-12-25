/* app.js: the RTL explorer. One selection (a line, an instruction, a wait, a cycle) is shown in the source, the instructions, the pipeline and
   the signals at once. The server keeps the recording; this page only ever holds the cycles around what is on screen. */
"use strict";
(async () => {
  const { $, h, call, store, kind } = KX;
  KX.theme();
  const S = { state: null, ed: null, marks: null, heat: null, data: null, busy: false, error: null, t0: 0, px: 8, cur: 0, top: 0, sel: null, rule: null, cause: null, unit: "",
    rows: null, sigs: null, extra: [], names: [], quiet: false };
  const ROW = 18, AXIS = 20, SIG = 24, MOST = 20000;
  const run = () => S.data?.run;
  const css = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
  const n0 = (x) => Math.round(x).toLocaleString("en-US");
  const target = () => $("target").value;
  const design = () => S.state.designs.find((d) => d.ok && d.targets.some((t) => t.id === target().split("+")[0]));       // a version, such as abacus+GRID=16, is its design's
  const ruleOf = (k) => run().rules[k] || { cause: null, detail: "", signals: [] };

  /* ---------------- run */
  async function simulate() {
    if (S.busy) return;
    const t = design()?.targets.find((x) => x.id === target());
    S.busy = true; S.error = null; S.first = t && !t.built; summary();
    try {
      const got = await call("run", { source: S.ed.getValue(), name: $("example").value || "program", target: target() });
      if (t) t.built = true;
      show(got);
    } catch (e) { S.error = e.message; }
    S.busy = false; summary();
  }
  function show(got) {
    S.data = got; S.error = null; S.rows = S.sigs = S.sel = S.rule = S.cause = null; S.cur = 0; S.top = 0; S.extra = []; S.stale = false;
    history.replaceState(null, "", got.example ? location.pathname : "#r=" + got.run.id);
    const r = got.run;
    if (S.ed.getValue() !== r.source) { S.quiet = true; S.ed.setValue(r.source); S.quiet = false; }
    const has = (id, v) => [...$(id).options].some((o) => o.value === v);
    if (!has("target", r.target)) $("target").append(h("option", { value: r.target }, got.record.target.name));            // a version that was run from somewhere else
    $("target").value = r.target;
    examples(false);
    if (!has("example", r.name)) $("example").prepend(h("option", { value: r.name }, r.name));                             // so is its program: name it, not one of the examples
    $("unit").replaceChildren(h("option", { value: "" }, "Every unit"), ...r.units.filter((u) => u.alive).map((u) => h("option", {}, u.name)));
    S.unit = "";
    $("example").value = r.name;
    $("names").replaceChildren(...r.signals.map((s) => h("option", { value: s.name }, `${s.bits || "?"} bits`)));
    S.t0 = 0; S.px = Math.max(least(), Math.min(10, plotWidth() / Math.min(r.cycles, 160)));
    summary(); listing(); heat(); legend(); size();
    const top = got.record.causes.find((c) => c.id !== "compute") || got.record.causes[0];
    if (top) pickCause(top.id);
    else if (r.code.length) { const first = r.code.find((c) => c.level === "error") || r.code[0]; pick({ pc: first.pc, line: first.line }, true); }        // a testbench's run has reports and no causes
    else pick({ unit: r.units[0].name }, false);
  }

  function summary() {
    const d = S.data, out = [];
    $("run").disabled = S.busy || !S.ed || !S.state?.ready;
    document.querySelector("#sum + .busy")?.remove();
    if (S.error) out.push(h("div", { class: "error" }, S.error));
    if (S.busy) out.push(h("div", { class: "muted" }, S.first ? "Building the simulator, then simulating. The first time takes a few minutes for a large design…" : "Simulating…"));
    else if (d) {
      const r = d.run, c = d.record;
      out.push(h("div", { class: "answer" }, c.answer));
      if (r.wrong) out.push(h("div", { class: "error" }, r.wrong));
      out.push(h("div", { class: "row" }, kind("simulated"), d.example && h("span", {}, h("b", {}, "A recorded example."), " Change the program or choose another, then Simulate."), h("span", { class: "muted" }, `${n0(r.cycles)} cycles${r.done ? "" : ", not finished"}`),
        ...c.causes.filter((x) => x.share >= 0.005).map((x) => h("button", { class: "btn cause", "aria-pressed": String(S.cause === x.id), title: x.detail, onclick: () => pickCause(x.id) }, x.id, h("b", {}, `${(x.share * 100).toFixed(x.share < 0.1 ? 1 : 0)}%`))),
        c.unexplained > 0 && h("span", { class: "muted" }, `unexplained ${(c.unexplained * 100).toFixed(1)}%`)));
    } else if (S.state && !S.error) out.push(h("div", {}, S.state.ready ? "Choose a design and an example, then simulate it. What the program does and where it waits appears below." : S.state.why));
    out.push(h("div", { class: "muted" }, "Exact for this hardware design in simulation, not a measurement of a chip. NVIDIA's and Apple's designs aren't public, so those chips can't be shown here."));
    $("sum").replaceChildren(...out);
    $("srcinfo").textContent = S.stale ? "Changed since this run" : d ? d.run.name : "";
  }

  function listing() {
    const code = run().code, word = run().row;
    $("listname").textContent = word[0].toUpperCase() + word.slice(1) + "s";
    $("listinfo").textContent = `${code.length}`;
    S.list = KX.listing($("listing"), { rows: code.map((r) => ({ text: r.text.replace(/\s+/, "\t"), line: r.line })), functions: [], onLine: () => {}, onRow: (i) => pick({ pc: code[i].pc, line: code[i].line }, true) });
  }
  function heat() {
    const lines = S.data.record.lines.filter((l) => l.share >= 0.005 && l.line), top = Math.max(...lines.map((l) => l.share), 0);
    S.heat.set(lines.filter((l) => l.line <= S.ed.getModel().getLineCount()).map((l) => {
      const end = S.ed.getModel().getLineMaxColumn(l.line);
      return { range: new monaco.Range(l.line, end, l.line, end), options: { showIfCollapsed: true, after: { content: `   ${l.causes[0].id}`, inlineClassName: "heat" + (l.share === top ? " top" : "") } } };
    }));
    shares();
  }
  /* Each line's share of the time, before its number, where a long line can't push it out of sight. */
  function shares() {
    const share = new Map(S.stale ? [] : S.data.record.lines.filter((l) => l.share >= 0.005).map((l) => [l.line, `${Math.round(l.share * 100)}%`]));
    S.ed.updateOptions({ lineNumbersMinChars: 8, lineNumbers: (n) => `${share.get(n) || ""}${"\u00a0".repeat(4 - Math.min(3, `${n}`.length))}${n}` });
  }
  function legend() {
    $("legend").replaceChildren(...run().stages.map((s, i) => h("span", {}, h("i", { style: `background:var(--k${i % 8})` }), s.name)), h("span", {}, h("i", { class: "wait" }), "Waiting"));
  }

  /* ---------------- choosing: everything goes through here */
  async function pick(want, look) {
    if (!run()) return;
    if (look) {                                                         // a line or an instruction: go to its longest wait
      const asked = S.asked = {};
      let got;
      try { got = (await call("longest", { id: run().id, line: want.pc == null ? want.line : null, pc: want.pc ?? null })).found; } catch (e) { S.error = e.message; return summary(); }
      if (asked !== S.asked) return;
      if (!got) { S.sel = { ...want, never: true }; S.rule = null; return after(); }
      S.sel = { ...want, tag: got.tag, unit: got.unit, start: got.start, end: got.end }; S.rule = got.rule; S.cur = got.start;
      center(got.start, got.end);
    } else { S.asked = {}; S.sel = want; S.rule = want.rule ?? null; }
    if (S.rule) S.cause = ruleOf(S.rule).cause;
    after(true);
  }
  async function pickCause(cause) {
    const asked = S.asked = {};
    let got;
    try { got = (await call("longest", { id: run().id, cause })).found; } catch (e) { S.error = e.message; return summary(); }
    if (asked !== S.asked) return;
    S.cause = cause; S.rule = got?.rule ?? null;
    S.sel = got ? { tag: got.tag, unit: got.unit, start: got.start, end: got.end } : null;
    if (got) { S.cur = got.start; center(got.start, got.end); }
    after(true);
  }
  async function after(see) {
    if (S.unit && S.sel?.unit && S.unit !== S.sel.unit) { S.unit = ""; $("unit").value = ""; S.rows = null; }
    summary(); await load();
    if (S.sel?.unit && S.sel.tag == null && !S.rule) {                  // it never waited: the instruction that started here
      const r = S.rows?.rows.find((q) => q.unit === S.sel.unit && (S.sel.pc != null ? q.pc === S.sel.pc : S.sel.line == null || q.line === S.sel.line) && q.stages[0][0] <= S.cur && S.cur < q.stages.at(-1)[1]);
      if (r) S.sel = { ...S.sel, tag: r.tag };
    }
    const row = S.sel?.tag != null && S.rows?.rows.find((r) => r.tag === S.sel.tag && r.unit === S.sel.unit);
    if (row) S.sel = { ...S.sel, pc: row.pc, line: row.line, text: row.text };
    const line = S.sel?.line, code = run().code;
    S.marks.set(line && !S.stale ? [{ range: new monaco.Range(line, 1, line, 1), options: { isWholeLine: true, className: "srcline" } }] : []);
    if (line && !S.stale) S.ed.revealLineInCenterIfOutsideViewport(line);
    S.list.mark(line);
    code.forEach((c, i) => S.list.row(i).classList.toggle("cur", S.sel?.pc === c.pc));
    const at = code.findIndex((c) => c.pc === S.sel?.pc);
    if (at >= 0) S.list.row(at).scrollIntoView({ block: "nearest" });
    if (see) reveal();
    say(); draw();
  }
  function say() {
    const s = S.sel, out = [];
    if (s) {
      const r = S.rule && ruleOf(S.rule);
      const row = S.rows?.rows.find((x) => x.tag === s.tag && x.unit === s.unit);
      const wait = row?.waits.find((w) => w[0] <= S.cur && S.cur < w[1]);
      out.push([s.line && `Line ${s.line}`, s.text, s.unit].filter(Boolean).join(" · "));
      if (s.never) out.push(h("span", { class: "muted" }, "It never ran, or never waited."));
      else if (r) out.push(h("b", {}, `${r.detail}${r.cause ? ` (${r.cause})` : ""}`), h("span", { class: "muted" }, `${n0(s.end - s.start)} cycle${s.end - s.start === 1 ? "" : "s"}, from ${n0(s.start)}`));
      if (wait?.[3] != null) out.push(h("button", { class: "btn", onclick: () => jump(wait[3]) }, "What it waits for"));
    }
    $("said").replaceChildren(...out);
  }
  /* The instruction another one waits for. A tag alone finds it: it is in the same unit unless the design counts tags once for all. */
  async function jump(tag) {
    const find = () => S.rows?.rows.find((r) => r.tag === tag && r.unit === S.sel.unit) || S.rows?.rows.find((r) => r.tag === tag);
    let r = find();
    if (!r) { await load(Math.max(0, S.cur - 2000), S.cur + 1); r = find(); }
    if (r) { pick({ tag, unit: r.unit, pc: r.pc, line: r.line, text: r.text, start: r.stages[0][0], end: r.stages.at(-1)[1] }); }
  }

  /* ---------------- what is loaded */
  const gutter = () => Math.min(270, Math.max(120, $("pipebox").clientWidth * 0.32));
  const plotWidth = () => Math.max(50, $("pipebox").clientWidth - gutter());
  const least = () => Math.max(0.02, plotWidth() / Math.min(MOST / 3, run() ? run().cycles : 100));
  const span = () => plotWidth() / S.px;
  function clamp() {
    if (!run()) return;
    S.px = Math.min(40, Math.max(Math.min(40, least()), S.px));
    S.t0 = Math.max(0, Math.min(S.t0, run().cycles - span() * 0.5));
    S.cur = Math.max(0, Math.min(run().cycles - 1, Math.round(S.cur)));
  }
  function center(a, b) {
    if (b - a > span() * 0.8) S.px = Math.max(least(), plotWidth() * 0.7 / (b - a));
    S.t0 = b - a > span() * 0.7 ? a - span() * 0.1 : (a + b) / 2 - span() / 2;
    clamp();
  }
  const shown = () => (S.rule ? ruleOf(S.rule).signals : run().units.find((u) => u.name === S.sel?.unit)?.signals || []).concat(S.extra).filter((x, i, a) => a.indexOf(x) === i);
  let loading = 0;
  async function load(from, to) {
    if (!run()) return;
    const id = run().id, all = run().cycles, a = Math.max(0, Math.floor(from ?? S.t0)), b = Math.min(all, Math.ceil(to ?? S.t0 + span()) + 1), wide = Math.min(MOST / 3, Math.max(b - a, 200));
    const range = { from: Math.floor(Math.max(0, a - wide)), to: Math.ceil(Math.min(all, b + wide)) };
    const has = (x) => x && x.id === id && x.from <= a && x.to >= b, names = shown(), seq = ++loading, jobs = [];
    if (!has(S.rows) || S.rows.of !== S.unit) { const of = S.unit; jobs.push(call("rows", { id, ...range, unit: of }).then((g) => { if (run()?.id === id && of === S.unit && seq === loading) S.rows = { ...g, id, of }; })); }
    if (names.length && (!has(S.sigs) || names.some((n) => !(n in S.sigs.signals)))) jobs.push(call("signals", { id, ...range, names }).then((g) => { if (run()?.id === id && seq === loading) S.sigs = { ...g, id }; }));
    if (!jobs.length) return;
    try { await Promise.all(jobs); } catch (e) { S.error = e.message; summary(); }
    draw();
  }

  /* ---------------- drawing */
  let asked = 0;
  function draw() { if (!asked) asked = requestAnimationFrame(() => { asked = 0; if (run()) { strip(); pipe(); wave(); } }); }
  function context(canvas) {
    const box = canvas.getBoundingClientRect(), dpr = devicePixelRatio || 1, w = Math.max(1, Math.round(box.width * dpr)), t = Math.max(1, Math.round(box.height * dpr));
    if (canvas.width !== w || canvas.height !== t) { canvas.width = w; canvas.height = t; }
    const c = canvas.getContext("2d");
    c.setTransform(dpr, 0, 0, dpr, 0, 0); c.clearRect(0, 0, box.width, box.height);
    c.textBaseline = "middle"; c.font = "11px " + css("--code");
    return [c, box.width, box.height];
  }
  const x = (n) => gutter() + (n - S.t0) * S.px;
  function clip(c, text, room) {
    if (c.measureText(text).width <= room) return text;
    const each = c.measureText("m").width;
    return room < each * 2 ? "" : text.slice(0, Math.floor(room / each) - 1) + "…";
  }
  function hatch(c, a, b, y, t, C, strong) {
    c.fillStyle = C.stall; c.fillRect(a, y, b - a, t);
    if (strong) { c.strokeStyle = C.warn; c.lineWidth = 1.5; c.strokeRect(a + 0.75, y + 0.75, Math.max(1, b - a - 1.5), t - 1.5); }
  }
  /* Black or white, whichever is easier to read on a colour. */
  function ink(hex) {
    const [r, g, b] = [1, 3, 5].map((i) => { const v = parseInt(hex.slice(i, i + 2), 16) / 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.179 ? "#000000" : "#ffffff";
  }
  function colours() {
    const K = Array.from({ length: 8 }, (_, i) => css("--k" + i));
    return { fg: css("--fg"), muted: css("--muted"), bg: css("--bg"), panel: css("--panel"), grid: css("--grid"), border: css("--border"), stall: css("--stall"), warn: css("--warn"), accent: css("--accent"), hit: css("--hit"), k: K, ink: K.map(ink) };
  }
  function axis(c, w, t, C) {
    const g = gutter(), step = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000].find((s) => s * S.px >= 64) || 50000;
    c.fillStyle = C.panel; c.fillRect(0, 0, w, AXIS); c.fillStyle = C.muted;
    for (let n = Math.ceil(S.t0 / step) * step; n <= S.t0 + span(); n += step) {
      const at = x(n); c.fillText(n0(n), at + 3, AXIS / 2); c.fillStyle = C.grid; c.fillRect(at, AXIS, 1, t); c.fillStyle = C.muted;
    }
    c.fillText("cycle", 12, AXIS / 2);
    c.fillStyle = C.border; c.fillRect(g - 1, 0, 1, t); c.fillRect(0, AXIS - 1, w, 1);
  }
  function cursor(c, t, C) {
    const at = x(S.cur);
    if (at < gutter()) return;
    c.fillStyle = C.accent; c.globalAlpha = 0.18; c.fillRect(at, 0, Math.max(1, S.px), t); c.globalAlpha = 1; c.fillRect(at, 0, 1, t);
  }
  const lanes = () => run().units.filter((u) => u.alive && (!S.unit || S.unit === u.name));
  const inView = () => (S.rows ? S.rows.rows.filter((r) => r.stages.at(-1)[1] > S.t0 && r.stages[0][0] < S.t0 + span()) : []);
  const headSize = () => AXIS + lanes().length * ROW + 4;
  function pipe() {
    const [c, w, t] = context($("pipe")), C = colours(), g = gutter(), rows = inView(), top = headSize();
    S.top = Math.max(0, Math.min(S.top, rows.length * ROW - (t - top)));
    axis(c, w, t, C);
    const names = run().stages.map((s) => s.name);
    const cell = (a, b, y, fill, label, dark) => {
      a = Math.max(g, a); if (b <= a) return;
      c.fillStyle = fill; c.fillRect(a, y, Math.max(1, b - a - (S.px > 4 ? 1 : 0)), ROW - 4);
      if (b - a >= 9 && label) { c.fillStyle = dark; c.fillText(clip(c, label, b - a - 4) || label[0], a + 3, y + ROW / 2 - 2); }
    };
    const first = Math.floor(S.top / ROW), last = Math.min(rows.length, first + Math.ceil((t - top) / ROW) + 1), by = S.sel && awaited();
    c.save(); c.beginPath(); c.rect(0, top, w, t - top); c.clip();
    for (let i = first; i < last; i++) {
      const r = rows[i], y = top + i * ROW - S.top + 2, on = S.sel && r.tag === S.sel.tag && r.unit === S.sel.unit, same = S.sel?.pc != null && r.pc === S.sel.pc;
      if (on || same) { c.fillStyle = C.hit; c.fillRect(0, y - 2, w, ROW); }
      if (on) { c.fillStyle = C.accent; c.fillRect(0, y - 2, 2, ROW); }
      if (by != null && r.tag === by) { c.strokeStyle = C.warn; c.setLineDash([3, 3]); c.strokeRect(1, y - 1.5, w - 2, ROW - 1); c.setLineDash([]); }
      c.fillStyle = C.muted; c.fillText(clip(c, r.unit, 58), 8, y + ROW / 2 - 2); c.textAlign = "right"; c.fillText(r.line || "", 90, y + ROW / 2 - 2); c.textAlign = "left";
      c.fillStyle = C.fg; c.fillText(clip(c, r.text, g - 104), 98, y + ROW / 2 - 2);
      for (const [a, b, name] of r.stages) { const k = names.indexOf(name) % 8; cell(x(a), x(b), y, C.k[k], name, C.ink[k]); }
      for (const [a, b, rule] of r.waits) {
        const from = Math.max(g, x(a)), to = x(b);
        if (to <= from) continue;
        const f = ruleOf(rule); hatch(c, from, to, y, ROW - 4, C, f.cause === S.cause);
        if (to - from > 30) { c.fillStyle = C.fg; c.fillText(clip(c, f.detail, to - from - 8), from + 4, y + ROW / 2 - 2); }
      }
    }
    c.restore();
    lanes().forEach((u, i) => {                                         // what each unit does when no instruction of its is there to be shown
      const y = AXIS + i * ROW + 2;
      c.fillStyle = C.muted; c.fillText(clip(c, u.name + ", nothing to start", g - 16), 8, y + ROW / 2 - 2);
      for (const e of S.rows?.empty || []) {
        const from = Math.max(g, x(e.start)), to = x(e.end), f = ruleOf(e.rule);
        if (e.unit !== u.name || to <= from) continue;
        hatch(c, from, to, y, ROW - 4, C, f.cause === S.cause);
        if (to - from > 30) { c.fillStyle = C.fg; c.fillText(clip(c, f.detail, to - from - 8), from + 4, y + ROW / 2 - 2); }
      }
    });
    c.fillStyle = C.border; c.fillRect(0, top - 1, w, 1);
    cursor(c, t, C);
    $("range").textContent = `${n0(Math.max(0, S.t0))} to ${n0(Math.min(run().cycles, S.t0 + span()))} of ${n0(run().cycles)}` + (S.rows?.more ? `, ${n0(S.rows.more)} more instructions: zoom in` : "");
  }
  const awaited = () => S.rows?.rows.find((r) => r.tag === S.sel.tag && r.unit === S.sel.unit)?.waits.find((w) => w[0] <= S.cur && S.cur < w[1])?.[3];
  const value = (v, bits) => (typeof v === "string" ? v : bits > 8 ? "0x" + v.toString(16) : String(v));
  function at(changes, n) { let lo = 0, hi = changes.length; while (lo < hi) { const m = (lo + hi) >> 1; if (changes[m][0] <= n) lo = m + 1; else hi = m; } return lo - 1; }
  function wave() {
    const [c, w, t] = context($("wave")), C = colours(), g = gutter(), names = shown(), end = S.t0 + span();
    $("siginfo").textContent = names.length ? "" : "Choose an instruction or a wait";
    S.wtop = Math.max(0, Math.min(S.wtop || 0, names.length * SIG - (t - AXIS)));
    axis(c, w, t, C);
    c.save(); c.beginPath(); c.rect(0, AXIS, w, t); c.clip();
    names.forEach((n, i) => {
      const s = S.sigs?.signals[n], y = AXIS + i * SIG + 4 - S.wtop, tall = SIG - 8;
      c.fillStyle = C.grid; c.fillRect(0, y + tall + 3, w, 1);
      c.fillStyle = C.fg; c.fillText(clip(c, n, g * 0.6), 8, y + tall / 2);
      if (!s) return;
      const k = at(s.changes, S.cur);
      c.fillStyle = C.accent; c.textAlign = "right"; if (k >= 0 && S.sigs.from <= S.cur && S.cur < S.sigs.to) c.fillText(clip(c, value(s.changes[k][1], s.bits), g * 0.36), g - 8, y + tall / 2); c.textAlign = "left";
      if (!s.changes.length) { c.fillStyle = C.muted; c.fillText(s.missing || "No change recorded", g + 8, y + tall / 2); return; }
      let drawn = -1;
      c.lineWidth = 1.25;
      for (let j = Math.max(0, at(s.changes, S.t0)); j < s.changes.length && s.changes[j][0] < end; j++) {
        const from = Math.max(g, x(s.changes[j][0])), to = Math.min(w, x(j + 1 < s.changes.length ? s.changes[j + 1][0] : S.sigs.to)), v = s.changes[j][1];
        if (to - drawn < 0.5) continue;                                  // several changes in one pixel are one mark
        drawn = to;
        if (s.bits === 1) {
          c.strokeStyle = v ? C.k[2] : C.muted; c.beginPath(); c.moveTo(from, y); c.lineTo(from, y + tall); c.moveTo(from, v ? y : y + tall); c.lineTo(to, v ? y : y + tall); c.stroke();
          if (v) { c.globalAlpha = 0.16; c.fillStyle = C.k[2]; c.fillRect(from, y, to - from, tall); c.globalAlpha = 1; }
        } else {
          c.strokeStyle = C.k[0]; c.strokeRect(from + 0.5, y + 0.5, Math.max(0.5, to - from - 1), tall - 1);
          c.fillStyle = C.fg; if (to - from > 14) c.fillText(clip(c, value(v, s.bits), to - from - 6), from + 4, y + tall / 2);
        }
      }
    });
    c.restore(); cursor(c, t, C);
  }
  function strip() {
    const host = $("strip"), units = S.data.strip, each = Math.max(5, Math.min(12, 60 / units.length));
    host.style.height = units.length * each + "px";
    const [c, w, t] = context(host), C = colours(), g = gutter() - 12, room = w - g;
    units.forEach((u, i) => {
      if (each >= 9) { c.fillStyle = C.muted; c.font = "9.5px " + css("--sans"); c.fillText(u.unit, 0, i * each + each / 2); }
      const wide = room / u.pieces.length;
      u.pieces.forEach((p, k) => {
        if (p == null) return;
        c.fillStyle = p === "work" ? C.k[0] : ruleOf(p).cause === S.cause ? C.warn : C.stall;
        c.fillRect(g + k * wide, i * each, wide + 0.5, each - 1);
      });
    });
    const a = g + S.t0 / run().cycles * room, b = g + Math.min(1, (S.t0 + span()) / run().cycles) * room;
    c.strokeStyle = C.fg; c.lineWidth = 1.5; c.strokeRect(a + 0.75, 0.75, Math.max(3, b - a - 1.5), t - 1.5);
  }
  const size = () => { clamp(); draw(); };

  /* ---------------- moving about */
  function reveal() {
    const t = $("pipebox").clientHeight - headSize(), i = inView().findIndex((r) => r.tag === S.sel?.tag && r.unit === S.sel?.unit);
    if (i >= 0 && (i * ROW < S.top || (i + 1) * ROW > S.top + t)) S.top = Math.max(0, i * ROW - t / 3);
  }
  function move(by) { S.t0 += by; clamp(); draw(); load(); }
  function zoom(by, around) {
    const at = around ?? S.cur, where = Math.min(1, Math.max(0, (at - S.t0) / span()));
    S.px *= by; clamp(); S.t0 = at - where * span(); clamp(); draw(); load();
  }
  function step(by) {
    S.cur += by; clamp();
    if (S.cur < S.t0 || S.cur >= S.t0 + span() - 1) S.t0 = S.cur - span() / 2;
    clamp(); hold(); say(); draw(); load();
  }
  /* The chosen instruction's own wait at the cursor, so that signals follow it. */
  function hold() {
    const r = S.rows?.rows.find((q) => q.tag === S.sel?.tag && q.unit === S.sel?.unit), w = r?.waits.find((q) => q[0] <= S.cur && S.cur < q[1]);
    if (w) { S.rule = w[2]; S.sel = { ...S.sel, start: w[0], end: w[1] }; if (ruleOf(S.rule).cause !== S.cause) { S.cause = ruleOf(S.rule).cause; summary(); } }
  }
  function choose(r, cycle) {
    const w = r.waits.find((q) => q[0] <= cycle && cycle < q[1]) || (cycle == null && r.waits[0]);
    S.cur = cycle ?? (w ? w[0] : r.stages[0][0]);
    if (S.cur < S.t0 || S.cur > S.t0 + span()) S.t0 = S.cur - span() / 3;
    clamp();
    pick({ tag: r.tag, unit: r.unit, pc: r.pc, line: r.line, text: r.text, rule: w ? w[2] : null, start: w ? w[0] : r.stages[0][0], end: w ? w[1] : r.stages.at(-1)[1] });
  }
  function neighbour(by) {
    const rows = S.rows?.rows || [], i = rows.findIndex((r) => r.tag === S.sel?.tag && r.unit === S.sel?.unit), r = i < 0 ? inView()[0] : rows[i + by];
    if (r) choose(r);
  }
  function waits(by) {
    const all = (S.rows?.rows || []).flatMap((r) => r.waits.map((w) => [w, r])).concat((S.rows?.empty || []).map((e) => [[e.start, e.end, e.rule], e]))
      .filter(([w]) => (!S.cause || S.cause === "compute" || ruleOf(w[2]).cause === S.cause) && (by > 0 ? w[0] > S.cur : w[0] < S.cur)).sort((a, b) => a[0][0] - b[0][0]);
    const got = by > 0 ? all[0] : all.at(-1);
    if (!got) return by > 0 ? move(span() * 0.8) : move(-span() * 0.8);
    const [w, r] = got;
    if (r.stages) return choose(r, w[0]);
    empty(r, w[0]);
  }
  function empty(e, cycle) {
    S.cur = cycle; if (S.cur < S.t0 || S.cur > S.t0 + span()) S.t0 = S.cur - span() / 3;
    clamp(); pick({ unit: e.unit, rule: e.rule, start: e.start, end: e.end });
  }
  const place = (e, el) => { const b = el.getBoundingClientRect(); return [e.clientX - b.left, e.clientY - b.top]; };
  const cycleAt = (px) => Math.max(0, Math.min(run().cycles - 1, Math.floor(S.t0 + (px - gutter()) / S.px)));
  function hit(e) {
    const [px, py] = place(e, $("pipebox")), n = px >= gutter() ? cycleAt(px) : null, top = headSize();
    if (py < AXIS) return { n };
    if (py < top) { const u = lanes()[Math.floor((py - AXIS) / ROW)]; return { n, empty: u && n != null && S.rows?.empty.find((q) => q.unit === u.name && q.start <= n && n < q.end) }; }
    return { n, row: inView()[Math.floor((py - top + S.top) / ROW)] };
  }
  function drag(el, click) {
    el.addEventListener("pointerdown", (e) => {
      if (!run()) return;
      $("time").focus({ preventScroll: true }); el.setPointerCapture(e.pointerId);
      const from = S.t0, top = el.id === "pipebox" ? S.top : S.wtop || 0; let moved = false;
      const go = (m) => {
        const dx = m.clientX - e.clientX, dy = m.clientY - e.clientY;
        if (!moved && Math.abs(dx) + Math.abs(dy) < 5) return;
        moved = true; S.t0 = from - dx / S.px; if (el.id === "pipebox") S.top = top - dy; else S.wtop = top - dy;
        clamp(); draw(); load();
      };
      el.addEventListener("pointermove", go);
      const end = () => { el.removeEventListener("pointermove", go); el.removeEventListener("pointerup", end); el.removeEventListener("pointercancel", end); if (!moved) click(e); };
      el.addEventListener("pointerup", end); el.addEventListener("pointercancel", end);
    });
    el.addEventListener("wheel", (e) => {
      if (!run()) return;
      e.preventDefault();
      if (e.ctrlKey || e.metaKey) return zoom(Math.exp(-e.deltaY * 0.01), cycleAt(place(e, el)[0]));
      if (el.id === "pipebox") S.top += e.deltaY; else S.wtop = (S.wtop || 0) + e.deltaY;
      move(e.deltaX / S.px);
    }, { passive: false });
  }
  drag($("pipebox"), (e) => {
    const got = hit(e);
    if (got.row) choose(got.row, got.n); else if (got.empty) empty(got.empty, got.n); else if (got.n != null) { S.cur = got.n; step(0); }
  });
  /* A cycle chosen in the signals chooses the instruction that waits there for this reason. */
  drag($("wavebox"), (e) => {
    const [px, py] = place(e, $("wavebox"));
    if (px < gutter()) { const n = shown()[Math.floor((py - AXIS + (S.wtop || 0)) / SIG)]; if (S.extra.includes(n)) { S.extra = S.extra.filter((q) => q !== n); draw(); } return; }
    const n = cycleAt(px), here = (w) => w[0] <= n && n < w[1] && ruleOf(w[2]).detail === ruleOf(S.rule).detail;
    const r = S.rule && S.rows?.rows.find((q) => q.waits.some(here) && (!S.sel?.unit || q.unit === S.sel.unit));
    if (r) choose(r, n); else { S.cur = n; step(0); }
  });
  $("pipebox").addEventListener("mousemove", (e) => {
    if (!run() || e.buttons) return KX.tip(e, "");
    const got = hit(e);
    if (got.empty) return KX.tip(e, ruleOf(got.empty.rule).detail);
    if (!got.row) return KX.tip(e, "");
    const w = got.n != null && got.row.waits.find((q) => q[0] <= got.n && got.n < q[1]), s = got.n != null && got.row.stages.find((q) => q[0] <= got.n && got.n < q[1]);
    KX.tip(e, w ? `Cycle ${n0(got.n)}: ${ruleOf(w[2]).detail}` : s ? `Cycle ${n0(got.n)}: ${s[2]}` : got.n == null ? got.row.text : "");
  });
  $("pipebox").addEventListener("mouseleave", (e) => KX.tip(e, ""));
  const jumpTo = (e) => { const b = $("strip").getBoundingClientRect(), g = gutter() - 12; S.t0 = (e.clientX - b.left - g) / (b.width - g) * run().cycles - span() / 2; S.top = 0; clamp(); draw(); load(); };
  $("strip").addEventListener("pointerdown", (e) => { if (!run()) return; $("strip").setPointerCapture(e.pointerId); jumpTo(e); $("strip").addEventListener("pointermove", jumpTo); $("strip").addEventListener("pointerup", () => $("strip").removeEventListener("pointermove", jumpTo), { once: true }); });

  const KEYS = { ArrowLeft: (e) => step(e.shiftKey ? -10 : -1), ArrowRight: (e) => step(e.shiftKey ? 10 : 1), ArrowUp: () => neighbour(-1), ArrowDown: () => neighbour(1), "+": () => zoom(1.5), "=": () => zoom(1.5), "-": () => zoom(1 / 1.5),
    n: () => waits(1), p: () => waits(-1), Home: () => { S.cur = 0; S.t0 = 0; step(0); }, End: () => { S.cur = run().cycles - 1; S.t0 = S.cur; step(0); }, PageDown: () => move(span() * 0.8), PageUp: () => move(-span() * 0.8),
    f: () => { if (S.sel?.start != null) { center(S.sel.start, S.sel.end); draw(); load(); } } };
  $("time").addEventListener("keydown", (e) => {
    if (!run() || e.metaKey || e.ctrlKey || e.altKey || !KEYS[e.key] || e.target.closest("input, select, .split")) return;
    e.preventDefault(); KEYS[e.key](e);
  });
  $("prev").onclick = () => run() && waits(-1); $("next").onclick = () => run() && waits(1); $("in").onclick = () => run() && zoom(1.5); $("out").onclick = () => run() && zoom(1 / 1.5);
  $("unit").onchange = () => { S.unit = $("unit").value; S.rows = null; S.top = 0; load(); draw(); };
  $("add").onchange = () => { const n = $("add").value; if (run()?.signals.some((s) => s.name === n)) { S.extra.push(n); $("add").value = ""; load().then(draw); } };

  /* ---------------- the page */
  const HELP = [["Click a line or an instruction", "go to its longest wait"], ["Click a wait", "show the signals behind it"], ["← →", "one cycle, ten with ⇧"], ["↑ ↓", "the instruction before or after"], ["N, P", "the next or previous wait for the same cause"],
    ["+ −", "zoom, also ⌘ and scroll"], ["F", "bring the chosen wait into view"], ["Home, End, Page Up, Page Down", "move through the run"], ["⌘↵", "simulate"], ["⌘K", "every command"]];
  function help() {
    $("about").replaceChildren(h("div", { class: "help" }, h("h2", {}, "Hardware"),
      h("p", {}, "Runs a program on a hardware design's own source, in simulation, and shows each instruction's way through it and the signals that made it wait."),
      h("p", { class: "muted" }, "Only designs with public source can be here. NVIDIA's and Apple's aren't public, and nothing here guesses at them. To add a design, see ", h("a", { href: "https://github.com/RandNMR73/cudaexplorer/blob/main/docs/PERF_RTL.md", target: "_blank", rel: "noreferrer" }, "docs/PERF_RTL.md"), "."),
      h("h3", {}, "In the timeline"), h("dl", {}, HELP.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      design() && h("h3", {}, design().title), design() && h("p", { class: "muted" }, design().about)));
    $("about").showModal();
  }
  $("about").addEventListener("click", (e) => { if (e.target === $("about")) $("about").close(); });
  function examples(pickFirst) {
    const d = design();
    $("example").replaceChildren(...(d?.examples || []).map((e) => h("option", {}, e.name)));
    if (pickFirst && d?.examples.length) example();
    if (d && !d.fetched) { S.error = `${d.title}'s source isn't here yet. Get it with: ${KX.me} rtl setup ${d.name}`; } else S.error = null;
    summary();
  }
  function example() { const e = design()?.examples.find((q) => q.name === $("example").value) || (run()?.name === $("example").value && run()); if (e) { S.ed.setValue(e.source); S.ed.setScrollTop(0); } }
  const commands = () => [["Simulate", simulate, "⌘↵"], ["Switch light and dark", KX.flip], ["Help", help, "?"], ...(S.data?.record.causes || []).map((c) => [`Longest wait: ${c.id}`, () => pickCause(c.id)]),
    ...S.state.designs.filter((d) => d.ok).flatMap((d) => d.targets.map((t) => [`Design: ${t.name}`, () => { $("target").value = t.id; examples(true); }]))];
  const palette = KX.palette(commands);
  $("run").onclick = simulate; $("help").onclick = help; $("commands").onclick = palette;
  KX.keys({ "mod+enter": simulate, "mod+k": palette, "?": help, "shift+?": help });
  for (const [el, row, a, b, key, d] of [["s1", false, "--a", "--b", "rtl.cols", 0.34], ["s2", true, "--c", "--d", "rtl.left", 0.55], ["s3", true, "--e", "--f", "rtl.time", 0.6]]) {
    let f = store.get(key, d);
    KX.splitter($(el), { row, get: () => f, set: (v) => { f = v; store.set(key, v); const p = $(el).parentElement; p.style.setProperty(a, v + "fr"); p.style.setProperty(b, 1 - v + "fr"); size(); } });
  }
  new ResizeObserver(() => { size(); load(); }).observe($("panes"));
  new MutationObserver(draw).observe(document.documentElement, { attributeFilter: ["data-theme"] });

  const [state, ed] = await Promise.all([call("state").catch((e) => ({ designs: [], ready: false, why: e.message })),
    KX.editor($("editor"), { onChange: () => { if (!S.quiet && S.data) { const was = S.stale; S.stale = S.ed.getValue() !== run().source; summary(); if (was !== S.stale) shares(); } }, onLine: () => {} })]);
  S.state = state; S.ed = ed; S.marks = ed.createDecorationsCollection(); S.heat = ed.createDecorationsCollection();
  ed.onMouseDown((e) => { const line = e.target.position?.lineNumber; if (line && run() && !S.stale) pick({ line }, true); });
  ed.addAction({ id: "rtl-line", label: "Show this line's longest wait", keybindings: [monaco.KeyMod.Alt | monaco.KeyCode.Enter], run: () => run() && !S.stale && pick({ line: ed.getPosition().lineNumber }, true) });
  $("target").replaceChildren(...state.designs.filter((d) => d.ok).flatMap((d) => d.targets.map((t) => h("option", { value: t.id }, t.name))));
  $("target").onchange = () => examples(true); $("example").onchange = example;
  const want = new URLSearchParams(location.hash.slice(1)).get("r");
  examples(!want);
  if (want) try { show(await call("open", { id: want })); } catch (e) { S.error = e.message; examples(true); S.error = e.message; summary(); }
  else try { show(await call("open", { id: "example" })); } catch (e) { S.error = e.message; }         // a run that comes with the explorer: every pane has something to read before anything is simulated
  summary();
})();
