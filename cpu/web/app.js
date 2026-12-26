/* app.js: the CPU explorer. One source, built for ARM and x86 side by side; below, what the numbers say and where they
   come from. Everything it shows comes from cpu/server.py. */
"use strict";
(async () => {
  const { $, h, call, store, num, size, kind, tip } = KX;
  KX.theme();
  const S = { state: null, ed: null, line: 0, marks: null, problems: [], tab: "overview", running: false, sweeping: false, sweep: {}, deep: store.get("deep", true) };
  const SIDES = {
    arm: { id: "arm", arch: "arm64", archs: ["arm64"], name: "ARM", target: "arm-native", cpu: "neoverse-v2" },
    x86: { id: "x86", archs: ["x86_64", "riscv64"], get arch() { return (!py() && S.state?.targets[this.target]?.arch) || "x86_64"; }, get name() { return this.arch === "riscv64" ? "RISC-V" : "x86"; }, target: "x86-v3", cpu: "sapphirerapids" },
  };
  const both = Object.values(SIDES);
  for (const s of both) Object.assign(s, { compiler: "clang", flags: "-O3" }, store.get("side." + s.id, {}), { built: null, loop: 0, run: null, model: null, seq: 0 });

  /* ---------------- requests */
  /* Python has interpreters where C has compilers, one target a side and no flags. */
  const py = () => $("lang").value === "python";
  const known = () => (py() ? S.state.python : S.state);
  const goal = (s) => known().targets[target(s)];
  const target = (s) => (py() ? "py-" + s.id : s.target);
  const args = (s) => (py() ? { source: S.ed.getValue(), lang: "python", compiler: s.python, target: target(s) } : { source: S.ed.getValue(), lang: $("lang").value, compiler: s.compiler, target: s.target, flags: s.flags, ...(S.fn ? { function: S.fn } : {}) });
  const key = (s) => JSON.stringify(args(s));       // what a result belongs to: this source with these settings
  const keep = (s) => store.set("side." + s.id, { target: s.target, compiler: s.compiler, flags: s.flags, cpu: s.cpu, python: s.python });

  async function build(only) {
    store.set("source", { text: S.ed.getValue(), lang: $("lang").value, example: $("example").value });
    if (S.tab === "sweep") draw();               // a line from before this change goes at once
    await Promise.all(both.filter((s) => !only || s === only).map((s) => (s.pending = one(s))));
    problems(); draw(); forms();
  }

  /* One side's build. A newer one for that side makes this one's answer old, whichever comes back first. */
  async function one(s) {
    const seq = ++s.seq;
    s.busy = true; frame(s);
    try {
      const got = await call("compile", args(s));
      if (seq !== s.seq) return;
      if (got.functions_here) S.names = got.functions_here;
      if (S.fn && !(S.names || []).includes(S.fn)) { S.fn = ""; if (!got.ok) return one(s); }      // it was renamed or taken out
      if (got.choose) { S.fn = got.functions_here[0] || ""; if (!S.fn) throw new Error(got.choose); return one(s); }      // several could be meant: start with the first, and the list has the others
      s.error = null;
      if (got.ok) { s.stale = false; s.built = got; s.loop = Math.min(s.loop, Math.max(0, got.loops.length - 1)); if (!s.picked) s.loop = 0; } else s.stale = !!s.built;
      s.problems = got.problems;
      s.run = s.run && s.run.of === key(s) ? s.run : null;
    } catch (e) { if (seq !== s.seq) return; s.error = e.message; s.problems = []; s.stale = !!s.built; }
    s.busy = false; frame(s); list(s); await model(s);
  }

  async function model(s) {
    s.model = null; s.modelError = null;
    const loop = s.built && s.built.loops[s.loop];
    const ask = s.asked = {};                    // the last question asked is the one answered
    if (!loop || s.stale || !S.state.mca || py()) return;
    try { const got = await call("model", { ...args(s), start: loop.start, end: loop.end, cpu: s.cpu }); if (ask === s.asked) s.model = got; } catch (e) { if (ask === s.asked) s.modelError = e.message; }
  }

  /* Ask the server for both sides, one after the other: two at once would measure each other. Both run the source and
     settings there were at the start. An answer, or an error, only counts while its side still has those settings. */
  const CHANGED = "The source or a setting changed before this side finished, so it has no numbers. Start it again.";
  const TOKEN = Math.random().toString(36).slice(2);      // this window's own runs: Stop here never ends another window's
  async function stop() { S.stop = true; buttons(); try { await call("stop", { token: TOKEN }); } catch { /* it ended by itself */ } }
  async function inTurn(verb, ready, put) {
    const jobs = both.map((s) => [s, args(s), key(s)]);
    for (const [s, a, of] of jobs) {
      if (S.stop) { put(s, null, { text: "Stopped before it started.", of }); draw(); continue; }
      let got = null, error = of === key(s) ? (goal(s).runs ? ready(s) : goal(s).why) : CHANGED;
      if (!error) try { got = { ...(await call(verb, { ...a, token: TOKEN })), of }; } catch (e) { error = e.message; }
      if (of !== key(s)) { got = null; error = CHANGED; }
      put(s, got, error && { text: error, of: error === CHANGED ? null : of });
      draw();
    }
  }
  /* An error to show: about the settings there are now, or that they changed. */
  const live = (s, e) => (e && (!e.of || e.of === key(s)) ? e.text : null);

  async function run() {
    if (S.running) return stop();
    leave();
    S.running = true; S.stop = false; buttons();
    if (["sweep", "model", "across"].includes(S.tab)) pickTab("overview");         // those don't come from a run
    await build();
    while (both.some((s) => s.busy)) await Promise.all(both.map((s) => s.pending));      // an edit since then started a newer build
    for (const s of both) s.runError = null;
    await inTurn("run", (s) => (s.error || s.stale || !s.built ? "Fix the build first." : null), (s, got, error) => { s.run = got; s.runError = error; });
    if (S.deep && !S.stop) await record();
    S.running = false; S.stop = false; buttons(); draw();
  }

  async function sweep() {
    if (S.sweeping) return;
    S.sweeping = true; S.stop = false; S.sweep = {}; S.sweepError = {}; draw();
    await inTurn("sweep", () => null, (s, got, error) => { if (got) S.sweep[s.id] = got; S.sweepError[s.id] = error; });
    S.sweeping = false; draw();
  }
  const buttons = () => { $("run").disabled = !!(S.running && S.stop); $("run").firstChild.textContent = !S.running ? "Run both " : S.stop ? "Stopping… " : "Stop "; $("run").classList.toggle("main", !S.running); };

  /* What the processor ran for each bytecode instruction. It runs the kernel, so it waits for Run or for the button. */
  async function record() {
    if (S.recording || !py()) return;
    S.recording = true;
    for (const s of both) { s.stepsError = null; frame(s); }
    await inTurn("steps", (s) => (s.error || s.stale || !s.built ? "Fix the build first." : null), (s, got, error) => { s.steps = got || s.steps; s.stepsError = error; if (s.built) { frame(s); list(s); } });
    S.recording = false;
    for (const s of both) frame(s);
    draw();
  }
  const steps = (s) => (py() && S.deep && s.steps && s.steps.of === key(s) && !s.stale ? s.steps : null);
  function under(s) {
    const got = steps(s);
    if (!got) return null;
    s.opened ||= new Set();
    return (r) => {
      const o = got.ops[r.in]?.[r.at], id = r.in + " " + r.at;
      if (!o) { r.note = got.fused[r.in]?.[r.at] ? "ran as one with the row above" : "didn't run"; return null; }
      const each = o.instructions / o.times, became = got.became[r.in]?.[r.at];
      return { text: `${num(each, each % 1 ? 1 : 0)} instructions`, title: `Ran ${o.times.toLocaleString("en-US")} times${became && became !== r.op ? " as " + became : ""}`, open: s.opened.has(id), onOpen: (on) => (on ? s.opened.add(id) : s.opened.delete(id)), body: () => machine(got, o) };
    };
  }
  /* The commonest way through one bytecode instruction, function by function. */
  function machine(got, o) {
    const box = h("div", { class: "mc" });
    if (o.ways > 1) box.append(h("div", { class: "fnname" }, `The commonest of ${o.ways} ways it went: ${o.same.toLocaleString("en-US")} of ${o.times.toLocaleString("en-US")} times`));
    let last;
    for (const i of o.path) {
      const c = got.code[i];
      if (c.in !== last) { const f = got.symbols[c.in] || { name: "", image: "unknown" }; box.append(h("div", { class: "fnname" }, h("b", {}, f.name || "No name"), " " + f.image)); last = c.in; }
      const [op, args] = c.text.split("\t");
      box.append(h("div", { class: "i", title: c.at }, h("span", {}, c.offset == null ? "" : "+" + c.offset.toString(16)), h("span", { class: "op" }, op), h("span", { class: "args" }, args || "")));
    }
    if (o.length > o.path.length) box.append(h("div", { class: "fnname" }, `and ${(o.length - o.path.length).toLocaleString("en-US")} more`));
    return box;
  }

  /* ---------------- a side: controls, a line about the build, the listing */
  const pick = (s, label, options, value, set) => h("select", { class: "field", "aria-label": s.name + " " + label, onchange: (e) => { set(e.target.value); keep(s); build(s); } },
    grouped(options.map(([v, text, off, group]) => [group, h("option", { value: v, selected: v === value, disabled: off }, text)])));
  const grouped = (rows) => [...new Set(rows.map(([g]) => g))].flatMap((g) => { const mine = rows.filter(([x]) => x === g).map(([, o]) => o); return g ? h("optgroup", { label: g }, mine) : mine; });
  /* Another target for a side. A chip by name is modelled as itself. */
  const aim = (s, v) => { s.target = v; s.controls = null; const cpu = S.state.targets[v].cpu; deep.aim(s, cpu); if (cpu) s.cpu = cpu; else if (!S.state.models[s.arch].some((m) => m.id === s.cpu)) s.cpu = S.state.models[s.arch][0].id; };
  /* What to build a side with: a Python, or a target and a compiler. */
  function pickers(s) {
    const t = S.state, here = (x) => x.archs.includes(s.arch);
    if (py()) return [pick(s, "Python", Object.entries(t.python.compilers).map(([k, x]) => [k, x.label + " " + x.version + (here(x) ? (x.numpy[s.arch] ? ", NumPy " + x.numpy[s.arch] : "") : " (ARM only)"), !here(x)]), s.python, (v) => { s.python = v; })];
    return [pick(s, "target", s.archs.flatMap((arch) => Object.entries(t.targets).filter(([, x]) => x.arch === arch).map(([k, x]) => [k, x.label + (x.runs ? "" : " (can't run here)"), false, arch === "riscv64" ? `RISC-V, ${x.maker}` : x.maker])), s.target, (v) => aim(s, v)),
      pick(s, "compiler", Object.entries(t.compilers).map(([k, x]) => [k, x.label + " " + x.version + (here(x) ? "" : " (ARM only)"), !here(x)]), s.compiler, (v) => { s.compiler = v; })];
  }
  function frame(s) {
    const host = $(s.id), t = S.state;
    if (s.controls !== py()) {
      s.controls = py(); host.replaceChildren();
      const flags = h("input", { class: "field flags", value: s.flags, "aria-label": s.name + " flags", spellcheck: "false", onkeydown: (e) => { if (e.key === "Enter" && !e.metaKey) e.target.blur(); } });
      flags.addEventListener("change", () => { s.flags = flags.value.trim(); keep(s); build(s); });
      if (!(s.compiler in t.compilers)) s.compiler = Object.keys(t.compilers)[0];
      if (!(s.target in t.targets)) s.target = s.id === "arm" ? "arm-native" : "x86-v3";
      const pys = Object.entries(t.python.compilers), here = ([, x]) => x.archs.includes(s.arch);
      if (!(s.python in t.python.compilers)) s.python = (pys.find(([, x]) => x.archs.length > 1) || pys.find(here) || [""])[0];     // one Python on both sides, so they compare
      s.strip = h("div", { class: "strip" });
      s.body = h("div", { class: "body" });
      host.append(h("div", { class: "head" }, h("h2", {}, s.name), pickers(s), !py() && flags), s.strip, s.body);
      s.flagBox = flags;
    }
    s.flagBox.classList.toggle("bad", /isn't allowed/.test(s.error || ""));
    const loops = s.built ? s.built.loops : [];
    const parts = [];
    if (s.built) {
      const rows = s.built.rows.filter((r) => r.text), vec = rows.filter((r) => r.vec).length;
      parts.push(h("span", {}, h("b", {}, rows.length), py() ? " bytecode instructions" : " instructions"), !py() && h("span", {}, h("b", {}, vec), " vector"));
      if (loops.length) parts.push(h("label", {}, "Loop ", h("select", { "aria-label": s.name + " loop", class: "field", style: "height:22px;padding:0 2px", onchange: async (e) => { s.loop = +e.target.value; s.picked = true; mark(s); await model(s); draw(); } },
        loops.map((l, i) => h("option", { value: i, selected: i === s.loop }, `${l.function === (s.built.plan?.function || "kernel") ? "" : l.function + ", "}line ${l.lines[0] || "?"}, ${l.instructions} instructions${l.vector || py() ? "" : ", scalar"}`)))));
      if (py()) {
        const got = steps(s);
        parts.push(h("button", { class: "btn quiet deep", "aria-pressed": String(S.deep), title: "Show what the processor ran under each bytecode instruction", onclick: () => { S.deep = !S.deep; store.set("deep", S.deep); for (const x of both) { frame(x); if (x.built) list(x); } if (S.deep && both.some((x) => !steps(x))) record(); } }, "Processor instructions"));
        if (got) parts.push(h("button", { class: "btn quiet", onclick: () => { const all = Object.entries(got.ops).flatMap(([f, x]) => Object.keys(x).map((at) => f + " " + at)); s.opened = s.opened?.size ? new Set() : new Set(all); frame(s); list(s); } }, s.opened?.size ? "Close all" : "Open all"),
          h("span", { class: "muted", title: "Recorded one at a time in one small call, so this is what ran and not a speed" }, h("b", {}, num(got.per_element, 0)), ` an element at n = ${got.n}`));
        else if (S.deep) parts.push(h("span", { class: "muted" }, S.recording ? "Recording…" : live(s, s.stepsError) ? "" : "Run to record them"));
      }
      parts.push(h("button", { class: "btn into", title: py() ? "Every form your source takes: syntax tree, bytecode, and what the processor ran" : "Every form your source takes, such as LLVM IR, and what each pass of the compiler changed", onclick: () => enter(s) }, "Compiler steps"));
      if (s.stale) parts.push(h("span", { style: "color:var(--warn)" }, "From the last build that worked"));
    }
    s.strip.replaceChildren(...parts.filter(Boolean));
    s.strip.hidden = !parts.length;
    host.querySelector(".busy")?.remove();
    if (s.busy) { host.style.position = "relative"; host.prepend(h("div", { class: "busy", role: "status", "aria-label": "Building " + s.name })); }
  }
  const inside = (s) => { const l = s.built.loops[s.loop]; return (i) => !!l && i >= l.start && i <= l.end; };
  const mark = (s) => { s.list?.inside(inside(s)); const l = s.built?.loops[s.loop]; if (l) KX.show(s.list.row(l.start), "center"); };

  const atlas = (s, text) => "/atlas/#" + new URLSearchParams({ isa: s.arch, line: text.replace("\t", " ") });
  function list(s) {
    if (s.error && !s.built) { s.list = null; return s.body.replaceChildren(h("div", { class: "error" }, s.error)); }
    if (!s.built) { s.list = null; return s.body.replaceChildren(h("div", { class: "empty" }, h("b", {}, "No listing yet"), "Fix the errors under the source and it appears here.")); }
    s.list = KX.listing(s.body, { under: under(s), wide: py(), link: py() ? null : (r) => atlas(s, r.text), rows: s.built.rows, functions: s.built.functions, inside: inside(s), onLine: (l) => point(l, s), onRow: (i) => { const l = s.built.rows[i].line; if (l) { S.ed.revealLineInCenterIfOutsideViewport(l); S.ed.setPosition({ lineNumber: l, column: 1 }); } } });
    if (s.error) s.body.prepend(h("div", { class: "error" }, s.error));
    const got = steps(s);
    if (py() && S.deep && live(s, s.stepsError)) s.body.prepend(h("p", { class: "note" }, live(s, s.stepsError)));
    if (got?.over) s.body.prepend(h("p", { class: "note" }, "The call was longer than the most that is recorded, so this is its first part."));
    if (got?.differs.length) s.body.prepend(h("p", { class: "note", style: "color:var(--warn)" }, `Python's own counts differ for ${got.differs.length} bytecode instructions, so treat those with care.`));
    s.list.mark(S.line);
  }

  /* One source line is pointed at, wherever the pointer or the cursor is: it shows in all three panes. */
  function point(line, from) {
    S.line = line;
    for (const s of both) s.list?.mark(line, s !== from);
    S.marks.set(line ? [{ range: new monaco.Range(line, 1, line, 1), options: { isWholeLine: true, className: "srcline" } }] : []);
    deep.mark(line);
  }

  function problems() {
    const seen = new Map();
    for (const s of both) for (const p of s.problems || []) {
      const k = `${p.line}:${p.text}`;
      seen.has(k) ? seen.get(k).on.push(s.name) : seen.set(k, { ...p, on: [s.name] });
    }
    const all = [...seen.values()].sort((a, b) => a.level.localeCompare(b.level) || a.line - b.line);
    $("problems").replaceChildren(...all.map((p) => h("button", { onclick: () => { S.ed.setPosition({ lineNumber: p.line, column: p.col }); S.ed.revealLineInCenter(p.line); S.ed.focus(); } },
      h("span", { class: "lv " + p.level }, p.level === "error" ? "Error" : "Warning"), `Line ${p.line}: ${p.text}`, p.on.length < 2 && h("span", { class: "muted" }, ` (${p.on[0]} only)`))));
    monaco.editor.setModelMarkers(S.ed.getModel(), "build", all.map((p) => ({ startLineNumber: p.line, endLineNumber: p.line, startColumn: p.col, endColumn: p.col + 1, message: p.text, severity: p.level === "error" ? 8 : 4 })));
    const plan = both.map((s) => s.built && s.built.plan).find(Boolean);
    $("srcinfo").textContent = plan ? `n = ${plan.n.toLocaleString("en-US")}` + (plan.unknown.length ? `. Unused //@ line: ${plan.unknown.join(", ")}` : "") : "";
    if (plan && plan.says) $("srcinfo").textContent = plan.scaled ? $("srcinfo").textContent : "";
    const names = py() ? [] : S.names || [], now = S.fn || (plan && plan.function) || (names.includes("kernel") ? "kernel" : "");
    $("function").hidden = names.length < 2 && !(plan && plan.says);
    $("function").replaceChildren(...(names.includes(now) ? names : [now, ...names]).filter(Boolean).map((x) => h("option", { value: x, selected: x === now }, x)));
    if (plan && plan.says) $("problems").prepend(h("p", { class: "note" }, [plan.says, ...new Set(both.map((s) => s.built?.plan?.leaves).filter((x) => x && !plan.says.endsWith(x)))].join(" ")));
  }

  /* ---------------- results */
  const TABS = [["overview", "Overview"], ["sweep", "Cache sweep"], ["model", "Pipeline model"], ["vec", "Vectorization"], ["check", "Output check"], ["across", "Across chips"], ["cycles", "Cycle by cycle"], ["memory", "Memory map"], ["cache", "Cache levels"]];
  const deep = KXDeep({ both, sides: SIDES, args, key, py, tab: () => S.tab, state: () => S.state, draw: () => draw(), row: (s, i) => KX.show(s.list?.row(i), "center"),
    go: (l) => { S.ed.revealLineInCenterIfOutsideViewport(l); S.ed.setPosition({ lineNumber: l, column: 1 }); point(l); } });
  function draw() {
    const view = { overview, sweep: sweepView, model: modelView, vec, check, across: () => chips.view(), ...deep }[S.tab]();
    $("tabtools").replaceChildren(...(view.tools || []));
    $("out").replaceChildren(...[].concat(view.body));
  }
  const sideHead = (s, k) => h("th", {}, h("div", {}, `${s.name}${py() ? " " : ", "}${goal(s).label}`), h("div", {}, kind(k)));

  function samples(run) {
    const w = 120, lo = Math.min(...run.all), hi = Math.max(...run.all), x = (v) => 4 + ((v - lo) / (hi - lo || 1)) * (w - 8);
    return h("svg", { class: "samples", width: w, height: 12, role: "img", "aria-label": `${run.all.length} samples from ${num(lo)} to ${num(hi)} cycles` }, run.all.map((v) => h("circle", { cx: x(v), cy: 6, r: 3, fill: "var(--muted)", "fill-opacity": .45 })),
      h("line", { x1: x(run.cycles), x2: x(run.cycles), y1: 0, y2: 12, stroke: "var(--fg)", "stroke-width": 2 }));
  }
  function overview() {
    if (!both.some((s) => s.run || live(s, s.runError))) return { body: h("div", { class: "empty" }, h("b", {}, S.running ? "Running…" : "Not run yet"), S.running ? "ARM first, then x86, so they don't measure each other." : "Run both builds with ⇧⌘↵. ARM runs on this Mac's own cores. x86 runs through Rosetta 2, so its numbers describe the translated code and not an x86 chip.") };
    const timed = (s) => s.run && s.run.kind !== "simulated";      // an emulator counts what ran and has no time
    const cell = (f, any) => both.map((s) => h("td", {}, any ? (s.run ? f(s.run) : "–") : timed(s) ? f(s.run) : "–"));
    const row = (label, f, cls, any) => h("tr", { class: cls }, h("td", {}, label), cell(f, any));
    const flops = both.some((s) => s.run && s.run.flops_per_cycle);
    const body = !both.some((s) => s.run) ? [] : [h("div", { class: "wrap" }, h("table", { class: "t" }, h("thead", {}, h("tr", {}, h("th", {}, `One call of ${both.map((s) => s.run && s.run.function).find(Boolean) || "the kernel"}`), sideHead(SIDES.arm, SIDES.arm.run?.kind || "measured"), sideHead(SIDES.x86, SIDES.x86.run?.kind || "translated"))), h("tbody", {},
      both.some((s) => s.run && s.run.scaled !== false) && row("Cycles per element", (r) => num(r.per_element, 3), "lead"), row("Cycles", (r) => num(r.cycles), both.some((s) => s.run && s.run.scaled === false) ? "lead" : null), row("Instructions", (r) => num(r.instructions), null, true), row("Instructions per cycle", (r) => num(r.ipc)),
      row("Time on a core", (r) => (r.ns >= 1e6 ? num(r.ns / 1e6) + " ms" : r.ns >= 1e3 ? num(r.ns / 1e3) + " µs" : num(r.ns) + " ns")), row("Clock", (r) => num(r.ghz) + " GHz"),
      flops && row("Floating-point operations per cycle", (r) => num(r.flops_per_cycle)), flops && row("GFLOP/s", (r) => num(r.gflops)),
      both.some((s) => s.run && s.run.python) && row("Bytecode instructions per element", (r) => (r.python ? num(r.python.per_element) : "–")),
      row("Samples, in cycles", samples))))];
    if (py() && both.every((s) => s.run) && SIDES.arm.python !== SIDES.x86.python) body.push(h("p", { class: "note" }, "The two sides use different versions of Python, so part of the difference is the version."));
    for (const s of both) {
      if (live(s, s.runError)) body.push(h("div", { class: "error" }, `${s.name}: ${live(s, s.runError)}`));
      for (const n of (s.run && s.run.notes) || []) body.push(h("p", { class: "note" }, `${s.name}: ${n}`));
    }
    const short = both.map((s) => s.run).find((r) => r && r.scaled !== false && r.kind !== "simulated" && r.n < 1024);
    if (short && !py()) body.push(h("p", { class: "note" }, `These calls are short, n = ${short.n.toLocaleString("en-US")}. The processor starts the next call before the last one has ended, so an element costs less here than one turn of the loop does under Cycle by cycle, which looks at the loop alone. With //@ n = 4096 the two come close.`));
    for (const s of both) if (s.run?.kind === "simulated") body.push(h("p", { class: "note" }, `${s.name}: run by ${s.run.label}. That shows the code works and how many instructions ran, never how fast the chip is. For cycles, see Pipeline model.`));
    if (SIDES.x86.run?.kind === "translated") body.push(h("p", { class: "note" }, "The x86 column counts this Mac's ARM cycles while it runs Rosetta 2's translation. Don't compare it with ARM as if it were an x86 chip. For a named x86 chip, see Pipeline model."));
    return { body };
  }

  function sweepView() {
    const tools = [h("button", { class: "btn", onclick: S.sweeping ? stop : sweep }, S.sweeping ? "Stop" : "Sweep")];
    const swept = both.filter((s) => S.sweep[s.id] && S.sweep[s.id].points.length), got = swept.filter((s) => S.sweep[s.id].of === key(s)), body = [];
    const old = swept.filter((s) => !got.includes(s));
    if (old.length && !S.sweeping) body.push(h("p", { class: "note", style: "color:var(--warn)" }, `The source or a setting changed since ${old.length > 1 ? "the last sweep" : `${old[0].name}'s last sweep`}. Sweep again to see its line.`));
    for (const s of both) if (live(s, S.sweepError?.[s.id])) body.push(h("div", { class: "error" }, `${s.name}: ${live(s, S.sweepError[s.id])}`));
    if (!got.length) return { tools, body: [...body, h("div", { class: "empty" }, h("b", {}, S.sweeping ? "Sweeping…" : "Not swept yet"), S.sweeping ? `The kernel runs at sizes from 4 KB to ${py() ? 16 : 64} MB. This takes up to a minute.` : "Sweep runs the kernel on data from 4 KB up to " + (py() ? 16 : 64) + " MB. The line drops where the data stops fitting a cache.")] };
    const m = S.sweep[got[0].id].machine, W = 900, H = 230, L = 46, R = 96, T = 14, B = 30;
    const all = got.flatMap((s) => S.sweep[s.id].points), x0 = Math.log2(Math.min(...all.map((p) => p.bytes))), x1 = Math.log2(Math.max(...all.map((p) => p.bytes))), top = Math.max(...all.map((p) => p.bytes_per_cycle)) * 1.08;
    const x = (b) => L + ((Math.log2(b) - x0) / (x1 - x0 || 1)) * (W - L - R), y = (v) => H - B - (v / top) * (H - B - T);
    const step = [1, 2, 5, 10, 20, 50, 100].find((v) => top / v <= 5) || 200, svg = h("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "Bytes per cycle by data size. The table below has the numbers." });
    for (let v = 0; v <= top; v += step) svg.append(h("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: "var(--grid)" }), h("text", { x: L - 8, y: y(v) + 4, "text-anchor": "end" }, v));
    for (let e = Math.ceil(x0); e <= x1; e += 2) svg.append(h("text", { x: x(2 ** e), y: H - 10, "text-anchor": "middle" }, size(2 ** e)));
    for (const [b, name] of [[m.l1d, "L1"], [m.l2, "L2"]]) if (b && Math.log2(b) > x0 && Math.log2(b) < x1) svg.append(h("line", { x1: x(b), x2: x(b), y1: T, y2: H - B, stroke: "var(--muted)", "stroke-dasharray": "2 4" }), h("text", { x: x(b) + 4, y: T + 8 }, `${name} ${size(b)}`));
    const ends = got.map((s) => y(S.sweep[s.id].points.at(-1).bytes_per_cycle));
    got.forEach((s, i) => {
      const pts = S.sweep[s.id].points, color = s.id === "arm" ? "var(--s1)" : "var(--s2)";
      svg.append(h("path", { d: pts.map((p, j) => `${j ? "L" : "M"}${x(p.bytes)},${y(p.bytes_per_cycle)}`).join(""), fill: "none", stroke: color, "stroke-width": 2, "stroke-dasharray": s.id === "x86" ? "6 4" : null }));
      let ty = ends[i] + 4;
      if (ends.length > 1 && Math.abs(ends[0] - ends[1]) < 14) ty = Math.min(H - B, (ends[0] + ends[1]) / 2 + 4 + (ends[i] < ends[1 - i] || (ends[i] === ends[1 - i] && !i) ? -7 : 7));
      svg.append(h("text", { class: "k", x: W - R + 8, y: ty }, s.name));
      for (const p of pts) svg.append(h("circle", { cx: x(p.bytes), cy: y(p.bytes_per_cycle), r: 4, fill: p.pcore ? color : "var(--bg)", stroke: p.pcore ? "var(--bg)" : color, "stroke-width": 2 }),
        h("circle", { cx: x(p.bytes), cy: y(p.bytes_per_cycle), r: 13, fill: "transparent", onmousemove: (e) => tip(e, `${s.name}, ${size(p.bytes)}: ${num(p.bytes_per_cycle)} bytes per cycle (n = ${p.n.toLocaleString("en-US")})${p.pcore ? "" : ". Ran partly on efficiency cores"}`), onmouseleave: () => tip() }));
    });
    body.push(h("div", { class: "chart" }, h("div", { class: "legend" }, h("span", {}, "Bytes of data per cycle"), got.map((s) => h("span", {}, h("i", { class: s.id === "x86" ? "dash" : "", style: `border-color:var(--${s.id === "arm" ? "s1" : "s2"})` }), s.name, " ", kind(S.sweep[s.id].kind))), all.some((p) => !p.pcore) && h("span", { class: "muted" }, "Hollow points ran partly on efficiency cores")), svg));
    const sizes = [...new Set(all.map((p) => p.bytes))].sort((a, b) => a - b), at = (s, b) => S.sweep[s.id].points.find((p) => p.bytes === b);
    body.push(h("div", { class: "wrap" }, h("table", { class: "t" }, h("thead", {}, h("tr", {}, h("th", {}, "Data"), h("th", {}, "n"), got.flatMap((s) => [h("th", {}, `${s.name}, bytes per cycle`), h("th", {}, "Core")]))),
      h("tbody", {}, sizes.map((b) => h("tr", {}, h("td", {}, size(b)), h("td", {}, (got.map((s) => at(s, b)).find(Boolean) || {}).n?.toLocaleString("en-US")), got.flatMap((s) => { const p = at(s, b); return [h("td", {}, p ? num(p.bytes_per_cycle) : "–"), h("td", {}, p ? (p.pcore ? "Performance" : "Mixed") : "–")]; })))))));
    return { tools, body };
  }

  function modelView() {
    if (py()) return { body: h("div", { class: "empty" }, h("b", {}, "Nothing to model"), "Python makes no machine code from your source. The processor runs the interpreter's own: turn on Processor instructions above a listing to see it.") };
    if (!S.state.mca) return { body: h("div", { class: "empty" }, h("b", {}, "llvm-mca isn't installed"), "It comes with Homebrew's llvm: brew install llvm.") };
    return { body: h("div", { class: "two" }, both.map((s) => {
      const pick = h("select", { class: "field", "aria-label": s.name + " CPU model", onchange: async (e) => { s.cpu = e.target.value; keep(s); await model(s); draw(); } }, S.state.models[s.arch].map((m) => h("option", { value: m.id, selected: m.id === s.cpu }, m.label)));
      const head = h("div", { class: "strip" }, h("b", {}, s.name), pick, kind("modelled"));
      const m = s.model;
      if (!m) return h("div", {}, head, h("div", { class: s.modelError ? "error" : "empty" }, s.modelError || (s.busy ? "Modelling…" : "This build has no loop to model.")));
      const top = Math.max(...m.ports.map((p) => p.use), 0.01), out = [head];
      if (s.target === "arm-native" && s.cpu !== "apple-m3") out.push(h("p", { class: "note" }, `Why ${m.cpu.label} and not this Mac: LLVM has no timing table for Apple's cores, so it can only model another ARM chip. For this Mac see Overview, which is measured, and Cycle by cycle.`));
      if (m.cpu.warn) out.push(h("p", { class: "note", style: "color:var(--warn)" }, m.cpu.warn));
      out.push(h("table", { class: "t" }, h("tbody", {}, h("tr", { class: "lead" }, h("td", {}, "Cycles per loop iteration"), h("td", {}, num(m.cycles))),
        h("tr", {}, h("td", {}, "Instructions per cycle"), h("td", {}, num(m.ipc))), h("tr", {}, h("td", {}, "Micro-ops per iteration"), h("td", {}, `${m.uops} of ${m.width} a cycle`)))),
      h("p", { class: "note" }, h("b", { style: "color:var(--fg)" }, "Limit: "), m.limit.text),
      h("p", { class: "note" }, "Cycles each port is busy per iteration"),
      h("div", { class: "bars" }, m.ports.flatMap((p) => [h("span", { class: "code" }, p.name), h("div", { class: "bar " + (s.id === "x86" ? "x86" : ""), style: `width:${(p.use / top) * 100}%` }), h("span", {}, num(p.use))])));
      if (m.timeline.length) {
        const start = Math.max(0, Math.min(...m.timeline.map((t) => t.dispatched))), end = Math.min(start + 70, Math.max(...m.timeline.map((t) => t.retired)));
        out.push(h("p", { class: "note" }, "Timeline of the first iterations: grey waits, solid runs, pale is done and waits to retire"),
          h("div", { class: "tl" }, h("table", {}, h("tbody", {}, m.timeline.filter((t) => t.dispatched <= end).slice(0, 60).map((t) => {
            const r = s.built.rows[t.row], row = h("tr", {}, h("td", { title: r.text.replace("\t", " ") }, `${t.iteration + 1}  ${r.text.replace("\t", " ").slice(0, 30)}`));
            for (let c = start; c <= end; c++) row.append(h("td", { class: c >= t.dispatched && c < t.issued ? "w" : c >= t.issued && c < Math.max(t.executed, t.issued + 1) ? "e" : c >= t.executed && c <= t.retired ? "d" : "" }));
            if (r.line) row.addEventListener("mouseenter", () => point(r.line));
            return row;
          })))));
      }
      out.push(h("p", { class: "note" }, `llvm-mca, with LLVM's ${m.cpu.table} table. It assumes every load hits the first cache and every branch is predicted. ${m.note}`));
      return h("div", {}, out);
    })) };
  }

  /* What the interpreter did: how often each instruction ran, and the faster form Python rewrote it into. */
  function interpreter() {
    if (!both.some((s) => s.run)) return { body: h("div", { class: "empty" }, h("b", {}, "Not run yet"), "After a run, this shows how often each bytecode instruction ran and which ones Python rewrote into faster forms.") };
    return { body: h("div", { class: "two" }, both.map((s) => {
      const p = s.run && s.run.python;
      if (!p) return h("div", {}, h("div", { class: "strip" }, h("b", {}, s.name)), h("div", { class: live(s, s.runError) ? "error" : "empty" }, live(s, s.runError) || "Not run yet."));
      const rows = s.built.rows.filter((r) => r.text && p.counts[r.in]?.[r.at]).sort((a, b) => p.counts[b.in][b.at] - p.counts[a.in][a.at] || 0);
      return h("div", {}, h("div", { class: "strip" }, h("b", {}, `${s.name}, Python ${p.version}`), `${num(p.per_element)} instructions per element, counted at n = ${p.traced}`),
        h("table", { class: "t left" }, h("thead", {}, h("tr", {}, ["Line", "Instruction", "Times", "Became", ...(steps(s) ? ["Processor instructions"] : [])].map((x) => h("th", {}, x)))), h("tbody", {}, rows.slice(0, 80).map((r) => h("tr", { onmouseenter: () => point(r.line) },
          h("td", {}, r.line || ""), h("td", { class: "code" }, r.text.replace("\t", " ")), h("td", {}, p.counts[r.in][r.at].toLocaleString("en-US")), h("td", { class: "code" }, p.special?.[r.in]?.[r.at] || ""), steps(s) && h("td", {}, ((o) => (o ? num(o.instructions / o.times, 0) : "–"))(steps(s).ops[r.in]?.[r.at])))))),
        h("p", { class: "note" }, p.special ? "“Became” is the form Python had switched to by the end of the timed run." : `Python ${p.version} doesn't rewrite its instructions. That came with 3.11.`));
    })) };
  }

  function vec() {
    if (py()) return interpreter();
    return { body: h("div", { class: "two" }, both.map((s) => {
      const list = (s.built && s.built.remarks) || [];
      return h("div", {}, h("div", { class: "strip" }, h("b", {}, s.name), list.length ? "What the compiler reported" : ""), list.length
        ? h("table", { class: "t left" }, h("thead", {}, h("tr", {}, h("th", {}, "Line"), h("th", {}, "Result"), h("th", {}, "Remark"))), h("tbody", {}, list.map((r) => h("tr", { onmouseenter: () => point(r.line) }, h("td", {}, r.line), h("td", {}, { done: "Done", missed: "Missed", why: "Reason" }[r.state]), h("td", { style: "overflow-wrap:anywhere" }, r.text)))))
        : h("div", { class: "empty" }, h("b", {}, "Nothing reported"), "The compiler said nothing about vectorizing this source at these flags. At -O0 and -O1 it doesn't try."));
    })) };
  }

  function check() {
    const words = (c) => (!c ? "–" : c.same ? "The same, bit for bit" : c.max == null ? "One has a number that isn't finite" : `Largest relative difference ${c.max.toExponential(1)}, at ${c.buffer}[${c.index}]`);
    if (!both.some((s) => s.run)) return { body: h("div", { class: "empty" }, h("b", {}, "Not run yet"), "After a run, this compares the kernel's output with reference() in your source, and ARM's output with x86's.") };
    const rows = both.filter((s) => s.run).map((s) => { const r = s.run.reference; return h("tr", {}, h("td", {}, `${s.name} against reference()`), h("td", {}, r ? (r.ok ? "Pass" : "Fail") : "No reference"), h("td", {}, r ? `${words(r)}. Allowed: ${r.tolerance}` : "Add void reference(…) with the same parameters.")); });
    for (const s of both) if (s.run?.native) rows.push(h("tr", {}, h("td", {}, `${s.name} against this Mac's own run`), h("td", {}, s.run.native.ok ? "Pass" : "Fail"), h("td", {}, `${words(s.run.native)}. Allowed: ${s.run.native.tolerance}`)));
    const x = both.every((s) => s.run) && SIDES.x86.run.agrees?.[target(SIDES.arm)];
    if (x) rows.push(h("tr", {}, h("td", {}, SIDES.x86.name + " against ARM"), h("td", {}, x.same ? "Same" : "Differs"), h("td", {}, words(x))));
    return { body: h("table", { class: "t left" }, h("thead", {}, h("tr", {}, h("th", {}, "Check"), h("th", {}, "Result"), h("th", {}, "Detail"))), h("tbody", {}, rows)) };
  }

  /* ---------------- one kernel over many chips (across.js). A chip's name there puts its build above. */
  const chips = KXAcross({ fn: () => S.fn || "", source: () => S.ed.getValue(), lang: () => $("lang").value, draw: () => S.tab === "across" && draw(), chips: () => Object.values(S.state.targets).filter((t) => t.chip && !t.same_as).length,
    show: (id) => { const s = S.state.targets[id].arch === "arm64" ? SIDES.arm : SIDES.x86; s.compiler = "clang"; aim(s, id); keep(s); build(s); } });

  /* ---------------- compiler steps: every form of one side's build, in place of the listings (lower.js) */
  const L = { side: null, of: null, seq: 0, place: null, home: "" };
  function enter(s, place) {
    if (!L.side) history.pushState(null, "", location.href);         // so the browser's Back comes back here
    L.side = s; L.of = null; L.place = place || null;
    $("main").hidden = true; $("lower").hidden = false;
    return forms();
  }
  function leave(stay) {
    if (!L.side) return;
    L.side = null; L.seq++;
    $("lower").hidden = true; $("main").hidden = false;
    if (!stay) history.pushState(null, "", location.pathname + (L.home ? "#" + L.home : ""));
  }
  const view = KXLower.mount($("lower"), { onClose: () => leave(), onPlace: address, controls: h("span", { id: "lowerside", class: "strip", style: "border:0;padding:0" }) });
  function sides() {
    $("lowerside").replaceChildren(h("span", { class: "lw-seg", role: "group", "aria-label": "Side" }, both.map((s) => h("button", { "aria-pressed": String(s === L.side), onclick: () => enter(s) }, s.name))), ...pickers(L.side));
  }
  /* Ask for the document again when the source or a setting isn't the one it was made from. */
  async function forms() {
    const s = L.side;
    if (!s || L.of === key(s)) return;
    const seq = ++L.seq, of = L.of = key(s);
    s.controls = null; frame(s); if (s.built) list(s);               // a setting changed here shows there too
    sides(); view.wait(py() ? "Compiling, and running it once to record what the processor does…" : "Compiling, and writing down every step…");
    try {
      const example = S.state.examples.find((x) => x.source === S.ed.getValue()), name = example?.name || S.name;
      if (example) L.from = { example: example.name };
      else if (L.from?.text !== S.ed.getValue()) L.from = { d: (await call("draft", { source: S.ed.getValue(), name: name || (py() ? "kernel.py" : $("lang").value === "c" ? "kernel.c" : "kernel.cpp") })).id, text: S.ed.getValue() };
      const doc = await call("lower", { ...args(s), name });
      if (seq === L.seq) view.show(doc, L.place);
    } catch (e) { if (seq === L.seq) view.fail(e.message); }
    if (seq === L.seq) L.place = null;
  }
  /* The address of what is shown: the source, the side with its settings, and the place in it. */
  function address(place) {
    const s = L.side, q = new URLSearchParams(L.from.d ? { d: L.from.d } : { example: L.from.example, lang: $("lang").value });
    q.set("lower", s.id);
    for (const [k, v] of Object.entries(py() ? { compiler: s.python } : { target: s.target, compiler: s.compiler, flags: s.flags })) q.set(k, v);
    history.replaceState(null, "", "#" + q + "&" + KXLower.query(place));
  }

  /* ---------------- layout, keys, start */
  const lay = Object.assign({ a: .34, b: .67, top: .58 }, store.get("layout", {}));
  const apply = () => {
    const c = $("cols").style, m = $("main").style;
    c.setProperty("--a", lay.a + "fr"); c.setProperty("--b", Math.max(.08, lay.b - lay.a) + "fr"); c.setProperty("--c", 1 - lay.b + "fr");
    m.setProperty("--top", lay.top + "fr"); m.setProperty("--bottom", 1 - lay.top + "fr"); store.set("layout", lay);
  };
  KX.splitter($("s1"), { get: () => lay.a, set: (v) => { lay.a = Math.min(v, lay.b - .1); apply(); } });
  KX.splitter($("s2"), { get: () => lay.b, set: (v) => { lay.b = Math.max(v, lay.a + .1); apply(); } });
  KX.splitter($("s3"), { row: true, get: () => lay.top, set: (v) => { lay.top = v; apply(); } });

  const fatal = (e) => { $("editor").querySelector(":scope > .empty")?.remove(); $("out").replaceChildren(h("div", { class: "error" }, e.message || "The editor didn't load. Reload the page.")); };
  try { S.state = await call("state"); } catch (e) { return fatal(e); }
  let timer;
  try {
    S.ed = await KX.editor($("editor"), { onChange: () => { const own = S.state.examples.find((x) => x.name === $("example").value); if (own && own.source !== S.ed.getValue()) $("example").value = ""; clearTimeout(timer); timer = setTimeout(() => build(), 700); }, onLine: (l) => point(l) });
  } catch (e) { return fatal(e); }
  S.marks = S.ed.createDecorationsCollection();
  $("build").disabled = $("run").disabled = false;

  const examples = S.state.examples;
  $("example").append(h("option", { value: "" }, "Your source"), ...examples.map((x) => h("option", { value: x.name }, x.name)));
  function speak() {
    monaco.editor.setModelLanguage(S.ed.getModel(), { "c++": "kx-cpp", python: "kx-py" }[$("lang").value] || "kx-c");
    $("tab-vec").textContent = py() ? "Interpreter" : "Vectorization";
  }
  function load(text, lang, example, name, fn = "") {
    S.name = name || example || ""; S.fn = fn; S.names = [];
    $("example").value = example || ""; $("lang").value = lang || "c";
    speak();
    for (const s of both) Object.assign(s, { built: null, run: null, runError: null, steps: null, stepsError: null, opened: null, model: null, picked: false, loop: 0 });
    S.sweep = {}; S.sweepError = {};
    S.ed.setValue(text); clearTimeout(timer);
    return build();
  }
  $("example").onchange = (e) => { L.home = ""; const x = examples.find((y) => y.name === e.target.value); if (x) load(x.source, x.lang, x.name); };
  $("lang").onchange = () => { for (const s of both) Object.assign(s, { built: null, run: null, runError: null, steps: null, stepsError: null, opened: null, model: null, error: null, picked: false, loop: 0 }); S.sweep = {}; S.sweepError = {}; speak(); build(); };
  $("function").onchange = (e) => { S.fn = e.target.value; for (const s of both) s.picked = false; build(); };
  $("build").onclick = () => build(); $("run").onclick = run;
  const pickTab = KX.tabs($("tabs"), TABS, (id) => { S.tab = id; draw(); }, "tab");
  const about = () => {
    const m = S.state.machine;
    $("about").replaceChildren(h("div", { class: "help" }, h("h2", {}, "CPU"), h("p", {}, "Paste any C or C++ function. If the file has several, choose one above the source. Numbers and buffers it needs are made up and listed under the source; a //@ line sets one yourself. It is built for ARM and x86, and its assembly sits beside the source. Point at a line to see its instructions on both."),
      h("h3", {}, "Compiler steps"), h("p", {}, "Above each listing, Compiler steps shows every form the source takes on the way to the processor, such as LLVM IR, and what each pass changed."),
      h("h3", {}, "Where the numbers come from"), h("dl", {}, h("dt", {}, kind("measured")), h("dd", {}, `Counted by this ${m.cpu} while the ARM build ran on it.`), h("dt", {}, kind("translated")), h("dd", {}, "Counted while Rosetta 2 ran the x86 build. These are ARM cycles of translated code. They aren't an x86 chip's speed."), h("dt", {}, kind("modelled")), h("dd", {}, "Estimated by llvm-mca for a named CPU. Nothing ran."), h("dt", {}, kind("simulated")), h("dd", {}, "Run by Bochs or QEMU, for chips this Mac can't run code for. It shows that the result is right and how many instructions ran, never how fast.")),
      h("h3", {}, "Close up"), h("p", {}, "Cycle by cycle shows what each instruction of a loop waited for, and what limits the loop. For an Apple M3 it draws the inside of the core, from the front end to retirement, with every slot of every cycle accounted for. Memory map records every load and store of one call: its steps, the lines it shares and how soon it comes back to them. Cache levels draws a chip's caches and sends that call through them: what each level found, and why the rest missed."),
      h("h3", {}, "The //@ lines"), h("p", {}, "Set the size with //@ n = 4096, a buffer's length with //@ A = n*n, and the work with //@ flops = 2*n. Add void reference(…) to check the output. In Python they are #@ lines, and they also give each buffer its type: #@ x: f32[n], and #@ out y: f32[n] for a result."),
      h("h3", {}, "Instructions"), h("p", {}, "Click an instruction's name in a listing to look it up in the ", h("a", { href: "/atlas/", target: "isa" }, "instruction atlas"), ": its forms, its bits, and how long it takes. From the keyboard, ⌘K lists the ones on the current source line."),
      h("h3", {}, "Keys"), h("dl", {}, [["⌘↵", "Build"], ["Esc", "Leave the compiler steps"], ["⇧⌘↵", "Run both"], ["⌘K", "Commands"], ["1 to 9", "Results tabs"], ["?", "This help"]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("form", { method: "dialog", style: "margin-top:16px;text-align:right" }, h("button", { class: "btn" }, "Close"))));
    $("about").showModal();
  };
  $("help").onclick = about;
  const kindOf = (s) => (py() ? "python" : S.state.compilers[s.compiler].kind);
  const open = KX.palette(() => [...(L.side ? [...view.commands(), ["Back to the listings", () => leave(), "esc"], ...both.filter((s) => s !== L.side).map((s) => [`Show ${s.name}'s compiler steps`, () => enter(s)])]
    : both.flatMap((s) => [[`Show ${s.name}'s compiler steps`, () => enter(s)], ...S.state.forms[kindOf(s)].map(([form, title]) => [`Show ${title} for ${s.name}`, () => enter(s, { form })])])), ["Build", () => build(), "⌘↵"], ["Run both", run, "⇧⌘↵"], ["Sweep the caches", () => { leave(); pickTab("sweep"); sweep(); }], ...TABS.map(([id, l], i) => ["Show " + $("tab-" + id).textContent, () => { leave(); pickTab(id); }, String(i + 1)]),
    ...(py() ? [] : [["Compare all the chips", () => { leave(); pickTab("across"); chips.compare(); }]]), ...(py() ? [["Record processor instructions", () => { S.deep = true; store.set("deep", true); record(); }]] : []),
    ...examples.map((x) => ["Open example " + x.name, () => load(x.source, x.lang, x.name)]), ["Switch light and dark", KX.flip], ["Reset the layout", () => { Object.assign(lay, { a: .34, b: .67, top: .58 }); apply(); }],
    ["Look up an instruction", () => window.open("/atlas/", "isa")], ...both.flatMap((s) => [...new Set(((!py() && s.built && s.built.rows) || []).filter((r) => r.text && S.line && r.line === S.line).map((r) => r.text))].slice(0, 12).map((t) => [`Look up ${s.name} ${t.replace("\t", " ")}`, () => window.open(atlas(s, t), "isa"), "line " + S.line])),
    ["Help", about, "?"]]);
  $("commands").onclick = open;
  KX.keys({ "mod+enter": () => build(), "mod+shift+enter": run, "mod+k": open, "?": about, "shift+?": about, ...Object.fromEntries(TABS.map(([id], i) => [String(i + 1), () => L.side || pickTab(id)])) });

  async function start() {
    const q = new URLSearchParams(location.hash.slice(1)), id = q.get("d"), saved = store.get("source"), example = examples.find((x) => x.name === q.get("example"));
    const s = SIDES[q.get("lower")];
    if (!s) { L.home = id ? "d=" + id : ""; leave(true); }
    else if (q.get("compiler")) {                // a link says what it was built with
      if (q.get("compiler") in S.state.python.compilers) s.python = q.get("compiler");
      if (q.get("compiler") in S.state.compilers) s.compiler = q.get("compiler");
      if (s.archs.includes(S.state.targets[q.get("target")]?.arch)) aim(s, q.get("target"));
      if (q.has("flags")) s.flags = q.get("flags");
      s.controls = null;
    }
    const there = () => { if (s) { L.side = L.side || s; enter(s, KXLower.place(q)); } };
    if (id) try {
      const d = await call("drafted", { id }), fn = q.get("fn") || ""; L.from = { d: id, text: d.source };
      if (TABS.some(([t]) => t === q.get("tab"))) pickTab(q.get("tab"));
      const done = S.ed.getValue() === d.source && (S.fn || "") === fn ? build() : load(d.source, d.lang, "", d.name, fn); there(); return done;
    } catch (e) { fatal(e); }
    if (example) { const done = S.ed.getValue() === example.source ? build() : load(example.source, q.get("lang") || example.lang, example.name); there(); return done; }
    if (S.name != null && !s) return null;       // back from the steps: the source is still here
    if (saved && saved.text) { const done = load(saved.text, saved.lang, saved.example); there(); return done; }
    return load(examples.find((x) => x.name === "saxpy.c").source, "c", "saxpy.c");
  }
  window.addEventListener("hashchange", start);
  window.addEventListener("popstate", () => { if (!location.hash) start(); });
  window.addEventListener("keydown", (e) => { if (e.key === "Escape" && L.side && !document.querySelector("dialog[open]") && !e.target.closest("select")) leave(); });
  await start();
})();
