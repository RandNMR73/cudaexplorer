/* flame.js: a flame graph of paths of calls, for any amount that can be added up (perf/flame.py says the format), with memory over time above it.
   KXFlame.make(id, options) gives one section. It asks the server for its data and starts nothing. */
"use strict";
window.KXFlame = (() => {
  const { h, call, tip, kind } = KX;
  const ROW = 21, LEAST = 1.2, DAY = 1e-12;
  const pct = (x) => (x > 0 && x < 0.005 ? "<1%" : Math.round(100 * x) + "%");
  const base = (f) => String(f).split("/").pop();
  function amount(v, unit) {
    const a = Math.abs(v);
    if (unit === "B") { for (const [u, by] of [["GiB", 2 ** 30], ["MiB", 2 ** 20], ["KiB", 1024]]) if (a >= by) return `${a >= 100 * by ? Math.round(v / by).toLocaleString("en-US") : +(v / by).toPrecision(3)} ${u}`; return Math.round(v) + " B"; }
    if (unit === "s") { if (a < DAY) return "0 s"; for (const [u, by] of [["s", 1], ["ms", 1e3], ["µs", 1e6]]) if (a * by >= 1) return +(v * by).toPrecision(3) + " " + u; return +(v * 1e9).toPrecision(3) + " ns"; }
    return `${a >= 1000 ? Math.round(v).toLocaleString("en-US") : +v.toPrecision(3)} ${unit}`;
  }
  const signed = (v, unit) => (v > 0 ? "+" : v < 0 ? "−" : "") + amount(Math.abs(v), unit);
  const ORDER = ["peak", "end", "bytes", "count", "time", "busy", "copied"];

  /* The tree under one root. values: [stack, amount, error] or, for a difference, [stack, before, after, error]. A box of a difference is as wide as the larger of the two. */
  function tree(frames, stacks, values, { upside, diff }) {
    const root = { name: "All", v: 0, e: 0, was: 0, now: 0, self: 0, kids: new Map(), deep: 0, up: null, kind: "part" };
    for (const row of values) {
      const [s, was, now] = diff ? row : [row[0], 0, row[1]], v = diff ? Math.max(was, now) : now, e = row[row.length - 1];
      let at = root;
      const path = upside ? [...stacks[s]].reverse() : stacks[s];
      const add = (n) => { n.v += v; n.was += was; n.now += now; n.e += e * e; };
      add(root);
      for (const i of path) {
        const [name, file, line, k] = frames[i], key = diff ? name + "\n" + file : i;
        let next = at.kids.get(key);
        if (!next) at.kids.set(key, next = { name, file, line, kind: k, v: 0, e: 0, was: 0, now: 0, self: 0, kids: new Map(), deep: at.deep + 1, up: at });
        add(next); at = next;
      }
      at.self += v;
    }
    (function sort(n) { n.e = Math.sqrt(n.e); n.list = [...n.kids.values()].sort((a, b) => b.v - a.v); n.list.forEach(sort); })(root);
    return root;
  }

  /* given: a difference that the caller has already, {title, difference, note}, instead of a saved answer's paths. source may be left out: then no line opens. */
  function make(id, { record, held, others = [], source, when, given }) {
    let F = null, D = null, width = null, against = "", upside = false, find = "", asTable = false, moment = null, root = null, top = null, on = null, spots = new Map(), seq = 0, charge = "", hidden = [];
    const said = h("p", { class: "muted" }), tools = h("div", { class: "tools" }), chart = h("div", { class: "fover" }), graph = h("div", { class: "flame", role: "tree", tabindex: -1 }), detail = h("div", { class: "step fsaid", "aria-live": "polite" }), rows = h("div"), made = h("div"), crumbs = h("div", { class: "fcrumbs" }), legend = h("div", { class: "legend" });
    const box = h("section", { "aria-label": "Paths of calls" }, h("h2", {}, "Memory and time by path of calls"), h("p", { class: "muted" }, "Opening…"));
    const unit = () => (D || W()).unit, W = () => F.widths.find((w) => w.id === width);
    const now = () => (D ? { ...D, total: Math.max(D.before, D.after) } : moment != null ? { ...W(), id: "moment", unit: "B", source: "sampled", name: `Held ${amount(F.moments[moment].t, "s")} after the start`, values: F.moments[moment].values, total: F.moments[moment].total, said: "Memory held at the moment chosen in the graph above. Paths under a two-thousandth of it are added up, and what isn't from malloc is from the nearest look at the memory's regions, so more can be unexplained than at the peak." } : W());
    const label = (n) => n.name + (n.line ? ` (${base(n.file)}:${n.line})` : "");
    const shown = (n) => !find || `${n.name} ${n.file || ""}`.toLowerCase().includes(find);

    const title = given ? given.title : "Memory and time by path of calls";
    async function load() {
      if (given) {
        D = given.difference; F = { widths: [{ ...D, total: D.after }], series: [], moments: [] }; width = D.id;
        box.setAttribute("aria-label", title);
        box.replaceChildren(h("h2", {}, title), h("p", { class: "muted" }, given.note), chart, tools, said, legend, crumbs, detail, h("div", { class: "fscroll" }, graph), rows, made);
        bar(); return again();
      }
      try { F = await call("flame", { id }); } catch (e) { return box.replaceChildren(h("h2", {}, "Memory and time by path of calls"), h("p", { class: "muted" }, e.message)); }
      width = (ORDER.find((x) => F.widths.some((w) => w.id === x)) || F.widths[0].id);
      box.replaceChildren(h("h2", {}, "Memory and time by path of calls"), chart, tools, said, legend, crumbs, detail, h("div", { class: "fscroll" }, graph), rows, made);
      bar(); again();
    }
    function bar() {
      const have = [...F.widths].sort((a, b) => (ORDER.indexOf(a.id) + 99) % 99 - (ORDER.indexOf(b.id) + 99) % 99);
      const pick = h("select", { class: "field", "aria-label": "What the width of a box means", onchange: (e) => { width = e.target.value; moment = null; change(); } }, have.map((w) => h("option", { value: w.id, selected: w.id === width }, `Width: ${w.name.toLowerCase()}, ${amount(w.total, w.unit)}`)));
      const versus = others.length ? h("select", { class: "field", "aria-label": "Compare with an earlier run", onchange: (e) => { against = e.target.value; moment = null; change(); } }, h("option", { value: "" }, "Compare with…"), others.map((o) => h("option", { value: o.id, selected: o.id === against }, "The run of " + when(o.when)))) : null;
      const search = h("input", { class: "field", type: "search", placeholder: "Find a function or file", "aria-label": "Find a function or file", oninput: (e) => { find = e.target.value.trim().toLowerCase(); mark(); } });
      search.value = find;
      const flip = h("button", { class: "btn", "aria-pressed": upside, title: "Begin with the calls that did it, and show who called them", onclick: () => { upside = !upside; flip.setAttribute("aria-pressed", upside); again(); } }, "Upside down");
      const table = h("button", { class: "btn", "aria-pressed": asTable, onclick: () => { asTable = !asTable; table.setAttribute("aria-pressed", asTable); list(); } }, "Table");
      const libs = h("select", { class: "field", "aria-label": "Whether libraries have boxes of their own", onchange: (e) => reshape([e.target.value, hidden]) }, [["", "Libraries shown"], ["library", "Libraries charged to their caller"], ["library system", "Libraries and macOS charged to their caller"]].map(([v, t]) => h("option", { value: v, selected: v === charge }, t)));
      const back = hidden.map((n) => h("button", { class: "btn", title: "Show it again", onclick: () => reshape([charge, hidden.filter((x) => x !== n)]) }, `Hidden: ${n.length > 40 ? n.slice(0, 39) + "…" : n} ×`));
      tools.replaceChildren(...[!given && pick, versus, search, !given && libs, flip, table, ...back].filter(Boolean));
    }
    /* The same recording read another way: libraries charged to their callers, or a function left out. The server works it out, as for the command. */
    const how = () => ({ fold: charge ? charge.split(" ") : [], hide: hidden });
    async function reshape(next) {
      const was = [charge, hidden], mine = ++seq;
      [charge, hidden] = next;
      try { const got = await call("flame", { id, ...how() }); if (mine !== seq) return; F = got; bar(); await change(); } catch (e) { if (mine === seq) { [charge, hidden] = was; bar(); said.textContent = e.message; } }
    }
    async function change() {
      const mine = ++seq;
      if (!against) { D = null; return again(); }
      try { const got = await call("flame_change", { a: against, b: id, width, ...how() }); if (mine === seq) { D = got; again(); } } catch (e) { if (mine === seq) { D = null; against = ""; bar(); again(); said.textContent = e.message; } }
    }
    function again() {
      const w = now();
      root = top = tree(D ? D.frames : F.frames, D ? D.stacks : F.stacks, w.values, { upside, diff: !!D });
      on = null;
      over(); draw(); list(); parts();
    }

    /* ---- the boxes */
    function tone(n) {
      if (!D) return n.kind === "own" ? "own" : n.kind === "part" ? "part" : "other";
      const d = n.now - n.was;
      if (Math.abs(d) <= n.e || Math.abs(d) < 0.02 * n.v) return "same";
      return (d > 0 ? "more" : "less") + (Math.abs(d) > 0.5 * n.v ? " far" : "");
    }
    function draw() {
      const w = now(), wide = Math.max(280, graph.parentElement?.clientWidth || box.clientWidth - 36 || 700);
      said.replaceChildren(h("b", {}, D ? `${w.name}: ${amount(D.before, w.unit)} before, ${amount(D.after, w.unit)} now (${signed(D.after - D.before, w.unit)}) ` : `${w.name}: ${amount(w.total, w.unit)} `), kind(w.source), " ", w.said || "", !D && w.hidden ? ` Left out, and not in the total or the shares: ${amount(w.hidden, w.unit)} on paths through what is hidden.` : "",
        moment != null && !D ? h("button", { class: "link", onclick: () => { moment = null; again(); } }, " Back to the peak") : "");
      const key = (c, t) => h("span", {}, h("i", { class: "fkey " + c }), t);
      legend.replaceChildren(...(D ? [key("less far", "Less than before"), key("same", "No clear change"), key("more far", "More than before"), h("span", { class: "muted" }, "A box is as wide as the larger of the two.")] : [key("own", "Your code"), key("other", "Libraries and the system"), key("part", "Not from a call")]));
      const line = []; for (let n = top; n.up; n = n.up) line.unshift(n);
      crumbs.replaceChildren(...(line.length ? [h("button", { class: "link", onclick: () => zoom(root) }, "All"), ...line.flatMap((n, i) => [" › ", i === line.length - 1 ? h("span", {}, n.name) : h("button", { class: "link", onclick: () => zoom(n) }, n.name)])] : []));
      crumbs.hidden = !line.length;
      spots = new Map();
      let deepest = 0;
      const out = [], here = graph.contains(document.activeElement);
      (function put(n, x, y, room) {
        if (n !== root) {
          deepest = Math.max(deepest, y);
          const e = h("div", { class: "fbox " + tone(n), role: "treeitem", tabindex: -1, "aria-level": y + 1, "aria-label": words(n), style: `left:${x}px;top:${y * ROW}px;width:${Math.max(1, room - 1)}px` }, room > 26 ? n.name + (n.line && room > 150 ? ` ${base(n.file)}:${n.line}` : "") : "");
          e.node = n; spots.set(n, e); out.push(e);
        }
        const from = n === root ? 0 : y + 1;
        let left = x;
        for (const c of n.list) { const r = room * c.v / (n.v || 1); if (r < LEAST) break; put(c, left, from, r); left += r; }
      })(top, 0, 0, wide);
      graph.style.height = (out.length ? (deepest + 1) * ROW : 30) + "px";
      graph.replaceChildren(...(out.length ? out : [h("p", { class: "muted" }, "Nothing to show for this amount.")]));
      if (out.length) (spots.get(on) || out[0]).tabIndex = 0;
      mark(); tell(on && spots.has(on) ? on : null);
      if (here && on && spots.has(on)) choose(on, true);              // drawn again, the keyboard stays where it was
    }
    function words(n) {
      const w = now(), of = n.v / (root.v || 1);
      if (D) return `${label(n)}: ${amount(n.was, w.unit)} before, ${amount(n.now, w.unit)} now, ${signed(n.now - n.was, w.unit)}${Math.abs(n.now - n.was) <= n.e ? ", inside the sampling error" : ""}`;
      return `${label(n)}: ${amount(n.v, w.unit)}${n.e > 0.005 * n.v ? ` ± ${amount(n.e, w.unit)}` : ""}, ${pct(of)} of all`;
    }
    function tell(n) {
      if (!n) return detail.replaceChildren(h("span", { class: "muted" }, "Point at a box for its numbers. Click it, or press Enter, to zoom in. Arrow keys move between boxes, and Escape zooms out."));
      const u = unit(), self = D ? null : n.self;
      detail.replaceChildren(h("b", {}, words(n)), h("div", { class: "muted" }, { own: "Your code", library: "A library", system: "macOS", part: "Not from a call: a kind of its own" }[n.kind], self != null && n.list.length ? `. ${amount(self, u)} in it alone, the rest in what it ${upside ? "was called from" : "calls"}` : "", "."),
        h("div", { class: "row", style: "margin:4px 0 0" }, n !== top ? h("button", { class: "btn small", onclick: () => zoom(n) }, "Zoom here") : null, top !== root ? h("button", { class: "btn small", onclick: () => zoom(top.up) }, "Zoom out") : null, n.file && n.line && n.kind === "own" && source ? h("button", { class: "btn small", onclick: () => source(n.file, n.line) }, `Open ${base(n.file)}:${n.line}`) : null,
          n.kind !== "part" && !given ? h("button", { class: "btn small", title: "Leave out every path through this function", onclick: () => reshape([charge, [...hidden, n.name]]) }, "Hide this function") : null));
    }
    function choose(n, focus) {
      const e = spots.get(n);
      if (!e) return;
      if (on && spots.get(on)) { spots.get(on).classList.remove("on"); spots.get(on).tabIndex = -1; }
      graph.querySelectorAll('[tabindex="0"]').forEach((x) => { x.tabIndex = -1; });
      on = n; e.classList.add("on"); e.tabIndex = 0;
      if (focus) e.focus({ preventScroll: false });
      tell(n);
    }
    function zoom(n) { const back = top; top = n; on = n === root ? null : n; draw(); if (spots.has(n)) choose(n, true); else if (spots.has(back)) choose(back, true); }
    function mark() {
      let hit = 0;
      for (const [n, e] of spots) { e.classList.toggle("dim", !!find && !shown(n)); e.classList.toggle("hit", !!find && shown(n)); }
      if (find) (function sum(n) { if (n !== root && shown(n)) hit += n.v; else n.list.forEach(sum); })(root);
      crumbs.dataset.found = find ? "1" : "";
      let line = box.querySelector(".ffound");
      if (!find) return void line?.remove();
      if (!line) { line = h("p", { class: "ffound", "aria-live": "polite" }); legend.after(line); }
      line.textContent = hit ? `Paths with “${find}” hold ${amount(hit, unit())}, ${pct(hit / (root.v || 1))} of all.` : `No path has “${find}”.`;
    }
    graph.addEventListener("mousemove", (e) => { const n = e.target.node; if (n) tip(e, words(n)); else tip(); });
    graph.addEventListener("mouseleave", () => tip());
    graph.addEventListener("click", (e) => { const n = e.target.node; if (n) { tip(); n === top && top !== root ? zoom(n.up) : zoom(n); } });
    graph.addEventListener("focusin", (e) => { if (e.target.node && e.target.node !== on) choose(e.target.node); });
    graph.addEventListener("keydown", (e) => {
      const n = on || e.target.node;
      if (!n) return;
      const mates = (n.up || root).list, i = mates.indexOf(n);
      const to = { ArrowDown: n.list[0], ArrowUp: n.up !== root ? n.up : null, ArrowRight: mates[i + 1], ArrowLeft: mates[i - 1], Home: mates[0] }[e.key];
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); zoom(n); }
      else if (e.key === "Escape" && top !== root) { e.preventDefault(); e.stopPropagation(); zoom(top.up); }
      else if (e.key in { ArrowDown: 1, ArrowUp: 1, ArrowRight: 1, ArrowLeft: 1, Home: 1 }) { e.preventDefault(); if (to && spots.has(to)) choose(to, true); }
    });

    /* ---- the same numbers as a table */
    function list() {
      if (!asTable) return rows.replaceChildren();
      const u = unit(), by = new Map();
      (function walk(n, above) {                      // a function that calls itself counts once
        const key = n.name + "\n" + (n.file || "") + "\n" + (D ? "" : n.line), new_ = n !== root && !above.has(key);
        if (n !== root) {
          let r = by.get(key);
          if (!r) by.set(key, r = { n, v: 0, self: 0, was: 0, now: 0, e: 0 });
          if (new_) { r.v += n.v; r.was += n.was; r.now += n.now; r.e += n.e * n.e; }
          r.self += n.self;
        }
        const next = new_ ? new Set(above).add(key) : above;
        n.list.forEach((c) => walk(c, next));
      })(root, new Set());
      const all = [...by.values()].filter((r) => shown(r.n)).sort((a, b) => (D ? Math.abs(b.now - b.was) - Math.abs(a.now - a.was) : b.v - a.v)), most = all.slice(0, 60);
      const where = (n) => (n.file && n.line ? (n.kind === "own" && source ? h("button", { class: "link", onclick: () => source(n.file, n.line) }, `${base(n.file)}:${n.line}`) : `${base(n.file)}:${n.line}`) : "–");
      const heads = D ? ["Function", "Before", "Now", "Change", "Where"] : ["Function", "With what it calls", "Itself", "Give or take", "Share", "Where"];
      const cells = (r) => (D ? [r.n.name, amount(r.was, u), amount(r.now, u), signed(r.now - r.was, u) + (Math.abs(r.now - r.was) <= Math.sqrt(r.e) ? " (not clear)" : ""), where(r.n)] : [r.n.name, amount(r.v, u), amount(r.self, u), r.e ? amount(Math.sqrt(r.e), u) : "–", pct(r.v / (root.v || 1)), where(r.n)]);
      rows.replaceChildren(h("div", { style: "overflow-x:auto;margin-top:10px" }, h("table", { class: "t" }, h("thead", {}, h("tr", {}, heads.map((x, i) => h("th", { class: (i === 0 || i === heads.length - 1) && "l" }, x)))), h("tbody", {}, most.map((r) => h("tr", {}, cells(r).map((x, i) => h("td", { class: (i === 0 || i === heads.length - 1) && "l" }, x))))))),
        all.length > most.length ? h("p", { class: "muted" }, `The largest ${most.length} of ${all.length.toLocaleString("en-US")} are listed.`) : "");
    }
    /* What the footprint was made of. It adds up, with what isn't explained as a row of its own. */
    function parts() {
      const p = !D && moment == null && held && held[width], told = held && held.notes.length && ["peak", "end", "bytes", "count"].includes(width);     // they are about memory held, not about time or copies
      if (!p) return made.replaceChildren(...(!D && told ? [h("ul", { class: "notes" }, held.notes.map((n) => h("li", {}, n)))] : []));
      made.replaceChildren(h("details", {}, h("summary", {}, `What the ${amount(p.footprint, "B")} was made of`), h("table", { class: "t" }, h("thead", {}, h("tr", {}, h("th", { class: "l" }, "Part"), h("th", {}, "Memory"), h("th", { class: "l" }, "Kind"))), h("tbody", {}, p.parts.map((x) => h("tr", {}, h("td", { class: "l" }, x.name[0].toUpperCase() + x.name.slice(1)), h("td", {}, (x.bytes < 0 ? "−" : "") + amount(Math.abs(x.bytes), "B")), h("td", { class: "l" }, x.name === "unexplained" ? "–" : kind(x.source)))))),
        h("p", { class: "muted", style: "margin-top:6px" }, "The total is what macOS counts as this program's memory (its footprint)." + (held.kernel_peak ? ` Its own highest count was ${amount(held.kernel_peak, "B")}, this profiler included.` : ""))),
        ...(told ? [h("ul", { class: "notes" }, held.notes.map((n) => h("li", {}, n)))] : []));
    }

    /* ---- memory over time */
    const LINES = [["footprint", "var(--s1)"], ["allocated", "var(--s2)"], ["resident", "var(--c2)"]];
    function over() {
      const got = LINES.map(([i, c]) => [F.series.find((s) => s.id === i), c]).filter(([s]) => s && s.points.length > 1);
      chart.hidden = !got.length || !F.moments.length || !!D;
      if (chart.hidden) return;
      const w = Math.max(280, chart.clientWidth || box.clientWidth - 36 || 700), tall = 128, left = 58, bottom = 20, right = 8, end = Math.max(...got.map(([s]) => s.points[s.points.length - 1][0])), most = Math.max(...got.flatMap(([s]) => s.points.map((p) => p[1]))) || 1;
      const by = [1, 2, 4, 8, 16, 32, 64, 128, 256, 512].flatMap((k) => [k * 1024, k * 2 ** 20, k * 2 ** 30]).sort((a, b) => a - b).find((k) => most / k <= 4) || most, x = (t) => left + t / end * (w - left - right), y = (v) => 8 + (1 - v / most) * (tall - bottom - 8);
      const kids = [];
      for (let v = 0; v <= most; v += by) kids.push(h("line", { x1: left, x2: w - right, y1: y(v), y2: y(v), class: "g" }), h("text", { x: left - 6, y: y(v) + 4, "text-anchor": "end" }, amount(v, "B").replace(/^0 B$/, "0")));
      for (let i = 0; i <= 4; i++) kids.push(h("text", { x: x(end * i / 4), y: tall - 4, "text-anchor": i === 4 ? "end" : i ? "middle" : "start" }, amount(end * i / 4, "s")));
      got.forEach(([s, c]) => kids.push(h("path", { d: s.points.map((p, i) => `${i ? "H" + x(p[0]).toFixed(1) + "V" : `M${x(p[0]).toFixed(1)} `}${y(p[1]).toFixed(1)}`).join(""), fill: "none", stroke: c, "stroke-width": 2 })));
      const chosen = moment ?? (width === "peak" ? F.moments.findIndex((m) => m.peak) : -1), hair = h("line", { y1: 4, y2: tall - bottom, class: "hair", x1: -9, x2: -9 });
      if (chosen >= 0) { const a = x(F.moments[chosen].t); kids.push(h("line", { x1: a, x2: a, y1: 4, y2: tall - bottom, class: "at" })); }
      const svg = h("svg", { viewBox: `0 0 ${w} ${tall}`, height: tall, tabindex: 0, role: "slider", "aria-label": "Memory over time. Choose a moment to see what held it", "aria-valuemin": 0, "aria-valuemax": F.moments.length - 1, "aria-valuenow": Math.max(0, chosen),
        "aria-valuetext": chosen >= 0 ? `${amount(F.moments[chosen].t, "s")} after the start, ${amount(F.moments[chosen].total, "B")}` : "no moment chosen" }, kids, hair);
      const near = (e) => { const r = svg.getBoundingClientRect(), t = ((e.clientX - r.left) / r.width * w - left) / (w - left - right) * end; return F.moments.reduce((b, m, i) => (Math.abs(m.t - t) < Math.abs(F.moments[b].t - t) ? i : b), 0); };
      const value = (s, t) => { let v = s.points[0][1]; for (const p of s.points) { if (p[0] > t) break; v = p[1]; } return v; };
      const go = (i) => { moment = Math.max(0, Math.min(F.moments.length - 1, i)); if (W().unit !== "B" || width !== "peak") { width = F.widths.some((q) => q.id === "peak") ? "peak" : width; bar(); } again(); };
      svg.addEventListener("mousemove", (e) => { const m = F.moments[near(e)]; hair.setAttribute("x1", x(m.t)); hair.setAttribute("x2", x(m.t)); tip(e, `${amount(m.t, "s")} after the start${m.peak ? ", the peak" : ""}. ` + got.map(([s]) => `${s.name}: ${amount(value(s, m.t), "B")}`).join(". ")); });
      svg.addEventListener("mouseleave", () => { tip(); hair.setAttribute("x1", -9); hair.setAttribute("x2", -9); });
      svg.addEventListener("click", (e) => go(near(e)));
      svg.addEventListener("keydown", (e) => { const d = { ArrowLeft: -1, ArrowRight: 1, PageUp: 5, PageDown: -5, Home: -1e9, End: 1e9 }[e.key]; if (d) { e.preventDefault(); go((chosen < 0 ? 0 : chosen) + d); chart.querySelector("svg").focus(); } });
      chart.replaceChildren(h("div", { class: "legend" }, got.map(([s, c]) => h("span", {}, h("i", { style: `border-color:${c}` }), s.name)), h("span", { class: "muted" }, "Click a moment to see what held the memory then.")), svg);
    }
    let wideWas = 0;
    new ResizeObserver(() => { if (F && root && box.isConnected && Math.abs(box.clientWidth - wideWas) > 1) { wideWas = box.clientWidth; over(); draw(); } }).observe(box);
    load();
    return box;
  }
  return { make, amount };
})();
