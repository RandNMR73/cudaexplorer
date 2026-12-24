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
      onRow: (i) => { const r = S.built.rows[i + from]; if (!r.text) return; S.op = base(r.op); S.row = r; waited(r); if (r.line) S.ed.revealLineInCenterIfOutsideViewport(r.line); if (S.tab === "isa") draw(); } });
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
  const TABS = [["regs", "Registers and waves"], ["waits", "Waits"], ["mix", "Instruction mix"], ["isa", "All instructions"], ["run", "Run"]];
  const nothing = () => ({ body: h("div", { class: "empty" }, h("b", {}, S.busy ? "Building…" : "No build yet"), S.busy ? "" : "Fix the errors under the source first.") });
  const shown = () => S.built.kernels.filter((k) => !$("kernel").value || k.name === $("kernel").value);
  const from = () => h("span", { class: "muted" }, "From the compiler. Nothing ran.");
  function draw() {
    if (!S.state) return;
    const view = S.tab === "isa" ? isa() : S.built ? { regs, waits, mix, run }[S.tab]() : nothing();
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
      mine && mine.latency != null && h("p", {}, KX.kind("modelled"), ` ${many(mine.latency, "cycle")} until the result can be used, in the table LLVM uses to choose an order. Nobody here has measured it.`));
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
      h("h3", {}, "Waits"), h("p", {}, "A wave goes on while its loads are on their way, until a wait instruction. Choose a wait in the assembly to mark what it waits for. The marks follow the straight path to it; where a jump also leads there, it says so."),
      h("h3", {}, "Keys"), h("dl", {}, [["⌘↵", "Build"], ["⌘K", "Commands"], ["1 to 5", "Results tabs"], ["R", "Run"], ["S", "Compiler steps"], ["?", "This help"]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("form", { method: "dialog", style: "margin-top:16px;text-align:right" }, h("button", { class: "btn" }, "Close"))));
    $("about").showModal();
  };
  $("help").onclick = about;
  const steps = () => $("steps").click();
  const rerun = () => { if (L.on || !S.built) return; pickTab("run"); go_run(); };
  const open = KX.palette(() => [["Build", build, "⌘↵"], ["Run in the emulator", () => { leave(); rerun(); }, "R"], [L.on ? "Back to the kernel" : "Compiler steps", steps, "S"], ...(L.on ? L.view.commands() : []), ...TABS.map(([id, l], i) => ["Show " + l.toLowerCase(), () => { leave(); pickTab(id); }, String(i + 1)]),
    ...Object.entries(chips).map(([id, c]) => ["Build for " + c.label, () => { $("chip").value = id; build(); }]), ...examples.map((x) => ["Open example " + x.id, () => load(x.source, x.lang, x.id)]),
    ["Switch light and dark", KX.flip], ["Reset the layout", () => { Object.assign(lay, { a: .42, top: .6 }); apply(); }], ["Open the CPU explorer", () => (location.href = "/cpu/")],
    ["Open the GPU explorer", () => (location.href = "/ide/#p=scratch&t=guest_kernel")], ["Open the Tenstorrent explorer", () => (location.href = "/tt/")], ["Help", about, "?"]]);
  $("commands").onclick = open;
  KX.keys({ "mod+enter": build, "mod+k": open, s: steps, r: rerun, "?": about, "shift+?": about, ...Object.fromEntries(TABS.map(([id], i) => [String(i + 1), () => { if (!L.on) pickTab(id); }])) });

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
