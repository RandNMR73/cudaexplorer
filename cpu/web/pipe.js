/* pipe.js: inside a core, from the front end to the end. KXCore.chip() draws any chip's pipeline (core/FORMAT.md) and what a program did in it; tab() is the CPU explorer's own.
   The parts come from core/chips.py, each value with its kind; what a program does in them from core/model.py, always modelled. */
"use strict";
window.KXCore = (() => {
  const { h, call, num, tip, store } = KX;
  const kind = (k) => (k === "unknown" ? h("span", { class: "muted" }, "Not known") : KX.kind(k));
  const big = (x) => (x == null ? "–" : x.toLocaleString("en-US"));
  const val = (p, k) => (p[k] && typeof p[k] === "object" ? p[k].value : p[k]);
  const pct = (x) => (x > 0 && x < .001 ? "under 0.1" : num(x * 100, 1)) + "%";
  const up = (s) => s[0].toUpperCase() + s.slice(1);
  const plain = (r) => r.text.replace("\t", " ");
  const STAGES = [["front", "Front end", "Which instructions come next, and what they are"], ["middle", "Middle", "A place, and registers of its own"], ["back", "Back end", "Waiting for data and a unit, and doing the work"], ["end", "End", "Leaving in order"]];

  /* ---------------- one value and how it is known */
  const amount = (f, unit = true) => (f.value == null ? "not known" : `${f.weak ? "weak source: " : ""}${f.least ? "at least " : f.most ? "at most " : ""}${typeof f.value === "number" ? num(f.value, f.value % 1 ? 2 : 0) : f.value}${unit && f.unit ? " " + (f.value === 1 ? f.unit.replace(/^cycles\b/, "cycle") : f.unit) : ""}`);
  let drawn = "";                                           // the chip drawn, so that a number about another one says so beside it
  const other = (f, short) => { const on = KX.elsewhere(f, drawn, short); return on && h("span", { class: "muted" }, ` (${on})`); };
  const fact = (f, unit) => (f == null ? null : h("span", { class: "cv-f k-" + f.kind, title: `${up(f.kind)}${f.by ? " by " + f.by : ""}${Array.isArray(f.spread) && f.spread[0] !== f.spread[1] ? `, ${f.spread.map((x) => num(x, 2)).join(" to ")}` : ""}. ${f.note || f.source}` }, amount(f, unit), other(f, true)));

  /* why a slot was lost: one colour for each kind of cause, a shade for each queue */
  function colour(cause, order) {
    if (cause === "used") return "var(--s1)";
    if (cause === "unexplained") return "repeating-linear-gradient(135deg, var(--muted) 0 2px, transparent 2px 6px)";
    if (cause === "guess") return "var(--bad)";
    if (cause.startsWith("front")) return "var(--warn)";
    return `color-mix(in srgb, var(--s2) ${[100, 68, 44, 28][Math.min(3, Math.max(0, order))]}%, var(--bg))`;
  }
  const causeName = (c, names) => (c === "used" ? "Used" : c === "unexplained" ? "Unexplained" : c === "guess" ? "Wrong guesses" : c.startsWith("wait:") ? { result: "Waits for a result", unit: "Waits for a unit", pair: "Can't start together" }[c.slice(5)] : c === "front:jump" ? "After a jump" : c === "front:change" ? "A branch changed its way" : c.startsWith("front") ? "Front end empty" : ((n) => n + (n.includes("registers") ? " all taken" : " full"))(names[c.slice(5)] || c.slice(5)));

  /* ---------------- the core, stage by stage */
  function box(p, got, picked, open, inside) {
    const q = got && got.queues.find((x) => x.id === p.id), units = got ? got.units.filter((x) => x.id === p.id) : [], w = val(p, "width"), many = val(p, "count"), busy = units.length ? units.reduce((a, u) => a + u.busy, 0) / units.length : 0;
    const used = got && got.narrow === p.id ? got.slots.used / got.slot_total : null;
    const cells = p.kind_of === "width" && w ? h("span", { class: "pc-cells", "aria-hidden": "true" }, Array.from({ length: Math.min(16, Math.round(w)) }, (_, i) => h("i", { style: used == null ? null : `--f:${Math.max(0, Math.min(1, used * w - i)) * 100}%` })))
      : p.kind_of === "unit" && many ? h("span", { class: "pc-cells round", "aria-hidden": "true" }, Array.from({ length: Math.min(16, many) }, (_, i) => h("i", { style: units[i] ? `--f:${units[i].busy * 100}%` : null }))) : null;
    const rows = [["Holds", p.size], ["A cycle", p.width], ["Each packs", p.packs], ["Cycles", p.latency], ["Each starts", p.rate && val(p, "rate") !== 1 ? p.rate : null]].filter(([, f]) => f);
    return h("button", { class: `pc-box ${p.kind_of}${picked === p.id ? " on" : ""}${q && q.lost ? " stops" : ""}`, onclick: (e) => { e.stopPropagation(); open(p.id); }, "aria-pressed": String(picked === p.id), title: p.about },
      h("span", { class: "pc-name" }, p.name, many > 1 && p.kind_of !== "unit" ? ` ×${many}` : ""), cells,
      rows.length > 0 && h("span", { class: "pc-facts" }, rows.map(([n, f]) => h("span", {}, h("span", { class: "muted" }, n + " "), fact(f)))),
      q && h("span", { class: "pc-fill", title: `Usually ${num(q.usual, 0)} of ${big(q.size)}, at most ${big(q.most)}` }, h("i", { style: `width:${Math.min(100, (q.usual / q.size) * 100)}%` }), h("b", { style: `left:${Math.min(100, (q.most / q.size) * 100)}%` })),
      q && h("span", { class: "pc-say" }, `${num(q.usual, 0)} in it`, q.lost ? h("b", {}, `, stops the core ${pct(q.stopped / Math.max(1, got.settled[1] - got.settled[0]))} of cycles`) : ""),
      units.length > 0 && h("span", { class: "pc-say" }, `Busy ${pct(busy)}`),
      p.kind_of === "unit" && inside && h("span", { class: "pc-takes" }, p.takes.map((t) => inside[t] || t).join(", ")));
  }
  function core(chip, which, got, picked, open) {
    drawn = chip.name;
    const mine = chip.pipeline.filter((p) => (p.core ?? null) === which), at = new Map(mine.map((p) => [p.id, p])), work = Object.fromEntries(chip.work.filter((w) => (w.core ?? null) === which).map((w) => [w.id, w.name])), out = h("div", { class: "pc-core" });
    STAGES.forEach(([id, name, about], n) => {
      const parts = mine.filter((p) => p.stage === id);
      if (!parts.length) return;
      const lane = h("div", { class: "pc-parts" }), inside = new Set();
      if (id === "back") {                                 // a queue stands above the units it feeds
        for (const q of parts.filter((p) => p.kind_of === "queue" && (p.next || []).some((x) => at.get(x)?.kind_of === "unit"))) {
          const units = q.next.map((x) => at.get(x)).filter((u) => u && u.kind_of === "unit" && !inside.has(u.id));
          const some = parts.filter((p) => p.within === q.id), show = picked === q.id || some.some((p) => p.id === picked);         // limits on what some of its places can hold: only once it is chosen
          [q, ...units, ...some].forEach((x) => inside.add(x.id));
          lane.append(h("div", { class: "pc-group" }, box(q, got, picked, open), show && some.length > 0 && h("div", { class: "pc-units" }, some.map((p) => box(p, got, picked, open))), h("div", { class: "pc-units" }, units.map((u) => box(u, got, picked, open, work)))));
        }
      }
      for (const p of parts.filter((x) => !inside.has(x.id))) lane.append(box(p, got, picked, open, work));
      out.append(h("section", { class: "pc-lane", "aria-label": name }, h("div", { class: "pc-stage" }, h("b", {}, name), h("span", { class: "muted" }, about)), lane));
      if (n < 3) out.append(h("div", { class: "pc-flow", "aria-hidden": "true" }, "↓"));
    });
    return out;
  }

  /* ---------------- one part: every value, who says so, and the curve behind it */
  const NAMES = { size: "Holds", width: "A cycle", packs: "Instructions in one place", jumps: "Taken jumps among them", count: "How many", latency: "Cycles", rate: "Each starts a cycle", shared_by: "Shared by" };
  const source = (f) => (/^https?:/.test(f.source || "") ? h("a", { href: f.source, target: "_blank", rel: "noreferrer" }, f.by || new URL(f.source).host) : h("span", {}, f.source));
  function part(p, chip) {
    const rows = Object.keys(NAMES).filter((k) => p[k] && typeof p[k] === "object").flatMap((k) => [p[k], ...(p[k].others || [])].map((f, i) => h("tr", {}, h("td", {}, i ? "" : NAMES[k]), h("td", { class: "l" }, h("b", {}, amount(f)), other(f), Array.isArray(f.spread) && f.spread[0] !== f.spread[1] ? h("span", { class: "muted" }, ` ${f.spread.map((x) => num(x, 2)).join(" to ")}`) : ""), h("td", { class: "l" }, kind(f.kind)), h("td", { class: "l" }, source(f), f.note ? h("span", { class: "muted" }, " " + f.note) : ""))));
    const cases = p.cases || [];
    const SAYS = { joined: "Goes as one", removed: "Needs no unit", kept: "Two, or a unit", unknown: "Not known" };
    return h("div", { class: "pc-part" }, h("p", { class: "dp-h" }, p.name, " ", h("span", { class: "muted" }, p.about)),
      rows.length > 0 && h("div", { class: "wrap" }, h("table", { class: "t cv-facts" }, h("thead", {}, h("tr", {}, ["What", "Value", "Known by", "From"].map((x, i) => h("th", { class: i ? "l" : "" }, x)))), h("tbody", {}, rows))),
      cases.length > 0 && h("div", { class: "wrap" }, h("table", { class: "t cv-facts" }, h("tbody", {}, cases.map((c) => h("tr", {}, h("td", { class: "code l" }, c.text), h("td", { class: "l" }, h("b", { class: "pc-" + c.says }, SAYS[c.says])), h("td", { class: "l" }, kind(c.kind)), h("td", { class: "l" }, c.note || "")))))),
      p.note && h("p", { class: "note" }, p.note), h("div", { class: "cv-curves" }, chip.curves.filter((c) => c.part === p.id).map(curve)));
  }
  function curve(c) {
    const W = 520, H = 220, L = 46, R = 14, T = 14, B = 36, pts = c.points.filter((p) => typeof p[0] === "number"), xs = pts.map((p) => p[0]), ys = pts.map((p) => p[1]);
    if (pts.length < 2) {                                    // named cases, not a sweep: a bar each
      const top = Math.max(...c.points.map((p) => p[1]));
      return h("div", { class: "cv-curve" }, h("p", { class: "dp-h" }, c.name, " ", h("span", { class: "muted" }, c.y), kind(c.kind)), h("div", { class: "bars dp-bounds" }, c.points.flatMap((p) => [h("span", {}, String(p[0])), h("span", { class: "n" }, num(p[1], 2)), h("div", { class: "bar", style: `width:${(p[1] / top) * 100}%` })])), c.note && h("p", { class: "note", style: "padding-top:0" }, c.note));
    }
    const log = Math.min(...xs) > 0 && Math.max(...xs) / Math.min(...xs) > 60, f = log ? Math.log2 : (v) => v, x0 = f(Math.min(...xs)), x1 = f(Math.max(...xs)), y1 = Math.max(...ys) * 1.08;
    const x = (v) => L + ((f(v) - x0) / (x1 - x0 || 1)) * (W - L - R), y = (v) => H - B - (v / y1) * (H - T - B);
    const svg = h("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${c.name}: ${c.y} by ${c.x}${c.at ? `. The step is at ${c.at}` : ""}` }), s = [.1, .2, .5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000].find((v) => y1 / v <= 5) || 2000;
    for (let v = 0; v <= y1; v += s) svg.append(h("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: "var(--grid)" }), h("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end" }, num(v, s < 1 ? 1 : 0)));
    const tick = (v) => svg.append(h("text", { x: x(v), y: H - 19, "text-anchor": "middle" }, big(v)));
    if (log) for (let e = Math.ceil(x0); e <= x1; e += Math.ceil((x1 - x0) / 7)) tick(2 ** e);
    else { const d = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000].find((v) => (x1 - x0) / v <= 7) || 2000; for (let v = Math.ceil(x0 / d) * d; v <= x1; v += d) tick(v); }
    svg.append(h("text", { x: L, y: H - 4 }, c.x));
    if (c.at) svg.append(h("line", { x1: x(c.at), x2: x(c.at), y1: T, y2: H - B, stroke: "var(--s2)", "stroke-dasharray": "3 3" }), h("text", { class: "k", x: x(c.at) + (x(c.at) > W * .7 ? -5 : 5), y: T + 9, "text-anchor": x(c.at) > W * .7 ? "end" : "start" }, big(c.at)));
    svg.append(h("path", { d: pts.map((p, i) => `${i ? "L" : "M"}${x(p[0])},${y(p[1])}`).join(""), fill: "none", stroke: "var(--s1)", "stroke-width": 1.8 }));
    for (const p of pts) svg.append(h("circle", { cx: x(p[0]), cy: y(p[1]), r: 2, fill: "var(--s1)" }), h("circle", { cx: x(p[0]), cy: y(p[1]), r: 7, fill: "transparent", onmousemove: (e) => tip(e, `${big(p[0])}: ${num(p[1], 2)} ${c.y}`), onmouseleave: () => tip() }));
    return h("div", { class: "cv-curve" }, h("p", { class: "dp-h" }, c.name, " ", h("span", { class: "muted" }, c.y), kind(c.kind)), h("div", { class: "dp-chart" }, svg), c.note && h("p", { class: "note", style: "padding-top:0" }, c.note));
  }

  /* ---------------- where every slot went */
  function slots(g, open) {
    const c = g.check, extra = c && c.unexplained ? Math.round((c.unexplained / g.cycles) * g.slot_total) : 0, total = g.slot_total + extra;
    const lost = Object.entries(g.slots).filter(([k, v]) => k !== "used" && v).sort((a, b) => b[1] - a[1]), backs = lost.filter(([k]) => k.startsWith("back:")).map(([k]) => k);
    const all = [["used", g.slots.used], ...lost, ...(extra ? [["unexplained", extra]] : [])], look = (k) => colour(k, backs.indexOf(k));
    return h("div", {}, h("p", { class: "dp-h" }, "Where every slot went ", h("span", { class: "muted" }, `${g.width} a cycle at ${g.names[g.narrow]}, over ${big(g.settled[1] - g.settled[0])} settled cycles`)),
      h("div", { class: "pc-slots", role: "img", "aria-label": all.map(([k, v]) => `${causeName(k, g.names)} ${pct(v / total)}`).join(", ") }, all.map(([k, v]) => h("i", { style: `flex:${v / total};background:${look(k)}`, onmousemove: (e) => tip(e, `${causeName(k, g.names)}: ${pct(v / total)}, ${big(v)} slots`), onmouseleave: () => tip() }))),
      h("div", { class: "wrap" }, h("table", { class: "t pc-lost" }, h("tbody", {}, all.map(([k, v]) => {
        const why = k === "used" ? [`Instructions that went through: ${num(g.instructions / g.cycles, 2)} a cycle.`] : k === "unexplained" ? ["The run took longer than the model has a reason for."] : g.because.filter((b) => b.cause === k).slice(0, 3).map((b) => [b.text, b]);
        return h("tr", {}, h("td", {}, h("span", { class: "dp-sw", style: `background:${look(k)}` }), " ", k.startsWith("back:") ? h("button", { class: "pc-link", onclick: () => open(k.slice(5)) }, causeName(k, g.names)) : causeName(k, g.names)), h("td", {}, pct(v / total)),
          h("td", { class: "l" }, why.map((w) => (Array.isArray(w) ? h("div", {}, w[0], g.because.filter((b) => b.cause === k).length > 1 ? h("span", { class: "muted" }, ` ${pct((w[1].slots) / total)}`) : "") : w))));
      })))));
  }

  /* ---------------- how full each queue was, cycle by cycle */
  function queues(g, picked, open) {
    const list = g.queues.filter((q) => q.most > 0).sort((a, b) => b.lost - a.lost || b.most / b.size - a.most / a.size), W = 300, H = 62;
    return h("div", {}, h("p", { class: "dp-h" }, "How full each queue gets ", h("span", { class: "muted" }, g.first ? `${g.names[g.first.queue]} is the first to stop the core, in cycle ${big(g.first.cycle)}` : "none ever stops the core")),
      h("div", { class: "pc-queues" }, list.map((q) => {
        const n = q.over.length, x = (i) => (i / Math.max(1, n - 1)) * W, y = (v) => H - 2 - (v / q.size) * (H - 8), svg = h("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img", "aria-label": `${q.name}: at most ${q.most} of ${q.size}` });
        svg.append(h("path", { d: `M0,${H - 2}` + q.over.map((v, i) => `L${x(i)},${y(v)}`).join("") + `L${W},${H - 2}Z`, fill: q.lost ? "color-mix(in srgb, var(--s2) 34%, var(--bg))" : "color-mix(in srgb, var(--s1) 34%, var(--bg))" }), h("line", { x1: 0, x2: W, y1: y(q.size), y2: y(q.size), stroke: "var(--muted)", "stroke-dasharray": "3 3", "vector-effect": "non-scaling-stroke" }));
        if (g.first && g.first.queue === q.id) svg.append(h("line", { x1: x(g.first.cycle / q.each), x2: x(g.first.cycle / q.each), y1: 0, y2: H, stroke: "var(--s2)", "vector-effect": "non-scaling-stroke" }));
        svg.addEventListener("mousemove", (e) => { const r = svg.getBoundingClientRect(), i = Math.min(n - 1, Math.max(0, Math.floor(((e.clientX - r.left) / r.width) * n))); tip(e, `Cycle ${big(i * q.each)}: ${big(q.over[i])} of ${big(q.size)}`); });
        svg.addEventListener("mouseleave", () => tip());
        return h("button", { class: "pc-queue" + (picked === q.id ? " on" : ""), onclick: () => open(q.id) }, h("span", {}, h("b", {}, q.name), h("span", { class: "muted" }, ` ${big(q.most)} of ${big(q.size)}`)), svg);
      })), h("p", { class: "note", style: "padding-top:2px" }, `From the first cycle to cycle ${big(g.queues[0] ? g.queues[0].over.length * g.queues[0].each : 0)}. The dashed line is full.`));
  }

  /* ---------------- each instruction's life */
  const BARS = [["place", "decoded", "renamed", "Waits for a place"], ["data", "renamed", "ready", "Waits for data"], ["unit", "ready", "issued", "Waits for a unit"], ["run on", "issued", "done", "Runs"], ["done", "done", "retired", "Done, leaves in order"]];
  const span = (s, a, b) => (s[a] == null || s[b] == null ? null : [s[a], Math.max(s[b], s[a])]);
  function lives(g, pin, click, room) {
    const at = new Map(g.rows.map((r) => [r.row, r])), from = Math.min(...g.life.map((s) => s.decoded)), to = Math.max(...g.life.map((s) => s.retired ?? s.renamed)) + 1, cyc = to - from, w = Math.max(1.2, Math.min(16, room / cyc)), x = (t) => (t - from) * w;
    const every = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000].find((v) => v * w >= 34) || 2000, ticks = [];
    for (let t = Math.ceil(from / every) * every; t < to; t += every) ticks.push(h("span", { style: `left:${x(t)}px` }, big(t)));
    const table = h("div", { class: "dp-sched", role: "table", style: `--cw:${every * w}px`, "aria-label": "Life of each instruction, one row each and one column a cycle" });
    table.append(h("div", { class: "dp-row dp-ruler", role: "row" }, h("span", { class: "w" }, h("span", {}, "Line"), h("span"), h("span", {}, "Instruction")), h("span", { class: "c", style: `width:${cyc * w}px` }, ticks)));
    g.life.forEach((s, i) => {
      const r = at.get(s.row) || { text: "?" }, bars = BARS.map(([cls, a, b, name]) => { const p = s.how === "run" ? span(s, a, b) : cls === "place" ? span(s, a, b) : cls === "done" ? [s.renamed, s.retired] : null; return p && p[1] > p[0] ? h("b", { class: "dp-bar " + cls, title: name, style: `left:${x(p[0])}px;width:${Math.max(1, (p[1] - p[0]) * w - (cls === "done" ? 0 : .5))}px` }) : null; });
      const row = h("div", { class: `dp-row${i && g.life[i - 1].turn !== s.turn ? " first" : ""}${pin === i ? " pin" : ""}`, role: "row", tabindex: i ? -1 : 0, onclick: () => click(i), onkeydown: (e) => { const j = { ArrowDown: row.nextSibling, ArrowUp: row.previousSibling }[e.key]; if (j && j.tabIndex != null) { e.preventDefault(); j.focus(); } if (e.key === "Enter") click(i); } },
        h("span", { class: "w" }, h("span", {}, r.line || ""), h("span"), h("span", {}, plain(r))), h("span", { class: "c", style: `width:${cyc * w}px` }, bars), h("span", { class: "why" }, s.how === "joined" ? "goes with the one before" : s.how === "removed" ? "needs no unit" : s.waits.length ? s.waits.reduce((a, b) => (b.cycles > a.cycles ? b : a)).text : ""));
      row.dataset.line = r.line || "";
      table.append(row);
    });
    return h("div", {}, h("p", { class: "dp-h" }, "Each instruction's life ", h("span", { class: "muted" }, `turns ${g.from + 1} to ${g.life.length ? g.life[g.life.length - 1].turn + 1 : g.from + 1}. Choose a row for all of it`)), h("div", { class: "dp-key" }, BARS.map(([c, , , t]) => h("span", {}, h("i", {}, h("b", { class: "dp-bar " + c })), t))), table);
  }
  function life(g, i) {
    const s = g.life[i];
    if (!s) return null;
    const r = g.rows.find((x) => x.row === s.row), wait = (m) => s.waits.filter((w) => w.moment === m).map((w) => w.text).join("; ");
    const run = s.done - s.issued, steps = s.how === "joined" ? [["Decoded", s.decoded, "It goes through as one with the instruction before it, so it takes no place of its own."], ["Left", s.retired, ""]]
      : [["Decoded", s.decoded, ""], ["Placed", s.renamed, wait("renamed") || "at once: it has a place and registers"], ...(s.how === "removed" ? [["Done", s.done, "It never reaches a unit"]] : [["Data there", s.ready, wait("ready") || "nothing to wait for"], ["Started", s.issued, `${wait("issued") || "a unit was free"}. On ${s.unit}${s.queue ? `, from ${g.names[s.queue]}` : ""}`], ["Done", s.done, `${run} cycle${run === 1 ? "" : "s"}${s.level ? `, its data comes from ${s.level}` : ""}${s.handed === "named" ? ". What needs it didn't wait: the store it reads was renamed in an earlier cycle, so its value is the stored register under a new name" : s.handed === "waited" ? ", taken from the store before it" : ""}`]]), ["Left", s.retired, wait("retired") || "as soon as it was done"]];
    return h("div", { class: "pc-life" }, h("p", { class: "dp-h" }, h("span", { class: "code" }, plain(r)), " ", h("span", { class: "muted" }, `line ${r.line || "?"}, turn ${s.turn + 1}. ${s.retired - s.decoded} cycles in the core`)), h("ol", {}, steps.map(([name, at, why], n) => h("li", {}, h("b", {}, name), h("span", { class: "n" }, big(at)), h("span", { class: "muted" }, n && steps[n - 1][1] != null && at != null ? `+${at - steps[n - 1][1]}` : ""), h("span", {}, why)))));
  }
  function each(g, go) {
    const names = g.work;
    return h("div", {}, h("p", { class: "dp-h" }, "By instruction ", h("span", { class: "muted" }, "cycles, on average over the settled turns")), h("div", { class: "wrap" }, h("table", { class: "t dp-t" }, h("thead", {}, h("tr", {}, [["Line", 1], ["Instruction", 1], ["Kind of work", 1], ["Went to", 1], ["For a place"], ["For data"], ["For a unit"], ["In the core"], ["Slots lost behind it"]].map(([t, l]) => h("th", { class: l ? "l" : "" }, t)))), h("tbody", {}, g.rows.map((r) =>
      h("tr", { "data-line": r.line || "", onclick: () => go(r) }, h("td", { class: "l" }, r.line || ""), h("td", { class: "code l" }, plain(r)), h("td", { class: "l" }, r.class ? names[r.class] || up(r.class) : "–"), h("td", { class: "l" }, r.how === "never ran" ? "Never ran" : (r.runs == null || r.runs === 1 ? "" : `${num(r.runs)} times a turn. `) + (r.how === "joined" ? "Joined to the one before" : r.how === "removed" ? "No unit" : Object.entries(r.units).sort((a, b) => b[1] - a[1]).slice(0, 4).map(([u, v]) => `${u} ${num(v * 100, 0)}%`).join(", ") + (Object.keys(r.units).length > 4 ? ", …" : ""))),
        h("td", {}, num(r.wait_place, 1)), h("td", {}, num(r.wait_result, 1)), h("td", {}, num(r.wait_unit, 1)), h("td", {}, num(r.in_flight, 0)), h("td", {}, r.lost ? pct(r.lost) : "–")))))));
  }
  const least = (g) => { const top = Math.max(g.cycles, ...g.least.map((b) => b.cycles)); return h("div", {}, h("p", { class: "dp-h" }, "The least a turn could take ", h("span", { class: "muted" }, "by each limit alone, in cycles")), h("div", { class: "bars dp-bounds" }, g.least.slice(0, 6).flatMap((b, i) => [h("span", {}, up(b.text)), h("span", { class: "n" }, num(b.cycles)), h("div", { class: "bar" + (i ? " no" : ""), style: `width:${Math.max(1, (b.cycles / top) * 100)}%` })]))); };

  /* ---------------- the tab */
  const T = Object.assign({ chip: null, core: null, with: true, turns: 3, first: 0, real: false, wrong: 0, behind: false }, store.get("pipe", {}));
  const keep = () => store.set("pipe", { with: T.with, turns: T.turns });
  /* The view of a loop in a core known part by part. `at()`: which chip and core are wanted, null for this Mac's own. `tools(s)`: the choices that stand before these. */
  function tab(app, at, tools) {
    const pick = (label, options, value, set) => h("select", { class: "field", "aria-label": label, onchange: (e) => { set(e.target.value); keep(); app.draw(); } }, options.map(([v, t]) => h("option", { value: v, selected: String(v) === String(value) }, t)));
    const open = (id) => { T.part = T.part === id ? null : id; app.draw(); if (T.part) document.querySelector(".pc-part")?.scrollIntoView({ block: "nearest" }); };
    async function load() {
      if (T.loading) return;
      T.loading = true;
      try { T.got = await call("pipeline", { chip: T.chip }); T.why = null; } catch (e) { T.why = e.message; }
      T.loading = false;
    }
    const loopOf = (s) => s.built && s.built.loops[s.loop];
    const keyOf = (s, w) => JSON.stringify([app.key(s), loopOf(s) && loopOf(s).start, T.chip, w, T.turns, T.first, T.real, T.wrong, T.behind]);
    async function ask(s, w, run) {
      const of = keyOf(s, w), loop = loopOf(s);
      if (T.asked === of && !run) return;
      T.asked = of;
      if (run) { T.measuring = true; app.draw(); }
      try { T.view = { ...(await call("pipe", { ...app.args(s), start: loop.start, end: loop.end, chip: T.chip, core: w, turns: T.turns, first: T.first, real: T.real, wrong: T.wrong || null, behind: T.behind, run: !!run })), of };
        const c = T.view.check;
        if (c && c.state != null && c.state !== +T.behind) { T.behind = !T.behind; const seen = await call("pipe", { ...app.args(s), start: loop.start, end: loop.end, chip: T.chip, core: w, turns: T.turns, first: T.first, real: T.real, wrong: T.wrong || null, behind: T.behind }), over = c.cycles - seen.cycles; T.asked = keyOf(s, w); T.view = { ...seen, check: { ...c, unexplained: Math.max(0, over), says: `The run was in this one of the two states. ${Math.abs(over) < .03 * c.cycles ? "The model and the run agree within 3%." : `The model is ${num(Math.abs(over))} cycles a turn ${over > 0 ? "quicker" : "slower"}.`}` }, of: T.asked }; } T.error = null; } catch (e) { T.error = { of, text: e.message }; }
      if (run) T.measuring = false;
      T.pin = null;
      if (app.tab() === "cycles") app.draw();
    }
    return function draw() {
      const [wanted, whichCore] = at();
      if (T.chip !== wanted) { T.chip = wanted; T.got = null; T.part = null; T.why = null; }
      if (T.core !== whichCore) { T.core = whichCore; T.part = null; }
      if (T.why) return { body: h("div", { class: "error" }, T.why) };
      if (!T.got) { load().then(app.draw); return { body: h("div", { class: "empty" }, "Loading the core…") }; }
      const chip = T.got, s = app.sides.arm, w = chip.cores.some((c) => c.id === T.core) ? T.core : chip.cores[0].id, loop = loopOf(s), can = !app.py() && loop && chip.programs === "arm64";
      const on = T.with && can, of = keyOf(s, w), g = on && T.view && T.view.of === of ? T.view : null, error = on && T.error && T.error.of === of ? T.error.text : null;
      if (on && !g && !error && !s.busy && !s.stale) ask(s, w);
      const seg = (label, all, value, set) => h("span", { class: "lw-seg", role: "group", "aria-label": label }, all.map(([v, t]) => h("button", { "aria-pressed": String(v === value), onclick: () => { set(v); keep(); app.draw(); } }, t)));
      const head = h("div", { class: "strip dp-top" }, ...tools(s), can && seg("What to show", [[true, "With this loop"], [false, "The core alone"]], T.with, (v) => { T.with = v; }),
        on && h("label", {}, "Turns", pick("Turns shown", [1, 2, 3, 6, 12].map((x) => [x, x]), T.turns, (v) => { T.turns = +v; })), on && h("label", { title: "The core settles after some turns. The first ones show how it gets there" }, "From turn", pick("First turn", [[0, "1"], [8, "9"], [64, "65"]], T.first, (v) => { T.first = +v; })),
        on && h("label", { title: "Records one call here and uses the addresses it really touched, how long since each line was last used, and the way each branch really went" }, h("input", { type: "checkbox", checked: T.real, onchange: (e) => { T.real = e.target.checked; app.draw(); } }), "Real places and branches"),
        on && h("label", { title: "What if: a branch of the loop is guessed wrong this often" }, "Wrong guess", pick("Wrong guesses", [[0, "Never"], [100, "1 in 100"], [20, "1 in 20"], [10, "1 in 10"], [2, "1 in 2"]], T.wrong, (v) => { T.wrong = +v; })),
        g && !g.unchecked && h("button", { class: "btn", disabled: T.measuring, title: "Runs the kernel here and divides its cycles by the turns this loop took", onclick: () => ask(s, w, true) }, T.measuring ? "Measuring…" : "Measure it too"));
      const body = [head], p = chip.pipeline.find((x) => x.id === T.part), c = g && g.check;
      if (error) body.push(h("div", { class: "error" }, error));
      if (on && !g && !error) body.push(h("div", { class: "empty" }, s.stale ? "Fix the build first." : "Following the loop through the core…"));
      if (g) {
        body.push(h("div", { class: "dp-say" }, h("span", { class: "big" }, `${g.states ? g.states.cycles.map((v) => num(v)).join(" or ") : num(g.cycles)} cycles a turn`, kind("modelled")), c && c.cycles != null && h("span", { class: "big" }, `${num(c.cycles)} cycles a turn`, kind("measured")), h("p", {}, g.headline)));
        if (g.states) body.push(h("div", { class: "strip" }, seg("Which state to show", [[false, `Keeps up, ${num(g.states.cycles[0])}`], [true, `Fallen behind, ${num(g.states.cycles[1])}`]], g.behind, (v) => { T.behind = v; })), h("p", { class: "note", style: "padding-top:0" }, g.states.text));
        body.push(h("p", { class: "note", style: "padding-top:0" }, `Model: ${chip.name}, part by part (core/model.py). ${g.unchecked || ""}`));
        for (const t of [...(c ? [c.error || c.says, ...(c.notes || [])] : []), ...g.doubts]) body.push(h("p", { class: "note", style: "padding-top:0" }, t));
        body.push(h("div", { class: "dp-cols" }, slots(g, open), least(g)));
      }
      body.push(h("p", { class: "dp-h pc-top" }, `${chip.name}, ${chip.cores.find((x) => x.id === w).name[0].toLowerCase() + chip.cores.find((x) => x.id === w).name.slice(1)} `, h("span", { class: "muted" }, g ? "how full each part is with this loop. Choose a part for what is known of it" : "choose a part for what is known of it, and how")), key(), core(chip, w, g, T.part, open));
      if (p) body.push(part(p, chip));
      if (g) {
        const room = Math.max(280, document.getElementById("out").clientWidth - 262 - 300);
        body.push(queues(g, T.part, open), lives(g, T.pin, (i) => { T.pin = T.pin === i ? null : i; const r = g.rows.find((x) => x.row === g.life[i].row); if (r && r.line) app.go(r.line); app.row(s, g.life[i].row); app.draw(); document.querySelector(".pc-life")?.scrollIntoView({ block: "nearest" }); }, room), T.pin != null && life(g, T.pin), each(g, (r) => { if (r.line) app.go(r.line); app.row(s, r.row); }));
        body.push(h("details", { class: "dp-more" }, h("summary", {}, "What this leaves out, and where it comes from"), Object.values(g.sources).map((x) => h("p", {}, kind(x.kind), x.source)), h("p", {}, g.note), h("ul", {}, g.left_out.map((t) => h("li", {}, t)))));
      } else for (const t of chip.notes || []) body.push(h("p", { class: "note" }, t));
      return { body: body.filter(Boolean) };
    };
  }
  /* A core on its own, for a chip whose programs core/model.py can't follow yet. */
  const A = { chip: null, part: null, got: null, why: null };
  function alone(app, id) {
    if (A.chip !== id) { Object.assign(A, { chip: id, part: null, got: null, why: null }); call("pipeline", { chip: id }).then((got) => { if (A.chip === id) A.got = got; }, (e) => { if (A.chip === id) A.why = e.message; }).then(app.draw); }
    if (!A.got) return h("p", { class: "note" }, A.why || "Loading the core…");
    const open = (x) => { A.part = A.part === x ? null : x; app.draw(); if (A.part) document.querySelector(".pc-part")?.scrollIntoView({ block: "nearest" }); }, p = A.got.pipeline.find((x) => x.id === A.part);
    return h("div", { class: "pc-alone" }, h("p", { class: "dp-h pc-top" }, `Inside ${A.got.name} `, h("span", { class: "muted" }, "choose a part for what is known of it, and how. The schedule above doesn't use these numbers")), key(), ...A.got.cores.map((c) => core(A.got, c.id, null, A.part, open)), p && part(p, A.got));
  }
  const key = () => h("div", { class: "dp-key pc-key" }, [["measured", "Measured here"], ["modelled", "Fitted with the model"], ["documented", "Published by somebody"], ["unknown", "Not known"]].map(([k, t]) => h("span", { class: "cv-f k-" + k }, t)));
  /* The chips a program can be followed through part by part, and whether this Mac is one: [value, label] for a menu. */
  const choices = (chips) => chips.filter((c) => c.programs === "arm64").flatMap((c) => c.cores.map((k) => [`${c.id}:${k.id}`, c.cores.length > 1 ? `${c.name}, ${k.name.toLowerCase()}` : c.name]));
  return { tab, core, part, choices, alone };
})();
