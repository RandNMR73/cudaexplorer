/* app.js: the AMD GPU explorer. An OpenCL C or HIP kernel beside its AMD assembly, with the registers it needs, how many waves fit, and what
   each wait instruction waits for. Those numbers are the compiler's. The Run tab's are counts from AMD's emulator; nothing here runs on a GPU. */
"use strict";
(async () => {
  const { $, h, call, store, size } = KX;
  KX.theme();
  const S = { state: null, ed: null, marks: null, built: null, seq: 0, busy: false, tab: "regs", op: null, find: "", only: "all", isa: null, name: null };
  const args = () => ({ source: S.ed.getValue(), lang: $("lang").value, chip: $("chip").value, flags: $("flags").value.trim() });
  const base = (op) => op.replace(/_(e32|e64|dpp|dpp8|sdwa|e64_dpp|e64_dpp8)$/, "");
  const many = (n, one, more) => `${n.toLocaleString("en-US")} ${n === 1 ? one : more || one + "s"}`;

  /* ---------------- build */
  async function build() {
    const seq = ++S.seq, a = args();
    store.set("amd.source", { text: a.source, lang: a.lang, example: $("example").value });
    store.set("amd.setup", { chip: a.chip, flags: a.flags });
    S.busy = true; S.error = null; frame(); if (!S.built) draw();
    try {
      const got = await call("compile", a);
      if (seq !== S.seq) return;
      S.problems = got.problems; S.stale = !got.ok && !!S.built;
      if (got.ok) S.built = got;
    } catch (e) { if (seq !== S.seq) return; S.error = e.message; S.problems = []; S.stale = !!S.built; }
    S.busy = false; frame(); list(); problems(); draw();
    if (L.on) forms();
  }
  function frame() {
    $("flags").classList.toggle("bad", /isn't allowed/.test(S.error || ""));
    document.querySelector(".busy")?.remove();
    if (S.busy) $("listing").parentElement.prepend(h("div", { class: "busy", role: "status", "aria-label": "Building" }));
    const b = S.built, bytes = b ? b.functions.reduce((n, f) => n + (f.bytes || 0), 0) : 0;
    $("listinfo").textContent = b ? (S.stale ? "From the last build that worked. " : "") + many(b.rows.filter((r) => r.text).length, "instruction") + (bytes ? `, ${size(bytes)}` : "") : "";
  }
  function list() {
    const host = $("listing");
    $("warn").replaceChildren(); S.list = null;
    if (S.error && !S.built) return host.replaceChildren(h("div", { class: "error" }, S.error));
    if (!S.built) return host.replaceChildren(h("div", { class: "empty" }, h("b", {}, "No assembly yet"), "Fix the errors under the source and it appears here."));
    const fns = S.built.functions, was = $("kernel").value;
    $("kernel").replaceChildren(h("option", { value: "" }, "Every function"), ...fns.map((f) => h("option", { value: f.id }, f.name)));
    $("kernel").value = fns.some((f) => f.id === was) ? was : "";
    const f = fns.find((x) => x.id === $("kernel").value), from = S.from = f ? f.start : 0, to = f ? f.end : S.built.rows.length;
    const inner = S.built.loops.filter(([a, b]) => !S.built.loops.some(([c, d]) => (c > a && d <= b) || (c >= a && d < b)));
    S.list = KX.listing(host, { rows: S.built.rows.slice(from, to), functions: fns.filter((x) => x.start >= from && x.end <= to).map((x) => ({ ...x, start: x.start - from })), onLine: (l) => point(l, true),
      inside: (i) => inner.some(([a, b]) => i + from >= a && i + from <= b),
      onRow: (i) => { const r = S.built.rows[i + from]; if (!r.text) return; S.op = base(r.op); S.row = r; waited(r); if (r.line) S.ed.revealLineInCenterIfOutsideViewport(r.line); if (S.tab === "isa") draw(); if (S.tab === "issue") { I.row = i + from; I.part = null; draw(); } } });
    if (S.error) host.prepend(h("div", { class: "error" }, S.error));
    if (S.built.missing.length) $("warn").replaceChildren(h("p", { class: "note" }, h("span", { class: "lv error" }, "Can't link"), `Nothing here defines ${S.built.missing.join(", ")}. AMD's device library may, but it comes with ROCm. The functions in gpu.h need no library.`));
    S.list.mark(S.line); counted();
  }
  /* How often each instruction ran, beside it, while the emulator's run is of this very build. */
  function counted() {
    document.querySelectorAll("#listing .ran").forEach((e) => e.remove());
    if (!R.got || !S.built || S.stale || R.of !== JSON.stringify({ ...args(), kernel: R.got.kernel })) return;
    for (const [i, a] of Object.entries(R.got.at)) {
      const row = S.list.row(i - S.from), on = a.lanes / a.runs / R.got.wave_size;
      row?.lastChild.append(h("span", { class: "flag quiet ran", title: "How often waves ran it in the emulator" }, `ran ${a.runs.toLocaleString("en-US")}` + (on < .995 && S.built.rows[i].op[0] !== "s" ? `, ${as(on)} of lanes` : "")));
    }
  }
  /* A wait: mark the instructions whose results it holds the wave for. */
  function waited(r) {
    document.querySelectorAll(".cur2").forEach((e) => e.classList.remove("cur2"));
    (r.waits || []).forEach((i) => S.list.row(i - S.from)?.classList.add("cur2"));
  }
  function point(line, fromList) {
    S.line = line; S.list?.mark(line, !fromList);
    S.marks.set(line ? [{ range: new monaco.Range(line, 1, line, 1), options: { isWholeLine: true, className: "srcline" } }] : []);
  }
  function go(i) {
    const f = S.built.functions.find((x) => i >= x.start && i < x.end);
    if ($("kernel").value && $("kernel").value !== f?.id) { $("kernel").value = ""; list(); }
    S.list.row(i - S.from).scrollIntoView({ block: "center" });
    const r = S.built.rows[i];
    waited(r); if (r.line) { point(r.line, true); S.ed.revealLineInCenterIfOutsideViewport(r.line); }
  }
  function problems() {
    const all = (S.problems || []).slice().sort((a, b) => a.level.localeCompare(b.level) || a.line - b.line);
    $("problems").replaceChildren(...all.map((p) => h("button", { onclick: () => { S.ed.setPosition({ lineNumber: p.line, column: p.col }); S.ed.revealLineInCenter(p.line); S.ed.focus(); } },
      h("span", { class: "lv " + p.level }, p.level === "error" ? "Error" : "Warning"), `Line ${p.line}: ${p.text}`)));
    monaco.editor.setModelMarkers(S.ed.getModel(), "build", all.map((p) => ({ startLineNumber: p.line, endLineNumber: p.line, startColumn: p.col, endColumn: p.col + 1, message: p.text, severity: p.level === "error" ? 8 : 4 })));
  }

  /* ---------------- results */
  const TABS = [["regs", "Registers and waves"], ["waits", "Waits"], ["mix", "Instruction mix"], ["isa", "All instructions"], ["run", "Run"], ["waves", "Waves"], ["memory", "Memory"], ["caches", "Caches"], ["issue", "Issue"]];
  const nothing = () => ({ body: h("div", { class: "empty" }, h("b", {}, S.busy ? "Building…" : "No build yet"), S.busy ? "" : "Fix the errors under the source first.") });
  const shown = () => S.built.kernels.filter((k) => !$("kernel").value || k.name === $("kernel").value);
  const from = () => h("span", { class: "muted" }, "From the compiler. Nothing ran.");
  function draw() {
    if (!S.state) return;
    const view = S.tab === "isa" ? isa() : S.tab === "waves" && T.path ? waves() : S.built ? { regs, waits, mix, run, waves, memory, caches, issue }[S.tab]() : nothing();
    $("tabtools").replaceChildren(...(view.tools || []));
    $("out").replaceChildren(...[].concat(view.body));
  }

  function regs() {
    const all = shown();
    if (!all.length) return { body: h("div", { class: "empty" }, h("b", {}, "No kernel here"), "Choose a kernel above the assembly.") };
    return { tools: [from()], body: all.map((k) => {
      const facts = [["Waves on a SIMD", k.waves == null || k.dynamic ? "Not known" : `${k.waves} of ${k.most}`], ["Vector registers", k.vgprs], ...(k.agprs ? [["Matrix registers", `${k.agprs} of them`]] : []), ["Scalar registers", k.sgprs], ["Lanes in a wave", k.wave],
        ["Local memory", `${size(k.lds)} a work-group`], ["Scratch memory", `${size(k.scratch)} a lane`], ...(k.vgpr_spills + k.sgpr_spills ? [["Registers kept in memory", `${k.vgpr_spills} vector, ${k.sgpr_spills} scalar`]] : []), ["Arguments", size(k.kernarg)], ["Largest work-group", many(k.group, "work-item")]];
      const here = k.table.findIndex(([n]) => k.vgprs <= n);
      return h("div", { class: "regs" }, h("div", {}, h("h3", {}, k.name), h("table", { class: "t" }, h("tbody", {}, facts.map(([n, v], i) => h("tr", { class: i ? null : "lead" }, h("td", {}, n), h("td", {}, v)))))),
        h("div", {}, h("h3", {}, "Waves that fit, by vector registers"), h("div", { class: "bars" }, k.table.flatMap(([n, w], i) => [h("span", { class: i === here ? "on" : null }, i ? `${k.table[i - 1][0] + 1} to ${n}` : `Up to ${n}`),
          h("span", { class: "bar " + (i === here ? "here" : "off"), style: `width:${100 * w / k.most}%` }), h("span", { class: i === here ? "on" : null }, i === here ? `${w}, this kernel` : w)])),
          h("p", { class: "note" }, h("b", {}, k.limited_by), ` These are for ${S.state.chips[S.built.chip].label}, as the compiler counts them. More waves hide more waiting for memory.`)));
    }) };
  }

  function waits() {
    const rows = S.built.rows, k = $("kernel").value, f = S.built.functions.find((x) => x.id === k);
    const got = rows.map((r, i) => [r, i]).filter(([r, i]) => r.waits && (!f || (i >= f.start && i < f.end)));
    if (!got.length) return { body: h("div", { class: "empty" }, h("b", {}, "No waits"), "Nothing here waits for memory.") };
    return { tools: [from()], body: h("div", { class: "wrap" }, h("table", { class: "t left" }, h("thead", {}, h("tr", {}, ["Wait", "Line", "Holds the wave until these are done"].map((t) => h("th", {}, t)))),
      h("tbody", {}, got.map(([r, i]) => h("tr", { tabindex: 0, onclick: () => go(i), onkeydown: (e) => { if (e.key === "Enter") go(i); } }, h("td", { class: "code" }, r.text.replace("\t", " ")), h("td", {}, r.line || ""),
        h("td", {}, h("span", { class: "code" }, r.waits.map((w) => rows[w].op + (rows[w].line ? ` (line ${rows[w].line})` : "")).join(", ")), r.also && h("span", { class: "muted" }, (r.waits.length ? ", and work" : "Work") + " begun on another path to here"))))))) };
  }

  function mix() {
    const all = shown();
    return { tools: [from()], body: all.map((k) => {
      const rows = Object.entries(k.kinds).sort((a, b) => b[1] - a[1]), top = rows[0]?.[1] || 1;
      return h("div", { class: "mix" }, h("h3", {}, k.name), h("div", { class: "bars" }, rows.flatMap(([id, n]) => [h("span", {}, S.state.kinds[id]), h("span", { class: "bar", style: `width:${100 * n / top}%` }), h("span", {}, n)])));
    }).concat(h("p", { class: "note" }, "Counted in the assembly. An instruction in a loop counts once, however often it runs.")) };
  }

  /* ---------------- the emulator: what the kernel does, never how long it takes */
  const R = { got: null, of: null, busy: false, error: null, inputs: {}, seq: 0 };
  const chosen = () => $("kernel").value && shown().length ? $("kernel").value : S.built.kernels[0]?.name || "";
  const as = (n) => `${(100 * n).toFixed(n && n < .1 ? 1 : 0)}%`;
  async function go_run() {
    if (R.busy || !S.built || S.state.needs.length) return;
    const a = { ...args(), kernel: chosen() }, seq = ++R.seq, inputs = Object.fromEntries(Object.entries(R.inputs[a.kernel] || {}).filter(([, v]) => v.trim()));
    R.busy = true; R.error = null; draw();
    try { const got = await call("run", { ...a, inputs }); if (seq === R.seq) { R.got = got; R.of = JSON.stringify(a); } }
    catch (e) { if (seq === R.seq) { R.error = e.message; R.got = null; } }
    R.busy = false; counted(); if (S.tab === "run") draw();
  }
  function run() {
    const name = chosen(), k = S.built.kernels.find((x) => x.name === name);
    if (!k) return { body: h("div", { class: "empty" }, h("b", {}, "No kernel here"), "Choose a kernel above the assembly.") };
    if (S.state.needs.length) return { body: h("div", { class: "empty" }, h("b", {}, "The emulator isn't set up"), `This needs ${S.state.needs.join(", and ")}. Then reload.`) };
    const got = R.got && R.got.kernel === name ? R.got : null, mine = R.inputs[name] ||= {};
    const tools = [KX.kind("simulated"), " ", h("button", { class: "btn main", id: "run", disabled: R.busy, onclick: go_run }, R.busy ? "Running…" : got || R.error ? "Run again" : "Run")];
    const field = (id, value, title) => h("label", { title }, h("span", {}, id), h("input", { class: "field", value: mine[id] ?? "", placeholder: value, spellcheck: "false", oninput: (e) => { mine[id] = e.target.value; }, onkeydown: (e) => { if (e.key === "Enter" && !e.metaKey) go_run(); } }));
    const ins = got ? h("div", { class: "ins" }, field("grid", got.grid.join("x"), "Work-items, such as 1024 or 64x64"), field("group", got.group.join("x"), "Work-items in a group"),
      got.args.map((a) => field(a.name, String(a.count ?? a.value), a.count ? `${a.type}: how many elements` : a.type))) : null;
    if (R.error) return { tools, body: [h("div", { class: "error" }, R.error), h("p", { class: "note" }, h("button", { class: "btn", onclick: () => { R.inputs[name] = {}; go_run(); } }, "Run with the usual inputs"))] };
    if (!got) return { tools, body: h("div", { class: "empty" }, h("b", {}, R.busy ? "Running in the emulator…" : "Not run yet"), "AMD's emulator, rocjitsu, runs the kernel on made-up numbers. It shows the results and what each line did. It can't tell how long anything takes.") };
    const old = R.of !== JSON.stringify({ ...args(), kernel: name });
    const facts = [["Waves", `${got.waves.toLocaleString("en-US")}, each of ${got.wave_size} lanes`], ["Instructions, all waves", got.instructions.toLocaleString("en-US")], ["Instructions a wave", got.wave_least === got.wave_most ? got.wave_most.toLocaleString("en-US") : `${got.wave_least.toLocaleString("en-US")} to ${got.wave_most.toLocaleString("en-US")}`],
      ["Lanes on in vector instructions", got.lanes_on == null ? "None ran" : as(got.lanes_on)], ["Memory touched", size(got.bytes_touched)]];
    const click = (line, row) => ({ tabindex: 0, onclick: () => (old ? line && point(line) : go(row)), onkeydown: (e) => { if (e.key === "Enter") e.currentTarget.click(); } });
    const say = (level, word, text) => h("p", { class: "note" }, h("span", { class: "lv " + level }, word), text);
    const s = got.stray[0];
    const n = (x) => x.toLocaleString("en-US"), table = (cls, head, rows) => h("div", { class: "wrap" }, h("table", { class: "t " + cls }, head && h("thead", {}, h("tr", {}, head.map((t) => h("th", {}, t)))), h("tbody", {}, rows)));
    const wrote = got.args.filter((a) => a.changed).map((a) => h("tr", {}, h("td", {}, a.name), h("td", { class: "code" }, a.first.map((v) => (Number.isInteger(v) ? v : +v.toPrecision(6))).join(", ") + (a.count > 8 ? ", …" : ""))));
    const lines = got.by_line.map((x) => h("tr", click(x.line, x.row), h("td", {}, x.line || "No line"), h("td", {}, `${n(x.instructions)} (${as(x.share)})`), h("td", {}, x.lanes_on == null ? "" : as(x.lanes_on)),
      h("td", {}, x.bytes ? size(x.bytes) : ""), h("td", {}, x.local ? size(x.local) : "")));
    const left = h("div", {}, h("h3", {}, "What it did"), table("", null, facts.map(([k, v]) => h("tr", {}, h("td", {}, k), h("td", {}, v)))), h("h3", {}, "What it wrote"),
      wrote.length ? table("left", null, wrote) : h("p", { class: "note" }, "Nothing changed in its buffers."));
    const right = h("div", {}, h("h3", {}, "By line"), table("", ["Line", "Instructions", "Lanes on", "Global memory", "Local memory"], lines), got.signs.map((x) => h("p", { class: "note" }, h("b", {}, x.text), " " + x.try)));
    return { tools, body: [ins,
      old && h("p", { class: "note" }, "The source or its settings have changed since this ran."),
      got.problem && say("error", "Stopped", got.problem.text + (got.problem.line ? ` Line ${got.problem.line}.` : "")),
      got.strays > 0 && say("error", "Outside its memory", `${many(got.strays, "access", "accesses")}. The first is a ${s.write ? "write" : "read"} on line ${s.line}, ${n(s.offset)} bytes from the start of ${s.near}. Give a longer buffer, or the kernel has a bug.`),
      ...got.notes.map((x) => h("p", { class: "note" }, x)), h("div", { class: "regs" }, left, right),
      got.unchecked.length > 0 && h("p", { class: "note" }, `Not among the instructions whose results were checked against a real processor: ${got.unchecked.join(", ")}.`),
      h("p", { class: "note" }, "Counted by rocjitsu, AMD's emulator. A line with many instructions isn't always the slow one: the emulator doesn't know how long any of them takes.")].filter(Boolean) };
  }

  /* ---------------- step by step: each wave's instructions in order, and each address */
  const T = { got: null, mem: null, of: null, ask: null, busy: false, error: null, seq: 0, path: "", wave: 0, step: 0, page: null, from: 0, colour: "kind", buffer: null, row: null, view: {}, mview: {}, cache: null, order: "turns", level: null, cacheError: null, cacheBusy: false };
  const GROUPS = [["Vector maths", "--g1", ["valu", "trans", "matrix"]], ["Global memory", "--g2", ["vmem", "smem", "atomic", "scratch"]], ["Local memory", "--g3", ["lds"]], ["Wait", "--g4", ["wait"]], ["Barrier", "--g5", ["sync"]], ["Scalar maths and branches", "--g0", ["salu", "branch", "other"]]];
  const ink = (v) => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const num = (x) => x.toLocaleString("en-US"), PAGE = 200;
  const traced = () => { const a = { ...args(), kernel: chosen() }; return { ...a, inputs: Object.fromEntries(Object.entries(R.inputs[a.kernel] || {}).filter(([, v]) => v.trim())) }; };
  const stale = () => !T.path && T.of !== JSON.stringify(traced());
  const redraw = () => { if (["waves", "memory", "caches", "issue"].includes(S.tab)) draw(); };
  async function go_trace() {
    if (T.busy || (!T.path && (!S.built || S.state.needs.length))) return;
    const ask = T.path ? { recording: T.path } : traced(), seq = ++T.seq;
    Object.assign(T, { busy: true, error: null, view: {}, mview: {}, row: null, cache: null, cacheError: null }); redraw();
    try {
      const got = await call("waves", ask), first = await call("wave", { ...ask, wave: 0, from: 0, count: PAGE });
      const mem = got.source === "simulated" ? await call("memory", { ...ask, buffer: T.buffer }) : null;
      if (seq === T.seq) Object.assign(T, { got, ask, mem, of: JSON.stringify(ask), wave: 0, step: 0, page: first, detail: null });
    } catch (e) { if (seq === T.seq) { T.error = e.message; T.got = T.mem = null; } }
    T.busy = false; redraw();
  }
  const refused = (work) => async (...a) => { try { return await work(...a); } catch (e) { T.error = e.message; redraw(); } };
  const strip = refused(async (view) => { T.view = view; T.got.strip = (await call("waves", { ...T.ask, ...view })).strip; redraw(); });
  const map = refused(async (more) => { T.mem = await call("memory", { ...T.ask, buffer: T.buffer, row: T.row, ...more }); redraw(); });
  /* Go to one step of one wave: load its page if it isn't the one shown, and mark it in the assembly. */
  const choose = refused(async (wave, step) => {
    const most = T.got.waves[wave].steps - 1;
    step = Math.max(0, Math.min(step, most));
    const p = T.page, here = p && p.wave.id === wave && step >= p.from && step < p.from + p.steps.length;
    T.wave = wave; T.step = step; T.detail = null;
    if (!here) { const got = await call("wave", { ...T.ask, wave, from: Math.max(0, Math.min(step - PAGE / 4, most + 1 - PAGE)) | 0, count: PAGE }); if (T.wave !== wave) return; T.page = got; }
    const s = T.page.steps[step - T.page.from];
    if (!T.path && !stale() && s?.row != null && !S.stale) go(s.row);
    redraw();
    if (s?.access) { const got = await call("step", { ...T.ask, wave, step }); if (T.wave === wave && T.step === step) { T.detail = got; redraw(); } }
  });
  /* The tools and notes that both views have, or what to show when there is no trace yet. */
  function trace_top(what) {
    const field = h("input", { class: "field path", id: "recording", value: T.path, placeholder: "Or the path of a recorded ui_output_ folder", "aria-label": "Path of a recorded folder", spellcheck: "false", onkeydown: (e) => { if (e.key === "Enter") { T.path = e.target.value.trim(); go_trace(); } } });
    const tools = [T.got && KX.kind(T.got.source), " ", what === "waves" && field, " ", h("button", { class: "btn main", id: "trace", disabled: T.busy, onclick: () => { T.path = what === "waves" ? $("recording").value.trim() : ""; go_trace(); } }, T.busy ? "Running…" : T.got || T.error ? "Run again" : "Run step by step")].filter(Boolean);
    const empty = (b, text) => ({ tools, body: h("div", { class: "empty" }, h("b", {}, b), text) });
    if (T.error) return { tools, body: h("div", { class: "error" }, T.error) };
    if (T.got) return null;
    if (!S.built) return nothing();
    if (S.state.needs.length) return empty("The emulator isn't set up", `This needs ${S.state.needs.join(", and ")}. Then reload. A recorded folder opens without it.`);
    return empty(T.busy ? "Running in the emulator…" : "Not run yet", what === "waves" ? "AMD's emulator runs the kernel and writes down each instruction of each wave, the lanes that were on, and what each wait waits for. It gives the order, never the time." : "AMD's emulator runs the kernel and writes down every address: how far apart the lanes are, how many cache lines an instruction touches, and which waves share them.");
  }
  function trace_notes() {
    return [T.path && h("p", { class: "note" }, h("b", {}, `The recording is of ${T.got.kernel}. `), "The source and assembly above are not part of it."), stale() && h("p", { class: "note" }, "The source or its settings have changed since this ran. Run it again."), ...T.got.notes.map((x) => h("p", { class: "note" }, x))].filter(Boolean);
  }
  /* A canvas as wide as its place, drawn again when the size or the theme changes. paint(ctx, width) draws; at(x, y) says what is there. */
  const seen = new ResizeObserver((all) => all.forEach((e) => e.target.paint?.()));
  function canvas(height, label, paint, { say, pick, zoom }) {
    const c = h("canvas", { class: "plot", role: "img", "aria-label": label, tabindex: 0, style: `height:${height}px` }), box = h("div", { class: "plotbox" }, c), mark = h("div", { class: "zoomed", hidden: true });
    box.append(mark);
    c.paint = () => { const w = c.clientWidth, d = devicePixelRatio || 1; if (!w) return; c.width = w * d; c.height = height * d; const x = c.getContext("2d"); x.scale(d, d); paint(x, w); };
    seen.observe(c);
    const tip = h("div", { class: "plottip", hidden: true }); box.append(tip);
    let from = null;
    c.onpointermove = (e) => {
      const text = say(e.offsetX, e.offsetY, c.clientWidth);
      tip.hidden = !text; if (text) { tip.textContent = text; tip.style.left = Math.max(0, Math.min(e.offsetX + 12, c.clientWidth - tip.offsetWidth - 4)) + "px"; tip.style.top = e.offsetY + 16 + "px"; }
      if (from != null && Math.abs(e.offsetX - from) > 4) { mark.hidden = false; mark.style.left = Math.min(from, e.offsetX) + "px"; mark.style.width = Math.abs(e.offsetX - from) + "px"; }
    };
    c.onpointerleave = () => { tip.hidden = true; };
    c.onpointerdown = (e) => { from = e.offsetX; c.setPointerCapture(e.pointerId); };
    c.onpointerup = (e) => { const a = from; from = null; mark.hidden = true; if (a == null) return; if (Math.abs(e.offsetX - a) > 4) zoom(Math.min(a, e.offsetX), Math.max(a, e.offsetX), c.clientWidth); else pick(e.offsetX, e.offsetY, c.clientWidth); };
    return box;
  }
  const legend = (all) => h("div", { class: "legend" }, all.map(([text, colour]) => h("span", {}, h("i", { style: `background:var(${colour})` }), text)));
  const wide = (b, each) => Math.max(1, Math.round((b + 1) * each) - Math.round(b * each) - (each > 6 ? 1 : 0));      // whole pixels, so there are no seams
  const LEFT = 44;                                    // the room for the waves' numbers

  function waves() {
    const no = trace_top("waves"); if (no) return no;
    const g = T.got, s = g.strip, timed = g.order === "cycles", many_waves = g.waves.length, high = Math.max(3, Math.min(14, Math.floor(300 / many_waves))), top = 18, unit = timed ? "cycle" : "step";
    const colour = g.strip.names.map((k) => GROUPS.find(([, , ks]) => ks.includes(k))[1]), named = g.strip.names.map((k) => S.state.kinds[k]);
    const x_of = (n, w) => LEFT + (w - LEFT) * (n - s.from) / (s.to - s.from), n_at = (x, w) => s.from + (x - LEFT) / (w - LEFT) * (s.to - s.from), wave_at = (y) => Math.floor((y - top) / high);
    const paint = (c, w) => {
      const paints = colour.map(ink), each = (w - LEFT) / s.bins, on = ink("--g1"), gap = high > 5 ? 1 : 0;
      c.font = "11px " + ink("--sans"); c.fillStyle = ink("--muted"); c.textBaseline = "middle";
      for (let i = 0; i <= 4; i++) { const n = Math.round(s.from + (s.to - s.from) * i / 4); c.textAlign = i === 0 ? "left" : i === 4 ? "right" : "center"; c.fillText(num(n) + (i === 4 ? ` ${unit}s` : ""), x_of(n, w), 8); }
      c.textAlign = "right";
      const every = Math.ceil(14 / high);
      s.strips.forEach((row, i) => { if (i % every === 0) c.fillText(String(i), LEFT - 8, top + i * high + Math.max(high, 10) / 2); });
      s.strips.forEach((row, i) => row.kinds.forEach((k, b) => {
        if (k < 0) return;
        const lanes = T.colour === "lanes" && row.lanes ? row.lanes[b] : null;
        c.globalAlpha = lanes == null ? 1 : .12 + .88 * lanes; c.fillStyle = lanes == null ? paints[k] : on;
        c.fillRect(LEFT + Math.round(b * each), top + i * high, wide(b, each), high - gap);
      }));
      c.globalAlpha = 1; c.strokeStyle = ink("--fg"); c.lineWidth = 1.5; c.strokeRect(LEFT - .5, top + T.wave * high - 1, w - LEFT, high + 1);
      const now = timed ? g.waves[T.wave].start + (T.page.steps[T.step - T.page.from]?.start || 0) : T.step, x = x_of(now, w);
      if (now >= s.from && now <= s.to) { c.beginPath(); c.moveTo(x, top - 4); c.lineTo(x, top + many_waves * high + 2); c.stroke(); }
    };
    const near = (x, y, w) => { const i = wave_at(y), n = Math.floor(n_at(x, w)); return i >= 0 && i < many_waves && x >= LEFT ? [i, n] : null; };
    const plot = canvas(top + many_waves * high + 6, `${many_waves} waves by ${unit}`, paint, {
      say: (x, y, w) => { const at = near(x, y, w); if (!at) return ""; const b = Math.min(s.bins - 1, Math.floor((x - LEFT) / (w - LEFT) * s.bins)), r = s.strips[at[0]]; if (r.kinds[b] < 0) return `Wave ${at[0]}`; return `Wave ${at[0]}, ${unit} ${num(at[1])}: ${s.to - s.from > s.bins ? "mostly " : ""}${named[r.kinds[b]].toLowerCase()}${r.lanes ? `, ${as(r.lanes[b])} of lanes on` : ""}`; },
      pick: async (x, y, w) => { const at = near(x, y, w); if (!at) return; if (!timed) return choose(...at); await choose(at[0], await step_at(...at)); },
      zoom: (a, b, w) => { const lo = Math.max(0, Math.floor(n_at(Math.max(a, LEFT), w))), hi = Math.ceil(n_at(b, w)); if (hi - lo >= 4) strip({ from: lo, to: hi }); } });
    const w = g.waves[T.wave], one = g.paths.length === 1;
    const facts = (timed ? `${many(many_waves, "wave")} on ${new Set(g.waves.map((v) => `${v.se}.${v.simd}`)).size} SIMDs, in shader clock cycles.` : `${many(many_waves, "wave")} of ${g.wave_size} lanes. The order of steps in each, not time.`)
      + (one ? many_waves > 1 ? " All took the same path." : "" : ` They took ${g.paths.length} paths; the commonest has ${many(g.paths[0].waves.length, "wave")}.`);
    const bar = h("div", { class: "bar2" }, h("span", {}, facts), h("span", { class: "grow" }), T.view.to && h("button", { class: "btn", onclick: () => strip({}) }, "Show all"),
      !timed && h("select", { class: "field", "aria-label": "Colour by", onchange: (e) => { T.colour = e.target.value; draw(); } }, h("option", { value: "kind", selected: T.colour === "kind" }, "Colour by kind"), h("option", { value: "lanes", selected: T.colour === "lanes" }, "Colour by lanes on")));
    const left = h("div", {}, bar, T.colour === "lanes" && !timed ? h("p", { class: "note" }, "Strong blue: every lane on. Faint: few.") : legend(GROUPS.map(([t, c]) => [t, c])), plot,
      h("p", { class: "note" }, "Drag across to look closer. Click to read that step."), path_table(g));
    const at = `Wave ${w.id}` + (w.group != null ? `, group ${w.group}` : `: ${w.place}`), p = T.page, move = (n) => choose(T.wave, n);
    const go_wave = h("select", { class: "field", "aria-label": "Wave", onchange: (e) => choose(+e.target.value, 0) }, g.waves.map((v) => h("option", { value: v.id, selected: v.id === T.wave }, `Wave ${v.id}` + (one ? "" : `, path ${v.path}`))));
    const right = h("div", { class: "steps", id: "steplist", tabindex: 0, "aria-label": "Steps", onkeydown: (e) => { const by = { ArrowDown: 1, ArrowUp: -1 }[e.key]; if (by) { e.preventDefault(); move(T.step + by); } } },
      h("div", { class: "bar2" }, go_wave, h("span", {}, `${at}. Steps ${num(p.from)} to ${num(p.from + p.steps.length - 1)} of ${num(w.steps)}`), h("span", { class: "grow" }),
        h("button", { class: "btn", disabled: p.from === 0, onclick: () => move(p.from - 1) }, "Before"), h("button", { class: "btn", disabled: p.from + p.steps.length >= w.steps, onclick: () => move(p.from + p.steps.length + PAGE / 4) }, "After")),
      h("table", { class: "t left stept" }, h("thead", {}, h("tr", {}, [timed ? "Cycle" : "Step", timed ? "Took" : "Lanes on", "Line", "Instruction", "What it did"].map((t) => h("th", {}, t)))), h("tbody", {}, p.steps.map((x) => step_row(x, timed, move)))));
    requestAnimationFrame(() => { const row = $("steplist")?.querySelector(".now"); row?.scrollIntoView({ block: "nearest" }); if (T.keep) $("steplist")?.focus({ preventScroll: true }); T.keep = false; });
    T.keep = document.activeElement?.id === "steplist";
    return { tools: trace_tools("waves"), body: [...trace_notes(), h("div", { class: "regs wide" }, left, right)] };
  }
  async function step_at(wave, cycle) {               // the step that was running at a cycle: halve the wave until it is found
    let lo = 0, hi = T.got.waves[wave].steps - 1; const at = cycle - T.got.waves[wave].start;
    while (lo < hi) { const mid = (lo + hi + 1) >> 1, got = await call("wave", { ...T.ask, wave, from: mid, count: 1 }); if (got.steps[0].start <= at) lo = mid; else hi = mid - 1; }
    return lo;
  }
  const trace_tools = (what) => { const got = T.got; T.got = null; const e = T.error; T.error = "x"; const { tools } = trace_top(what); T.got = got; T.error = e; tools.unshift(KX.kind(got.source), " "); return tools; };
  function path_table(g) {
    if (g.paths.length < 2) return null;
    return h("table", { class: "t left" }, h("thead", {}, h("tr", {}, ["Path", "Waves", "Steps", "First of them"].map((t) => h("th", {}, t)))), h("tbody", {}, g.paths.slice(0, 40).map((p) => h("tr", { tabindex: 0, onclick: () => choose(p.waves[0], 0), onkeydown: (e) => { if (e.key === "Enter") choose(p.waves[0], 0); } }, h("td", {}, p.path), h("td", {}, num(p.waves.length)), h("td", {}, num(p.steps)), h("td", {}, `Wave ${p.waves[0]}`)))));
  }
  const did = (a) => `${{ r: "Reads", w: "Writes", a: "Atomic on" }[a.how]} ${a.place}, byte ${num(a.first)}` + (a.lanes > 1 ? `: ${a.lanes} lanes, ${a.pattern}` : "") + (a.lines != null ? `, ${many(a.lines, "line")}` + (a.lines > a.needed ? ` (${a.needed} would hold it)` : "") : "");
  function step_row(x, timed, move) {
    const now = x.step === T.step, chosen_step = T.page.steps[T.step - T.page.from], held = chosen_step?.waits?.some((w) => w.step === x.step), link = (n, text) => h("button", { class: "link", onclick: (e) => { e.stopPropagation(); move(n); } }, text);
    const says = [];
    if (x.waits) says.push(x.waits.length ? h("span", {}, "Waits for ", x.waits.slice(0, now ? 64 : 3).flatMap((w, i) => [i ? ", " : "", link(w.step, `step ${num(w.step)}`), now ? ` (${w.text.split("\t")[0]}${w.line ? `, line ${w.line}` : ""})` : ""]), !now && x.waits.length > 3 ? ` and ${x.waits.length - 3} more` : "") : "Nothing was outstanding");
    if (x.waits && now && x.first_use) says.push(h("div", {}, "Its result is first used at ", link(x.first_use.step, `step ${num(x.first_use.step)}`), `, in ${x.first_use.registers.slice(0, 4).join(", ")}`));
    if (x.waits && now && !x.sure) says.push(h("div", {}, "Scalar loads and local memory share this counter and can finish in either order, so it may be others of them."));
    if (x.why && now) says.push(x.why);
    if (x.meets?.length) says.push(`Meets ${many(x.meets.length, "other wave")} of its group` + (now ? `: ${x.meets.slice(0, 32).join(", ")}` : ""));
    for (const a of x.access || []) says.push(h("div", {}, did(a)));
    if (now && x.mask != null) says.push(lanes(x));
    const size_ = T.got.wave_size;
    return h("tr", { class: (now ? "now " : "") + (held ? "held" : ""), onclick: () => move(x.step) }, h("td", {}, timed ? num(x.start ?? 0) : num(x.step)),
      h("td", { class: "lanes" }, timed ? num(x.cycles ?? 0) + (x.stall ? `, ${num(x.stall)} stalled` : "") : [h("i", { style: `width:${32 * x.lanes / size_}px` }), h("span", {}, x.lanes)]), h("td", {}, x.line || ""), h("td", { class: "code" }, x.text.replace("\t", " ")), h("td", {}, says));
  }
  /* The chosen step's lanes, one box each, with the address it used when it touched memory. */
  function lanes(x) {
    const n = T.got.wave_size, on = BigInt("0x" + x.mask), at = {}, d = T.detail && T.detail.step === x.step && T.detail.wave === T.wave ? T.detail.access : [];
    d.forEach((a) => a.each.forEach(([lane, place, byte, line]) => { (at[lane] ||= []).push(`${place}, byte ${num(byte)}`); }));
    const scalar = d.length && "s" === d[0].space;
    return h("div", { class: "lanebox", style: `grid-template-columns:repeat(${n / 2}, 9px)`, role: "img", "aria-label": `${x.lanes} of ${n} lanes on` }, Array.from({ length: n }, (_, i) => h("i", { class: on >> BigInt(i) & 1n ? "on" : "", title: `Lane ${i}` + (on >> BigInt(i) & 1n ? "" : ", off") + (!scalar && at[i] ? `: ${at[i].join("; ")}` : "") })));
  }

  function memory() {
    if (T.path && T.got) return { tools: trace_tools("memory"), body: h("div", { class: "empty" }, h("b", {}, "No addresses in a recording"), "A thread trace has times and no addresses. Run the kernel in the emulator for its memory map.") };
    const no = trace_top("memory"); if (no) return no;
    const m = T.mem, p = m.picture, high = p ? Math.max(3, Math.min(14, Math.floor(260 / p.waves.length))) : 0, top = 44;
    const most = p ? Math.max(1, ...p.sharers) : 1;
    const byte_at = (x, w) => p.from + (x - LEFT) / (w - LEFT) * p.bins * p.each;
    const paint = (c, w) => {
      const each = (w - LEFT) / p.bins, paints = [null, ink("--g1"), ink("--g2"), ink("--g5")];
      c.font = "11px " + ink("--sans"); c.textBaseline = "middle"; c.fillStyle = ink("--muted");
      for (let i = 0; i <= 4; i++) { const n = Math.round(p.from + (p.to - p.from) * i / 4); c.textAlign = i === 0 ? "left" : i === 4 ? "right" : "center"; c.fillText((i ? "" : "Byte ") + num(n), LEFT + (w - LEFT) * i / 4, 8); }
      c.textAlign = "right"; c.fillText(String(most), LEFT - 8, 21); 
      p.sharers.forEach((n, b) => { if (!n) return; c.fillStyle = ink(n > 1 ? "--fg" : "--muted"); const t = Math.max(1, 20 * n / most); c.fillRect(LEFT + Math.round(b * each), 38 - t, wide(b, each), t); });
      c.fillStyle = ink("--muted"); const every = Math.ceil(14 / high);
      p.waves.forEach((_, i) => { if (i % every === 0) c.fillText(String(i), LEFT - 8, top + i * high + Math.max(high, 10) / 2); });
      p.waves.forEach((row, i) => row.forEach((v, b) => { if (v) { c.fillStyle = paints[v]; c.fillRect(LEFT + Math.round(b * each), top + i * high, wide(b, each), high - (high > 5 ? 1 : 0)); } }));
    };
    const plot = p && canvas(top + p.waves.length * high + 6, `${p.buffer} by wave`, paint, {
      say: (x, y, w) => { const b = Math.floor((x - LEFT) / (w - LEFT) * p.bins); if (b < 0 || b >= p.bins) return ""; const i = Math.floor((y - top) / high), lo = p.from + b * p.each, v = p.waves[i]?.[b]; return `Bytes ${num(lo)} to ${num(Math.min(lo + p.each, p.to) - 1)}: ` + (i >= 0 && i < p.waves.length ? `wave ${i} ${["didn't touch them", "reads", "writes", "reads and writes"][v]}. ` : "") + (p.sharers[b] ? `${p.each > p.line_bytes ? "At most " : ""}${many(p.sharers[b], "wave")} on a line.` : "No wave."); },
      pick: () => {}, zoom: (a, b, w) => { const lo = Math.max(0, Math.floor(byte_at(Math.max(a, LEFT), w))), hi = Math.ceil(byte_at(b, w)); if (hi - lo >= p.line_bytes) { T.mview = { from: lo, to: hi }; map(T.mview); } } });
    const bufs = m.buffers.map((b) => h("tr", { tabindex: 0, class: b.name === p?.buffer ? "now" : "", onclick: () => { T.buffer = b.name; T.row = null; T.mview = {}; map({}); }, onkeydown: (e) => { if (e.key === "Enter") e.currentTarget.click(); } }, h("td", {}, b.name), h("td", {}, size(b.bytes)), h("td", {}, num(b.touched)), h("td", {}, num(b.shared)), h("td", {}, num(b.fought)), h("td", {}, num(b.same_bytes))));
    const row = T.row == null ? null : m.instructions.find((x) => x.row === T.row);
    const left = h("div", {}, h("div", { class: "bar2" }, h("span", {}, p ? `${p.buffer}: which wave used which bytes` + (row ? `, by ${row.op} on line ${row.line || "?"}` : "") : "This kernel has no buffers."), h("span", { class: "grow" }), row && h("button", { class: "btn", onclick: () => { T.row = null; map(T.mview); } }, "Every instruction"), T.mview.to && h("button", { class: "btn", onclick: () => { T.mview = {}; map({}); } }, "Show all")),
      p && legend([["Read", "--g1"], ["Written", "--g2"], ["Both", "--g5"]]), plot, p && h("p", { class: "note" }, `The top row is how many waves use each line of ${p.line_bytes} bytes. Drag across to look closer.`),
      h("div", { class: "wrap" }, h("table", { class: "t" }, h("thead", {}, h("tr", {}, ["Buffer", "Size", "Lines used", "By more than one wave", "One writes, another uses", "Same bytes"].map((t) => h("th", {}, t)))), h("tbody", {}, bufs))));
    const again = (x) => { const [by, n] = x.again[0] || []; return n > x.runs * .4 ? (by > 0 ? "+" : "") + num(by) : x.again.length ? "Varies" : ""; };
    const fold = []; m.instructions.forEach((x) => { const k = [x.line, x.op, x.place, x.pattern, x.lines, x.runs, again(x)].join("|"), was = fold.find((y) => y.k === k); if (was) was.n++; else fold.push({ k, x, n: 1 }); });
    const pick = (x) => { const b = m.buffers.some((y) => y.name === x.place); if (!stale() && !S.stale) go(x.row); if (b) { T.buffer = x.place; T.row = x.row; T.mview = {}; map({}); } };
    const rows = fold.map(({ x, n }) => h("tr", { tabindex: 0, class: x.row === T.row ? "now" : "", onclick: () => pick(x), onkeydown: (e) => { if (e.key === "Enter") pick(x); } }, h("td", { class: "code" }, x.op, n > 1 && h("span", { class: "muted" }, ` ×${n}`)), h("td", {}, x.line || ""), h("td", {}, x.place), h("td", {}, x.pattern),
      h("td", {}, x.lines == null ? "" : +x.lines.toFixed(1)), h("td", {}, x.lines == null ? "" : +x.lines_needed.toFixed(1)), h("td", {}, again(x)), h("td", {}, num(x.runs))));
    const right = h("div", { class: "wrap" }, h("table", { class: "t left memt" }, h("thead", {}, h("tr", {}, [["Instruction"], ["Line"], ["Where"], ["From lane to lane"], ["Lines", "Cache lines it touches each time"], ["Fewest", "The fewest lines that could hold those bytes"], ["Next time", "Bytes the first lane moves on by, the next time the same wave runs it"], ["Times"]].map(([t, title]) => h("th", { title }, t)))), h("tbody", {}, rows)));
    return { tools: trace_tools("memory"), body: [...trace_notes(), h("div", { class: "regs wide" }, left, right)] };
  }

  /* The caches: every level with what it had and why it lacked the rest, for one order of the waves, and how far the other orders differ. */
  const WHY = [["hits", "Had it", "--g1"], ["capacity", "Too big", "--g2"], ["first", "First time", "--g3"], ["conflict", "Badly placed", "--g4"], ["taken", "Taken by another unit", "--g5"], ["pushed", "Pushed out from below", "--g0"]];
  const WHAT = { capacity: "The program uses more than the cache holds before it comes back", first: "This cache never had the line", conflict: "Too many lines share one set; a cache that can put a line anywhere would have kept it" };
  const FIELDS = [["size", "Size"], ["line", "Line"], ["sector", "Sector"], ["ways", "Ways"], ["sets", "Sets"], ["banks", "Banks"], ["count", "On the chip"], ["shared_by", "Shared by"], ["write", "Writes"], ["allocate", "A missing write brings the line in"], ["inclusive", "Holds what the levels above hold"], ["replacement", "Drops"], ["latency", "Latency"], ["bandwidth", "Bandwidth"], ["misses_in_flight", "Misses in flight"]];
  const pct = (r) => r == null ? "" : r > .9995 && r < 1 ? "99.9%" : `${(100 * r).toFixed(r && r < .9995 ? 1 : 0)}%`;
  async function go_cache() {
    if (T.cacheBusy || !T.ask) return;
    const seq = T.seq; T.cacheBusy = true; T.cacheError = null; redraw();
    try { const got = await call("cache", { ...T.ask, order: T.order }); if (seq === T.seq) { T.cache = got; if (!got.levels.some((x) => x.id === T.level)) T.level = got.levels[0].id; } }
    catch (e) { if (seq === T.seq) T.cacheError = e.message; }
    T.cacheBusy = false; redraw();
  }
  const field_text = (k, f) => {
    if (f.value == null) return "Not known";
    if (typeof f.value === "boolean") return f.value ? "Yes" : "No";
    if (f.unit === "bytes/s") return f.value >= 1e12 ? `${+(f.value / 1e12).toFixed(1)} TB/s` : `${num(f.value / 1e9)} GB/s`;
    const by = { bytes: 1, KB: 1024, MB: 1048576, GB: 1073741824 }[f.unit];
    if (by && ["size", "line", "sector"].includes(k)) return f.value * by >= 1073741824 ? `${+(f.value * by / 1073741824).toFixed(1)} GB` : size(f.value * by);
    return `${typeof f.value === "number" ? num(f.value) : f.value}${f.unit ? " " + (f.value === 1 ? f.unit.replace(/s$/, "") : f.unit) : ""}`;
  };
  function bar(t, title) {
    const all = t.accesses - (t.passed || 0) || 1, parts = WHY.map(([k, text, c]) => [k === "hits" ? t.hits : t.reasons[k], text, c]).filter(([n]) => n);
    return h("div", { class: "why", role: "img", "aria-label": title }, parts.map(([n, text, c]) => h("i", { style: `flex:${n / all};background:var(${c})`, title: `${text}: ${num(n)} (${pct(n / all)})` })));
  }
  const said = (t) => WHY.slice(1).filter(([k]) => t.reasons[k]).map(([k, text]) => `${num(t.reasons[k])} ${text.toLowerCase()}`).join(", ");
  function caches() {
    if (T.path && T.got) return { tools: trace_tools("caches"), body: h("div", { class: "empty" }, h("b", {}, "No addresses in a recording"), "A thread trace has times and no addresses. Run the kernel in the emulator to see its caches.") };
    const no = trace_top("caches"); if (no) return no;
    const tools = trace_tools("caches"); tools[0] = KX.kind("modelled");
    if (T.cacheError) return { tools, body: h("div", { class: "error" }, T.cacheError) };
    const c = T.cache;
    if (!c) { if (!T.cacheBusy) setTimeout(go_cache); return { tools, body: h("div", { class: "empty" }, h("b", {}, "Going through the caches…"), "Four times, with the waves in four orders.") }; }
    const now = c.levels.find((x) => x.id === T.level), order = c.orders.find((o) => o.shown), main = (x) => x.kind === "main" || x.kind === "scratchpad", get = (x, k) => x.shape[k]?.value;
    const shape = (x) => [get(x, "size") && field_text("size", x.shape.size), get(x, "line") && `${x.kind === "tlb" ? "pages" : "lines"} of ${field_text("line", x.shape.line)}`, get(x, "ways") && (get(x, "ways") === "full" ? "any line anywhere" : `${get(x, "ways")} ways`), get(x, "shared_by") > 1 && `shared by ${get(x, "shared_by")} ${x.shape.shared_by.unit || "units"}`].filter(Boolean).join(", ");
    const card = (x) => h("button", { class: "level", "aria-pressed": String(x === now), onclick: () => { T.level = x.id; redraw(); } }, h("span", { class: "lname" }, h("b", {}, x.name), h("span", { class: "muted" }, shape(x))),
      main(x) ? h("span", { class: "muted" }, `${many(x.accesses, "request")}`) : !x.simulated ? h("span", { class: "muted" }, "Not modelled: its size or line isn't known") : [bar(x, `${x.name}: ${pct(x.hit_rate)} hits`), h("span", { class: "lnums" }, h("span", {}, x.accesses ? `${pct(x.hit_rate)} of ${num(x.accesses)}` : "Not asked"), x.accesses > 0 && h("span", { class: x.most - x.least > .05 ? "wide" : "muted" }, x.least == null ? `Tried in one order. The kernel is ${size(x.code_bytes)}` : x.most - x.least > .0005 ? `${pct(x.least)} to ${pct(x.most)} across the orders` : "Same in every order"))]);
    const pick = h("select", { class: "field", "aria-label": "Order of the waves", onchange: (e) => { T.order = e.target.value; go_cache(); } }, c.orders.map((o) => h("option", { value: o.id, selected: o.shown }, o.name)));
    const widest = c.levels.filter((x) => x.simulated && x.accesses && !main(x)).sort((a, b) => (b.most - b.least) - (a.most - a.least))[0];
    const left = h("div", {}, h("div", { class: "bar2" }, h("span", {}, "Waves:"), pick, h("span", { class: "muted grow" }, order.about)),
      widest && widest.most - widest.least > .05 && h("p", { class: "note" }, h("b", {}, "The order decides this. "), `${widest.name} has ${pct(widest.least)} to ${pct(widest.most)} hits, and nobody knows which order a card would take.`),
      legend(WHY.filter(([k]) => c.levels.some((x) => k === "hits" || x.reasons[k])).map(([, t, k]) => [t, k])), h("div", { class: "levels" }, c.levels.map(card)),
      h("h3", { class: "sub" }, "Hits in each order"), h("div", { class: "wrap" }, h("table", { class: "t left" }, h("thead", {}, h("tr", {}, h("th", {}, "Level"), c.orders.map((o) => h("th", { title: o.about }, o.name)))),
        h("tbody", {}, c.levels.filter((x) => x.simulated && x.accesses && !main(x)).map((x) => h("tr", {}, h("td", {}, x.name), c.orders.map((o) => h("td", { class: o.shown ? "strong" : "" }, pct(x.by_order[o.id].hit_rate) || "Not tried"))))))),
      h("h3", { class: "sub" }, "Not in the model"), h("ul", { class: "out" }, c.left_out.map((t) => h("li", {}, t))));
    const x = now, go_row = (row) => ({ tabindex: 0, onclick: () => { if (!stale() && !S.stale) go(row); }, onkeydown: (e) => { if (e.key === "Enter") e.currentTarget.click(); } });
    const table = (head, rows) => h("div", { class: "wrap" }, h("table", { class: "t left" }, h("thead", {}, h("tr", {}, head.map((t) => h("th", {}, t)))), h("tbody", {}, rows)));
    const line = (t) => [h("td", {}, num(t.accesses)), !main(x) && h("td", { class: "whycell" }, bar(t, "")), !main(x) && h("td", {}, said(t) || (t.passed ? `${num(t.passed)} writes passed on` : "None missed"))].filter(Boolean), cols = main(x) ? ["Requests"] : ["Requests", "", "Missed"];
    const right = h("div", {}, h("div", { class: "bar2" }, h("b", {}, x.name), h("span", { class: "muted" }, x.about)),
      x.accesses > 0 && [x.buffers.length > 0 && h("h3", { class: "sub" }, "By buffer"), x.buffers.length > 0 && table(["Buffer", ...cols], x.buffers.map((b) => h("tr", {}, h("td", {}, b.name), line(b)))),
        h("h3", { class: "sub" }, "By line"), table(["Line", ...cols], x.lines.map((r) => h("tr", go_row(r.row), h("td", {}, r.line || "No line"), line(r)))),
        h("h3", { class: "sub" }, "By instruction"), table(["Line", "Instruction", ...cols], x.instructions.slice(0, 60).map((r) => h("tr", go_row(r.row), h("td", {}, r.line || ""), h("td", { class: "code" }, r.op), line(r))))],
      x.sets && x.sets.count > 1 && x.accesses > 0 && set_map(x), x.over_time?.length > 1 && held(x),
      h("h3", { class: "sub" }, "What it is"), h("div", { class: "wrap" }, h("table", { class: "t left" }, h("tbody", {}, FIELDS.filter(([k]) => x.shape[k]).map(([k, t]) => fact_row(k, t, x.shape[k]))))));
    return { tools, body: [...trace_notes(), h("div", { class: "regs wide" }, left, right)] };
  }
  function fact_row(k, text, f) {
    const from = (g) => /^https?:/.test(g.source || "") ? h("a", { href: g.source, target: "_blank", rel: "noopener" }, "Source") : g.source || "";
    return h("tr", {}, h("td", {}, text), h("td", {}, field_text(k, f)), h("td", {}, f.value == null ? "" : KX.kind(f.kind)), h("td", { class: "muted" }, f.note ? f.note + " " : "", from(f)));
  }
  /* How often each set of the cache was asked, and how much of that missed. */
  function set_map(x) {
    const s = x.sets, bins = Math.min(s.count, 256), per = s.count / bins, sum = (list, b) => { let n = 0; for (let i = Math.floor(b * per); i < Math.floor((b + 1) * per); i++) n += list[i]; return n; };
    const all = Array.from({ length: bins }, (_, b) => [sum(s.accesses, b), sum(s.misses, b)]), most = Math.max(1, ...all.map(([n]) => n)), used = s.accesses.filter((n) => n).length, H = 74;
    const paint = (c, w) => {
      const each = (w - LEFT) / bins; c.font = "11px " + ink("--sans"); c.fillStyle = ink("--muted"); c.textBaseline = "middle"; c.textAlign = "right"; c.fillText(num(most), LEFT - 8, 12);
      c.fillText("0", LEFT - 8, H); c.textAlign = "left"; c.fillText("Set 0", LEFT, H + 12); c.textAlign = "right"; c.fillText(num(s.count - 1), w, H + 12);
      all.forEach(([n, m], b) => { const a = LEFT + Math.round(b * each), t = (H - 8) * n / most, u = (H - 8) * m / most; c.fillStyle = ink("--g1"); c.fillRect(a, H - t, wide(b, each), t); c.fillStyle = ink("--g2"); c.fillRect(a, H - u, wide(b, each), u); });
    };
    return [h("h3", { class: "sub" }, "Its sets"), h("p", { class: "note" }, used < s.count ? `Only ${num(used)} of ${num(s.count)} sets were used` + (used < s.count / 2 + 1 && s.conflict.some((n) => n) ? ", so lines crowd each other out while the rest stays empty." : ".") : `All ${num(s.count)} sets were used at some time.`), legend([["Requests that hit", "--g1"], ["Missed", "--g2"]]),
      canvas(H + 22, `Requests to each set of ${x.name}`, paint, { say: (a, b, w) => { const n = Math.floor((a - LEFT) / (w - LEFT) * bins); if (n < 0 || n >= bins) return ""; const lo = Math.floor(n * per), hi = Math.floor((n + 1) * per) - 1; return `${lo === hi ? `Set ${lo}` : `Sets ${lo} to ${hi}`}: ${many(all[n][0], "request")}, ${num(all[n][1])} missed`; }, pick: () => {}, zoom: () => {} })];
  }
  /* How many of the cache's lines each buffer held as the run went on. */
  function held(x) {
    const room = x.room, last = x.over_time.length - 1, rows = x.names.map((n, i) => [n, x.over_time.map(([, l]) => l[i])]).filter(([, l]) => l.some((n) => n)), most = Math.max(1, ...rows.flatMap(([, l]) => l));
    return [h("h3", { class: "sub" }, "What stayed in it"), h("p", { class: "note" }, `Lines held as the run went on, over ${many(x.instances, "cache")} with room for ${num(room)}. The order of requests, not time.`), h("div", { class: "heldrows" }, rows.flatMap(([n, l]) => {
      const pts = l.map((v, i) => `${(100 * i / last).toFixed(2)},${(24 - 24 * v / most).toFixed(2)}`).join(" L");
      return [h("span", {}, n), h("svg", { viewBox: "0 0 100 24", preserveAspectRatio: "none", role: "img", "aria-label": `${n}: up to ${Math.max(...l)} lines` }, h("path", { d: `M0,24 L${pts} L100,24 Z` })), h("span", {}, `${num(l[last])} at the end, ${num(Math.max(...l))} at most`)];
    }))];
  }

  /* ---------------- the inside of the compute unit: which slot and unit each instruction takes */
  const I = { got: null, of: null, busy: false, error: null, row: null, part: null };
  const issue_ask = () => { const a = { ...args(), kernel: chosen() }; return T.got && !T.path && !stale() && T.ask ? { ...T.ask, ran: true } : a; };
  async function go_issue(ask, key) {
    I.busy = true; I.error = null;
    try { I.got = await call("issue", ask); } catch (e) { I.got = null; I.error = e.message; }
    I.of = key; I.busy = false; if (S.tab === "issue") draw();
  }
  const STAGES = [["front", "Front"], ["middle", "Issue and registers"], ["back", "Units"], ["end", "End"]];
  const PARTS = [["count", "How many"], ["size", "Size"], ["width", "Width"], ["rate", "Rate"], ["latency", "Latency"], ["shared_by", "Shared by"]];
  const TRIED = { could: "Could be one", needs: "The second needs the first", banks: "Same register bank", literal: "Two constants", scalar: "Too many scalar registers", kind: "Can't be in a pair", other: "Refused" };
  function issue() {
    if (!S.built.kernels.length) return { body: h("div", { class: "empty" }, h("b", {}, "No kernel here"), "") };
    const ask = issue_ask(), key = JSON.stringify(ask);
    if (I.of !== key && !I.busy) setTimeout(() => { if (!I.busy && I.of !== key) go_issue(ask, key); });
    const tools = [KX.kind("modelled"), " ", !T.path && h("button", { class: "btn main", id: "trace", disabled: T.busy || S.state.needs.length > 0, title: S.state.needs.length ? "The emulator isn't set up" : "", onclick: go_trace }, T.busy ? "Running…" : ask.ran ? "Run again" : "Count along a run")].filter(Boolean);
    if (I.error) return { tools, body: h("div", { class: "error" }, I.error) };
    const d = I.got; if (!d) return { tools, body: h("div", { class: "empty" }, h("b", {}, "Looking at each instruction…"), "") };
    const at = Object.fromEntries(d.parts.map((p) => [p.id, p])), x = d.instructions.find((r) => r.row === I.row), rows = S.built.rows, per = (n) => n >= 100 || n === Math.round(n) ? num(Math.round(n)) : n.toFixed(1), each = d.waves || 1;
    const slot = d.slots.find((s) => s.id === d.busiest), most = Math.max(1, ...d.slots.map((s) => s.a_wave)), kinds = (s) => Object.entries(s.by).filter(([, n]) => n).sort((a, b) => b[1] - a[1]).map(([c, n]) => `${d.names[c] || c} ${per(n / each)}`).join(", ");
    const part = (id) => { I.part = I.part === id ? null : id; draw(); }, pick = (row) => { I.row = row; I.part = null; draw(); if (!S.stale) go(row); };
    const tried = d.dual.tried, tally = Object.entries(TRIED).map(([k, t]) => [k, t, tried.filter((p) => p.kind === k).length]).filter(([, , n]) => n);
    const left = h("div", {}, h("h3", { class: "sub" }, d.waves ? `Instructions a wave sends to each slot, over ${many(d.waves, "wave")}` : "Instructions for each slot, each counted once"),
      h("div", { class: "bars slots" }, d.slots.flatMap((s) => [h("button", { class: "link", onclick: () => part(s.id) }, s.name), h("span", { class: "bar" + (s.id === d.busiest ? " here" : s.id === "iss_internal" ? " off" : ""), title: kinds(s), style: `width:${100 * s.a_wave / most}%` }), h("span", { class: s.id === d.busiest ? "on" : null }, per(s.a_wave))])),
      slot && h("p", { class: "note" }, h("b", {}, `${slot.name} is needed most. `), `A slot takes one instruction a turn, and a SIMD gets a turn every ${d.turn === "1 cycle" ? "cycle" : d.turn}. A wave sends at most one a turn, so alone it needs at least ${per(d.alone)} turns. Many waves together can reach ${d.together.toFixed(2)} instructions a turn${d.bound ? `, and ${d.bound}` : ", and no more"}.`),
      h("h3", { class: "sub" }, "Two vector instructions at once"), d.dual.why_not ? h("p", { class: "note" }, d.dual.why_not) : [h("p", { class: "note" }, `Clang made ${many(d.dual.made.length, "dual instruction")}. ${d.dual.could.length ? `${many(d.dual.could.length, "more pair")} could be made.` : "No other two in a row could be one."}`),
        tally.length > 0 && h("div", { class: "wrap" }, h("table", { class: "t left" }, h("thead", {}, h("tr", {}, ["Other two in a row", "Pairs"].map((t) => h("th", {}, t)))), h("tbody", {}, tally.map(([, t, n]) => h("tr", {}, h("td", {}, t), h("td", {}, num(n))))))),
        tried.some((p) => p.kind !== "kind" && p.kind !== "needs") && h("div", { class: "wrap" }, h("table", { class: "t left" }, h("thead", {}, h("tr", {}, ["Line", "These two", "Why"].map((t) => h("th", {}, t)))), h("tbody", {}, tried.filter((p) => p.kind !== "kind" && p.kind !== "needs").slice(0, 60).map((p) => h("tr", { tabindex: 0, onclick: () => pick(p.rows[0]), onkeydown: (e) => { if (e.key === "Enter") pick(p.rows[0]); } }, h("td", {}, rows[p.rows[0]].line || ""), h("td", { class: "code" }, p.rows.map((i) => h("div", {}, rows[i].text.replace("\t", " ")))), h("td", {}, p.why))))))],
      h("h3", { class: "sub" }, "Not in this"), h("ul", { class: "out" }, d.left_out.map((t) => h("li", {}, t))));
    const cell = (p) => h("button", { class: "part" + (x?.route.includes(p.id) ? " on" : ""), "aria-pressed": String(I.part === p.id), title: p.about, onclick: () => part(p.id) }, p.name);
    const shows = at[I.part], cls = x ? x.classes : [], rules = d.rules.filter((r) => shows ? r.takes.some((t) => t !== "all" && shows.takes.includes(t)) : x && r.takes.some((t) => cls.includes(t) || (t === "flat" && cls.length > 1)));
    const other = x && [...new Set(d.slots.filter((s) => s.id !== "iss_internal" && !x.slots.some((y) => y === s.id || (y === "iss_vopd" && s.id === "iss_valu"))).map((s) => s.name))];
    const right = h("div", {}, h("div", { class: "stages" }, STAGES.map(([s, t]) => h("div", {}, h("h4", {}, t), d.parts.filter((p) => p.stage === s).map(cell)))),
      !x && !shows && h("p", { class: "note" }, "Choose an instruction in the assembly to see its way through, or a part to see what is known of it."),
      x && !shows && [h("h3", { class: "sub code" }, x.text), h("p", { class: "note" }, `${x.classes.map((c) => d.names[c] || c).join(" and ")}. `, x.slots[0] === "iss_internal" ? "It goes to no unit, so it takes none of the slots. " : `It takes ${x.slots.map((s) => at[s]?.name || s).join(" and ")}. In the same turn, other waves could send: ${other.join(", ") || "nothing of this kernel's"}. `, d.waves ? `Waves ran it ${num(x.runs)} times.` : ""),
        ...x.units.filter((u) => at[u]).flatMap((u) => known(at[u]))],
      shows && known(shows), rules.length > 0 && [h("h3", { class: "sub" }, "Rules"), h("div", { class: "wrap" }, h("table", { class: "t left" }, h("tbody", {}, rules.map((r) => { const c = r.cases[0]; return h("tr", {}, h("td", {}, r.about), h("td", {}, KX.kind(c.kind)), h("td", { class: "muted" }, c.note ? c.note + " " : "", h("a", { href: c.source, target: "_blank", rel: "noopener" }, "Source"))); }))))]);
    return { tools, body: h("div", { class: "regs wide" }, left, right) };
  }
  function known(p) {
    return [h("h3", { class: "sub" }, p.name), h("p", { class: "note" }, p.about), h("div", { class: "wrap" }, h("table", { class: "t left" }, h("tbody", {}, PARTS.filter(([k]) => p[k]).flatMap(([k, t]) => [fact_row(k, t, p[k]), ...(p[k].others || []).map((o) => fact_row(k, "Another source", o))]))))];
  }

  /* ---------------- every instruction */
  async function load_isa() {
    try { S.isa = await call("isa"); } catch (e) { S.isa = { error: e.message }; }
    if (S.tab === "isa") draw();
  }
  function detail(op) {
    const chip = $("chip").value, now = S.isa.alias[chip][op] || op, x = S.isa.instructions[now];
    if (!x) return h("div", { class: "empty" }, h("b", {}, op ? `Nothing is known about ${op}` : "Choose an instruction"), op ? "" : "Its encodings and the GPUs that have it appear here. Clicking one in the assembly also chooses it.");
    const old = Object.entries(S.isa.alias[chip]).filter(([, to]) => to === now).map(([n]) => n), mine = x.chips[chip], r = S.row && base(S.row.op) === op && S.row.bytes ? S.row : null;
    return h("div", { class: "detail" }, h("h3", {}, now), h("p", {}, `${S.state.kinds[x.kind]}. ` + (now !== op ? `${op} is an older name for it. ` : old.length ? `Also written ${old.join(", ")}. ` : "")),
      r && h("p", {}, "The one you chose: ", h("span", { class: "code" }, `${r.text.replace("\t", " ")} at ${r.address.toString(16).padStart(6, "0")}, bytes ${r.bytes}`)),
      h("p", {}, "On ", Object.entries(S.state.chips).filter(([c]) => x.chips[c]).map(([, c]) => c.label).join(", ") + ".", !mine && ` Not on ${S.state.chips[chip].label}.`),
      mine && h("table", { class: "t left" }, h("thead", {}, h("tr", {}, ["Form", "Example", "Bytes in memory"].map((t) => h("th", {}, t)))), h("tbody", {}, mine.forms.map(([f, a, b]) => h("tr", {}, h("td", {}, f || "Only one"), h("td", { class: "code" }, `${now} ${a}`), h("td", { class: "code" }, b.match(/.{8}/g).join(" ")))))),
      mine && mine.latency != null && h("p", {}, KX.kind("modelled"), ` ${/^gfx9/.test(chip) ? `${many(mine.latency, "pass", "passes")} of 4 cycles` : many(mine.latency, "cycle")} until the result can be used, in the table LLVM uses to choose an order. Nobody here has measured it.`));
  }
  function isa() {
    if (!S.isa) { S.isa = {}; load_isa(); }
    if (S.isa.error) return { body: h("div", { class: "error" }, S.isa.error) };
    if (!S.isa.instructions) return { body: h("div", { class: "empty" }, h("b", {}, "Loading…")) };
    const chip = $("chip").value, ops = Object.entries(S.isa.instructions).filter(([, x]) => x.chips[chip]), names = h("div", { class: "names" }), side = h("div", {});
    const pick = (op) => { S.op = op; S.row = null; side.replaceChildren(detail(op)); names.querySelectorAll("button").forEach((b) => b.setAttribute("aria-current", b.dataset.op === op)); };
    const fill = () => {
      const got = ops.filter(([op, x]) => op.includes(S.find.toLowerCase()) && (S.only === "all" || x.kind === S.only));
      names.replaceChildren(...(got.length ? got.map(([op, x]) => h("button", { "data-op": op, "aria-current": String(op === S.op), onclick: () => pick(op) }, h("span", { class: "n" }, op), h("span", { class: "k" }, S.state.kinds[x.kind])))
        : [h("p", { class: "note" }, "No instruction matches.")]));
    };
    const count = (k) => ops.filter(([, x]) => x.kind === k).length;
    const find = h("input", { class: "field", type: "search", placeholder: "Find", "aria-label": "Find an instruction", value: S.find, oninput: (e) => { S.find = e.target.value; fill(); } });
    const only = h("select", { class: "field", "aria-label": "Show", onchange: (e) => { S.only = e.target.value; fill(); } }, h("option", { value: "all" }, `All ${ops.length}`),
      Object.entries(S.state.kinds).filter(([k]) => count(k)).map(([k, t]) => h("option", { value: k, selected: k === S.only }, `${t} (${count(k)})`)));
    fill(); side.replaceChildren(detail(S.op));
    requestAnimationFrame(() => names.querySelector('[aria-current="true"]')?.scrollIntoView({ block: "center" }));
    return { tools: [find, " ", only], body: h("div", { class: "isa" }, names, side) };
  }

  /* ---------------- compiler steps, in the view every explorer shares (lower/web) */
  const L = { on: false, view: KXLower.mount($("lower"), { onClose: () => leave(), onPlace: address }), seq: 0, of: null, place: null };
  function address(place) {
    const e = $("example").value, q = new URLSearchParams(e ? { example: e } : L.draft ? { d: L.draft } : {});
    for (const k of ["chip", "flags"]) q.set(k, $(k).value);
    history.replaceState(null, "", `#${q}&lower=1&${KXLower.query(place)}`);
  }
  async function enter(q) {                          // q: the address's parameters, when it names a place
    if (!L.on) history.pushState(null, "", location.href);
    L.on = true; L.of = null; L.place = !q ? null : KXLower.place(q); $("main").hidden = true; $("lower").hidden = false;
    return forms();
  }
  function leave() {
    if (!L.on) return;
    L.on = false; L.seq++; $("lower").hidden = true; $("main").hidden = false;
    history.pushState(null, "", location.pathname);
  }
  async function forms() {
    const a = { ...args(), kernel: $("kernel").value && shown().length ? $("kernel").value : "", name: $("example").value || S.name || "" }, of = JSON.stringify(a);
    if (L.of === of) return;
    const seq = ++L.seq; L.of = of;
    L.view.wait("Compiling, and writing down every step…");
    try {
      if (!$("example").value) L.draft = (await call("draft", { source: a.source, name: S.name || `kernel.${a.lang}` })).id;
      const doc = await call("lower", a);
      if (seq === L.seq) L.view.show(doc, L.place);
    } catch (e) { if (seq === L.seq) L.view.fail(e.message); }
    if (seq === L.seq) L.place = null;
  }

  /* ---------------- layout, keys, start */
  const lay = Object.assign({ a: .42, top: .6 }, store.get("amd.layout", {}));
  const apply = () => {
    $("cols").style.setProperty("--a", lay.a + "fr"); $("cols").style.setProperty("--b", 1 - lay.a + "fr");
    $("main").style.setProperty("--top", lay.top + "fr"); $("main").style.setProperty("--bottom", 1 - lay.top + "fr"); store.set("amd.layout", lay);
  };
  KX.splitter($("s1"), { get: () => lay.a, set: (v) => { lay.a = v; apply(); } });
  KX.splitter($("s2"), { row: true, get: () => lay.top, set: (v) => { lay.top = v; apply(); } });
  const pickTab = KX.tabs($("tabs"), TABS, (id) => { S.tab = id; draw(); }, "amd.tab");

  const fatal = (e) => { $("editor").querySelector(":scope > .empty")?.remove(); $("out").replaceChildren(h("div", { class: "error" }, e.message || "The editor didn't load. Reload the page.")); };
  try { S.state = await call("state"); } catch (e) { return fatal(e); }
  if (!S.state.status.ready) return $("out").replaceChildren(h("div", { class: "empty" }, h("b", {}, "One step left"), `This needs ${S.state.status.missing.join(", and ")}. Then reload.`));
  const setup = store.get("amd.setup", {}), chips = S.state.chips;
  $("lang").append(...Object.entries(S.state.langs).map(([id, l]) => h("option", { value: id }, l.label)));
  $("chip").append(...Object.entries(chips).map(([id, c]) => h("option", { value: id }, `${c.label} (${c.family})`)));
  const settle = (q) => { $("chip").value = q.chip in chips ? q.chip : "gfx942"; $("flags").value = q.flags ?? "-O3"; };
  settle(setup);
  let timer;
  try { S.ed = await KX.editor($("editor"), { onChange: () => { clearTimeout(timer); timer = setTimeout(build, 700); if ($("example").value && S.state.examples.find((x) => x.id === $("example").value).source !== S.ed.getValue()) $("example").value = ""; }, onLine: (l) => point(l) }); } catch (e) { return fatal(e); }
  S.marks = S.ed.createDecorationsCollection();
  $("build").disabled = $("steps").disabled = false;
  const examples = S.state.examples, colour = () => monaco.editor.setModelLanguage(S.ed.getModel(), $("lang").value === "hip" ? "kx-cpp" : "kx-c");
  $("example").append(h("option", { value: "" }, "Your source"), ...examples.map((x) => h("option", { value: x.id }, x.id)));
  function load(text, lang, example, name) {
    S.name = name || null; $("lang").value = lang in S.state.langs ? lang : "cl"; S.built = null; $("example").value = "";
    colour(); S.ed.setValue(text); $("example").value = example || ""; clearTimeout(timer);
    return build();
  }
  $("example").onchange = (e) => { const x = examples.find((y) => y.id === e.target.value); if (x) load(x.source, x.lang, x.id); };
  $("lang").onchange = () => { colour(); build(); };
  $("chip").onchange = build; $("kernel").onchange = () => { list(); draw(); };
  $("flags").addEventListener("change", build);
  $("flags").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.metaKey) e.target.blur(); });
  $("build").onclick = build; $("steps").onclick = () => (L.on ? leave() : enter());
  const about = () => {
    $("about").replaceChildren(h("div", { class: "help" }, h("h2", {}, "AMD GPU explorer"),
      h("p", {}, "Write a kernel in OpenCL C or HIP. It is built for the GPU you choose by the Clang in Homebrew's LLVM, with nothing of ROCm. gpu.h goes in front of your source: it has the work-item functions, barriers, atomics and the usual maths."),
      h("h3", {}, "How far to trust it"), h("p", {}, "The assembly, bytes, registers and waves are the compiler's own, for a build of this source with these flags. ROCm's compiler is a different version and may choose differently. Nothing runs on a GPU here, so there are no times."),
      h("h3", {}, "Run"), h("p", {}, "AMD's emulator, rocjitsu, runs the kernel on made-up numbers and counts what each instruction did. Set a buffer's length, a value, the grid or the group above the results."),
      h("h3", {}, "Waves and Memory"), h("p", {}, "The same emulator writes down every instruction of every wave and every address. That is an order, not a time. A folder that rocprofv3 recorded on a card has real cycles; give its path in Waves."),
      h("h3", {}, "Issue"), h("p", {}, "Which slot and unit each instruction takes, and which slot runs out first. On RDNA it asks the assembler which two vector instructions could have been one."),
      h("h3", {}, "Caches"), h("p", {}, "Those addresses go through a model of the chip's caches. How waves really take turns isn't known, so four orders are compared: where they disagree, trust the range and not the number."),
      h("h3", {}, "Waits"), h("p", {}, "A wave goes on while its loads are on their way, until a wait instruction. Choose a wait in the assembly to mark what it waits for. The marks follow the straight path to it; where a jump also leads there, it says so."),
      h("h3", {}, "Keys"), h("dl", {}, [["⌘↵", "Build"], ["⌘K", "Commands"], ["1 to 9", "Results tabs"], ["R", "Run"], ["T", "Write a run down step by step"], ["↑ ↓", "In Waves: the step before or after"], ["S", "Compiler steps"], ["?", "This help"]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("form", { method: "dialog", style: "margin-top:16px;text-align:right" }, h("button", { class: "btn" }, "Close"))));
    $("about").showModal();
  };
  $("help").onclick = about;
  const retrace = () => { if (L.on || !S.built) return; T.path = ""; if (!["memory", "caches", "issue"].includes(S.tab)) pickTab("waves"); go_trace(); };
  const steps = () => $("steps").click();
  const rerun = () => { if (L.on || !S.built) return; pickTab("run"); go_run(); };
  const open = KX.palette(() => [["Build", build, "⌘↵"], ["Run in the emulator", () => { leave(); rerun(); }, "R"], ["Write a run down step by step", () => { leave(); retrace(); }, "T"], [L.on ? "Back to the kernel" : "Compiler steps", steps, "S"], ...(L.on ? L.view.commands() : []), ...TABS.map(([id, l], i) => ["Show " + l.toLowerCase(), () => { leave(); pickTab(id); }, String(i + 1)]),
    ...Object.entries(chips).map(([id, c]) => ["Build for " + c.label, () => { $("chip").value = id; build(); }]), ...examples.map((x) => ["Open example " + x.id, () => load(x.source, x.lang, x.id)]),
    ["Switch light and dark", KX.flip], ["Reset the layout", () => { Object.assign(lay, { a: .42, top: .6 }); apply(); }], ["Open the CPU explorer", () => (location.href = "/cpu/")],
    ["Open the GPU explorer", () => (location.href = "/ide/#p=scratch&t=guest_kernel")], ["Open the Tenstorrent explorer", () => (location.href = "/tt/")], ["Help", about, "?"]]);
  $("commands").onclick = open;
  KX.keys({ "mod+enter": build, "mod+k": open, s: steps, r: rerun, t: retrace, "?": about, "shift+?": about, ...Object.fromEntries(TABS.map(([id], i) => [String(i + 1), () => { if (!L.on) pickTab(id); }])) });

  async function start() {
    const q = new URLSearchParams(location.hash.slice(1)), saved = store.get("amd.source"), x = examples.find((y) => y.id === q.get("example")), id = q.get("d");
    if (q.has("chip")) settle({ chip: q.get("chip"), flags: q.get("flags") ?? undefined });
    let done;
    if (x) done = load(x.source, x.lang, x.id);
    else if (id) try { const d = await call("drafted", { id }); done = load(d.source, d.lang, "", d.name); } catch (e) { return fatal(e); }
    else if (saved && saved.text) done = load(saved.text, saved.lang, examples.some((y) => y.id === saved.example && y.source === saved.text) ? saved.example : "");
    else done = load(examples.find((y) => y.id === "saxpy.cl").source, "cl", "saxpy.cl");
    await done;
    if (q.has("lower")) await enter(q);
  }
  window.addEventListener("hashchange", start);
  window.addEventListener("popstate", () => { if (L.on && !location.hash.includes("lower=")) { L.on = false; L.seq++; $("lower").hidden = true; $("main").hidden = false; } });
  await start();
})();
