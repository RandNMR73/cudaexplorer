/* app.js: the Tenstorrent explorer. A bare-metal kernel for one Tensix tile, its RISC-V and Tensix code with what is known
   of ttsim's faithfulness beside each instruction, and the memory it leaves when ttsim runs it. */
"use strict";
(async () => {
  const { $, h, call, store, kind } = KX;
  KX.theme();
  const S = { state: null, ed: null, marks: null, built: null, run: null, seq: 0, busy: false, running: false, tab: "result", op: null, find: "", only: "all" };
  const STATES = { missing: "Not in ttsim", differs: "Differs", partial: "Partly there", same: "Matches the docs", read: "Not compared", unread: "Not audited" };
  const args = () => ({ source: S.ed.getValue(), lang: $("lang").value, chip: $("chip").value, flags: $("flags").value.trim() });
  const facts = (op) => S.state.audit.chips[$("chip").value]?.[op];

  /* ---------------- build */
  async function build() {
    const seq = ++S.seq, a = args();
    store.set("tt.source", { text: a.source, lang: a.lang, example: $("example").value });
    store.set("tt.setup", { chip: a.chip, flags: a.flags });
    S.busy = true; S.error = null; frame(); if (!S.built) draw();
    try {
      const got = await call("compile", a);
      if (seq !== S.seq) return;
      S.problems = got.problems; S.stale = !got.ok && !!S.built;
      if (got.ok) S.built = got;
    } catch (e) { if (seq !== S.seq) return; S.error = e.message; S.problems = []; S.stale = !!S.built; }
    if (S.run && S.run.of !== JSON.stringify(a)) S.run = null;
    S.busy = false; frame(); list(); problems(); draw();
  }
  async function run() {
    if (S.running) return;
    S.running = true; S.runError = null; $("run").disabled = true; pickTab("result");
    await build();
    if (S.error || S.stale || !S.built) S.runError = "Fix the build first.";
    else {
      const a = args();
      try { S.run = { ...(await call("run", a)), of: JSON.stringify(a) }; } catch (e) { S.run = null; S.runError = e.message; }
    }
    S.running = false; $("run").disabled = false; draw();
  }

  function frame() {
    $("flags").classList.toggle("bad", /isn't allowed/.test(S.error || ""));
    document.querySelector(".busy")?.remove();
    if (S.busy) $("listing").parentElement.prepend(h("div", { class: "busy", role: "status", "aria-label": "Building" }));
    const b = S.built, tensix = b ? b.rows.filter((r) => r.vec).length : 0;
    $("listinfo").textContent = b ? (S.stale ? "From the last build that worked. " : "") + `${b.rows.filter((r) => r.text).length} instructions, ${tensix} Tensix` : "";
    $("srcinfo").textContent = b ? b.plan.buffers.map((x) => `${x.name}: ${x.type}[${x.count}]`).join(", ") : "";
  }
  function list() {
    const host = $("listing");
    $("warn").replaceChildren(); S.list = null;
    if (S.error && !S.built) return host.replaceChildren(h("div", { class: "error" }, S.error));
    if (!S.built) return host.replaceChildren(h("div", { class: "empty" }, h("b", {}, "No listing yet"), "Fix the errors under the source and it appears here."));
    const fns = S.built.functions, was = $("core").value;
    $("core").replaceChildren(h("option", { value: "" }, "Every function"), ...fns.map((f) => h("option", { value: f.id }, f.name)));
    $("core").value = fns.some((f) => f.id === was) ? was : "";
    const f = fns.find((x) => x.id === $("core").value), from = f ? f.start : 0, to = f ? f.end : S.built.rows.length;
    S.list = KX.listing(host, { rows: S.built.rows.slice(from, to), functions: fns.filter((x) => x.start >= from && x.end <= to).map((x) => ({ ...x, start: x.start - from })), link: (r) => r.atlas || "/atlas/", onLine: (l) => point(l, true),
      onRow: (i) => { const r = S.built.rows[i + from]; if (r.vec) { S.op = r.op; pickTab("isa"); } if (r.line) S.ed.revealLineInCenterIfOutsideViewport(r.line); } });
    if (S.error) host.prepend(h("div", { class: "error" }, S.error));
    S.built.rows.slice(from, to).forEach((r, i) => {
      if (!r.pipe || (!r.vec && !r.pipe.why)) return;
      S.list.row(i).lastChild.append(h("button", { class: "unit", title: told(r.pipe), onclick: (e) => { e.stopPropagation(); S.at = i + from; S.stagesOpen = false; pickTab("pipeline"); } }, r.pipe.unit ? S.built.pipeline.units[r.pipe.unit] : "Unit unknown"));
    });
    $("warn").replaceChildren(...S.built.early.map((w) => h("button", { onclick: () => { $("core").value = ""; list(); S.list.row(w.row).scrollIntoView({ block: "center" }); point(w.line); } },
      h("span", { class: "lv error" }, "ttsim won't catch this"), `Line ${w.line}: ${w.text}`)),
      ...(S.built.unchecked.length ? [h("p", { class: "note" }, `Built while running, so not in the listing and not checked: ${S.built.unchecked.map((x) => "TT_" + x).join(", ")}. With fixed operands, use TTI_ instead.`)] : []));
    S.list.mark(S.line);
  }
  function point(line, fromList) {
    S.line = line; S.list?.mark(line, !fromList);
    S.marks.set(line ? [{ range: new monaco.Range(line, 1, line, 1), options: { isWholeLine: true, className: "srcline" } }] : []);
  }
  function problems() {
    const all = (S.problems || []).slice().sort((a, b) => a.level.localeCompare(b.level) || a.line - b.line);
    $("problems").replaceChildren(...all.map((p) => h("button", { onclick: () => { S.ed.setPosition({ lineNumber: p.line, column: p.col }); S.ed.revealLineInCenter(p.line); S.ed.focus(); } },
      h("span", { class: "lv " + p.level }, p.level === "error" ? "Error" : "Warning"), `Line ${p.line}: ${p.text}`)));
    monaco.editor.setModelMarkers(S.ed.getModel(), "build", all.map((p) => ({ startLineNumber: p.line, endLineNumber: p.line, startColumn: p.col, endColumn: p.col + 1, message: p.text, severity: p.level === "error" ? 8 : 4 })));
  }

  /* ---------------- results */
  const TABS = [["result", "Result"], ["pipeline", "Pipeline"], ["used", "Instructions used"], ["isa", "All instructions"]];
  function draw() {
    if (!S.state) return;
    const view = { result, pipeline, used, isa }[S.tab]();
    $("tabtools").replaceChildren(...(view.tools || []));
    $("out").replaceChildren(...[].concat(view.body));
  }
  const show = (v, type) => (typeof v === "string" ? v : type === "f32" ? String(+v.toPrecision(6)) : String(v));

  function result() {
    const r = S.run;
    if (S.runError) return { body: h("div", { class: "error" }, S.runError) };
    if (!r) return { body: h("div", { class: "empty" }, h("b", {}, S.running ? "Simulating…" : "Not run yet"), S.running ? "" : "Simulate runs this kernel in ttsim with ⇧⌘↵ and shows what it leaves in L1.") };
    const tools = [kind("simulated")];
    if (r.error) return { tools, body: [h("div", { class: "error" }, h("b", {}, `ttsim stopped: ${r.error.kind}`), h("br"), r.error.means, h("br"), h("span", { class: "code" }, r.error.text)),
      r.error.op && facts(r.error.op) && h("p", { class: "note" }, h("button", { class: "btn", onclick: () => { S.op = r.error.op; pickTab("isa"); } }, `What is known about ${r.error.op}`))].filter(Boolean) };
    const body = [];
    if (!r.finished) body.push(h("div", { class: "error" }, `Still running at the limit of 20 million clocks: ${r.waiting.join(", ")}. A core that waits for data nobody sends looks like this.`));
    const early = S.built.early.length, out = S.built.used.filter((u) => u.state === "read").map((u) => u.op);
    if (early) body.push(h("p", { class: "note", style: "color:var(--bad)" }, `Don't trust these values: ${early === 1 ? "one instruction reads" : early + " instructions read"} a result too early, and ttsim hides it. See the listing.`));
    for (const b of r.buffers.filter((x) => x.out || x.changed)) {
      body.push(h("div", { class: "buf" }, h("b", {}, b.name), h("span", { class: "muted" }, `${b.type}[${b.count}] at ${"0x" + b.address.toString(16)}`), !b.changed && h("span", { class: "muted" }, "The kernel didn't change it")),
        h("div", { class: "values" }, b.values.map((v, i) => h("span", { title: `${b.name}[${i}]` + (b.out ? "" : `, was ${show(b.before[i], b.type)}`) }, show(v, b.type)))));
    }
    if (!r.buffers.some((x) => x.out || x.changed)) body.push(h("div", { class: "empty" }, h("b", {}, "Nothing to show"), "Name a result with a line like //@ out y: f32[32], then write to Y."));
    body.push(h("p", { class: "note" }, "ttsim computes results, not speed. It isn't cycle-accurate, so there are no timings here." + (out.length ? ` This kernel uses instructions we haven't compared with the docs: ${out.join(", ")}.` : "")));
    return { tools, body };
  }

  /* ---------------- the pipeline: units, waits and overlap. Modelled by tt/pipeline.py */
  const cyc = (n) => `${n} cycle${n === 1 ? "" : "s"}`;
  const waitText = (w) => w.for + (w.cycles ? ": " + cyc(w.cycles) + (w.sure ? "" : " at most") : w.sure ? ": time unknown" : ", if it isn't there yet");
  const told = (p) => [p.why, p.takes && `Takes ${p.takes === "1" ? "1 cycle" : p.takes + " cycles"}.`, ...p.waits.map((w) => "Waits for " + waitText(w) + ".")].filter(Boolean).join("\n");
  const docsPage = (s) => `https://github.com/tenstorrent/tt-isa-documentation/blob/${S.state.audit.docs.commit}/TensixTile/${s.includes("BabyRISCV") ? "" : "TensixCoprocessor/"}${s}.md`;
  const SHORT = { front: "Front", sync: "Sync", unpack: "Unpack", fpu: "Matrix", sfpu: "Vector", pack: "Pack", thcon: "Scalar", cfg: "Config", mover: "Mover", misc: "Misc" };

  function pipeline() {
    const flip = h("button", { class: "btn quiet", "aria-pressed": String(!!S.stagesOpen), onclick: () => { S.stagesOpen = !S.stagesOpen; draw(); } }, S.stagesOpen ? "This kernel" : "Every stage");
    if (S.stagesOpen) return { tools: [flip], body: stages() };
    if (!S.built) return { tools: [flip], body: h("div", { class: "empty" }, h("b", {}, S.busy ? "Building…" : "No build yet"), S.busy ? "" : "Fix the errors under the source first.") };
    const b = S.built, units = Object.keys(SHORT), body = [], names = b.pipeline.units;
    for (const f of b.functions) {
      const sum = b.pipeline.functions.find((x) => x.id === f.id), rows = b.rows.slice(f.start, f.end).map((r, i) => [r, i + f.start]).filter(([r]) => r.vec === "tensix");
      if (!sum || !rows.length) continue;
      const later = b.rows.slice(f.start, f.end).filter((r) => r.pipe && r.pipe.unit === null && r.op === "sw").length;
      body.push(h("div", { class: "buf" }, h("b", { class: "plain" }, f.name), h("span", { class: "muted" }, `${sum.instructions} Tensix instructions, ${cyc(sum.waiting)} of waiting that the rules force` + (later ? `. ${later} more are built while running and can't be placed.` : "."))),
        h("div", { class: "wrap" }, h("table", { class: "t left units" }, h("thead", {}, h("tr", {}, h("th", { title: "The earliest cycle it could leave the wait gate, from the last label or call" }, "Earliest"), h("th", {}, "Instruction"), units.map((u) => h("th", { class: "u", title: names[u] }, SHORT[u])), h("th", { title: "Cycles" }, "Cycles"), h("th", {}, "Waits for"))),
          h("tbody", {}, rows.map(([r, i]) => { const p = r.pipe; return h("tr", { "data-row": i, "aria-selected": String(i === S.at), style: "cursor:pointer", onclick: () => { S.at = i; if (r.line) { point(r.line); S.ed.revealLineInCenterIfOutsideViewport(r.line); } } },
            h("td", {}, p.at ?? "–"), h("td", { class: "code" }, r.op),
            units.map((u) => { const own = p.unit === u, near = p.beside.includes(u), plays = p.plays?.includes(u), say = own ? `${names[u]} takes it` : plays ? `${names[u]} takes the instructions it plays` : near ? `${names[u]} may still be working` : "";
              return h("td", { class: "u" }, say && h("span", { class: "cell " + (own || plays ? "own" : "near"), role: "img", "aria-label": say, title: say })); }),
            h("td", {}, p.takes || (p.at === null || p.unit === "front" ? "–" : "Not given")),
            h("td", { class: "waits" }, p.why && h("div", {}, p.why), p.waits.map((w) => h("div", { class: w.sure ? "" : "muted" }, waitText(w), " ", w.source && link("Page", docsPage(w.source)))))); })))));
    }
    if (!body.length) body.push(h("div", { class: "empty" }, h("b", {}, "No Tensix instructions to place"), "RISC-V instructions stay on their own core. Add one with a TTI_ macro, for example TTI_SFPMAD, or open the example units."));
    else body.unshift(h("p", { class: "note" }, h("span", { class: "key" }, h("span", { class: "cell own" }), "takes it"), h("span", { class: "key" }, h("span", { class: "cell near" }), "may still be working on an earlier one of this thread"),
      " These come from Tenstorrent's documents, not from a chip. The chip can be later than the earliest cycle: other threads, L1 and the RISC-V core aren't in the model."));
    requestAnimationFrame(() => $("out").querySelector('tr[aria-selected="true"]')?.scrollIntoView({ block: "center" }));
    return { tools: [kind("modelled"), " ", flip], body };
  }

  function stages() {
    const all = S.state.stages[$("chip").value], PARTS = [["front", "Front end"], ["middle", "Middle"], ["back", "Back end"], ["end", "End"]];
    const val = (x) => { const v = x && (x.value ?? null); return !x ? "" : h("span", { title: [x.note, x.kind[0].toUpperCase() + x.kind.slice(1) + "."].filter(Boolean).join(" ") }, v === null ? "Unknown" : `${x.least ? "At least " : x.most ? "At most " : ""}${typeof v === "number" ? v.toLocaleString("en", { maximumFractionDigits: 2 }) : v}${x.unit ? " " + (v === 1 ? x.unit.replace(/^(\w+?)s(?=$|\/)/, "$1") : x.unit) : ""}`, x.source && h("span", {}, " ", link("Page", x.source))); };
    return [h("p", { class: "note" }, "What an instruction passes through in one Tensix tile, first on the RISC-V core that pushes it and then in the coprocessor. Every figure is from Tenstorrent's documents or worked out from them. An empty cell means nobody has looked, and Unknown that the page doesn't say."),
      ...PARTS.map(([id, name]) => h("div", { class: "wrap" }, h("table", { class: "t left stages" }, h("thead", {}, h("tr", {}, [name, "How many", "Holds", "Width", "Rate", "Delay"].map((t) => h("th", {}, t)))),
        h("tbody", {}, all.filter((s) => s.stage === id).map((s) => h("tr", {}, h("td", {}, h("b", {}, s.name), h("div", { class: "muted" }, s.about)), h("td", { title: `${s.count.note} Used by: ${s.shared_by.note}` }, `${s.count.value} in ${s.core === "riscv" ? "a RISC-V core" : "a coprocessor"}`), h("td", {}, val(s.size)), h("td", {}, val(s.width)), h("td", {}, val(s.rate)), h("td", {}, val(s.latency))))))))];
  }

  const LINKS = { compare: () => ["Our comparison", "https://github.com/RandNMR73/cudaexplorer/tree/main/tt/audit"], table: () => ["ttsim's instruction table", `https://github.com/tenstorrent/ttsim/tree/${S.state.audit.ttsim.commit}/data`],
    encoding: () => ["Docs' encoding diagrams", `https://github.com/tenstorrent/tt-isa-documentation/blob/${S.state.audit.docs.commit}/Diagrams/Src/Bits32.py`],
    source: (n) => [`ttsim's source, line ${n.line}`, `https://github.com/tenstorrent/ttsim/blob/${S.state.audit.ttsim.commit}/src/tensix.cpp#L${n.line}`], issue: (n) => ["ttsim issue " + n.url.split("/").pop(), n.url], read: () => null };
  const page = (x) => `https://github.com/tenstorrent/tt-isa-documentation/blob/${S.state.audit.docs.commit}/TensixTile/TensixCoprocessor/${x.page}.md`;
  const link = (text, url) => h("a", { href: url, target: "_blank", rel: "noreferrer" }, text);
  function detail(op) {
    const x = facts(op);
    if (!x) return h("div", { class: "empty" }, h("b", {}, "Choose an instruction"), "Its known limits in ttsim appear here.");
    return h("div", { class: "detail" }, h("h3", {}, op), h("span", { class: "st " + x.state }, STATES[x.state]), h("span", {}, "  ", h("a", { href: "/atlas/tt/" + op, target: "isa" }, "Its bits, times and rules")), x.page && h("span", {}, "  ", link("Tenstorrent's page", page(x))),
      h("ul", {}, x.notes.map((n) => { const l = LINKS[n.from]?.(n); return h("li", {}, n.text, l && h("span", { class: "src" }, link(l[0], l[1]))); })));
  }

  function used() {
    if (!S.built) return { body: h("div", { class: "empty" }, h("b", {}, S.busy ? "Building…" : "No build yet"), S.busy ? "" : "Fix the errors under the source first.") };
    if (!S.built.used.length) return { body: h("div", { class: "empty" }, h("b", {}, "No Tensix instructions"), "This kernel only uses the RISC-V cores. Add one with a TTI_ macro, for example TTI_SFPMAD.") };
    return { body: h("div", { class: "wrap" }, h("table", { class: "t left" }, h("thead", {}, h("tr", {}, ["Instruction", "Times", "In ttsim", "What to know"].map((t) => h("th", {}, t)))),
      h("tbody", {}, S.built.used.map((u) => h("tr", { style: "cursor:pointer", onclick: () => { S.op = u.op; pickTab("isa"); } }, h("td", { class: "code" }, u.op), h("td", {}, u.count), h("td", {}, h("span", { class: "st " + u.state }, STATES[u.state])),
        h("td", {}, (u.notes.find((n) => n.from === "issue") || u.notes.find((n) => n.from === "source") || u.notes.at(-1) || { text: "" }).text)))))) };
  }

  function isa() {
    const ops = Object.entries(S.state.audit.chips[$("chip").value] || {}), names = h("div", { class: "names" }), side = h("div", {});
    const pick = (op) => { S.op = op; side.replaceChildren(detail(op)); names.querySelectorAll("button").forEach((b) => b.setAttribute("aria-current", b.dataset.op === op)); };
    const fill = () => {
      const got = ops.filter(([op, x]) => op.includes(S.find.toUpperCase()) && (S.only === "all" || x.state === S.only));
      names.replaceChildren(...(got.length ? got.map(([op, x]) => h("button", { "data-op": op, "aria-current": String(op === S.op), onclick: () => pick(op) }, h("span", { class: "n" }, op), h("span", { class: "st " + x.state }, STATES[x.state])))
        : [h("p", { class: "note" }, "No instruction matches.")]));
    };
    const count = (s) => ops.filter(([, x]) => x.state === s).length;
    const find = h("input", { class: "field", type: "search", placeholder: "Find", "aria-label": "Find an instruction", value: S.find, oninput: (e) => { S.find = e.target.value; fill(); } });
    const only = h("select", { class: "field", "aria-label": "Show", onchange: (e) => { S.only = e.target.value; fill(); } }, h("option", { value: "all" }, `All ${ops.length}`),
      Object.entries(STATES).filter(([s]) => count(s)).map(([s, t]) => h("option", { value: s, selected: s === S.only }, `${t} (${count(s)})`)));
    fill(); side.replaceChildren(detail(S.op));
    const out = h("div", { class: "isa" }, names, side);
    requestAnimationFrame(() => names.querySelector('[aria-current="true"]')?.scrollIntoView({ block: "center" }));
    return { tools: [find, " ", only], body: out };
  }

  /* ---------------- layout, keys, start */
  const lay = Object.assign({ a: .46, top: .6 }, store.get("tt.layout", {}));
  const apply = () => {
    $("cols").style.setProperty("--a", lay.a + "fr"); $("cols").style.setProperty("--b", 1 - lay.a + "fr");
    $("main").style.setProperty("--top", lay.top + "fr"); $("main").style.setProperty("--bottom", 1 - lay.top + "fr"); store.set("tt.layout", lay);
  };
  KX.splitter($("s1"), { get: () => lay.a, set: (v) => { lay.a = v; apply(); } });
  KX.splitter($("s2"), { row: true, get: () => lay.top, set: (v) => { lay.top = v; apply(); } });
  const pickTab = KX.tabs($("tabs"), TABS, (id) => { S.tab = id; draw(); }, "tt.tab");

  const fatal = (e) => { $("editor").querySelector(":scope > .empty")?.remove(); $("out").replaceChildren(h("div", { class: "error" }, e.message || "The editor didn't load. Reload the page.")); };
  try { S.state = await call("state"); } catch (e) { return fatal(e); }
  const st = S.state.status;
  if (!st.ready) {
    $("build").disabled = $("run").disabled = true;
    $("out").replaceChildren(h("div", { class: "empty" }, h("b", {}, "One step left"), st.missing.length ? `This needs ${st.missing.join(", and ")}.` : "Run python3 explorer.py tt-setup in a terminal, then reload. It fetches ttsim's source from Tenstorrent's GitHub and builds it here, in about a minute."));
    return;
  }
  const setup = store.get("tt.setup", {});
  $("chip").append(...Object.entries(S.state.chips).map(([id, c]) => h("option", { value: id }, c.label)));
  $("chip").value = setup.chip in S.state.chips ? setup.chip : "bh";
  $("flags").value = setup.flags ?? "-O2";
  let timer;
  try { S.ed = await KX.editor($("editor"), { onChange: () => { clearTimeout(timer); timer = setTimeout(build, 700); }, onLine: (l) => point(l) }); } catch (e) { return fatal(e); }
  S.marks = S.ed.createDecorationsCollection();
  $("build").disabled = $("run").disabled = false;
  const examples = S.state.examples;
  $("example").append(h("option", { value: "" }, "Your source"), ...examples.map((x) => h("option", { value: x.id }, x.id)));
  function load(text, lang, example) {
    $("example").value = example || ""; $("lang").value = lang || "c"; S.run = null; S.runError = null; S.built = null;
    monaco.editor.setModelLanguage(S.ed.getModel(), lang === "c++" ? "kx-cpp" : "kx-c");
    S.ed.setValue(text); clearTimeout(timer);
    return build();
  }
  $("example").onchange = (e) => { const x = examples.find((y) => y.id === e.target.value); if (x) load(x.source, "c", x.id); };
  $("lang").onchange = (e) => { monaco.editor.setModelLanguage(S.ed.getModel(), e.target.value === "c++" ? "kx-cpp" : "kx-c"); build(); };
  $("chip").onchange = build; $("core").onchange = list;
  $("flags").addEventListener("change", build);
  $("flags").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.metaKey) e.target.blur(); });
  $("build").onclick = build; $("run").onclick = run;
  const about = () => {
    $("about").replaceChildren(h("div", { class: "help" }, h("h2", {}, "Tenstorrent explorer"),
      h("p", {}, "Write functions called brisc, unpack, math or pack. Each runs on that RISC-V core of one Tensix tile, with nothing of TT-Metal in between. TTI_ macros push Tensix instructions."),
      h("h3", {}, "How far to trust it"), h("p", {}, `ttsim ${S.state.audit.ttsim.tag} is Tenstorrent's own simulator. It lacks some instructions, refuses some modes and doesn't model some hardware bugs. Most instructions were checked by running the pseudocode in Tenstorrent's documentation beside ttsim on random inputs. A few, such as UNPACR and PACR, were only read and say "Not compared". Nothing was checked on a real chip.`),
      h("h3", {}, "The //@ lines"), h("p", {}, "//@ x: f32[32] = -4 .. 4 makes an input called X, and //@ out y: f32[32] a result called Y. Types are f32, i32, u32, u16 and u8."),
      h("h3", {}, "Keys"), h("dl", {}, [["⌘↵", "Build"], ["⇧⌘↵", "Simulate"], ["⌘K", "Commands"], ["1 to 4", "Results tabs"], ["?", "This help"]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("h3", {}, "Instructions"), h("p", {}, "Click an instruction's name in the listing to look it up in the ", h("a", { href: "/atlas/", target: "isa" }, "instruction atlas"), ": its bits, what it reads and writes, its documented times and the order to keep."),
      h("form", { method: "dialog", style: "margin-top:16px;text-align:right" }, h("button", { class: "btn" }, "Close"))));
    $("about").showModal();
  };
  $("help").onclick = about;
  const open = KX.palette(() => [["Build", build, "⌘↵"], ["Simulate", run, "⇧⌘↵"], ...TABS.map(([id, l], i) => ["Show " + l.toLowerCase(), () => pickTab(id), String(i + 1)]),
    ...Object.entries(S.state.chips).map(([id, c]) => ["Build for " + c.label, () => { $("chip").value = id; build(); }]), ...examples.map((x) => ["Open example " + x.id, () => load(x.source, "c", x.id)]),
    ["Look up an instruction", () => window.open("/atlas/", "isa")], ["Switch light and dark", KX.flip], ["Reset the layout", () => { Object.assign(lay, { a: .46, top: .6 }); apply(); }], ["Open the CPU explorer", () => (location.href = "/cpu/")],
    ["Open the GPU explorer", () => (location.href = "/ide/#p=scratch&t=guest_kernel")], ["Open the AMD GPU explorer", () => (location.href = "/amd/")], ["Help", about, "?"]]);
  $("commands").onclick = open;
  KX.keys({ "mod+enter": build, "mod+shift+enter": run, "mod+k": open, "?": about, "shift+?": about, ...Object.fromEntries(TABS.map(([id], i) => [String(i + 1), () => pickTab(id)])) });

  async function start() {
    const id = new URLSearchParams(location.hash.slice(1)).get("d"), saved = store.get("tt.source");
    if (id) try { const d = await call("drafted", { id }); return load(d.source, d.lang); } catch (e) { fatal(e); }
    if (saved && saved.text) return load(saved.text, saved.lang, saved.example);
    return load(examples.find((x) => x.id === "square").source, "c", "square");
  }
  window.addEventListener("hashchange", start);
  await start();
})();
