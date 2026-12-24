/* cache.js: a chip's memory levels, and what a program did to them. KXCache.chip() and .result() only draw, so any page can use them;
   tab() is the CPU explorer's own. Levels come from cache/chips.py, traffic and misses from cache/model.py (modelled). */
"use strict";
window.KXCache = (() => {
  const { h, num, tip } = KX;
  const size = (b) => (b >= 1073741824 ? +(b / 1073741824).toFixed(1) + " GB" : KX.size(b));
  const kind = (k) => (k === "unknown" ? h("span", { class: "muted" }, "Not known") : KX.kind(k));
  const big = (x) => (x == null ? "–" : Math.round(x).toLocaleString("en-US"));
  const val = (m, k) => (m[k] && typeof m[k] === "object" ? m[k].value : m[k]);
  const SCALE = { bytes: 1, KB: 1024, MB: 1048576, GB: 1073741824 };
  const bytes = (m, k) => { const v = val(m, k); return v == null ? null : v * (SCALE[m[k].unit] || 1); };
  const pct = (a, b) => (b ? (a && a / b < .001 ? "under 0.1" : num((a / b) * 100, 1)) + "%" : "–");
  /* why a miss happened, in the order they are asked */
  const WHY = [["first", "First touch", "var(--muted)", "This cache never had the line"],
    ["capacity", "Too big", "var(--s1)", "Even a cache of this size that could put any line anywhere wouldn't still have it"],
    ["conflict", "Badly placed", "var(--s2)", "A cache of this size that could put any line anywhere would still have it"],
    ["taken", "Taken by another core", "var(--warn)", "Another core wrote to the line, so it was thrown out here"],
    ["pushed", "Dropped from below", "var(--ok)", "The level below lost the line and must not have less than this one"]];

  /* ---------------- the chip */
  let drawn = "";                                             // the chip drawn, so that a number about another one says so beside it
  const other = (f, short) => { const on = KX.elsewhere(f, drawn, short); return on && h("span", { class: "muted" }, ` (${on})`); };
  const fact = (m, k, show) => {
    const f = m[k];
    if (f == null) return null;
    const v = f.value == null ? "not known" : show ? show(f.value, f) : `${typeof f.value === "number" ? num(f.value, f.value % 1 ? 1 : 0) : f.value}${f.unit ? " " + f.unit : ""}`;
    const spread = Array.isArray(f.spread) && f.spread[0] !== f.spread[1] ? `, ${f.spread.map((x) => num(x, 1)).join(" to ")}` : "";
    return h("span", { class: "cv-f k-" + f.kind, title: `${f.kind[0].toUpperCase() + f.kind.slice(1)}${spread}. ${f.source || ""}${f.note ? ". " + f.note : ""}` }, v, other(f, true));
  };
  function box(m, r, open) {
    const s = m.shape, tlb = m.kind === "tlb", row = (name, x) => x && h("div", {}, h("dt", {}, name), h("dd", {}, x));
    const built = s && !tlb ? `${big(s.sets)} sets of ${s.ways}` : null, given = m.ways || m.sets;
    return h("button", { class: `cv-box ${m.kind}${r ? " used" : ""}`, onclick: () => open && open(m.id), "aria-label": `${m.name}: details` },
      h("div", { class: "cv-name" }, h("b", {}, m.name), " ", fact(m, "size", (v, f) => (tlb && f.unit === "pages" ? `${big(v)} pages` : size(v * (SCALE[f.unit] || 1))))),
      h("dl", {}, [row(tlb ? "Page" : "Line", fact(m, "line", (v, f) => size(v * (SCALE[f.unit] || 1)))), m.sector && row("Sector", fact(m, "sector")),
        given && row("Placing", h("span", { class: "cv-f k-" + given.kind, title: `${given.source || ""}${given.note ? ". " + given.note : ""}` }, built || (given.value == null ? "not known" : given.value === "full" ? "anywhere" : `${given.value} ${m.ways ? "ways" : "sets"}`))),
        row("Latency", fact(m, "latency")), row("Bandwidth", fact(m, "bandwidth")), m.shared_by && val(m, "shared_by") !== 1 && row("Shared by", fact(m, "shared_by"))].filter(Boolean)));
  }
  /* Every way in is a column; a level that two ways lead to spans them, at the depth of the longer one. */
  function layout(chip) {
    const at = new Map(chip.memory.map((m) => [m.id, m])), ways = Object.entries(chip.starts);
    const paths = ways.map(([, id]) => { const p = []; for (let m = at.get(id); m; m = at.get(m.next)) p.push(m.id); return p; }), depth = new Map();
    for (let again = true, n = 0; again && n < 50; n++) {
      again = false;
      for (const p of paths) p.forEach((id, i) => { const d = Math.max(depth.get(id) || 0, i ? depth.get(p[i - 1]) + 1 : 0); if (d !== depth.get(id)) { depth.set(id, d); again = true; } });
    }
    const whose = new Map(chip.memory.filter((m) => m.for).map((m) => [m.id, m.for]));    // a TLB behind another one belongs to the same core
    for (let again = true; again;) { again = false; for (const m of chip.memory) if (whose.has(m.id) && m.kind === "tlb" && at.get(m.next) && !whose.has(m.next)) { whose.set(m.next, whose.get(m.id)); again = true; } }
    const beside = (path, first) => chip.memory.filter((m) => !paths.flat().includes(m.id) && (m.kind === "tlb" ? (whose.has(m.id) ? whose.get(m.id) === path[0] : first) : path.includes(m.next) && !paths.some((p) => p !== path && p.includes(m.next) && paths.indexOf(p) < paths.indexOf(path))));
    return { at, ways, paths, depth, beside };
  }
  function flow(x, below) {
    const w = (b) => (b ? Math.max(2, Math.min(22, Math.log2(b + 1) / 1.6)) : 0);
    return h("div", { class: "cv-flow" }, x && [h("span", { title: "Bytes brought up from the level below" }, h("i", { class: "up", style: `width:${w(x.bytes_in)}px` }), `${size(x.bytes_in)} in`),
      h("span", { title: "Bytes written down to the level below" }, h("i", { class: "down", style: `width:${w(x.bytes_out)}px` }), `${size(x.bytes_out)} out`)]);
  }
  /* The hierarchy. With `got`, what a program did stands in it; without, the chip alone. */
  function hierarchy(chip, got, open) {
    drawn = chip.name;
    const { at, ways, paths, depth, beside } = layout(chip), by = new Map((got ? got.levels : []).map((x) => [x.id, x]));
    const grid = h("div", { class: "cv-grid", style: `grid-template-columns:repeat(${ways.length}, minmax(0, 1fr))` });
    ways.forEach(([name, id], c) => grid.append(h("div", { class: "cv-core" + (got && got.start === id ? " on" : ""), style: `grid-row:1;grid-column:${c + 1}` }, name)));
    const done = new Set();
    paths.forEach((p, c) => p.forEach((id) => {
      if (done.has(id)) return;
      done.add(id);
      const cols = paths.map((q, i) => (q.includes(id) ? i : -1)).filter((i) => i >= 0), m = at.get(id), x = by.get(id), d = depth.get(id);
      grid.append(h("div", { class: "cv-cell" + (got && !x ? " off" : ""), style: `grid-row:${d + 2};grid-column:${cols[0] + 1} / ${cols[cols.length - 1] + 2}` },
        box(m, x, open), x && x.kind !== "main" && x.kind !== "scratchpad" && h("div", { class: "cv-hit" }, h("b", {}, found(x)), ` of ${both(x, (t) => t.accesses)} found here`, whyBar(x)),
        x && (x.kind === "main" || x.kind === "scratchpad") && h("div", { class: "cv-hit" }, h("b", {}, both(x, (t) => t.accesses)), " requests came this far"), m.next && flow(x)));
    }));
    ways.forEach((_, c) => { const side = beside(paths[c], c === 0); if (side.length) grid.append(h("div", { class: "cv-side", style: `grid-row:${Math.max(...depth.values()) + 3};grid-column:${c + 1}` }, side.map((m) => h("div", {}, box(m, by.get(m.id), open), by.get(m.id) && h("div", { class: "cv-hit" }, h("b", {}, found(by.get(m.id))), ` of ${both(by.get(m.id), (t) => t.accesses)} found here`, whyBar(by.get(m.id))))))); });
    return grid;
  }
  /* A count under both rules for the line to drop: one number when they agree within 1%, else both ends. */
  const both = (x, key, show = big) => { const a = key(x), b = x.random ? key(x.random) : a, lo = Math.min(a, b), hi = Math.max(a, b); return hi - lo <= .01 * Math.abs(hi) ? show(a) : `${show(lo).replace(/%$/, show(hi).endsWith("%") ? "" : "%")} to ${show(hi)}`; };
  const found = (x) => both(x, (t) => (t.accesses ? t.hits / t.accesses : 0), (v) => pct(v, 1)), missed = (x) => both(x, (t) => (t.accesses ? t.misses / t.accesses : 0), (v) => pct(v, 1)), misses = (x) => both(x, (t) => t.misses);
  const cause = (x, k) => both(x, (t) => t.reasons[k]), has = (x, k) => x.reasons[k] || (x.random && x.random.reasons[k]);
  const whyBar = (x, wide) => (x.misses ? h("div", { class: "cv-why" + (wide ? " wide" : ""), title: WHY.filter(([k]) => x.reasons[k]).map(([k, n]) => `${n}: ${big(x.reasons[k])}`).join(", ") }, WHY.filter(([k]) => x.reasons[k]).map(([k, , c]) => h("i", { style: `flex:${x.reasons[k] / x.misses};background:${c}` }))) : null);
  const legend = (used) => h("div", { class: "dp-key" }, WHY.filter(([k]) => used(k)).map(([, name, c, long]) => h("span", { title: long }, h("span", { class: "dp-sw", style: `background:${c}` }), name)));

  /* A curve against size, both ways logarithmic for a latency, with the sizes of the caches marked. */
  function curve(list, chip) {
    const W = 520, H = 230, L = 46, R = 118, T = 16, B = 34, pts = list.flatMap((c) => c.points), xs = pts.map((p) => p[0]).filter((v) => v > 0), ys = pts.map((p) => p[1]), log = /latency/i.test(list[0].name);
    const signed = pts.some((p) => p[0] < 0) || !/bytes/.test(list[0].x), lx = signed ? (v) => v : Math.log2, ly = log ? Math.log2 : (v) => v;
    const x0 = signed ? Math.min(...pts.map((p) => p[0])) : lx(Math.min(...xs)), x1 = signed ? Math.max(...pts.map((p) => p[0])) : lx(Math.max(...xs)), y0 = log ? Math.floor(ly(Math.min(...ys))) : 0, y1 = log ? Math.ceil(ly(Math.max(...ys))) : Math.max(...ys) * 1.08;
    const x = (v) => L + ((lx(v) - x0) / (x1 - x0 || 1)) * (W - L - R), y = (v) => H - B - ((ly(v) - y0) / (y1 - y0 || 1)) * (H - T - B), COL = ["var(--s1)", "var(--s2)", "var(--ok)", "var(--warn)"];
    const svg = h("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${list[0].name}. ${list.map((c) => `${c.series || ""}: ${c.points.map((p) => p.join(" to ")).slice(0, 4).join(", ")}`).join("; ")}` });
    const ticks = log ? Array.from({ length: y1 - y0 + 1 }, (_, i) => 2 ** (y0 + i)) : (() => { const s = [1, 2, 5, 10, 20, 50, 100, 200].find((v) => y1 / v <= 5) || 500; return Array.from({ length: Math.floor(y1 / s) + 1 }, (_, i) => i * s); })();
    for (const v of ticks) svg.append(h("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: "var(--grid)" }), h("text", { x: L - 6, y: y(v) + 4, "text-anchor": "end" }, num(v, 0)));
    if (signed) { const s = Math.max(1, Math.round((x1 - x0) / 5)); for (let v = Math.ceil(x0 / s) * s; v <= x1; v += s) svg.append(h("text", { x: x(v), y: H - 18, "text-anchor": "middle" }, big(v))); }
    else for (let e = Math.ceil(x0); e <= x1; e += 3) svg.append(h("text", { x: x(2 ** e), y: H - 18, "text-anchor": "middle" }, size(2 ** e)));
    svg.append(h("text", { x: L, y: H - 3 }, list[0].x === "bytes" ? "Size of the data" : list[0].x));
    if (!signed) for (const m of chip.memory) {
      const b = m.kind === "cache" && m.holds !== "instructions" ? bytes(m, "size") : null, core = (list[0].unit || "").split("_")[0];
      if (b && lx(b) > x0 && lx(b) < x1 && list.some((c) => !c.levels || c.levels.includes(m.id))) svg.append(h("line", { x1: x(b), x2: x(b), y1: T, y2: H - B, stroke: "var(--muted)", "stroke-dasharray": "2 4" }), h("title", {}, core));
    }
    const ends = [];
    list.forEach((c, i) => {
      svg.append(h("path", { d: c.points.map((p, j) => `${j ? "L" : "M"}${x(p[0])},${y(p[1])}`).join(""), fill: "none", stroke: COL[i % 4], "stroke-width": 2 }));
      for (const p of c.points) svg.append(h("circle", { cx: x(p[0]), cy: y(p[1]), r: 5, fill: "transparent", onmousemove: (e) => tip(e, `${c.series || c.name}, ${list[0].x === "bytes" ? size(p[0]) : big(p[0])}: ${num(p[1], 1)} ${c.y}`), onmouseleave: () => tip() }), h("circle", { cx: x(p[0]), cy: y(p[1]), r: 2, fill: COL[i % 4], "pointer-events": "none" }));
      let ty = y(c.points[c.points.length - 1][1]) + 4;
      while (ends.some((e) => Math.abs(e - ty) < 13)) ty += 13;
      ends.push(ty);
      svg.append(h("text", { class: "k", x: W - R + 6, y: ty, fill: COL[i % 4] }, c.series || ""));
    });
    return h("div", { class: "cv-curve" }, h("p", { class: "dp-h" }, list[0].name, " ", h("span", { class: "muted" }, list[0].y), KX.kind(list[0].kind)), h("div", { class: "dp-chart" }, svg));
  }
  const curves = (list, chip) => { const by = new Map(); for (const c of list) { const k = c.name; by.set(k, [...(by.get(k) || []), c]); } return h("div", { class: "cv-curves" }, [...by.values()].map((l) => curve(l, chip))); };

  /* Everything known of one level, with where it comes from. */
  const NAMES = { size: "Size", line: "Line", sector: "Sector", ways: "Ways", sets: "Sets", banks: "Banks", count: "How many", shared_by: "Shared by", latency: "Latency", bandwidth: "Bandwidth", misses_in_flight: "Misses in flight", write: "Writing", allocate: "Keeps what is written", inclusive: "Holds all that is above", replacement: "Which line it drops", coherent: "Sees other cores' writes" };
  const from = (s) => (/^https?:\/\/\S+$/.test(s || "") ? h("a", { href: s, target: "_blank", rel: "noreferrer" }, new URL(s).host.replace(/^www\./, "")) : s ? h("span", {}, s + ".") : null);
  function facts(m) {
    const show = (f) => (f.value == null ? "Not known" : f.value === true ? "Yes" : f.value === false ? "No" : `${typeof f.value === "number" ? num(f.value, f.value % 1 ? 1 : 0) : f.value}${f.unit ? " " + f.unit : ""}`);
    return h("div", {}, h("p", { class: "dp-h" }, m.name, " ", h("span", { class: "muted" }, m.about || "")), h("div", { class: "wrap" }, h("table", { class: "t dp-t cv-facts" }, h("tbody", {}, Object.keys(NAMES).filter((k) => m[k]).map((k) => h("tr", {}, h("td", {}, NAMES[k]), h("td", { class: "l" }, show(m[k]), other(m[k])), h("td", { class: "l" }, kind(m[k].kind)), h("td", { class: "l" }, (m[k].spread && m[k].spread[0] !== m[k].spread[1] ? `${m[k].spread.map((x) => num(x, 1)).join(" to ")}. ` : "") + "", from(m[k].source), m[k].note ? " " + m[k].note : "")))))));
  }
  const caches = (chip) => chip.memory.some((m) => m.kind === "cache");
  function chipOnly(chip, open, picked) {
    const m = chip.memory.find((x) => x.id === picked);
    return [!caches(chip) && h("p", { class: "note" }, `${chip.name} has no caches: a program puts its data in place itself. These are the memories it has.`), hierarchy(chip, null, open), m && facts(m), chip.curves.length > 0 && curves(chip.curves, chip), ...(chip.notes || []).map((t) => h("p", { class: "note" }, t))];
  }

  /* ---------------- the program on it */
  function sets(x) {
    const s = x.sets, n = s.misses.length, W = 1000, H = 90, top = Math.max(1, ...s.accesses), y = (v) => (v / top) * (H - 4), w = W / n;
    if (s.count < 2) return h("p", { class: "note" }, "Any line may go anywhere here" + (x.conflicts_known ? "." : ", as far as is known: nobody has found out how many ways it has.") + " There are no sets to crowd.");
    const svg = h("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img", "aria-label": `Accesses and misses of ${big(s.count)} sets` });
    const bar = (i, from, v, fill) => v && svg.append(h("rect", { x: i * w, y: H - y(from + v), width: Math.max(.6, w - (w > 4 ? 1 : 0)), height: Math.max(1, y(v)), fill }));
    s.misses.forEach((v, i) => { bar(i, v, s.accesses[i] - v, "color-mix(in srgb, var(--s1) 22%, var(--bg))"); bar(i, s.conflict[i], v - s.conflict[i], "var(--s1)"); bar(i, 0, s.conflict[i], "var(--s2)"); });
    svg.addEventListener("mousemove", (e) => { const r = svg.getBoundingClientRect(), i = Math.max(0, Math.min(n - 1, Math.floor(((e.clientX - r.left) / r.width) * n))); tip(e, `${s.each > 1 ? `Sets ${big(i * s.each)} to ${big(Math.min(s.count, (i + 1) * s.each) - 1)}` : `Set ${big(i)}`}: ${big(s.accesses[i])} accesses, ${big(s.misses[i])} misses, ${big(s.conflict[i])} of them badly placed`); });
    svg.addEventListener("mouseleave", () => tip());
    const busy = s.accesses.filter(Boolean).length;
    return h("div", {}, h("div", { class: "cv-sets" }, svg), h("div", { class: "dp-axis", style: "padding:0 12px" }, h("span", {}, "Set 0"), h("span", {}, `${big(Math.min(s.count, busy * s.each))} of ${big(s.count)} sets used${s.each > 1 ? `, ${s.each} to a bar` : ""}`), h("span", {}, big(s.count - 1))),
      h("div", { class: "dp-key" }, [["color-mix(in srgb, var(--s1) 22%, var(--bg))", "Found"], ["var(--s1)", "Missed"], ["var(--s2)", "Missed, badly placed"]].map(([c, t]) => h("span", {}, h("span", { class: "dp-sw", style: `background:${c}` }), t))));
  }
  /* Lines each array holds in this level as the call goes on. */
  function stays(x, names) {
    const t = x.over_time, W = 1000, H = 80, room = x.sets.count * x.ways * x.instances, top = Math.max(1, ...t.map(([, v]) => v.reduce((a, b) => a + b, 0))), full = top > room * .5 ? room : top, COL = ["var(--s1)", "var(--s2)", "var(--ok)", "var(--warn)", "var(--muted)"];
    if (t.length < 3) return null;
    const at = (i) => (i / (t.length - 1)) * W, used = names.map((n, i) => [n, i]).filter(([, i]) => t.some(([, v]) => v[i])), svg = h("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img", "aria-label": `Lines held in this level over the call, by array: ${used.map(([n]) => n).join(", ")}` });
    let base = t.map(() => 0);
    used.forEach(([, i], k) => { const up = t.map(([, v], j) => base[j] + v[i]), pt = (v, j) => `${at(j)},${H - (v / full) * H}`; svg.append(h("path", { d: `M${up.map(pt).join("L")}L${base.map(pt).reverse().join("L")}Z`, fill: COL[k % 5], "fill-opacity": .75 })); base = up; });
    return h("div", {}, h("p", { class: "dp-h" }, "What stays in it ", h("span", { class: "muted" }, `lines held as the call goes on, ${full === room ? "up to all" : "of"} ${big(room)}`)), h("div", { class: "cv-sets" }, svg), h("div", { class: "dp-key" }, used.map(([n], k) => h("span", {}, h("span", { class: "dp-sw", style: `background:${COL[k % 5]}` }), n === "other" ? "Everything else" : n))));
  }
  function result(got, { level, pick, go }) {
    const x = got.levels.find((l) => l.id === level) || got.levels[0], real = got.levels.filter((l) => l.sets), name = (id) => got.chip.memory.find((m) => m.id === id).name, seen = (k) => got.levels.some((l) => has(l, k));
    const table = (heads, rows) => h("div", { class: "wrap", style: "padding-bottom:6px" }, h("table", { class: "t dp-t" }, h("thead", {}, h("tr", {}, heads.map(([t, l]) => h("th", { class: l ? "l" : "" }, t)))), h("tbody", {}, rows)));
    const why = (r) => WHY.filter(([k]) => seen(k)).map(([k]) => h("td", {}, has(r, k) ? cause(r, k) : "–")), heads = WHY.filter(([k]) => seen(k)).map(([, n]) => [n]);
    const one = !x.sets ? null : h("div", {},
      h("div", { class: "strip dp-top" }, h("div", { class: "lw-seg", role: "group", "aria-label": "Level" }, real.map((l) => h("button", { "aria-pressed": String(l === x), onclick: () => pick(l.id) }, name(l.id)))),
        x.used != null && h("span", {}, `Fetched ${size(x.fetched)}, used ${size(x.used)} (${pct(x.used, x.fetched)})`), x.false_sharing > 0 && h("b", { class: "dp-warn", title: got.sharing }, `${big(x.false_sharing)} misses from false sharing`), x.passed > 0 && h("span", { class: "muted" }, `${big(x.passed)} writes passed by`)),
      h("div", { class: "dp-cols" }, h("div", {}, h("p", { class: "dp-h" }, "Its sets ", h("span", { class: "muted" }, "accesses to each")), sets(x), stays(x, got.names)),
        h("div", {}, h("p", { class: "dp-h" }, "Why it missed"), x.misses ? h("table", { class: "t" }, h("tbody", {}, WHY.filter(([k]) => has(x, k)).map(([k, n, c, long]) => h("tr", { title: long }, h("td", {}, h("span", { class: "dp-sw", style: `background:${c}` }), " " + n), h("td", {}, cause(x, k)), h("td", {}, both(x, (t) => (t.misses ? t.reasons[k] / t.misses : 0), (v) => pct(v, 1))))))) : h("p", { class: "note" }, "It never missed."))),
      h("p", { class: "dp-h" }, "By line of code"), table([["Line"], ["Accesses"], ["Misses"], ["Missed"], ...heads, ["", 1]], x.lines.slice(0, 12).map((r) => h("tr", { "data-line": r.line || "", onclick: () => r.line && go && go(r.line) }, h("td", {}, r.line || "–"), h("td", {}, big(r.accesses)), h("td", {}, misses(r)), h("td", {}, missed(r)), why(r), h("td", {}, whyBar(r, true))))),
      h("p", { class: "dp-h" }, "By instruction"), table([["Line"], ["Instruction", 1], ["Array", 1], ["Accesses"], ["Misses"], ...heads], x.rows.slice(0, 12).map((r) => h("tr", { "data-line": r.line || "", onclick: () => r.line && go && go(r.line, r.row) }, h("td", {}, r.line || "–"), h("td", { class: "code l" }, r.text.replace("\t", " ")), h("td", { class: "l" }, r.array), h("td", {}, big(r.accesses)), h("td", {}, misses(r)), why(r)))),
      h("p", { class: "dp-h" }, "By array"), table([["Array", 1], ["Accesses"], ["Misses"], ["Missed"], ...heads], x.arrays.map((r) => h("tr", {}, h("td", {}, r.name), h("td", {}, big(r.accesses)), h("td", {}, misses(r)), h("td", {}, missed(r)), why(r)))));
    const w = got.wait;
    return [got.sharing && h("p", { class: "note" }, h("b", {}, "False sharing. "), got.sharing), ...got.notes.map((t) => h("p", { class: "note" }, t)), got.rules && h("p", { class: "note" }, got.rules.why), legend(seen), hierarchy(got.chip, got, (id) => pick(id)),
      w && h("p", { class: "note", title: w.parts.map((p) => `${name(p.id)}: ${big(p.answers)} ${p.pages ? "pages looked up" : "answers"} × ${num(p.latency, 1)}`).join(", ") }, h("b", {}, `${both({ c: w.cycles, random: { c: w.random == null ? w.cycles : w.random } }, (t) => t.c)} cycles if every access waited for the one before.`), " " + w.says), one,
      h("details", { class: "dp-more" }, h("summary", {}, "What this leaves out, and where it comes from"), h("ul", {}, got.left_out.map((t) => h("li", {}, t))), Object.values(got.sources).map((s) => h("p", {}, KX.kind(s.kind), s.source)))];
  }

  /* ---------------- the tab */
  function tab(app) {
    const C = { chip: null, list: null, level: null, start: null, n: null, warm: false };
    const redraw = () => app.tab() === "cache" && app.draw(), key = () => JSON.stringify([app.key(app.sides.arm), C.chip && C.chip.id, C.start, C.n, C.warm]);
    async function open(id) {
      C.opening = true;
      try { const got = await KX.call("caches", { chip: id }); C.list = got.chips; C.chip = got.chip; C.start = got.chip ? Object.values(got.chip.starts)[0] : null; C.level = null; C.error = got.chip ? null : { text: got.why }; } catch (e) { C.error = { text: e.message }; C.list = C.list || []; }
      C.opening = false; redraw();
    }
    async function run() {
      const of = key();
      C.busy = true; app.draw();
      try { C.got = { ...(await KX.call("cache", { ...app.args(app.sides.arm), chip: C.chip.id, start: C.start, n: C.n, warm: C.warm })), of }; C.error = null; } catch (e) { C.error = { of, text: e.message }; }
      C.busy = false; redraw();
    }
    return () => {
      if (!C.list) { if (!C.opening) open(null); return { body: h("div", { class: "empty" }, "Reading the chips…") }; }
      const s = app.sides.arm, got = C.got && C.got.of === key() ? C.got : null, can = C.chip && !app.py() && s.built && !s.stale;
      const n = h("input", { class: "field", type: "text", inputmode: "numeric", "aria-label": "Size n", placeholder: String((s.built && s.built.plan.n) || ""), value: C.n || "" });
      n.addEventListener("change", () => { C.n = parseInt(n.value.replace(/\D/g, ""), 10) || null; app.draw(); });
      const head = h("div", { class: "strip dp-top" }, h("select", { class: "field", "aria-label": "Chip", onchange: (e) => open(e.target.value) }, !C.chip && h("option", { value: "" }, "Choose a chip"), C.list.map((x) => h("option", { value: x.id, selected: C.chip && x.id === C.chip.id }, x.name))),
        C.chip && Object.keys(C.chip.starts).length > 1 && h("select", { class: "field", "aria-label": "Kind of core", onchange: (e) => { C.start = e.target.value; app.draw(); } }, Object.entries(C.chip.starts).map(([name, id]) => h("option", { value: id, selected: id === C.start }, name))),
        C.chip && !app.py() && [h("label", {}, "n", n), h("label", { title: "Counts a second call, with the caches as the first one left them" }, h("input", { type: "checkbox", checked: C.warm, onchange: (e) => { C.warm = e.target.checked; app.draw(); } }), "Second call"),
          h("button", { class: "btn", disabled: C.busy || !can, onclick: run }, C.busy ? "Running…" : got ? "Run again" : "Run the program through it")]);
      const body = [head], bad = C.error && (!C.error.of || C.error.of === key());
      if (bad) body.push(h("div", { class: "error" }, C.error.text));
      if (!C.chip) return { body };
      const pick = (id) => { C.level = id; app.draw(); };
      if (!got) return { body: [...body, h("div", { class: "dp-say" }, h("span", { class: "big" }, C.chip.name), h("p", {}, C.chip.about)), ...chipOnly(C.chip, pick, C.level)].filter(Boolean) };
      const top = got.levels.find((x) => x.sets) || got.levels[0];
      body.push(h("div", { class: "dp-say" }, h("span", { class: "big" }, `${found(top)} found in the first level`, KX.kind("modelled")), h("p", {}, headline(got))), got.says && h("p", { class: "note" }, got.says), ...result(got, { level: C.level || top.id, pick, go: (l, r) => { app.go(l); if (r != null) app.row(s, r); } }));
      return { body: body.filter(Boolean) };
    };
  }
  function headline(got) {
    const x = got.levels.find((l) => l.sets && l.misses);
    if (!x) return "Nothing missed.";
    const [k, name] = WHY.map((w) => w).sort((a, b) => x.reasons[b[0]] - x.reasons[a[0]])[0], line = x.lines[0], part = x.reasons[k] / x.misses;
    const what = { first: "the first touch of a line", capacity: "more data in use than fits", conflict: "lines that share a set, although there is room elsewhere", taken: "another core writing to the line", pushed: "the level below dropping the line" }[k];
    return `${misses(x)} misses${line && line.line ? `, ${line.misses === x.misses ? "all" : misses(line)} on line ${line.line}` : ""}. ${part > .95 ? "The cause is" : `${both(x, (t) => (t.misses ? t.reasons[k] / t.misses : 0), (v) => num(v * 100, 0))}% come from`} ${what}.`;
  }
  return { hierarchy, result, chipOnly, curves, tab, name: WHY };
})();
