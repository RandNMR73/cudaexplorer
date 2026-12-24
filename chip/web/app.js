/* app.js: the chip designer. A design is work (M, K, N) and parameters; a run of it comes from the server whole, and everything here is drawn from
   that one answer. The run before stays, so that each change shows what it did. */
"use strict";
(async () => {
  const { $, h, call, store, kind } = KX;
  KX.theme();
  const S = { state: null, set: {}, work: [64, 64, 64], now: null, before: null, held: false, busy: "", error: null, tab: "", sweeps: {}, stop: false, param: "GRID", file: "", cell: null };
  const CAUSES = ["compute", "memory", "dependency", "transfer", "sharing", "divergence", "frontend", "launch"];     // one order and one colour each, everywhere
  const n0 = (x) => Math.round(x).toLocaleString("en-US"), pc = (x) => (x > 0 && x < 0.095 ? (x * 100).toFixed(1) : Math.round(x * 100)) + "%";
  const bytes = (b) => KX.size(b), times = (x) => x.toFixed(x < 10 ? 2 : 1) + "x";
  const swatch = (c) => h("i", { class: "sw", style: `background:var(--${CAUSES.includes(c) ? c : "launch"})` });
  const words = (set) => Object.entries(set).map(([k, v]) => `${k}=${v}`).join(" ") || "the default chip";
  const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
  const registers = (r) => r.made_of.filter((x) => /^(Sum r|R)egisters/.test(x.what)).reduce((a, x) => a + x.n, 0);
  const loss = (r) => r.reasons.find((x) => x.cause !== "compute");
  const differ = (a, b) => Object.keys(a).filter((k) => a[k] !== b[k]);
  const say = (e, text) => { KX.tip(e, text); };

  /* ---------------- the design */
  const defaults = () => Object.fromEntries(Object.entries(S.state.params).map(([k, p]) => [k, p.default]));
  function controls() {
    $("work").replaceChildren(...["M", "K", "N"].map((k, i) => h("label", {}, k, h("input", { class: "field", type: "number", min: 1, max: S.state.most, value: S.work[i], oninput: (e) => { S.work[i] = e.target.valueAsNumber; changed(); } }))));
    $("params").replaceChildren(...Object.entries(S.state.params).map(([k, p]) => {
      const set = (e) => { S.set[k] = +e.target.value; changed(); };
      const field = p.any ? h("input", { class: "field", id: "p-" + k, type: "number", min: 1, max: 1000, value: S.set[k], "aria-describedby": "a-" + k, oninput: set })
        : h("select", { class: "field", id: "p-" + k, "aria-describedby": "a-" + k, onchange: set }, p.values.map((v) => h("option", { value: v, selected: v === S.set[k] }, v)));
      return h("div", { class: "param", id: "row-" + k }, h("label", { for: "p-" + k }, k), field, h("small", { id: "a-" + k }, p.about[0].toUpperCase() + p.about.slice(1)));
    }));
    changed();
  }
  function changed() {
    const [m, k, n] = S.work, whole = S.work.every((v) => Number.isInteger(v) && v > 0);
    $("workinfo").textContent = whole ? `C (${m} x ${n}) = A (${m} x ${k}) x B (${k} x ${n}), int8 in, int32 out: ${n0(m * k * n)} multiplies.` : `M, K and N are whole numbers from 1 to ${S.state.most}.`;
    for (const [name, p] of Object.entries(S.state.params)) $("row-" + name).classList.toggle("off", S.set[name] !== p.default);
    fresh();
  }
  const stale = () => S.now && !(same(S.now.settings, S.set) && same(S.now.work, S.work));
  function fresh() { for (const id of ["right", "made"]) $(id).classList.toggle("old", !!stale()); $("run").disabled = !!S.busy || !S.state?.ready; summary(); }

  /* ---------------- a run */
  async function run() {
    if (S.busy || !S.state?.ready) return;
    S.busy = "Building this version and running it. The first build of a version takes some seconds…"; S.error = null; fresh();
    try { show(await call("run", { work: S.work, settings: S.set })); } catch (e) { S.error = e.message; }
    S.busy = ""; fresh();
  }
  function show(r) {
    const old = S.now;
    if (S.before && !same(S.before.work, r.work)) { S.before = null; S.held = false; }
    if (!S.held && old && same(old.work, r.work) && !same(old.settings, r.settings)) S.before = old;
    S.now = r; S.set = { ...r.settings }; S.work = [...r.work]; S.cell = null;
    history.replaceState(null, "", `#w=${r.work.join("x")}` + Object.entries(r.changed).map(([k, v]) => `&${k}=${v}`).join(""));
    controls(); picture(); why(); draw(); made();
  }
  function hold() { S.before = S.now; S.held = true; summary(); draw(); }

  function summary() {
    const r = S.now, out = [];
    if (S.error) out.push(h("div", { class: "error", role: "alert" }, S.error));
    if (S.busy) out.push(h("div", { class: "muted" }, S.busy), h("div", { class: "busy" }));
    else if (r) {
      const b = S.before && S.before !== r && S.before;
      if (stale()) out.push(h("div", { class: "answer" }, "The design has changed since this run. Run it to see what that does."));
      else if (!S.error) out.push(h("div", { class: "answer" }, r.answer));
      out.push(h("div", { class: "row" }, kind("simulated"), h("span", { class: "big" }, `${n0(r.cycles)} cycles`), h("span", { class: "muted" }, `at least ${n0(r.limits[0].cycles)}: ${r.limits[0].reason}`),
        b && h("span", {}, h("b", {}, r.cycles <= b.cycles ? `${times(b.cycles / r.cycles)} faster` : `${times(r.cycles / b.cycles)} slower`), ` than ${differ(b.settings, r.settings).map((k) => `${k}=${b.settings[k]}`).join(" ") || "the same chip"}`),
        h("span", { class: "grow" }), h("button", { class: "btn", type: "button", onclick: hold, title: "Compare every later run with this one", disabled: S.held && S.before === r }, S.held && S.before === r ? "Held to compare with" : "Hold to compare with"),
        h("a", { class: "btn", href: `/rtl/#r=${r.id}`, target: "rtl", title: "Commands and signals, cycle by cycle" }, "Follow the cycles")));
    } else if (S.state && !S.error) out.push(h("div", { class: "answer" }, S.state.ready ? "Choose the size of the matrices and the chip, then run it." : S.state.why));
    if (!r && S.state) out.push(h("div", { class: "muted" }, S.state.note));
    $("sum").replaceChildren(...out);
  }
  function made() {
    const r = S.now;
    $("made").replaceChildren(h("h3", {}, "Made of"), ...r.made_of.map((x) => h("div", {}, h("span", {}, x.what), h("b", {}, x.unit === "bits" ? bytes(x.n / 8) : n0(x.n)), h("small", {}, x.how))),
      h("small", { class: "muted" }, "Counts, worked out from the parameters. Area, clock speed and power aren't known here."));
  }

  /* ---------------- the picture: every part filled by the share of the run it worked */
  const fill = (b) => `color-mix(in oklab, var(--compute) ${Math.round(Math.min(1, b) * 100)}%, var(--idle))`;
  function picture() {
    const r = S.now, g = r.settings.GRID, unit = Object.fromEntries(r.units.map((u) => [u.id, u])), svg = [], X = 268, Y = 30, W = 212, gap = g > 16 ? 0.6 : 2, each = W / g;
    const T = (x, y, t, m, at = "start") => svg.push(h("text", { x, y, class: m ? "m" : "", "text-anchor": at }, t));
    const why = (u) => `${u.id}: busy ${pc(u.busy)} of the cycles` + u.causes.slice(0, 2).map((c) => `; ${pc(c.share)} ${c.detail || c.id}`).join("");
    const box = (x, y, w, t, b, tip, extra = {}) => { const e = h("rect", { x, y, width: w, height: t, rx: 3, class: "box", style: `fill:${fill(b)}`, onmousemove: (v) => say(v, tip), onmouseleave: (v) => say(v, ""), ...extra }); svg.push(e); return e; };
    const arrow = (d, x, y, turn) => { svg.push(h("path", { d, class: "wire" }), h("path", { d: "M-6,-3.5 L0,0 L-6,3.5 Z", transform: `translate(${x},${y}) rotate(${turn})`, class: "tipend" })); };
    const load = r.moves.find((m) => m.to === "scratchpad"), feed = r.moves.find((m) => m.to === "grid"), out = r.moves.find((m) => m.from === "grid"), mid = Y + 106;
    T(8, Y - 10, "Main memory"); box(8, Y, 66, W, unit["main memory"].busy, why(unit["main memory"])); T(8, Y + W + 15, pc(unit["main memory"].busy), true);
    T(104, Y - 10, "Mover"); box(104, Y + 60, 40, 92, unit["data mover"].busy, why(unit["data mover"])); T(104, Y + 167, pc(unit["data mover"].busy), true);
    T(176, Y - 10, "Scratchpad");
    const n = r.banks.length, bh = W / n;
    r.banks.forEach((b, i) => box(176, Y + i * bh, 58, Math.max(1, bh - (n > 16 ? 0.8 : 2)), b, `Bank ${i}: a row in or out in ${pc(b)} of the cycles`));
    T(176, Y + W + 15, n > 1 ? `${n} banks, ${pc(Math.max(...r.banks))}` : `1 bank, ${pc(r.banks[0])}`, true);
    T(X, Y - 10, `Grid, ${g} x ${g}`);
    const top = Math.max(...r.grid);
    const cells = r.grid.map((c, i) => box(X + (i % g) * each, Y + Math.floor(i / g) * each, each - gap, each - gap, c / r.cycles, `Unit ${Math.floor(i / g)}, ${i % g}: ${n0(c)} multiplies, ${pc(c / r.cycles)} of the cycles`, { class: "cell", rx: g > 8 ? 1 : 3 }));
    T(X, Y + W + 15, `${pc(r.used)} on average, ${pc(top / r.cycles)} at most`, true);
    arrow(`M74,${mid} H98`, 104, mid, 0); arrow(`M144,${mid} H170`, 176, mid, 0); arrow(`M234,${mid} H262`, 268, mid, 0);
    const low = Y + W + 26;                                              // the sums' way back
    arrow(`M${X + W - 20},${Y + W} V${low} H124 V${Y + 178}`, 124, Y + 172, -90);
    T(8, low + 18, `${bytes(load?.bytes || 0)} loaded, ${bytes(feed?.bytes || 0)} read by the grid, ${bytes(out?.bytes || 0)} of sums stored`, true);
    const readout = h("div", { id: "cell", role: "status" }, "Hover a part, or press an arrow key on the picture to go through the units.");
    const go = (e) => {
      const by = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -g, ArrowDown: g }[e.key];
      if (!by) return;
      e.preventDefault();
      const to = S.cell == null ? 0 : S.cell + by, wraps = S.cell != null && Math.abs(by) === 1 && Math.floor(to / g) !== Math.floor(S.cell / g);
      if (to < 0 || to >= g * g || wraps) return;
      if (S.cell != null) cells[S.cell].classList.remove("on");
      S.cell = to; cells[to].classList.add("on");
      readout.textContent = `Unit ${Math.floor(to / g)}, ${to % g} (row, column): ${n0(r.grid[to])} multiplies, busy ${pc(r.grid[to] / r.cycles)} of the cycles.`;
    };
    $("chip").replaceChildren(h("svg", { viewBox: "0 0 488 288", preserveAspectRatio: "xMidYMid meet", tabindex: 0, role: "img", "aria-label": `The chip. ${r.units.map(why).join(". ")}`, onkeydown: go }, svg), readout);
    $("scale").replaceChildren("0%", h("i"), "100%");
  }

  /* ---------------- the reasons */
  const byCause = (r) => CAUSES.map((c) => ({ cause: c, share: r.reasons.filter((x) => x.cause === c).reduce((a, x) => a + x.share, 0), cycles: r.reasons.filter((x) => x.cause === c).reduce((a, x) => a + x.cycles, 0) })).filter((x) => x.share);
  function why() {
    const r = S.now, parts = byCause(r), kinds = r.timeline.kinds, size = r.timeline.pieces.length, strip = [];
    const wide = $("why").clientWidth - 24;
    for (let i = 0; i < size;) {
      let j = i; while (j < size && r.timeline.pieces[j] === r.timeline.pieces[i]) j++;
      const k = kinds[r.timeline.pieces[i]];
      strip.push(h("rect", { x: i, y: 0, width: j - i, height: 14, style: `fill:var(--${CAUSES.includes(k.cause) ? k.cause : "launch"})`, onmousemove: (e) => say(e, `About cycle ${n0((e.offsetX / e.target.ownerSVGElement.clientWidth) * r.cycles)}: ${k.detail}`), onmouseleave: (e) => say(e, "") }));
      i = j;
    }
    const tries = r.tries.flatMap((t) => [t.set ? h("button", { class: "btn", type: "button", onclick: () => { S.set = { ...S.set, ...t.set }; controls(); run(); } }, "Try " + words(t.set)) : h("span", { class: "none" }, "No parameter"), h("span", {}, `${pc(t.share)} ${t.cause}: ${t.why}.`)]);
    $("why").replaceChildren(
      h("div", { class: "whole", role: "img", "aria-label": parts.map((p) => `${p.cause} ${pc(p.share)}`).join(", ") }, parts.map((p) => h("div", { class: p.cause, style: `flex:${p.share} 1 0;background:var(--${p.cause})`, onmousemove: (e) => say(e, `${p.cause}: ${n0(p.cycles)} cycles, ${pc(p.share)}`), onmouseleave: (e) => say(e, "") }, p.share * wide > 46 ? pc(p.share) : ""))),
      h("table", { class: "why" }, h("tbody", {}, r.reasons.map((x) => h("tr", {}, h("td", {}, swatch(x.cause), x.cause), h("td", {}, x.detail), h("td", { class: "n" }, n0(x.cycles)), h("td", { class: "n" }, pc(x.share)))),
        h("tr", { class: "none" }, h("td", {}, "unexplained"), h("td", {}, "no rule of the design fits"), h("td", { class: "n" }, n0(r.unexplained * r.cycles)), h("td", { class: "n" }, pc(r.unexplained))))),
      h("div", { class: "time" }, h("svg", { viewBox: `0 0 ${size} 14`, preserveAspectRatio: "none", role: "img", "aria-label": "The run from start to end, coloured by what took most of each piece" }, strip), h("div", {}, h("span", {}, "cycle 0"), h("span", {}, "the most common reason in each piece of the run"), h("span", {}, n0(r.cycles)))),
      ...(tries.length ? [h("h3", { class: "sub" }, "What to try"), h("div", { class: "try" }, tries)] : []));
  }

  /* ---------------- below: sweep, compare, units, Verilog */
  const TABS = [["sweep", "Sweep"], ["compare", "Compare"], ["units", "Units and bytes"], ["verilog", "Verilog"]];
  function draw() { if (!S.state) return; $("tools").replaceChildren(); $("out").setAttribute("aria-labelledby", "tab-" + S.tab); ({ sweep, compare, units, verilog })[S.tab](); }

  const sweepKey = () => { const rest = { ...S.set }; delete rest[S.param]; return JSON.stringify([S.work, S.param, rest]); };
  async function sweepRun() {
    if (S.busy || !S.state?.ready) return;
    const key = sweepKey(), name = S.param, set = { ...S.set }, work = [...S.work];
    const list = [...S.state.params[name].values].sort((a, b) => (S.state.less_is_more.includes(name) ? b - a : a - b));
    const got = S.sweeps[key] = { name, work, points: [], total: list.length, end: null };
    S.stop = false; S.error = null;
    for (const v of list) {
      if (S.stop) break;
      S.busy = `Sweeping ${name}: ${v}, ${got.points.length + 1} of ${list.length}…`; fresh(); draw();
      try { const r = await call("run", { work, settings: { ...set, [name]: v } }); got.points.push({ value: v, cycles: r.cycles, least: r.limits[0].cycles, used: r.used, loss: loss(r), run: r }); }
      catch (e) { got.points.push({ value: v, cycles: null, loss: null, error: e.message }); }
    }
    S.busy = "Reading the sweep…";
    try { got.end = await call("stops", { param: name, points: got.points.map(({ value, cycles, loss }) => ({ value, cycles, loss })) }); } catch (e) { S.error = e.message; }
    S.busy = ""; fresh(); draw();
  }
  function sweep() {
    const got = S.sweeps[sweepKey()];
    const pick = h("select", { class: "field", id: "param", onchange: (e) => { S.param = e.target.value; draw(); $("param").focus(); }, disabled: !!S.busy }, Object.keys(S.state.params).map((k) => h("option", { selected: k === S.param }, k)));
    const sweeping = S.busy.startsWith("Sweeping");
    $("tools").replaceChildren(h("label", { for: "param" }, "Every value of"), pick, sweeping ? h("button", { class: "btn", type: "button", onclick: () => { S.stop = true; } }, "Stop") : h("button", { class: "btn", type: "button", onclick: sweepRun, disabled: !!S.busy || !S.state.ready }, "Sweep"));
    if (!got?.points.length) return $("out").replaceChildren(h("div", { class: "empty" }, h("b", {}, `See where more ${S.param} stops helping`), "A sweep runs this work on every value of one parameter and leaves the others as they are at the left. Each version is built once, which takes some seconds."));
    const good = got.points.filter((p) => p.cycles), first = good[0], short = Object.values(S.state.params)[0] && got.name;
    const head = ["", "Cycles", "Faster", "Working", "Largest loss"];
    const table = h("table", { class: "t" }, h("thead", {}, h("tr", {}, head.map((x, i) => h("th", { class: i === 4 && "txt" }, i ? x : short)))), h("tbody", {}, got.points.map((p) => (p.cycles
      ? h("tr", { class: S.now && p.value === S.now.settings[got.name] && !stale() && "cur" }, h("td", {}, h("button", { class: "btn quiet", type: "button", title: "Show this version above", onclick: () => show(p.run) & fresh() }, p.value)), h("td", {}, n0(p.cycles)), h("td", {}, times(first.cycles / p.cycles)), h("td", {}, pc(p.used)), h("td", { class: "txt" }, p.loss && swatch(p.loss.cause), p.loss && `${pc(p.loss.share)} ${p.loss.detail}`))
      : h("tr", {}, h("td", {}, h("span", { class: "btn quiet" }, p.value)), h("td", { class: "txt muted", colspan: 4 }, p.error))))));
    $("out").replaceChildren(h("div", { class: "sweep" }, h("div", {}, h("p", { class: "said" }, got.end ? got.end.text : `${got.points.length} of ${got.total} values`), h("div", { class: "plot" }, good.length > 1 && chart(got, good))), h("div", { class: "wrap" }, table)));
  }
  /* Cycles against the parameter, both by doublings, so that twice as fast is the same step down anywhere. */
  function chart(got, points) {
    const W = Math.max(280, $("out").clientWidth * 0.47 - 24), T = 220, L = 52, R = 70, B = 40, A = 14, all = points.flatMap((p) => [p.cycles, p.least]);
    const lo = Math.floor(Math.log2(Math.min(...all)) - 0.1), hi = Math.ceil(Math.log2(Math.max(...all)) + 0.1), x = (i) => L + (W - L - R) * i / (points.length - 1), y = (v) => A + (T - A - B) * (hi - Math.log2(v)) / (hi - lo);
    const step = Math.ceil((hi - lo) / 5), ticks = [], line = (k) => points.map((p, i) => `${i ? "L" : "M"}${x(i).toFixed(1)},${y(p[k]).toFixed(1)}`).join(""), kilo = (v) => (v >= 1024 ? `${+(v / 1024).toFixed(1)}K` : v);
    for (let v = lo; v <= hi; v += step) ticks.push(h("line", { x1: L, x2: W - R, y1: y(2 ** v), y2: y(2 ** v), style: "stroke:var(--grid)" }), h("text", { x: L - 8, y: y(2 ** v) + 4, "text-anchor": "end" }, kilo(2 ** v)));
    const stop = got.end?.stops, at = stop && !stop.last ? points.findIndex((p) => p.value === stop.value) : -1, cross = h("line", { y1: A, y2: T - B, style: "stroke:var(--muted)", hidden: true }), end = points.at(-1), far = Math.abs(y(end.cycles) - y(end.least)) > 14;
    const over = (e) => {
      const box = e.currentTarget.getBoundingClientRect(), i = Math.max(0, Math.min(points.length - 1, Math.round(((e.clientX - box.left) / box.width * W - L) / (W - L - R) * (points.length - 1)))), p = points[i];
      cross.removeAttribute("hidden"); cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); say(e, `${got.name}=${p.value}: ${n0(p.cycles)} cycles, at least ${n0(p.least)}. ${p.loss ? `${pc(p.loss.share)} ${p.loss.detail}` : ""}`);
    };
    return h("svg", { viewBox: `0 0 ${W} ${T}`, role: "img", "aria-label": `Cycles for each value of ${got.name}; the table beside it has the numbers`, onmousemove: over, onmouseleave: (e) => { cross.setAttribute("hidden", ""); say(e, ""); } },
      ticks, points.map((p, i) => h("text", { x: x(i), y: T - B + 17, "text-anchor": "middle" }, p.value)), h("text", { x: L + (W - L - R) / 2, y: T - 4, "text-anchor": "middle" }, `${got.name}, cycles by doublings`),
      at >= 0 && [h("line", { x1: x(at), x2: x(at), y1: A, y2: T - B, style: "stroke:var(--muted);stroke-dasharray:3 3" }), h("text", { x: x(at) + 5, y: A + 8, class: "k" }, at < points.length - 1 && got.end.stops.value === got.points[0].value ? "" : "helps up to here")],
      h("path", { d: line("least"), style: "fill:none;stroke:var(--muted);stroke-width:1.5;stroke-dasharray:6 4" }), h("path", { d: line("cycles"), style: "fill:none;stroke:var(--compute);stroke-width:2;stroke-linejoin:round" }), cross,
      points.map((p, i) => h("circle", { cx: x(i), cy: y(p.cycles), r: 4, style: "fill:var(--compute);stroke:var(--bg);stroke-width:2" })),
      h("text", { x: x(points.length - 1) + 9, y: y(end.cycles) + (far ? 4 : -4), class: "k" }, "simulated"), h("text", { x: x(points.length - 1) + 9, y: y(end.least) + (far ? 4 : 12) }, "at least"));
  }

  function compare() {
    const a = S.before, b = S.now;
    if (!b || !a || a === b) return $("out").replaceChildren(h("div", { class: "empty" }, h("b", {}, "Nothing to compare yet"), b ? "Change a parameter and run again: the run before is put beside the new one. Hold to compare with keeps one run there for all that follow." : "Run a design, change a parameter and run again."));
    const causes = [...new Set([...byCause(a), ...byCause(b)].map((x) => x.cause))].sort((p, q) => CAUSES.indexOf(p) - CAUSES.indexOf(q)), cyc = (r, c) => byCause(r).find((x) => x.cause === c)?.cycles || 0;
    const row = (name, p, q, f, less = true) => { const d = q - p; return h("tr", {}, h("td", {}, name), h("td", {}, f(p)), h("td", {}, f(q)), h("td", { class: Math.abs(d) < 0.5 || less == null ? "" : (d < 0) === less ? "up" : "down" }, Math.abs(d) < 0.5 ? "same" : `${d > 0 ? "+" : "−"}${f(Math.abs(d))}`)); };
    const title = (r, o) => differ(r.settings, o.settings).map((k) => `${k}=${r.settings[k]}`).join(" ") || "same chip", load = (r) => r.fetched.loaded;
    $("out").replaceChildren(h("div", { class: "wrap cmp" }, h("table", { class: "t" }, h("thead", {}, h("tr", {}, h("th", {}, `${b.work.join(" x ")}, simulated`), h("th", {}, `${S.held ? "Held" : "Before"}: ${title(a, b)}`), h("th", {}, `Now: ${title(b, a)}`), h("th", {}, "Change"))),
      h("tbody", {}, row(h("b", {}, "Cycles"), a.cycles, b.cycles, n0), causes.map((c) => row(h("span", {}, swatch(c), c), cyc(a, c), cyc(b, c), n0, c === "compute" ? null : true)), row("unexplained", a.unexplained * a.cycles, b.unexplained * b.cycles, n0),
        row("Multipliers", a.settings.GRID ** 2, b.settings.GRID ** 2, n0, null), row("Register bits", registers(a), registers(b), n0, null), row("Bytes loaded", load(a), load(b), bytes), h("tr", {}, h("td", {}, "Multipliers working"), h("td", {}, pc(a.used)), h("td", {}, pc(b.used)), h("td", {}, `${((b.used - a.used) * 100).toFixed(1)} points`)))),
      h("p", { class: "note" }, "Both gave the right product for the same matrices. Cycles by reason add up to the whole run; on a larger grid a cycle of work does more multiplies.")));
  }

  function units() {
    const r = S.now;
    if (!r) return $("out").replaceChildren(h("div", { class: "empty" }, h("b", {}, "Nothing has run yet"), "Each part of the chip is listed here with what it waited for, and the bytes that moved between them."));
    $("out").replaceChildren(h("div", { class: "wrap" }, h("table", { class: "t left" }, h("thead", {}, h("tr", {}, ["Part", "Busy", "What it waited for, share of the run"].map((x) => h("th", {}, x)))), h("tbody", {}, r.units.map((u) => h("tr", {}, h("td", {}, u.id), h("td", {}, pc(u.busy)),
      h("td", {}, u.id === "grid" ? "See above" : u.causes.filter((c) => c.share >= 0.005).map((c) => `${pc(c.share)} ${c.detail}`).join("; ") || "–"))))),
      h("table", { class: "t left" }, h("thead", {}, h("tr", {}, ["From", "To", "Bytes", "Busy", "At most a cycle"].map((x) => h("th", {}, x)))), h("tbody", {}, r.moves.map((m) => h("tr", {}, h("td", {}, m.from), h("td", {}, m.to), h("td", {}, n0(m.bytes)), h("td", {}, pc(m.busy)), h("td", {}, `${m.most} bytes`))))),
      r.fetched.loaded > r.fetched.once && h("p", { class: "note" }, `Panels were loaded ${(r.fetched.loaded / r.fetched.once).toFixed(1)} times over: the scratchpad can't keep them all.`),
      h("p", { class: "note" }, r.caveats.join(" "))));
  }

  const KEY = /\b(module|endmodule|package|endpackage|import|input|output|logic|signed|int|parameter|localparam|assign|always_ff|always_comb|begin|end|if|else|for|case|endcase|default|posedge|typedef|struct|packed|enum|wire)\b/g;
  function verilog() {
    const files = S.state.sources, f = files.find((x) => x.name === S.file) || files[1];
    $("tools").replaceChildren(h("label", { for: "file" }, "File"), h("select", { class: "field", id: "file", onchange: (e) => { S.file = e.target.value; draw(); $("file").focus(); } }, files.map((x) => h("option", { selected: x === f }, x.name))));
    $("out").replaceChildren(h("div", { class: "src" }, f.text.trimEnd().split("\n").map((s, i) => {
      const cut = s.indexOf("//"), code = cut < 0 ? s : s.slice(0, cut), out = []; let at = 0;
      for (const m of code.matchAll(KEY)) { out.push(code.slice(at, m.index), h("span", { class: "w" }, m[0])); at = m.index + m[0].length; }
      return h("div", {}, h("span", {}, i + 1), ...out, code.slice(at), cut >= 0 && h("span", { class: "c" }, s.slice(cut)));
    })));
    $("out").scrollTop = 0;
  }

  /* ---------------- the page */
  function help() {
    $("about").replaceChildren(h("div", { class: "help" }, h("h2", {}, S.state.title), h("p", {}, S.state.about + " Change its parameters, and it is built again from its Verilog and run on a matrix multiply whose result is checked."),
      h("p", { class: "muted" }, S.state.note), h("h3", {}, "Keys"), h("dl", {}, [["⌘↵", "run"], ["⌘K", "every command"], ["Arrow keys", "on the picture, go from unit to unit; on the tabs and the divider, move them"], ["?", "this help"]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("h3", {}, "From the terminal"), h("p", {}, h("code", {}, "python3 explorer.py chip")), h("p", { class: "muted" }, "It does the same as this page, and gives data with --json. docs/CHIP.md has the rest.")));
    $("about").showModal();
  }
  $("about").addEventListener("click", (e) => { if (e.target === $("about")) $("about").close(); });
  const commands = () => [["Run", run, "⌘↵"], ["Sweep " + S.param, () => { tab("sweep"); sweepRun(); }], ["Hold this run to compare with", () => S.now && hold()], ["Every parameter back to its default", reset], ...TABS.map(([id, name]) => ["Show " + name, () => tab(id)]),
    ...(S.state ? Object.keys(S.state.params) : []).map((k) => ["Change " + k, () => $("p-" + k).focus()]), ["Switch between light and dark", KX.flip], ["Help", help, "?"]];
  const reset = () => { S.set = defaults(); controls(); };
  const palette = KX.palette(commands);
  $("run").onclick = run; $("help").onclick = help; $("commands").onclick = palette; $("reset").onclick = reset;
  $("design").addEventListener("submit", (e) => { e.preventDefault(); run(); });
  KX.keys({ "mod+enter": run, "mod+k": palette, "?": help, "shift+?": help });
  let part = store.get("chip.rows", 0.57);
  KX.splitter($("s1"), { row: true, get: () => part, set: (v) => { part = v; store.set("chip.rows", v); $("right").style.setProperty("--a", v + "fr"); $("right").style.setProperty("--b", 1 - v + "fr"); } });
  let last = 0; new ResizeObserver(() => { const w = $("out").clientWidth; if (w !== last) { last = w; if (S.now) why(); if (S.tab === "sweep" && S.state) draw(); } }).observe($("out"));

  const tab = KX.tabs($("tabs"), TABS, (id) => { S.tab = id; draw(); }, "chip.tab");
  document.querySelectorAll("#tabs button").forEach((b) => b.type = "button");
  $("chip").replaceChildren(h("div", { class: "empty" }, h("b", {}, "Nothing has run yet"), "The chip is drawn here after a run, with each part coloured by how much of the time it worked."));
  $("why").replaceChildren(h("div", { class: "empty" }, h("b", {}, "Every cycle has a reason"), "After a run: the cycles in which the multipliers worked, and what held them up in each of the others."));
  try { S.state = await call("state"); } catch (e) { S.error = e.message; return summary(); }
  S.set = defaults();
  const want = new URLSearchParams(location.hash.slice(1)), size = want.get("w")?.split("x").map(Number);
  if (size?.length === 3) S.work = size;
  for (const k of Object.keys(S.set)) if (want.has(k) && Number.isInteger(+want.get(k))) S.set[k] = +want.get(k);
  controls(); draw();
  if (size) run();
})();
