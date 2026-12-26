/* deep.js: the CPU explorer's two close-up tabs. Cycle by cycle is one loop in a core, always marked as modelled: pipe.js draws it for a chip whose parts are known
   one by one, and the schedule here (cpu/cycles.py) is for the rest.
   Memory map is every load and store of one call (cpu/memory.py): the addresses are measured, the cache levels modelled. */
"use strict";
window.KXDeep = (app) => {
  const { h, call, store, num, size, tip } = KX;
  const kind = (k) => (k === "assumed" ? h("span", { class: "kind documented" }, "Assumed") : KX.kind(k));
  const big = (x) => (x == null ? "–" : x.toLocaleString("en-US"));
  const many = (n, word) => `${big(n)} ${word}${n === 1 ? "" : "s"}`;
  const OWN = "measured-costs";
  const C = Object.assign({ side: "arm", cpu: { arm: OWN, x86: "sapphirerapids" }, turns: 3, first: 0, zoom: 0 }, store.get("cycles", {}));
  const M = { warm: false, n: null, thread: 0, first: 0 };
  /* The chip a side's loop is modelled as: the one chosen here, or the side's own when that one can't be a model of this build. */
  const cpuOf = (s) => (C.cpu[s.id] === OWN || C.cpu[s.id].includes(":") ? s.id === "arm" : app.state().models[s.arch].some((m) => m.id === C.cpu[s.id])) ? C.cpu[s.id] : s.cpu;
  const keep = () => store.set("cycles", { side: C.side, cpu: C.cpu, turns: C.turns, zoom: C.zoom });
  const words = (r) => r.text.replace("\t", " ");
  const python = () => ({ body: h("div", { class: "empty" }, h("b", {}, "Only for C and C++"), "Python makes no machine code from your source. Turn on Processor instructions above a listing to see what the interpreter runs.") });
  const pickOne = (label, options, value, set) => h("select", { class: "field", "aria-label": label, onchange: (e) => { set(e.target.value); keep(); app.draw(); } }, options.map(([v, t]) => h("option", { value: v, selected: String(v) === String(value) }, t)));

  /* ---------------- cycle by cycle */
  const SIZES = [0, 7, 10, 14, 20];                      // pixels a cycle; 0 fits the width
  const loopOf = (s) => s.built && s.built.loops[s.loop];
  const cyclesKey = (s) => JSON.stringify([app.key(s), loopOf(s) && loopOf(s).start, cpuOf(s), C.turns, C.first]);
  /* Chips known part by part (core/chips/), and this Mac's among them: asked for once. */
  let known = null, mine = null, drawn = [];
  const learn = () => { if (!known) { known = []; call("pipeline", { chip: null }).then((c) => { known = KXCore.choices(c.chips); drawn = c.chips.filter((x) => x.programs !== "arm64"); mine = c.id && known.some(([v]) => v.startsWith(c.id + ":")) ? `${c.id}:${c.cores[0].id}` : null; }, () => {}).then(() => { known.done = true; app.draw(); }); } return known.done; };
  const inside = (s) => { const v = cpuOf(s) === OWN ? mine : cpuOf(s); return s.id === "arm" && v && known.some(([x]) => x === v) ? v : null; };
  /* The file about the chip whose table is used here, if there is one: its core can be drawn, though no program is followed through it. */
  const file = (s) => { const m = app.state().models[s.arch].find((x) => x.id === cpuOf(s)); return m && drawn.find((c) => c.name === m.label || c.name.endsWith(" " + m.label)); };
  async function ask(s, run) {
    const of = cyclesKey(s), loop = loopOf(s);
    if (C.asked === of && !run) return;
    C.asked = of;
    if (run) { C.measuring = true; app.draw(); }
    let got = null, error = null;
    try { got = await call("cycles", { ...app.args(s), start: loop.start, end: loop.end, cpu: cpuOf(s), turns: C.turns, first: C.first, run: !!run }); } catch (e) { error = e.message; }
    if (run) C.measuring = false;
    if (C.asked === of && cyclesKey(s) === of) { C.got = got && { ...got, of, side: s.id }; C.error = error && { of, text: error }; C.pin = null; }
    if (app.tab() === "cycles") app.draw();
  }
  function which(s) {
    const models = app.state().models[s.arch].filter((m) => m.id !== "apple-m3").map((m) => [m.id, m.label]);
    return [h("span", { class: "lw-seg", role: "group", "aria-label": "Side" }, app.both.map((x) => h("button", { "aria-pressed": String(x === s), onclick: () => { C.side = x.id; keep(); app.draw(); } }, x.name))),
      pickOne("Chip", s.id === "arm" ? [...known, ...(mine ? [] : [[OWN, `This ${app.state().machine.cpu}, measured costs`]]), ...models] : models, inside(s) || cpuOf(s), (v) => { C.cpu[s.id] = v; })];
  }
  function cyclesTools(s) {
    return h("div", { class: "strip dp-top" }, ...which(s),
      h("label", {}, "Turns", pickOne("Turns shown", [1, 2, 3, 6, 12].map((x) => [x, x]), C.turns, (v) => { C.turns = +v; })),
      cpuOf(s) === OWN && h("label", { title: "The core settles after some turns. The first ones show how it gets there." }, "From turn", pickOne("First turn", [[0, "1"], [4, "5"], [16, "17"], [64, "65"]], C.first, (v) => { C.first = +v; })),
      h("label", {}, "Width", pickOne("Width of a cycle", SIZES.map((x) => [x, x || "Fit"]), C.zoom, (v) => { C.zoom = +v; })),
      s.id === "arm" && C.got && C.got.of === cyclesKey(s) && h("button", { class: "btn", disabled: C.measuring, title: "Runs the kernel here and divides its cycles by the turns this loop took", onclick: () => ask(s, true) }, C.measuring ? "Measuring…" : "Measure it too"));
  }
  const partByPart = KXCore.tab(app, () => (inside(app.sides.arm) || ":").split(":"), which);
  function cycles() {
    if (!learn()) return { body: h("div", { class: "empty" }, "Loading the core…") };
    if (inside(app.sides[C.side])) return partByPart();
    if (app.py()) return python();
    const s = app.sides[C.side], head = cyclesTools(s), loop = loopOf(s);
    if (!loop) return { body: [head, h("div", { class: s.error ? "error" : "empty" }, s.error || (s.busy ? "Building…" : "This build has no loop to look at."))] };
    const of = cyclesKey(s);
    if (C.error && C.error.of === of) return { body: [head, h("div", { class: "error" }, C.error.text)] };
    if (!C.got || C.got.of !== of) { if (!s.busy && !s.stale) ask(s); return { body: [head, h("div", { class: "empty" }, s.stale ? "Fix the build first." : "Working out the schedule…")] }; }
    const g = C.got, c = g.check, f = file(s);
    const say = h("div", { class: "dp-say" }, h("span", { class: "big" }, `${g.range ? g.range.map((v) => num(v, v < 9.5 && v % 1 > .05 && v % 1 < .95 ? 1 : 0)).join(" to ") : num(g.cycles)} cycles a turn`, kind("modelled")),
      c && c.cycles != null && h("span", { class: "big" }, `${num(c.cycles)} cycles a turn`, kind("measured")), h("p", {}, g.limit.text));
    const body = [head, say, h("p", { class: "note", style: "padding-top:0" }, `Model: ${g.model}. ${f ? "Its parts are drawn at the end, but no program is followed through them yet." : "This chip's parts aren't known one by one, so there is no picture of its inside."}`), ...(g.doubts || []).map((t) => h("p", { class: "note", style: "padding-top:0" }, t))];
    if (c) body.push(h("p", { class: "note", style: "padding-top:0" }, c.error || [c.text, ...c.notes].join(" ")));
    body.push(h("div", { class: "dp-cols" }, schedule(g, s), h("div", {}, bounds(g), waits(g))));
    if (f) body.push(KXCore.alone(app, f.id));
    body.push(sources(g, [g.note]));
    return { body };
  }

  function schedule(g, s) {
    const at = new Map(g.rows.map((r) => [r.row, r])), steps = g.steps;
    const stop = (t) => Math.max(t.end, t.start + 1);
    const begin = Math.floor(Math.min(...steps.map((t) => (g.first ? t.start : t.in)))), end = Math.ceil(Math.max(...steps.map(stop))) + 1, cycles = end - begin;
    const room = Math.max(300, document.getElementById("out").clientWidth - (innerWidth > 1100 ? 320 : 0) - 262 - 190);
    const w = C.zoom || Math.max(2, Math.min(20, Math.floor((room / cycles) * 4) / 4)), x = (t) => (Math.max(t, begin) - begin) * w;
    const bar = (cls, a, b, title) => (b > a && b > begin ? h("b", { class: "dp-bar " + cls, style: `left:${x(a)}px;width:${Math.max(2, x(b) - x(a) - (cls === "done" ? 0 : 1))}px`, title }) : null);
    const every = [1, 2, 5, 10, 20, 50].find((v) => v * w >= 34) || 100, ticks = [];
    for (let t = Math.ceil(begin / every) * every; (end - t) * w >= 22; t += every) ticks.push(h("span", { style: `left:${x(t)}px` }, t));
    const box = h("div", { class: "dp-sched", style: `--cw:${w * (w < 5 ? every : 1)}px`, role: "table", "aria-label": "Schedule of the loop, one row an instruction and one column a cycle" });
    box.append(h("div", { class: "dp-row dp-ruler", role: "row" }, h("span", { class: "w" }, h("span", {}, "Line"), h("span"), h("span", {}, "Instruction")), h("span", { class: "c", style: `width:${cycles * w}px` }, ticks), h("span", { class: "why" }, "Waited for")));
    const cells = [], place = new Map(steps.map((t, i) => [t.row + " " + t.turn, i]));
    const from = (t) => t.waits.filter((q) => q.row != null).map((q) => place.get(q.row + " " + q.turn)).filter((i) => i != null);
    const light = (i, on) => { for (const j of from(steps[i])) cells[j].classList.toggle("from", on); };
    steps.forEach((t, i) => {
      const r = at.get(t.row), long = `Turn ${t.turn + 1}. Came in at cycle ${num(t.in, 0)}, could start at ${num(t.could, 1)}, ran from ${num(t.start, 1)} to ${num(t.end, 1)}${t.unit ? ` on ${t.unit}` : ""}, left at ${num(t.out, 1)}`;
      const go = () => {
        if (C.pin != null && cells[C.pin]) { cells[C.pin].classList.remove("pin"); light(C.pin, false); }
        C.pin = i; cells[i].classList.add("pin"); light(i, true);
        if (r.line) app.go(r.line);
        app.row(s, t.row);
      };
      const row = h("div", { class: `dp-row${r.chain ? " chain" : ""}${i && steps[i - 1].turn !== t.turn ? " first" : ""}`, role: "row", tabindex: i ? -1 : 0, title: long, onclick: go,
        onmouseenter: () => light(i, true), onmouseleave: () => { if (C.pin !== i) light(i, false); if (C.pin != null) light(C.pin, true); },
        onkeydown: (e) => { const j = { ArrowDown: i + 1, ArrowUp: i - 1 }[e.key]; if (j != null && cells[j]) { e.preventDefault(); cells[j].focus(); } if (e.key === "Enter") go(); } },
        h("span", { class: "w" }, h("span", {}, r.line || ""), h("span", { title: r.chain ? "On the longest chain" : null }, r.chain ? "◆" : ""), h("span", {}, words(r))),
        h("span", { class: "c", style: `width:${cycles * w}px` }, bar("data", t.in, t.could, "Waits for data"), bar("unit", t.could, t.start, "Could start, but no unit was free"), bar("run" + (r.chain ? " on" : ""), t.start, stop(t), "Runs"), bar("done", stop(t), t.out, "Done, waits to leave in order")),
        h("span", { class: "why" }, t.waits.map((q) => q.text).join("; ")));
      row.dataset.line = r.line || "";
      cells.push(row); box.append(row);
    });
    const mark = (cls, text) => h("span", {}, h("i", {}, h("b", { class: "dp-bar " + cls })), text);
    return h("div", {}, h("div", { class: "dp-key" }, mark("data", "Waits for data"), mark("unit", "Waits for a free unit"), mark("run", "Runs"), mark("run on", "Runs, on the longest chain ◆"), mark("done", "Done, leaves in order")), box);
  }

  function bounds(g) {
    const top = Math.max(g.cycles, ...g.bounds.map((b) => b.cycles), .01);
    return h("div", {}, h("p", { class: "dp-h" }, "The least a turn could take ", h("span", { class: "muted" }, "by each limit alone, in cycles")),
      h("div", { class: "bars dp-bounds" }, g.bounds.slice(0, 8).flatMap((b, i) => [h("span", { title: { measured: "From a measured rate", assumed: "Assumed, not measured", modelled: "From the model" }[b.kind] }, b.text[0].toUpperCase() + b.text.slice(1) + (b.kind === "assumed" ? " (assumed)" : "")), h("span", { class: "n" }, num(b.cycles)), h("div", { class: "bar" + (i ? " no" : ""), style: `width:${Math.max(1, (b.cycles / top) * 100)}%` })])));
  }
  function waits(g) {
    const rows = g.rows.filter((r) => r.waits_for_data != null), worst = [...rows].sort((a, b) => b.waits_for_unit - a.waits_for_unit).filter((r) => r.waits_for_unit > .05).slice(0, 6);
    const held = g.held.reduce((a, x) => { a[x.kind] = (a[x.kind] || 0) + x.cycles; return a; }, {});
    const NAME = { result: "waiting for a result", store: "waiting for a store", unit: "waiting for a unit", "front end": "coming in", "taken branch": "jumping back", window: "the window being full" };
    const list = Object.entries(held).filter(([, v]) => v > .02).sort((a, b) => b[1] - a[1]);
    return h("div", {}, list.length > 0 && h("p", { class: "dp-h" }, "Where a settled turn goes ", h("span", { class: "muted" }, "walking back from the last result")), list.length > 0 && h("table", { class: "t" }, h("tbody", {}, list.map(([k, v]) => h("tr", {}, h("td", {}, NAME[k][0].toUpperCase() + NAME[k].slice(1)), h("td", {}, num(v)))))),
      worst.length > 0 && h("p", { class: "dp-h" }, "Queued longest for a unit ", h("span", { class: "muted" }, "cycles, settled, once the window has filled")), worst.length > 0 && h("table", { class: "t dp-t" }, h("tbody", {}, worst.map((r) => h("tr", { onclick: () => r.line && app.go(r.line) }, h("td", { class: "code" }, words(r)), h("td", {}, num(r.waits_for_unit)))))));
  }
  const sources = (g, more) => h("details", { class: "dp-more" }, h("summary", {}, "Where these numbers come from"), Object.values(g.sources).map((x) => h("p", {}, kind(x.kind), x.source)), more.filter(Boolean).map((t) => h("p", {}, t)));

  /* ---------------- memory map */
  const LEVELS = [["l1", "First cache"], ["l2", "Second cache"], ["beyond", "Beyond"], ["first", "First touch"]];
  const COLOR = { l1: "color-mix(in srgb, var(--s1) 38%, var(--bg))", l2: "var(--s1)", beyond: "var(--s2)", first: "var(--muted)" };
  const mapKey = () => JSON.stringify([app.key(app.sides.arm), M.n, M.warm]);
  async function record(first) {
    const of = mapKey(), s = app.sides.arm;
    M.busy = true; M.first = first || 0; app.draw();
    try { M.got = { ...(await call("memory", { ...app.args(s), n: M.n, warm: M.warm, first: M.first, count: 200 })), of }; M.error = null; } catch (e) { M.error = { of, text: e.message }; }
    M.busy = false;
    if (app.tab() === "memory") app.draw();
  }
  function memory() {
    if (app.py()) return python();
    const s = app.sides.arm, of = mapKey(), g = M.got && M.got.of === of ? M.got : null;
    const size_ = h("input", { class: "field", type: "text", inputmode: "numeric", "aria-label": "Size n", placeholder: String((s.built && s.built.plan.n) || ""), value: M.n || "" });
    size_.addEventListener("change", () => { const v = parseInt(size_.value.replace(/\D/g, ""), 10); M.n = v || null; app.draw(); });
    size_.addEventListener("keydown", (e) => { if (e.key === "Enter") { size_.blur(); record(); } });
    const head = h("div", { class: "strip dp-top" }, h("b", {}, "ARM"), h("label", {}, "n", size_), h("label", { title: "Records a second call, with the caches as the first one left them" }, h("input", { type: "checkbox", checked: M.warm, onchange: (e) => { M.warm = e.target.checked; app.draw(); } }), "Second call"),
      h("button", { class: "btn", disabled: M.busy || !s.built || s.stale, onclick: () => record() }, M.busy ? "Recording…" : g ? "Record again" : "Record one call"));
    if (M.error && M.error.of === of && !M.busy) return { body: [head, h("div", { class: "error" }, M.error.text)] };
    if (!g) return { body: [head, h("div", { class: "empty" }, h("b", {}, M.busy ? "Recording…" : "Not recorded yet"), "Runs one call of the ARM build and writes down the address of every load and store: how it steps, which lines it shares, and how soon it comes back to them.")] };
    const v = g.levels, t = g.touches || 1, pct = (x) => (x && x / t < .001 ? "under 0.1" : num((x / t) * 100, 1)) + "%";
    const body = [head, h("div", { class: "dp-say" }, h("span", { class: "big" }, `${big(g.accesses)} loads and stores`, kind("measured")), h("p", {}, `${many(g.lines, "line")} of ${g.machine.line} bytes on ${many(g.pages, "page")}. `, headline(g)))];
    for (const n of g.notes) body.push(h("p", { class: "note", style: "padding-top:0" }, n));
    if (g.sharing.length) body.push(sharing(g));
    const mix = h("table", { class: "t" }, h("tbody", {}, LEVELS.map(([k, name]) => h("tr", {}, h("td", {}, h("span", { class: "dp-sw", style: `background:${COLOR[k]}` }), " " + name), h("td", {}, big(v[k])), h("td", {}, pct(v[k]))))));
    body.push(h("div", { class: "dp-cols" }, picture(g), h("div", {}, h("p", { class: "dp-h" }, "Which cache would have it ", kind("modelled")), mix, reuse(g))));
    body.push(instructions(g, s), arrays(g), single(g), sources(g, [g.rule]));
    return { body };
  }
  function headline(g) {
    const worst = g.arrays.filter((a) => a.type && a.fetched && a.lines > 8).sort((a, b) => a.used / a.fetched - b.used / b.fetched)[0], part = worst && worst.used / worst.fetched;
    if (g.shared.other_bytes) return h("b", { class: "dp-warn" }, `${many(g.shared.other_bytes, "line")} written by more than one thread at different bytes: false sharing.`);
    if (part && part < .6) return `Only ${num(part * 100, 0)}% of the bytes in ${worst.name}'s lines are used.`;
    return "Every line that was fetched is mostly used.";
  }

  const css = (v) => { const e = h("i", { style: `color:${v}` }); document.body.append(e); const c = getComputedStyle(e).color; e.remove(); return c; };
  /* Each array is a band, low addresses at the top; time goes right. A cell takes the colour of the farthest cache anything in it needed; first touches show where nothing was fetched again. */
  function picture(g) {
    const ts = g.threads, t = ts[M.thread] || ts[0], T = g.picture.time, R = g.picture.rows, cells = new Map(), last = Math.max(1, Math.ceil(t.accesses / t.step));
    for (const c of t.grid) cells.set(c[0] * R * T + c[1] * T + c[2], c);
    const box = h("div", { class: "dp-pic" }), color = () => [COLOR.l1, COLOR.l2, COLOR.beyond, COLOR.first].map(css);
    const bands = g.names.map((name, r) => ({ r, name, a: g.arrays.find((a) => a.name === name), rows: R })).filter((b) => t.grid.some((c) => c[0] === b.r));
    if (t.grid.some((c) => c[0] === 16)) bands.push({ r: 16, name: "The rest", a: null, rows: 1 });
    const tall = bands.filter((b) => b.rows > 1).length;
    for (const b of bands) {
      const canvas = h("canvas", { width: last, height: b.rows, style: `height:${b.rows > 1 ? Math.max(58, Math.min(130, 260 / tall)) : 12}px`, role: "img", "aria-label": `Where ${b.name} is touched over time. The tables below have the numbers.` }), p = canvas.getContext("2d");
      canvas.paint = () => { const ink = color(); for (let y = 0; y < b.rows; y++) for (let x = 0; x < last; x++) { const c = cells.get(b.r * R * T + y * T + x); if (c) { p.fillStyle = ink[c[6] ? 2 : c[5] ? 1 : c[7] ? 3 : 0]; p.fillRect(x, y, 1, 1); } } };
      canvas.paint();
      const spot = (e) => { const q = canvas.getBoundingClientRect(); return [Math.min(last - 1, Math.max(0, Math.floor(((e.clientX - q.left) / q.width) * last))), Math.min(b.rows - 1, Math.max(0, Math.floor(((e.clientY - q.top) / q.height) * b.rows)))]; };
      canvas.addEventListener("mousemove", (e) => {
        const [x, y] = spot(e), c = cells.get(b.r * R * T + y * T + x), each = b.a ? b.a.bytes / R : 0;
        tip(e, `${b.name}${b.a ? `, bytes ${big(Math.round(y * each))} to ${big(Math.round((y + 1) * each) - 1)}` : ""}, accesses ${big(x * t.step)} to ${big(Math.min(t.accesses, (x + 1) * t.step) - 1)}: ${c ? `${many(c[3], "read")}, ${many(c[4], "write")}${c[5] + c[6] ? `, ${big(c[5] + c[6])} past the first cache` : ""}${c[7] ? `, ${big(c[7])} for the first time` : ""}. Click to list them` : "nothing here"}`);
      });
      canvas.addEventListener("mouseleave", () => tip());
      canvas.addEventListener("click", (e) => record(spot(e)[0] * t.step));
      box.append(h("div", { class: "dp-band" }, h("span", {}, h("b", { class: "code" }, b.name), h("span", { class: "muted" }, b.a ? size(b.a.bytes) : "stack, constants")), canvas));
    }
    box.append(h("div", { class: "dp-axis" }, h("span", {}, "Access 0"), h("span", {}, big(t.accesses))));
    return h("div", {}, h("p", { class: "dp-h" }, "Where, and when ", h("span", { class: "muted" }, "low addresses at the top"), ts.length > 1 && h("label", { class: "muted", style: "float:right" }, "Thread ", h("select", { class: "field", style: "height:24px;padding:0 4px", "aria-label": "Thread", onchange: (e) => { M.thread = +e.target.value; app.draw(); } }, ts.map((x, i) => h("option", { value: i, selected: x === t }, x.id ? x.id : "0, the first"))))),
      h("div", { class: "dp-key", style: "padding-top:2px" }, [["l1", "All in the first cache"], ["first", "Some for the first time"], ["l2", "Some need the second"], ["beyond", "Some go beyond"]].map(([k, text]) => h("span", {}, h("span", { class: "dp-sw", style: `background:${COLOR[k]}` }), text))), box);
  }

  function reuse(g) {
    const b = g.reuse.bins, W = 320, H = 190, L = 8, T = 22, B = 44, top = Math.max(1, g.reuse.first, ...b.map((x) => x.touches)), bw = (W - L - 40) / b.length, y = (v) => H - B - (v / top) * (H - B - T);
    const svg = h("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "How many other lines were touched before coming back to one" });
    const label = (x) => (x.from === x.to ? big(x.from) : `${big(x.from)} to ${big(x.to)}`);
    b.forEach((x, i) => {
      if (x.touches) svg.append(h("rect", { x: L + i * bw, y: Math.min(y(x.touches), H - B - 1.5), width: bw - 2, height: Math.max(1.5, H - B - y(x.touches)), rx: 1.5, fill: x.to < g.reuse.l1_lines ? COLOR.l1 : x.to < g.reuse.l2_lines ? COLOR.l2 : COLOR.beyond }));
      svg.append(h("rect", { x: L + i * bw, y: T, width: bw, height: H - B - T, fill: "transparent", onmousemove: (e) => tip(e, `${label(x)} other lines in between (${size(x.from * g.machine.line)}): ${big(x.touches)} times`), onmouseleave: () => tip() }));
    });
    const fx = W - 28;
    svg.append(h("line", { x1: L, x2: W, y1: H - B, y2: H - B, stroke: "var(--border)" }), h("rect", { x: fx, y: Math.min(y(g.reuse.first), H - B - 1.5), width: 20, height: Math.max(1.5, H - B - y(g.reuse.first)), rx: 1.5, fill: COLOR.first, onmousemove: (e) => tip(e, `First touch: ${big(g.reuse.first)}`), onmouseleave: () => tip() }), h("text", { x: W - 1, y: H - B + 14, "text-anchor": "end" }, "First"));
    for (const [name, lines, bytes] of [["L1", g.reuse.l1_lines, g.machine.l1], ["L2", g.reuse.l2_lines, g.machine.l2]]) {
      const i = b.findIndex((x) => x.from >= lines), at = L + (i < 0 ? b.length : i) * bw - 1;
      svg.append(h("line", { x1: at, x2: at, y1: T - 6, y2: H - B, stroke: "var(--muted)", "stroke-dasharray": "2 4" }), h("text", { class: "k", x: at - 3, y: T - 8, "text-anchor": "end" }, `${name} ${size(bytes)}`));
    }
    for (const i of [0, 5, 10, 15]) if (b[i]) svg.append(h("text", { x: L + i * bw + 1, y: H - B + 14 }, i ? size(b[i].from * g.machine.line) : "0"));
    svg.append(h("text", { x: L, y: H - 10 }, "Other data touched before coming back to a line"));
    return h("div", {}, h("p", { class: "dp-h" }, "How soon it comes back ", kind("measured")), h("div", { class: "dp-chart" }, svg));
  }

  const mixBar = (v) => { const sum = LEVELS.reduce((a, [k]) => a + v[k], 0) || 1; return h("div", { class: "dp-mix", title: LEVELS.map(([k, n]) => `${n}: ${big(v[k])}`).join(", ") }, LEVELS.filter(([k]) => v[k]).map(([k]) => h("i", { style: `flex:${v[k] / sum};background:${COLOR[k]}` }))); };
  const table = (heads, rows) => h("div", { class: "wrap", style: "padding-bottom:6px" }, h("table", { class: "t dp-t" }, h("thead", {}, h("tr", {}, heads.map(([t, l]) => h("th", { class: l ? "l" : "" }, t)))), h("tbody", {}, rows)));
  function instructions(g, s) {
    const rows = [...g.rows].sort((a, b) => b.count - a.count), some = M.all ? rows : rows.slice(0, 14);
    return h("div", {}, h("p", { class: "dp-h" }, "By instruction"), table([["Line", 1], ["Instruction", 1], ["Array", 1], ["Times"], ["Step", 1], ["Bytes"], ["Crosses a line"], ["Cache, modelled"]], some.map((r) =>
      h("tr", { "data-line": r.line || "", onclick: () => { if (r.line) app.go(r.line); app.row(s, r.row); } }, h("td", {}, r.line || ""), h("td", { class: "code l", title: words(r) }, words(r)), h("td", { class: "l" }, r.array), h("td", {}, big(r.count)), h("td", { class: "l", title: r.strides.map((x) => `${x.bytes >= 0 ? "+" : ""}${big(x.bytes)} bytes: ${num(x.share * 100, 1)}%`).join(", ") }, r.pattern.text[0].toUpperCase() + r.pattern.text.slice(1)), h("td", {}, r.size || "–"), h("td", {}, r.split ? big(r.split) : "–"), h("td", {}, mixBar(r.levels))))),
      rows.length > 14 && h("button", { class: "btn quiet", style: "margin:0 0 6px", onclick: () => { M.all = !M.all; app.draw(); } }, M.all ? "Show fewer" : `Show all ${rows.length}`));
  }
  const arrays = (g) => h("div", {}, h("p", { class: "dp-h" }, "By array"), table([["Array", 1], ["Size"], ["Reads"], ["Writes"], ["Lines"], ["Pages"], ["Bytes used of those lines"], ["Cache, modelled"]], g.arrays.map((a) =>
    h("tr", {}, h("td", {}, a.name === "everything else" ? "Everything else" : a.name), h("td", {}, a.bytes ? size(a.bytes) : "–"), h("td", {}, big(a.reads)), h("td", {}, big(a.writes)), h("td", {}, big(a.lines)), h("td", {}, big(a.pages)), h("td", {}, a.fetched ? num((a.used / a.fetched) * 100, 0) + "%" : "–"), h("td", {}, mixBar(a.levels))))));

  /* The lines more than one thread used while they ran, with the bytes each one touched. */
  function sharing(g) {
    const COLORS = ["var(--muted)", "var(--s1)", "var(--s2)", "var(--ok)", "var(--warn)"], two = g.sharing.filter((x) => x.writers > 1), list = two.length ? two : g.sharing;
    return h("div", {}, h("p", { class: "dp-h" }, two.length ? "Lines more than one thread writes " : "Lines one thread writes and others read ", h("span", { class: "muted" }, "while they run"), " ", kind("measured")),
      table([["Where", 1], ["What", 1], ["Thread", 1], ["Its bytes of the line", 1], ["Reads"], ["Writes"]], list.slice(0, 8).flatMap((x) => x.threads.map((t, i) => h("tr", { onclick: () => { const r = g.rows.find((q) => q.row === t.rows[0]); if (r && r.line) app.go(r.line); } }, h("td", {}, i ? "" : x.array + (x.offset == null ? "" : ` + ${big(x.offset)}`)),
        h("td", { class: "l" }, i ? "" : x.kind[0].toUpperCase() + x.kind.slice(1)), h("td", { class: "l" }, t.thread ? t.thread : "0, the first"), h("td", { class: "l" }, h("div", { class: "dp-bytes", title: `Bytes ${t.from} to ${t.to} of ${g.machine.line}` }, h("i", { style: `left:${(t.from / g.machine.line) * 100}%;width:${((t.to - t.from + 1) / g.machine.line) * 100}%;background:${COLORS[t.thread % 5]}` }))), h("td", {}, big(t.reads)), h("td", {}, big(t.writes)))))),
      list.length > 8 && h("p", { class: "note" }, `and ${many(list.length - 8, "more line")}`));
  }

  function single(g) {
    const t = g.threads[M.thread] || g.threads[0], at = new Map(g.rows.map((r) => [r.row, r])), from = t.seen.length ? t.seen[0][0] : 0;
    const where = (a, r) => { const x = g.arrays.find((b) => b.type && a >= b.at && a < b.at + b.bytes); return x ? `${x.name}[${big(Math.floor((a - x.at) / (SIZE[x.type])))}]` : r.array; };
    return h("details", { class: "dp-one", open: M.first > 0 || M.one, ontoggle: (e) => { M.one = e.target.open; } }, h("summary", { class: "dp-h", style: "cursor:pointer" }, "One by one ", h("span", { class: "muted" }, t.seen.length ? `accesses ${big(from)} to ${big(from + t.seen.length - 1)}. Click the picture to start elsewhere` : "none in this range")),
      table([["Access", 1], ["Line"], ["Instruction", 1], ["Where", 1], ["Address", 1], ["Lines since"]], t.seen.map(([i, row, addr, far]) => { const r = at.get(row); return h("tr", { onclick: () => r.line && app.go(r.line) }, h("td", {}, big(i)), h("td", {}, r.line || ""), h("td", { class: "code l" }, words(r)), h("td", { class: "code l" }, where(addr, r)), h("td", { class: "code l" }, "0x" + addr.toString(16)), h("td", {}, far < 0 ? "First touch" : big(far))); })),
      h("p", { style: "padding:0 12px 10px" }, h("button", { class: "btn", disabled: M.busy || from + 200 >= t.accesses, onclick: () => record(from + 200) }, "Next 200")));
  }
  const SIZE = { float: 4, double: 8, int8_t: 1, uint8_t: 1, int16_t: 2, uint16_t: 2, int32_t: 4, uint32_t: 4, int: 4, int64_t: 8, uint64_t: 8 };

  /* The line the pointer or the cursor is on, here too. */
  function mark(line) {
    let first = null;
    for (const e of document.querySelectorAll("#out [data-line]")) { const on = !!line && e.dataset.line === String(line); e.classList.toggle("hit", on); if (on && !first) first = e; }
    return first;
  }
  new MutationObserver(() => { if (app.tab() === "memory" && M.got) app.draw(); }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  /* Another target for a side: its loop is modelled as that chip, or on this Mac's own costs when the target isn't a chip by name. */
  const aim = (s, cpu) => { if (cpu || s.id === "arm") C.cpu[s.id] = cpu || OWN; keep(); };
  return { cycles, memory, cache: KXCache.tab(app), mark, aim };
};
