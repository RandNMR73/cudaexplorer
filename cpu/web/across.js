/* across.js: the Across chips tab. One kernel over every chip in cpu/processors: modelled cycles an element, whose timing table they are from,
   and, once run, whether the result is right. app.js gives it the source and shows what view() returns. */
"use strict";
window.KXAcross = ({ fn, source, lang, draw, show, chips }) => {
  const { h, call, store, num, kind } = KX;
  const A = { got: null, of: null, busy: false, error: null, runs: {}, running: false, flags: store.get("across.flags", "-O3"), sort: store.get("across.sort", "chip") };
  const ask = () => ({ source: source(), lang: lang(), flags: A.flags, function: fn() });
  const key = () => JSON.stringify(ask());

  async function compare() {
    if (A.busy) return;
    const of = key();
    A.busy = true; A.error = null; draw();
    try { A.got = await call("across", ask()); A.of = of; A.runs = {}; } catch (e) { A.error = e.message; }
    A.busy = false; draw();
  }
  /* One at a time, and only while the source is still the one the table is for. */
  async function run() {
    if (A.running) { A.running = false; return draw(); }
    A.running = true; draw();
    if (A.of !== key()) await compare();
    const of = A.of;
    for (const r of A.got?.rows || []) {
      if (!A.running || of !== key()) break;
      if (r.error || A.runs[r.id]?.kind) continue;
      A.runs[r.id] = { waiting: true }; draw();
      let got;
      try { got = await call("tried", { ...ask(), chip: r.id }); } catch (e) { got = { kind: null, why: e.message }; }
      if (of !== A.of) break;
      A.runs[r.id] = got; draw();
    }
    for (const [k, v] of Object.entries(A.runs)) if (v.waiting) delete A.runs[k];
    A.running = false; draw();
  }

  function result(r) {
    const got = A.runs[r.id];
    if (!got) return h("span", { class: "muted" }, r.places.length ? r.places.join(" or ") : "Nothing installed runs it");
    if (got.waiting) return h("span", { class: "muted" }, "Running…");
    if (!got.kind) return h("span", {}, h("b", {}, "Not run. "), got.why);
    const c = got.native;
    return h("div", { class: "ax-run", title: (got.notes || []).join(" ") }, h("b", { class: got.ok ? "" : "ax-bad" }, got.ok ? "Right" : "Wrong"), ", " + (c.same ? "the same bits" : c.max == null ? "a number isn't finite" : `within ${c.max.toExponential(0)}`) + " ", kind(got.kind), got.kind === "simulated" && h("span", { class: "muted" }, " " + got.label));
  }
  function whose(t) {
    if (!t.table) return h("span", {}, h("b", {}, "None. "), h("span", { class: "muted" }, "LLVM has no table for it"));
    return h("span", { title: t.warn || "LLVM's authors wrote this table for this chip" }, t.table, t.doubt ? h("b", { class: "ax-tag" }, "Doubtful") : !t.own && h("b", { class: "ax-tag" }, "Borrowed"));
  }

  function view() {
    const flags = h("input", { class: "field", style: "width:min(150px, 8vw);font-family:var(--code);font-size:12px;height:26px", value: A.flags, "aria-label": "Flags for every chip", spellcheck: "false", onkeydown: (e) => { if (e.key === "Enter") { e.stopPropagation(); e.target.blur(); compare(); } } });
    flags.addEventListener("change", () => { A.flags = flags.value.trim(); store.set("across.flags", A.flags); });
    const order = (id, text) => h("button", { class: "ax-chip", "aria-pressed": String(A.sort === id), title: id === "chip" ? "Order by maker" : "Order by cycles, fewest first", onclick: () => { A.sort = id; store.set("across.sort", id); draw(); } }, text, A.sort === id ? " ↓" : "");
    const tools = lang() === "python" ? [] : [flags, " ", h("button", { class: "btn", style: "height:26px", disabled: A.busy || A.running, onclick: compare }, A.busy ? "Comparing…" : "Compare"), " ", h("button", { class: "btn", style: "height:26px", disabled: A.busy, onclick: run }, A.running ? "Stop" : "Check results")];
    if (lang() === "python") return { body: h("div", { class: "empty" }, h("b", {}, "Nothing to compare"), "Python makes no machine code from your source, so it is the same on every chip.") };
    const out = [];
    if (A.error) out.push(h("div", { class: "error" }, A.error));
    if (!A.got) return { tools, body: [...out, h("div", { class: "empty" }, h("b", {}, A.busy ? "Comparing…" : "Not compared yet"), `Compare builds this kernel for ${chips()} chips from AMD, Intel, Arm and RISC-V makers and models each one's main loop. Check results then runs every build here, in Rosetta 2, Bochs or QEMU, and lays its output beside this Mac's own.`)] };
    if (A.of !== key()) out.push(h("p", { class: "note", style: "color:var(--warn)" }, "The source or the flags changed since. Compare again."));
    if (A.got.stale) out.push(h("p", { class: "note", style: "color:var(--warn)" }, A.got.stale));
    const each = (r) => r.timing?.per_element ?? null, top = Math.max(...A.got.rows.map((r) => each(r) || 0), 1e-9);
    const rows = [...A.got.rows];
    if (A.sort === "cycles") rows.sort((a, b) => (each(a) ?? Infinity) - (each(b) ?? Infinity));
    const cycles = (r) => {
      const t = r.timing, bad = A.runs[r.id]?.counted === false;
      if (each(r) == null) return h("span", { class: "muted", title: t.why || "" }, t.cycles ? `${num(t.cycles)} a pass` : "–");
      return h("div", { class: "ax-each", title: `${t.cycles} cycles a pass of the loop, ${r.elements} elements a pass. ${t.limit.text}` }, h("i", { class: t.own && !t.doubt ? "" : "ax-hollow", style: `width:${Math.max(1.5, (each(r) / top) * 100)}%` }), h("span", {}, bad ? "doesn't fit the count" : num(each(r), 3)));
    };
    out.push(h("div", { class: "wrap" }, h("table", { class: "t left ax" }, h("thead", {}, h("tr", {}, h("th", {}, order("chip", "Chip")), h("th", {}, h("div", {}, order("cycles", "Cycles an element")), h("div", {}, kind("modelled"))), h("th", {}, "Timing table LLVM uses"), h("th", {}, "Vectors used, bits"), h("th", { title: "Instructions in one pass of the main loop, and how many of the source's elements that pass does" }, "Loop"), h("th", {}, h("div", {}, "Result"), h("div", { class: "muted", style: "font-weight:400" }, "against this Mac's own run")))),
      h("tbody", {}, rows.map((r) => h("tr", {}, h("td", {}, h("button", { class: "ax-chip", title: `Show the ${r.name} build above.${r.note ? " " + r.note : ""}`, onclick: () => show(r.id) }, r.name)), ...(r.error ? [h("td", { colspan: 5 }, "Didn't build. " + r.error)]
        : [h("td", {}, cycles(r)), h("td", {}, whose(r.timing)), h("td", {}, r.vector.text), h("td", { class: "ax-one" }, r.loop ? `${r.loop.instructions} for ${r.elements ?? "?"}` : "–"), h("td", {}, result(r))])))))));
    out.push(h("p", { class: "note" }, `Modelled by llvm-mca ${A.got.llvm} for the main loop alone, with all data in the first cache. Nothing on this tab is timed. A hollow bar's cycles come from another chip's table, or from one with a known fault: point at the table's name for which.`));
    for (const d of new Set(A.got.rows.filter((r) => r.timing?.doubt).map((r) => `${r.timing.table}: ${r.timing.doubt}`))) out.push(h("p", { class: "note" }, d));
    for (const t of new Set(A.got.rows.map((r) => r.note).filter(Boolean))) out.push(h("p", { class: "note" }, "Rows that end in 512-bit: " + t));
    out.push(h("p", { class: "note" }, "A result is right when whole numbers match bit for bit, and floating-point ones are within the source's //@ tolerance (1e-5 unless it says). They may differ a little: some chips round once where others round twice, and -ffast-math adds in another order for each vector length."));
    return { tools, body: out };
  }
  return { view, compare, run };
};
