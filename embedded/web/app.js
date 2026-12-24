/* app.js: the embedded explorer. One function, built for a Raspberry Pi or a microcontroller, with what its loop should cost,
   how much of the chip it takes, and what it does in QEMU. Everything it shows comes from embedded/emapi.py. */
"use strict";
(async () => {
  const { $, h, call, store, num, size, kind } = KX;
  KX.theme();
  const S = { state: null, ed: null, marks: null, built: null, run: null, seq: 0, busy: false, running: false, tab: "cost", loop: 0, times: {}, all: null, name: "", fn: null, inside: {}, part: {}, pairs: {} };
  const args = () => ({ source: S.ed.getValue(), lang: $("lang").value, board: $("board").value, flags: $("flags").value.trim(), function: S.fn });
  const board = () => S.state.boards[$("board").value];
  const fact = (unit, name, b = board()) => b.facts.find((x) => x.unit === unit && x.name === name);
  const loops = () => S.built?.loops || [];

  /* ---------------- build */
  async function build() {
    const seq = ++S.seq, a = args(), of = JSON.stringify(a);
    if ($("example").value && !S.state.examples.some((x) => x.id === $("example").value && x.source === a.source)) $("example").value = "";
    store.set("em.source", { text: a.source, lang: a.lang, example: $("example").value });
    store.set("em.board", a.board); store.set("em.flags." + a.board, a.flags);
    S.busy = true; S.error = null; frame(); if (!S.built) draw();
    try {
      let got = await call("compile", a);
      if (seq !== S.seq) return;
      if (got.choose) { S.names = got.choose; S.fn = got.choose[0]; return build(); }
      if (got.ok) S.names = got.plan.functions.map((x) => x.name);
      S.problems = got.problems; S.stale = !got.ok && !!S.built;
      if (got.ok) { S.built = got; S.of = of; S.loop = 0; S.times = { 0: got.timing || { error: got.timing_error } }; }
    } catch (e) { if (seq !== S.seq) return; if (S.fn && /^There is no function/.test(e.message)) { S.fn = null; return build(); } S.error = e.message; S.problems = []; S.names = null; S.stale = !!S.built; }
    if (S.run && S.run.of !== of) S.run = null;
    if (S.all && S.all.of !== a.source + a.lang + a.function) S.all = null;
    S.runError = null; S.share = null; S.busy = false; frame(); list(); problems(); draw(); forms(); counts();
  }
  async function run() {
    if (S.running) return;
    leave(); S.running = true; S.run = null; $("run").disabled = true; pickTab("run");
    await build();
    if (S.error || S.stale || !S.built) S.runError = "Fix the build first.";
    else {
      const a = args();
      try { S.run = { ...(await call("run", a)), of: JSON.stringify(a) }; } catch (e) { S.run = null; S.runError = e.message; }
    }
    S.running = false; $("run").disabled = false; draw();
  }
  /* Where a time leaves out calls, how much of the work they are: one short count in QEMU, asked for by itself. */
  const soft = () => S.built && !S.stale && S.built.rows.some((r) => ["float", "divide", "long"].includes(r.soft)) && !S.state.cannot_run[$("board").value];
  async function counts() {
    if (!soft()) return;
    const seq = S.seq;
    let got; try { got = await call("share", args()); } catch (e) { return; }
    if (seq !== S.seq) return;
    S.share = got; frame(); draw();
  }
  function theirs() {
    const x = S.share, of = x && x.library / (x.kernel + x.library);
    return !x?.library ? "" : `${of > .5 ? "most of the work" : "part of the work"}: ${of > .99 && of < 1 ? "over 99" : Math.round(100 * of)}% of the instructions that ran in QEMU`;
  }
  /* The time of a loop other than the main one, asked for when it is chosen. */
  async function choose(i) {
    S.loop = i; frame(); mark(true);
    if (!S.times[i]) {
      const l = loops()[i], seq = S.seq;
      let got; try { got = await call("timing", { ...args(), start: l.start, end: l.end }); } catch (e) { got = { error: e.message }; }
      if (seq !== S.seq) return;
      S.times[i] = got;
    }
    frame(); draw();
  }

  function frame() {
    $("flags").classList.toggle("bad", /isn't allowed/.test(S.error || ""));
    document.querySelector(".busy")?.remove();
    if (S.busy) $("listing").parentElement.prepend(h("div", { class: "busy", role: "status", "aria-label": "Building" }));
    const b = S.built;
    $("listinfo").textContent = b ? (S.stale ? "From the last build that worked. " : "") + size(b.memory.code + b.memory.constants) : "";
    $("listinfo").title = "Code and constants";
    const names = S.names || [];
    $("fn").hidden = names.length < 2;
    $("fn").replaceChildren(...names.map((x) => h("option", { value: x, selected: x === (S.fn || b?.function) }, x)));
    $("says").replaceChildren(...(b && !S.error ? [b.plan.says, " ", h("span", { class: "muted" }, b.plan.made_up.length ? `Set one with a line such as //@ ${(b.plan.made_up.map((x) => /^\w+/.exec(x)).find(Boolean) || ["n"])[0]} = 64.` : "")] : []));
    const all = loops(), t = S.times[S.loop];
    $("loop").replaceChildren(...(!b ? [] : !all.length ? [h("span", { class: "muted" }, "Nothing to time")] : [
      all.length > 1 ? h("select", { class: "field", "aria-label": "Loop", onchange: (e) => choose(+e.target.value) }, all.map((l, i) => h("option", { value: i, selected: i === S.loop }, `Loop at line ${l.lines[0] ?? "?"}${l.function === b.function ? "" : " in " + l.function}`)))
        : h("span", {}, all[0].whole ? "The whole function, once" : `Loop at line ${all[0].lines[0] ?? "?"}`),
      ...(!t ? [h("span", { class: "muted" }, "Timing…")] : t.error ? [h("span", { class: "muted" }, "No time for it. See Cost."), theirs() && h("span", { class: "calls" }, "Its software routines are " + theirs())]
        : [h("b", {}, t.text_each ? `${t.text_each} cycles an element` : `${t.text_cycles} cycles a ${t.whole ? "call" : "pass"}`), kind(t.kind), t.elements > 1 && h("span", { class: "muted" }, `${t.text_cycles} for a pass of ${t.elements}`),
          !t.complete && h("span", { class: "calls", title: "Simulated in QEMU, with this explorer's own library" }, `plus ${t.call_count} call${t.call_count > 1 ? "s" : ""}` + (theirs() ? ", " + theirs() : ", not counted"))])].filter(Boolean)));
  }
  const mark = (go) => { const l = loops()[S.loop]; if (!S.list || !l) return; S.list.inside((i) => i >= l.start && i <= l.end); if (go) S.list.center(l.start); };
  function list() {
    const host = $("listing"); S.list = null;
    if (S.error && !S.built) return host.replaceChildren(h("div", { class: "error" }, S.error));
    if (!S.built) return host.replaceChildren(h("div", { class: "empty" }, h("b", {}, "No listing yet"), "Fix the errors under the source and it appears here."));
    S.list = KX.listing(host, { rows: S.built.rows, functions: S.built.functions, onLine: (l) => point(l, true), onRow: (i) => { const r = S.built.rows[i]; if (r.line) S.ed.revealLineInCenterIfOutsideViewport(r.line); } });
    mark(true); S.list.mark(S.line);
  }
  function point(line, fromList) {
    S.line = line; S.list?.mark(line, !fromList);
    S.marks.set(line ? [{ range: new monaco.Range(line, 1, line, 1), options: { isWholeLine: true, className: "srcline" } }] : []);
  }
  function problems() {
    const all = (S.problems || []).slice().sort((a, b) => a.level.localeCompare(b.level) || a.line - b.line);
    $("problems").replaceChildren(...(S.error && S.built ? [h("p", { role: "alert" }, h("span", { class: "lv error" }, "Can't build"), S.error)] : []), ...all.map((p) => h("button", { onclick: () => { S.ed.setPosition({ lineNumber: p.line, column: p.col }); S.ed.revealLineInCenter(p.line); S.ed.focus(); } },
      h("span", { class: "lv " + p.level }, p.level === "error" ? "Error" : "Warning"), `Line ${p.line}: ${p.text}`)));
    monaco.editor.setModelMarkers(S.ed.getModel(), "build", all.map((p) => ({ startLineNumber: p.line, endLineNumber: p.line, startColumn: p.col, endColumn: p.col + 1, message: p.text, severity: p.level === "error" ? 8 : 4 })));
  }

  /* ---------------- results */
  const TABS = [["cost", "Cost"], ["run", "Simulation"], ["all", "Every board"], ["memory", "Memory"], ["core", "Inside the core"], ["chip", "Board"]];
  function draw() {
    if (!S.state) return;
    const v = { cost, run: ran, all: every, memory: () => inner("memory"), core: () => inner("core"), chip }[S.tab]();
    $("tabtools").replaceChildren(...(v.tools || []));
    $("out").replaceChildren(...[].concat(v.body).filter(Boolean));
  }
  const table = (head, rows) => h("div", { class: "wrap" }, h("table", { class: "t left" }, h("thead", {}, h("tr", {}, head.map((x) => h("th", {}, x)))), h("tbody", {}, rows)));
  const share = (x, whole) => size(x) + (whole ? `, ${x / whole < .0001 ? "under 0.01" : (100 * x / whole).toFixed(x / whole < .01 ? 2 : 1)}% of ${size(whole)}` : "");
  const waiting = () => ({ body: h("div", { class: "empty" }, h("b", {}, S.busy ? "Building…" : "No build yet"), S.busy ? "" : "Fix the errors under the source first.") });

  function cost() {
    const b = S.built, t = S.times[S.loop];
    if (!b) return waiting();
    const m = b.memory, k = m.stack[b.function], out = [], add = (name, ...x) => out.push(h("dt", {}, name), h("dd", {}, ...x)), p = (...x) => h("p", {}, ...x);
    if (!loops().length) add("Time", "There is nothing to time in this build.");
    else if (!t) add("Time", "Timing…");
    else if (t.error) add("Time", t.error);
    else {
      add("Time", h("b", {}, t.text_each ? `${t.text_each} cycles an element` : `${t.text_cycles} cycles a ${t.whole ? "call" : "pass"}`), kind(t.kind), t.text_each && p(`One pass of the loop does ${t.elements} element${t.elements > 1 ? "s" : ""} in ${t.instructions} instructions, and takes ${t.text_cycles} cycles. An element is one pass of the innermost loop in your source.`),
        t.low.map((x) => p(`LLVM's table alone gives ${num(t.model, 0)} cycles a pass. ${x.text}`)), t.text && p(t.text), t.limit && p(t.limit.text), t.warn && p(t.warn), p(t.assumes));
      if (!t.complete) add("Calls", h("b", {}, theirs() ? `${t.call_count} calls a pass, ${theirs()}` : `${t.call_count} calls a pass, not in the time`), theirs() && kind("simulated"), p(theirs() ? "Counted in QEMU with this explorer's own library. A real board's library takes a different number." : "What they take depends on the library."));
      if (t.ports.length && !t.low.length) add("Busiest parts", t.ports.slice().sort((x, y) => y.use - x.use).slice(0, 5).map((x) => `${x.name}: ${num(x.use)}`).join(" · "), p("Cycles of work for each part of the core in one iteration."));
    }
    for (const n of b.notes) add({ float: "Software floating point", divide: "Software divide", long: "64-bit maths", unaligned: "Unaligned data" }[n.sort] || "Watch", n.text, p(n.try));
    if (b.flash) add("Flash", b.flash.text, b.flash.wait && kind(b.flash.wait.kind), p("Source: " + (b.flash.wait ? b.flash.wait.source : b.flash.source)));
    add("Code", share(m.code + m.constants, m.flash_size), m.constants ? p(`${size(m.constants)} of it is constants.`) : "");
    add("Stack", k ? `${size(k.bytes)} in ${b.function} itself` + (k.fixed ? "" : ", and more that depends on the input") : "Not reported by the compiler", p("What it calls needs more. Simulate measures how deep it really goes."));
    add("Data", h("span", { class: m.ram_size && m.buffers + m.variables > m.ram_size ? "bad" : "" }, `${share(m.buffers + m.variables, m.ram_size)} at n = ${m.n.toLocaleString("en-US")}`), m.ram_size && m.buffers + m.variables > m.ram_size ? p("That doesn't fit. Set a smaller //@ n.") : "");
    return { body: h("dl", { class: "facts" }, out) };
  }

  const words = (c) => (c.same ? "The same bits" : c.max == null ? "Not finite" : `Largest difference ${c.max.toPrecision(2)}, at ${c.buffer}[${c.index}]`);
  function ran() {
    const r = S.run, no = S.state.cannot_run[$("board").value];
    if (S.runError) return { body: h("div", { class: "error" }, S.runError) };
    if (!r) return { body: h("div", { class: "empty" }, h("b", {}, S.running ? "Simulating…" : no ? "Can't simulate this one" : "Not run yet"), S.running ? "" : no || `Simulate runs it in ${board().emulator.says}, and checks the results against this Mac.`) };
    const c = r.ran, total = c.kernel + c.library, line = (n) => S.ed.getModel().getLineContent(Math.min(n, S.ed.getModel().getLineCount())).trim();
    const head = [];
    const add = (name, ...x) => head.push(h("dt", {}, name), h("dd", {}, ...x));
    if (r.mac.ok === null) add("Against this Mac", h("b", {}, "Not compared"), ". " + r.mac.why[0].toUpperCase() + r.mac.why.slice(1));
    else add("Against this Mac", h("b", { class: r.mac.ok ? "good" : "bad" }, r.mac.ok ? "Right" : "Wrong"), `. ${words(r.mac)}, at n = ${r.n.toLocaleString("en-US")}`);
    if (r.reference) add("Against reference()", h("b", { class: r.reference.ok ? "good" : "bad" }, r.reference.ok ? "Right" : "Wrong"), `. ${words(r.reference)}`);
    add("Instructions", `${total.toLocaleString("en-US")} at n = ${c.n}${c.cut ? ", when it was cut off" : ""}: ${c.kernel.toLocaleString("en-US")} in this file's code, ${c.library.toLocaleString("en-US")} in library routines`, c.note && h("p", {}, c.note));
    add("Stack", `${size(r.stack)} touched`);
    add("Machine", r.says + ".", h("p", {}, "QEMU shows that code is right and what ran. It doesn't model time, so there is none here."), ...r.notes.map((x) => h("p", {}, x)));
    const rows = c.lines.map((x) => h("tr", { onmouseenter: () => point(x.line) }, h("td", {}, x.line), h("td", {}, x.times.toLocaleString("en-US")), h("td", {}, (100 * x.times / total).toFixed(1) + "%"), h("td", { class: "code" }, line(x.line))));
    const lib = c.library_parts.map((x) => h("tr", {}, h("td", {}, "Library"), h("td", {}, x.times.toLocaleString("en-US")), h("td", {}, (100 * x.times / total).toFixed(1) + "%"), h("td", { class: "code" }, x.name)));
    return { tools: [kind("simulated")], body: [h("dl", { class: "facts" }, head), table(["Line", "Instructions", "Share", "Code"], [...rows, ...lib])] };
  }

  async function compare() {
    const a = args(); S.all = { of: a.source + a.lang + a.function, busy: true }; draw();
    try { S.all = { of: S.all.of, ...(await call("compare", { source: a.source, lang: a.lang, function: a.function })) }; } catch (e) { S.all = { of: S.all.of, error: e.message }; }
    draw();
  }
  function every() {
    const x = S.all, sorts = { float: "floating point", divide: "divide", long: "64-bit maths", unaligned: "unaligned data", copy: "copies" };
    if (!x) return { body: h("div", { class: "empty" }, h("b", {}, "The same function on every board"), h("button", { class: "btn", style: "margin-top:10px", onclick: compare }, "Build for all")) };
    if (x.busy) return { body: h("div", { class: "empty" }, h("b", {}, "Building for each board…")) };
    if (x.error) return { body: h("div", { class: "error" }, x.error) };
    return { body: [h("p", { class: "note" }, x.says), table(["Board", "Core", "Cycles an element", "Cycles a pass", "Elements a pass", "", "Code", "Stack", "In software"], x.rows.map((r) => { const t = r.timing, m = r.memory;
      return h("tr", { class: r.board === $("board").value ? "me" : "", style: "cursor:pointer", onclick: () => { $("board").value = r.board; swap(); } }, h("td", {}, r.name), h("td", {}, r.core), h("td", {}, t ? h("b", {}, t.text_each || "–") : "None", !t && h("p", { class: "note", style: "margin:0;padding:0" }, r.error)),
        h("td", {}, t && t.text_cycles), h("td", {}, t && (t.elements || "–")), h("td", {}, t && kind(t.kind), t && t.own === false && h("span", { class: "muted" }, ` with ${t.table}'s table`)), h("td", { class: "size" }, m ? size(m.code + m.constants) : ""), h("td", { class: "size" }, m?.stack[m.function] ? size(m.stack[m.function].bytes) : ""), h("td", {}, (r.notes || []).map((n) => sorts[n]).join(", "))); })),
      h("p", { class: "note" }, "Cheapest first. An element is one pass of the innermost loop in your source; the compiler does several in one pass of the machine code, and a different number for each core. “At least” leaves out calls to software routines, or an instruction whose time isn't known, so those rows come last. Each board has its own usual flags. No emulator ran.")] };
  }

  /* ---------------- the board's memory levels, and the inside of its core: chosen part by part (cache/FORMAT.md, core/FORMAT.md) */
  const web = (t) => { const m = /https?:\/\/[^\s,;]+/.exec(t); if (!m) return [t]; const at = m[0].replace(/\.$/, ""); return [t.slice(0, m.index), h("a", { href: at, target: "_blank", rel: "noreferrer" }, at), t.slice(m.index + at.length)]; };
  const FIELDS = { count: "How many", shared_by: "Shared by", size: "Size", width: "Width", packs: "Instructions a place holds", sector: "Sector", line: "Line", ways: "Ways", sets: "Sets", banks: "Banks", latency: "Latency", rate: "Rate", bandwidth: "Bandwidth", misses_in_flight: "Misses in flight", write: "Writes go", allocate: "A write miss brings the line in", inclusive: "Keeps what the level above has", replacement: "Drops", coherent: "Sees other cores' writes" };
  const SAYS = { joined: "Together", kept: "Apart", removed: "Removed", unknown: "Not known" };
  const amount = (v) => {
    if (v.value == null) return "Not known";
    const x = v.value, one = x === 1 ? { cycles: "cycle", entries: "entry", instructions: "instruction", pages: "page", cores: "core", lines: "line" }[v.unit] : null;
    return (v.least ? "at least " : v.most ? "at most " : "") + (x === true ? "yes" : x === false ? "no" : typeof x === "number" ? +x.toPrecision(x < 1 ? 2 : 6) + "" : x).replace(/\B(?<!\..*)(?=(\d{3})+(?!\d))/g, ",") + (v.unit ? " " + (one || v.unit) : "");
  };
  function short(x, what) {
    const got = (what === "memory" ? ["size", "latency"] : x.kind_of === "width" ? ["width"] : x.kind_of === "unit" ? ["latency", "rate"] : ["size", "latency"]).map((k) => x[k]).filter(Boolean);
    const known = got.filter((v) => v.value != null);
    return known.length ? known.map((v) => amount(v) + (v.weak ? " (weak source)" : "")).join(", ") : got.length ? "Not known" : x.cases ? x.cases.length + (x.cases.length > 1 ? " cases" : " case") : "";
  }
  function inner(what) {
    const id = $("board").value, d = S.inside[id];
    if (!d) { S.inside[id] = { busy: true }; call("inside", { board: id }).then((x) => { S.inside[id] = x; }, (e) => { S.inside[id] = { error: e.message }; }).then(draw); }
    if (!d || d.busy) return { body: h("div", { class: "empty" }, "Loading…") };
    if (d.error) return { body: h("div", { class: "error" }, d.error) };
    const list = what === "memory" ? d.memory : d.pipeline, at = Object.fromEntries(list.map((x) => [x.id, x])), chosen = at[S.part[what]] || list[0], seen = new Set();
    const card = (x) => {
      const again = seen.has(x.id); seen.add(x.id);
      const text = short(x, what);
      return h("button", { class: "part" + (x === chosen ? " on" : "") + (again ? " again" : ""), "aria-pressed": String(x === chosen), title: x.about || "", onclick: () => { S.part[what] = x.id; const y = $("out").querySelector(".drawn").scrollTop; draw(); $("out").querySelector(".drawn").scrollTop = y; $("out").querySelector(".part.on")?.focus({ preventScroll: true }); } }, h("b", {}, x.name), h("span", { class: text === "Not known" ? "none" : "" }, text));
    };
    let drawing;
    if (what === "memory") {
      const asked = new Set(list.map((x) => x.next)), ways = Object.entries(d.start || Object.fromEntries(list.filter((x) => !asked.has(x.id)).map((x) => [x.name, x.id])));
      drawing = h("div", { class: "ways" }, ways.map(([name, go]) => { const row = []; for (const met = new Set(); go && at[go] && !met.has(go); go = at[go].next) { met.add(go); if (row.length) row.push(h("i", { "aria-hidden": "true" }, "→")); row.push(card(at[go])); } return h("div", { class: "way" }, d.start && h("span", { class: "muted" }, name), row); }));
      const rest = list.filter((x) => !seen.has(x.id));
      if (rest.length) drawing.append(h("div", { class: "way" }, d.start && h("span", { class: "muted" }, "Also there"), rest.map(card)));
    } else drawing = h("div", { class: "stages" }, [["front", "Front end"], ["middle", "Issue"], ["back", "Units"], ["end", "Finish"]].map(([k, title]) => h("section", {}, h("h3", {}, title), list.filter((x) => x.stage === k).map(card))));
    const value = (v, name) => [h("dt", {}, name), h("dd", {}, h("span", { class: v.value == null ? "muted" : "" }, amount(v)), v.kind === "unknown" ? "" : kind(v.kind), v.by && h("span", { class: "muted" }, " by " + v.by), v.weak && h("span", { class: "weak" }, "weak source"), v.note && h("p", {}, v.note), h("p", { class: "from" }, web(v.source)))];
    const detail = [h("h3", {}, chosen.name), chosen.about && h("p", {}, chosen.about),
      h("dl", {}, Object.keys(FIELDS).filter((k) => chosen[k] && typeof chosen[k] === "object").flatMap((k) => [value(chosen[k], FIELDS[k]), ...(chosen[k].others || []).map((v) => value(v, chosen[k].value === v.value ? "Agrees" : "Others say"))]).flat(),
        (chosen.cases || []).flatMap((c) => [h("dt", { class: "code" }, c.text), h("dd", {}, h("span", { class: c.says === "unknown" ? "muted" : "" }, SAYS[c.says]), c.kind === "unknown" ? "" : kind(c.kind), c.weak && h("span", { class: "weak" }, "weak source"), c.note && h("p", {}, c.note), h("p", { class: "from" }, web(c.source)))]))];
    const again = () => { const y = $("out").querySelector(".drawn")?.scrollTop || 0, all = $("out").scrollTop, on = document.activeElement?.id; draw(); const to = $("out").querySelector(".drawn"); if (to) to.scrollTop = y; $("out").scrollTop = all; if (on) $(on)?.focus({ preventScroll: true }); };
    const left = [drawing, h("div", { class: "about" }, h("h3", {}, "Good to know"), h("ul", {}, d.notes.map((x) => h("li", {}, web(x)))))];
    if (what === "core") left.push(h("div", { class: "about" }, h("h3", {}, "What each kind of work costs")), table(["Work", "Example", "Latency", "Rate", ""], d.work.map((w) => h("tr", { title: w.latency?.note || "" }, h("td", {}, w.name), h("td", { class: "code" }, w.example || ""), h("td", { class: w.latency?.value == null ? "muted" : "" }, w.latency ? amount(w.latency) + (w.latency.weak ? " (weak source)" : "") : ""), h("td", {}, w.rate ? amount(w.rate) : ""), h("td", {}, w.latency && w.latency.kind !== "unknown" ? [kind(w.latency.kind), " ", h("a", { href: w.latency.source, target: "_blank", rel: "noreferrer" }, w.latency.by || "source")] : "")))), ...KXPairs.view({ h, kind, web, amount, table, call, redraw: again }, board(), d, S.pairs));
    return { body: h("div", { class: "inner" }, h("div", { class: "drawn" }, left), h("div", { class: "detail", tabindex: "0", "aria-label": chosen.name }, detail)) };
  }

  function chip() {
    const b = board(), show = (x) => (x.value == null ? "Not known" : x.unit_of === "bytes" ? size(x.value) : x.unit_of === "Hz" ? num(x.value / 1e6, 0) + " MHz" : `${typeof x.value === "number" ? x.value.toLocaleString("en-US") : x.value} ${x.unit_of}`);
    const unit = Object.fromEntries(b.units.map((u) => [u.id, u.name]));
    return { body: [table(["Part", "Fact", "Value", "", "What it means", "Source"], b.facts.map((x) => h("tr", {}, h("td", {}, unit[x.unit]), h("td", {}, x.name), h("td", {}, show(x)), h("td", {}, x.kind === "unknown" ? "" : kind(x.kind)), h("td", { class: "wide" }, x.note), h("td", { class: "src" }, web(x.source))))),
      h("p", { class: "note" }, `Emulator: ${b.emulator ? b.emulator.says : "none"}. Timing: ${b.timing.by === "documented" ? "added up from the maker's manual" : `LLVM's ${b.timing.table} table`}. Edit embedded/boards/${b.id}.json to change this board, or copy it to add one.`)] };
  }

  /* ---------------- compiler steps, in place of the listing (lower.js) */
  const L = { on: false, of: null, seq: 0, place: null, home: "" };
  function enter(place) {
    if (!L.on) history.pushState(null, "", location.href);
    L.on = true; L.of = null; L.place = place || null; $("main").hidden = true; $("lower").hidden = false;
    return forms();
  }
  function leave(stay) {
    if (!L.on) return;
    L.on = false; L.seq++; $("lower").hidden = true; $("main").hidden = false;
    if (!stay) history.pushState(null, "", location.pathname + (L.home ? "#" + L.home : ""));
  }
  const view = KXLower.mount($("lower"), { onClose: () => leave(), onPlace: address, controls: h("span", { id: "lowerboard" }) });
  async function forms() {
    if (!L.on) return;
    const a = args(), of = JSON.stringify(a);
    if (L.of === of) return;
    const seq = ++L.seq; L.of = of;
    $("lowerboard").replaceChildren(h("select", { class: "field", "aria-label": "Board", onchange: (e) => { $("board").value = e.target.value; swap(); } }, Object.values(S.state.boards).map((b) => h("option", { value: b.id, selected: b.id === a.board }, b.name))));
    view.wait("Compiling, and writing down every step…");
    try {
      const example = S.state.examples.find((x) => x.source === a.source), name = example ? example.id + ".c" : S.name || (a.lang === "c" ? "kernel.c" : "kernel.cpp");
      if (example) L.from = { example: example.id };
      else if (L.from?.text !== a.source) L.from = { d: (await call("draft", { source: a.source, name })).id, text: a.source };
      const doc = await call("lower", { ...a, name });
      if (seq === L.seq) view.show(doc, L.place);
    } catch (e) { if (seq === L.seq) view.fail(e.message); }
    if (seq === L.seq) L.place = null;
  }
  function address(place) {
    const q = new URLSearchParams(L.from.d ? { d: L.from.d } : { example: L.from.example });
    q.set("lower", $("board").value); q.set("flags", $("flags").value.trim());
    history.replaceState(null, "", "#" + q + "&" + KXLower.query(place));
  }

  /* ---------------- layout, keys, start */
  const lay = Object.assign({ a: .46, top: .56 }, store.get("em.layout", {}));
  const apply = () => {
    $("cols").style.setProperty("--a", lay.a + "fr"); $("cols").style.setProperty("--b", 1 - lay.a + "fr");
    $("main").style.setProperty("--top", lay.top + "fr"); $("main").style.setProperty("--bottom", 1 - lay.top + "fr"); store.set("em.layout", lay);
  };
  KX.splitter($("s1"), { get: () => lay.a, set: (v) => { lay.a = v; apply(); } });
  KX.splitter($("s2"), { row: true, get: () => lay.top, set: (v) => { lay.top = v; apply(); } });
  apply();
  const pickTab = KX.tabs($("tabs"), TABS, (id) => { S.tab = id; draw(); }, "em.tab");

  const fatal = (e) => { $("editor").querySelector(":scope > .empty")?.remove(); $("out").replaceChildren(h("div", { class: "error" }, e.message || "The editor didn't load. Reload the page.")); };
  try { S.state = await call("state"); } catch (e) { return fatal(e); }
  if (!S.state.ready) return $("out").replaceChildren(h("div", { class: "empty" }, h("b", {}, "One step left"), "This needs Homebrew's LLVM: brew install llvm. Apple's Clang can't build for these chips. Then reload."));
  const boards = S.state.boards, examples = S.state.examples;
  for (const [title, of] of [["Raspberry Pi", (b) => b.kind === "cpu"], ["Microcontrollers", (b) => b.kind !== "cpu"]])
    $("board").append(h("optgroup", { label: title }, Object.values(boards).filter(of).map((b) => h("option", { value: b.id }, b.name))));
  const settings = (id, flags) => { $("board").value = id in boards ? id : "pico"; $("flags").value = flags ?? store.get("em.flags." + $("board").value) ?? board().build.opt; };
  settings(store.get("em.board"));
  function swap() { settings($("board").value); S.built = null; S.run = null; S.runError = null; S.times = {}; return build(); }
  let timer;
  try { S.ed = await KX.editor($("editor"), { onChange: () => { clearTimeout(timer); timer = setTimeout(build, 700); }, onLine: (l) => point(l) }); } catch (e) { return fatal(e); }
  S.marks = S.ed.createDecorationsCollection();
  $("build").disabled = $("run").disabled = false;
  $("example").append(h("option", { value: "" }, "Your source"), ...examples.map((x) => h("option", { value: x.id }, x.id)));
  const speak = () => monaco.editor.setModelLanguage(S.ed.getModel(), $("lang").value === "c++" ? "kx-cpp" : "kx-c");
  function load(text, lang, example, name) {
    $("example").value = example || ""; $("lang").value = lang || "c"; S.name = name || ""; S.fn = null; S.names = null; speak();
    Object.assign(S, { run: null, runError: null, built: null, times: {} });
    S.ed.setValue(text); clearTimeout(timer);
    return build();
  }
  $("example").onchange = (e) => { L.home = ""; const x = examples.find((y) => y.id === e.target.value); if (x) load(x.source, "c", x.id); };
  $("fn").onchange = (e) => { S.fn = e.target.value; S.built = null; S.run = null; S.times = {}; build(); };
  $("lang").onchange = () => { speak(); build(); };
  $("board").onchange = swap;
  $("flags").addEventListener("change", build);
  $("flags").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.metaKey) e.target.blur(); });
  $("build").onclick = build; $("run").onclick = run; $("steps").onclick = () => enter();
  const about = () => {
    $("about").replaceChildren(h("div", { class: "help" }, h("h2", {}, "Embedded explorer"),
      h("p", {}, "Paste any C or C++ function and choose a board. You don't need to own it: the code is built for that chip here, and QEMU can run it. Sizes and inputs that the file doesn't give are made up, and the line above the source says which."),
      h("h3", {}, "Where the numbers come from"), h("dl", {}, h("dt", {}, kind("modelled")), h("dd", {}, "Estimated from LLVM's timing table for the core. Some cores borrow another core's table, and it says so."), h("dt", {}, kind("documented")), h("dd", {}, "Added up from the maker's manual, for cores LLVM has no table for."), h("dt", {}, kind("simulated")), h("dd", {}, "Run in QEMU: results and instruction counts, never a time.")),
      h("h3", {}, "On a real board"), h("p", {}, "embedded/record/ has a script for a Pi and a header for a microcontroller. They write a recording, and python3 explorer.py perf why FILE.boardlog explains it."),
      h("h3", {}, "The //@ lines"), h("p", {}, "Set the size with //@ n = 256 and a buffer's length with //@ x = n + 16. Add void reference(…) to check the output."),
      h("h3", {}, "Keys"), h("dl", {}, [["⌘↵", "Build"], ["⇧⌘↵", "Simulate"], ["⌘K", "Commands"], ["1 to 6", "Results tabs"], ["Esc", "Leave the compiler steps"], ["?", "This help"]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("form", { method: "dialog", style: "margin-top:16px;text-align:right" }, h("button", { class: "btn" }, "Close"))));
    $("about").showModal();
  };
  $("help").onclick = about;
  const open = KX.palette(() => [...(L.on ? [...view.commands(), ["Back to the listing", () => leave(), "esc"]] : [["Show the compiler steps", () => enter()]]), ["Build", build, "⌘↵"], ["Simulate", run, "⇧⌘↵"], ["Build for every board", () => { leave(); pickTab("all"); compare(); }],
    ...TABS.map(([id, l], i) => ["Show " + l.toLowerCase(), () => { leave(); pickTab(id); }, String(i + 1)]), ...Object.values(boards).map((b) => ["Build for " + b.name, () => { $("board").value = b.id; swap(); }]), ...examples.map((x) => ["Open example " + x.id, () => load(x.source, "c", x.id)]),
    ["Switch light and dark", KX.flip], ["Reset the layout", () => { Object.assign(lay, { a: .46, top: .56 }); apply(); }], ["Open the CPU explorer", () => (location.href = "/cpu/")], ["Help", about, "?"]]);
  $("commands").onclick = open;
  KX.keys({ "mod+enter": build, "mod+shift+enter": run, "mod+k": open, "?": about, "shift+?": about, ...Object.fromEntries(TABS.map(([id], i) => [String(i + 1), () => L.on || pickTab(id)])) });

  async function start() {
    const q = new URLSearchParams(location.hash.slice(1)), id = q.get("d"), saved = store.get("em.source"), example = examples.find((x) => x.id === q.get("example")), steps = q.get("lower");
    const want = steps || q.get("board");
    if (want in boards) settings(want, q.get("flags"));
    if (!steps) { L.home = id ? "d=" + id : ""; leave(true); }
    const there = () => { if (steps) { L.on = true; enter(KXLower.place(q)); } };
    if (id) try { const d = await call("drafted", { id }); L.from = { d: id, text: d.source }; const done = S.ed.getValue() === d.source ? build() : load(d.source, d.lang, "", d.name); there(); return done; } catch (e) { fatal(e); }
    if (example) { const done = S.ed.getValue() === example.source ? build() : load(example.source, "c", example.id); there(); return done; }
    if (S.built && !steps) return build();
    if (saved && saved.text) { const done = load(saved.text, saved.lang, saved.example); there(); return done; }
    return load(examples.find((x) => x.id === "fir_float").source, "c", "fir_float");
  }
  window.addEventListener("hashchange", start);
  window.addEventListener("popstate", () => { if (!location.hash) start(); });
  window.addEventListener("keydown", (e) => { if (e.key === "Escape" && L.on && !document.querySelector("dialog[open]") && !e.target.closest("select")) leave(); });
  await start();
})();
