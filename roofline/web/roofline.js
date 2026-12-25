/* roofline.js: points under a chip's ceilings. Choosing a point anywhere shows which ceiling holds it and what to go after. */
"use strict";
(() => {
  const { $, h, call, store, tip, num } = KX;
  let D = null, B = null, C = null, S = { examples: [], kept: [], kinds: {} }, on = null, level = null, turn = 0;
  const WORDS = { measured: "Measured", counted: "Counted", published: "Published", modelled: "Modelled", simulated: "Simulated", unknown: "Not known", recorded: "Recorded" };
  const kind = (k) => h("span", { class: "kind " + k, title: S.kinds[k] || "" }, WORDS[k] || k);
  const big = (x, u) => { if (x == null) return "–"; for (const [s, n] of [[1e15, "P"], [1e12, "T"], [1e9, "G"], [1e6, "M"], [1e3, "k"]]) if (x >= s) return +(x / s).toPrecision(3) + " " + n + u; return +x.toPrecision(3) + " " + u; };
  const few = (x) => (x == null ? "–" : x >= 1000 ? Math.round(x).toLocaleString("en-US") : String(+x.toPrecision(3)));
  const spent = (p) => { const s = p.seconds; if (s == null) return "–"; if (p.unit === "cycles") return Math.round(s).toLocaleString("en-US") + " cycles"; for (const [k, n] of [[1, "s"], [1e-3, "ms"], [1e-6, "µs"]]) if (s >= k) return +(s / k).toPrecision(3) + " " + n; return +(s * 1e9).toPrecision(3) + " ns"; };
  const pct = (x) => (x == null ? "–" : x > 0 && x < 0.095 ? (100 * x).toFixed(1) + "%" : Math.round(100 * x) + "%");
  const times = (x) => (x == null ? null : x < 10 ? x.toFixed(1) + "x" : Math.round(x) + "x");
  const cap = (s) => s.slice(0, 1).toUpperCase() + s.slice(1);
  /* `x` in a sentence is a command or a name */
  const rich = (s) => s.split("`").map((x, i) => (i % 2 ? h("code", {}, x) : x)).filter((x) => x !== "");
  const reached = (x) => (x > 1.05 ? "over 100%" : pct(Math.min(1, x)));
  const levelName = (id, chip = D.chip) => (chip.levels.find((x) => x.id === id) || { name: id }).name;
  const total = (p) => Object.values(p.ops || {}).reduce((a, b) => a + b, 0);
  const side = (id) => (id === "arithmetic" ? "arithmetic" : D.chip.levels.some((x) => x.id === id) || /^move/.test(id || "") ? "memory" : "other");
  /* the colour of a point: what holds it, when something does */
  const holds = (p) => { const r = p.reading; return ["memory", "arithmetic"].includes(r.state) ? r.state : "other"; };
  /* what a result opens on: the whole, or in a report of many operations the one that takes the most time and can be placed */
  const first = () => (D.from === "tt" ? [...D.points].sort((a, b) => !!b.rate - !!a.rate || b.seconds - a.seconds)[0] : D.points[0]);
  const chosen = () => D.points.find((p) => p.id === on) || D.points[0];

  /* ---- the chart ---- */
  /* the bandwidth line for one level: the ceiling the chosen point is held to when it has one, else the best of the level */
  function slope(p) {
    const lim = p.reading.limits.find((x) => x.id === level);
    if (lim && lim.rate) return { value: lim.rate, source: lim.ceiling_source[0], name: levelName(level) };
    const c = D.chip.ceilings.filter((x) => x.kind === "bytes" && x.cores === D.cores && x.level === level).sort((a, b) => (a.source === "published") - (b.source === "published") || b.value - a.value)[0];
    return c && { value: c.value, source: c.source, name: levelName(level) };
  }
  /* the arithmetic lines: those of the types the points use, and never more than five */
  function flats() {
    const types = new Set(D.points.flatMap((p) => Object.keys(p.ops || {}).map((k) => k.split(".")[0]))), used = new Set(D.used);
    const all = D.chip.ceilings.filter((c) => c.kind === "arithmetic" && c.cores === D.cores && (types.has(c.type) || !types.size) && (c.form !== "matrix" || c.type === "block" || D.points.some((p) => Object.keys(p.ops || {}).some((k) => k.includes(".matrix.")))) && ["add", "fma", "matrix", "dot"].includes(c.how) && c.form !== "unit").sort((a, b) => used.has(b.id) - used.has(a.id) || b.value - a.value);
    const out = [];
    for (const c of all) if (out.length < 5 && !out.some((x) => Math.abs(Math.log(x.value / c.value)) < 0.08)) out.push(c);
    const own = D.points.flatMap((p) => (p.own || []).filter((x) => x.id === "arithmetic" && x.rate).map((x) => ({ id: "own", value: x.rate, source: "modelled", name: cap(x.what), own: true })));
    return [...own.slice(0, 2), ...out].sort((a, b) => b.value - a.value);
  }
  /* a point without a time has a place from left to right, and sits on the roof: hollow, and said */
  const at = (p) => ({ x: p.intensity[level], y: p.rate });

  function chart() {
    const p0 = chosen(), W = Math.max(300, $("out").clientWidth - 24), H = Math.max(260, Math.min(440, W * 0.6)), m = { l: 56, r: 14, t: 12, b: 40 };
    const line = slope(p0), tops = flats(), old = B ? B.points.filter((p) => p.intensity[level] && p.rate) : [];
    const pts = D.points.filter((p) => p.intensity[level]), none = D.points.filter((p) => total(p) && !p.intensity[level] && p.rate);
    if (!line || !tops.length || !(pts.length + none.length)) return h("p", { class: "note" }, `No point here has both operations and bytes at ${levelName(level)}, so there is nothing to draw. The table below has what is known.`);
    const roof = Math.max(...tops.map((c) => c.value)), xs = [...pts, ...old].map((p) => p.intensity[level]), ys = [...pts, ...none, ...old].map((p) => p.rate || Math.min(roof, p.intensity[level] * line.value)).filter(Boolean), knee = roof / line.value;
    const lx = [Math.floor(Math.log10(Math.min(knee / 8, ...xs) * 0.7)), Math.ceil(Math.log10(Math.max(knee * 8, ...xs) * 1.4))];
    const ly = [Math.floor(Math.log10(Math.min(tops[tops.length - 1].value / 4, ...ys) * 0.7)), Math.log10(roof * 1.9)];
    const X = (v) => m.l + ((Math.log10(v) - lx[0]) / (lx[1] - lx[0])) * (W - m.l - m.r), Y = (v) => H - m.b - ((Math.log10(v) - ly[0]) / (ly[1] - ly[0])) * (H - m.t - m.b);
    const svg = h("svg", { class: "roof", viewBox: `0 0 ${W} ${H}`, height: H, role: "group", "aria-label": `Roofline: operations a second against operations a byte at ${levelName(level)}. The table below has the same numbers.` });
    for (let e = lx[0]; e <= lx[1]; e++) svg.append(h("line", { class: "grid", x1: X(10 ** e), x2: X(10 ** e), y1: m.t, y2: H - m.b }), h("text", { x: X(10 ** e), y: H - m.b + 15, "text-anchor": "middle" }, e < -3 || e > 4 ? "1e" + e : String(+(10 ** e).toPrecision(1))));
    for (let e = Math.ceil(ly[0]); e <= ly[1]; e++) svg.append(h("line", { class: "grid", x1: m.l, x2: W - m.r, y1: Y(10 ** e), y2: Y(10 ** e) }), h("text", { x: m.l - 6, y: Y(10 ** e) + 4, "text-anchor": "end" }, big(10 ** e, "").trim()));
    svg.append(h("text", { x: W - m.r, y: H - 6, "text-anchor": "end" }, `Operations a byte at ${levelName(level)}`), h("text", { x: m.l + 4, y: m.t + 2 }, "Operations a second"));
    /* the slope, up to the highest flat line; each flat line from where the slope meets it */
    const x0 = 10 ** lx[0], x1 = 10 ** lx[1], y0 = 10 ** ly[0], start = Math.max(x0, y0 / line.value);
    svg.append(h("path", { class: "ceil main " + (["measured", "published"].includes(line.source) ? "" : "modelled"), d: `M${X(start)} ${Y(start * line.value)}L${X(knee)} ${Y(roof)}` }));
    const angle = (-Math.atan2(Y(start * line.value) - Y(roof), X(knee) - X(start)) * 180) / Math.PI, clear = (v) => Math.min(9, ...pts.map((p) => Math.abs(Math.log10(p.intensity[level] / v)))), mid = [0.5, 0.25, 0.75].map((f) => start * (knee / start) ** f).sort((a, b) => (clear(b) > 0.35) - (clear(a) > 0.35))[0];
    svg.append(h("text", { class: "halo", x: X(mid), y: Y(mid * line.value) - 7, "text-anchor": "middle", transform: `rotate(${angle} ${X(mid)} ${Y(mid * line.value) - 7})` }, `${line.name}, ${big(line.value, "B/s")}`));
    const taken = [];
    let last = -99;
    tops.forEach((c, i) => {
      svg.append(h("path", { class: "ceil " + (i ? "" : "main ") + (["measured", "published"].includes(c.source) ? "" : "modelled"), d: `M${X(Math.max(x0, c.value / line.value))} ${Y(c.value)}L${X(x1)} ${Y(c.value)}` }));
      const y = Y(c.value) - 5;
      if (y - last > 12) { const s = `${cap(c.name)}, ${big(c.value, "op/s")}`, room = Math.floor((X(x1) - X(Math.max(x0, c.value / line.value))) / 5.6); svg.append(h("text", { class: "halo", x: X(x1) - 2, y, "text-anchor": "end" }, s.length > room ? big(c.value, "op/s") : s)); last = y; const n = (s.length > room ? 10 : s.length) * 5.8; taken.push([X(x1) - 2 - n, y - 10, X(x1) - 2, y + 3]); }
    });
    /* the points: area by time, the ones with no bytes here on the right edge */
    const longest = Math.max(...D.points.map((p) => p.seconds || 0)), R = (p) => (p.seconds ? Math.max(5, 15 * Math.sqrt(p.seconds / longest)) : 6);
    const dot = (p, x, y, cls) => (holds(p) === "arithmetic" ? h("rect", { class: `pt arithmetic ${cls}`, x: x - R(p) * 0.89, y: y - R(p) * 0.89, width: R(p) * 1.78, height: R(p) * 1.78, rx: 2 }) : h("circle", { class: `pt ${holds(p)} ${cls}`, cx: x, cy: y, r: R(p) }));
    if (B) {
      const pairs = C ? C.points.map((q) => [B.points.find((p) => p.id === q.before), D.points.find((p) => p.id === q.after)]) : [];
      for (const [a, b] of pairs) {
        if (!a || !b || !a.rate || !b.rate || !a.intensity[level] || !b.intensity[level]) continue;
        const [ax, ay, bx, by] = [X(a.intensity[level]), Y(a.rate), X(b.intensity[level]), Y(b.rate)], d = Math.hypot(bx - ax, by - ay);
        svg.append(h("circle", { class: "pt other old", cx: ax, cy: ay, r: 6 }));
        if (d > R(b) + 12) { const u = (bx - ax) / d, v = (by - ay) / d, ex = bx - u * (R(b) + 4), ey = by - v * (R(b) + 4); svg.append(h("path", { class: "move", d: `M${ax + u * 8} ${ay + v * 8}L${ex} ${ey}M${ex - 7 * u + 4 * v} ${ey - 7 * v - 4 * u}L${ex} ${ey}L${ex - 7 * u - 4 * v} ${ey - 7 * v + 4 * u}` })); }
      }
    }
    const placed = [...pts.map((p) => [p, X(p.intensity[level]), Y(p.rate || Math.min(roof, p.intensity[level] * line.value))]), ...none.map((p) => [p, W - m.r - 16, Y(p.rate)])].sort((a, b) => R(b[0]) - R(a[0]));
    for (const [p, x, y] of placed) {
      if (p.id === p0.id) {
        const top = Y(Math.min(roof, p.intensity[level] ? p.intensity[level] * line.value : roof));
        if (y - top > R(p) + 6) svg.append(h("line", { class: "gap", x1: x, x2: x, y1: y - R(p), y2: top }));
        svg.append(h("circle", { class: "ring", cx: x, cy: y, r: R(p) + 4 }));
      }
      svg.append(dot(p, x, y, ""));
    }
    for (const [p, x, y] of placed) {
      const label = p.name.length > 30 ? p.name.slice(0, 28) + "…" : p.name, wide = label.length * 6, far = R(p) + 8;
      /* right, left, under or over the point: the first that hits no other label and no other point */
      const spots = [["start", x + far, y + 4], ["end", x - far, y + 4], ["middle", x, y + far + 9], ["middle", x, y - far - 3]].map(([a, tx, ty]) => { const l = a === "start" ? tx : a === "end" ? tx - wide : tx - wide / 2; return { a, tx, ty, box: [l, ty - 10, l + wide, ty + 3] }; });
      const free = spots.find((s) => s.box[0] > m.l && s.box[2] < W && s.box[1] > m.t && s.box[3] < H - m.b && !taken.some((b) => s.box[0] < b[2] && b[0] < s.box[2] && s.box[1] < b[3] && b[1] < s.box[3]) && !placed.some(([q, qx, qy]) => q !== p && qx + R(q) > s.box[0] && qx - R(q) < s.box[2] && qy + R(q) > s.box[1] && qy - R(q) < s.box[3]));
      if (free && (p.id === p0.id || placed.length < 6)) { taken.push(free.box); svg.append(h("text", { class: "name halo", x: free.tx, y: free.ty, "text-anchor": free.a }, label)); }
      const say = `${cap(p.name)}: ${spent(p)}, ${p.rate ? big(p.rate, "op/s") : "no time, so drawn on the roof"}. ` + (p.intensity[level] ? `${few(p.intensity[level])} operations a byte` : `No bytes at ${levelName(level)}`);
      svg.append(h("circle", { class: "hit", cx: x, cy: y, r: Math.max(12, R(p) + 3), tabindex: 0, role: "button", "aria-label": say, onclick: () => choose(p.id), onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); choose(p.id, true); } }, onpointermove: (e) => tip(e, say), onpointerleave: (e) => tip(e, "") }));
    }
    return h("div", { class: "plot" }, svg);
  }
  const mark = (k) => h("svg", { width: 12, height: 12, viewBox: "0 0 12 12", class: "roof", style: "width:12px", "aria-hidden": "true" }, k === "arithmetic" ? h("rect", { class: "pt arithmetic", x: 1, y: 1, width: 10, height: 10, rx: 2 }) : h("circle", { class: "pt " + k, cx: 6, cy: 6, r: 5 }));
  const stroke = (cls) => h("svg", { width: 22, height: 8, viewBox: "0 0 22 8", class: "roof", style: "width:22px", "aria-hidden": "true" }, h("line", { class: "ceil " + cls, x1: 0, x2: 22, y1: 4, y2: 4 }));
  const legend = () => h("div", { class: "key" }, D.points.length > 1 && D.chip.kind === "cpu" ? h("span", {}, "The slanted line is for the chosen point's own mix of reads and writes") : null, D.points.some((p) => total(p) && !p.rate) ? h("span", {}, "A point without a time is drawn on the roof") : null, h("span", {}, mark("memory"), "Held by a memory's bandwidth"), h("span", {}, mark("arithmetic"), "Held by arithmetic"), h("span", {}, mark("other"), "Waiting, or not sure"),
    D.points.some((p) => p.seconds) && D.points.length > 1 ? h("span", {}, "Larger points take more time") : null, h("span", {}, stroke("main"), "Ceiling, measured or published"), h("span", {}, stroke("main modelled"), "Ceiling, modelled"));

  /* ---- over time ---- */
  function strip() {
    const L = D.log, W = Math.max(300, $("out").clientWidth - 24), H = 96, end = Math.max(...L.map((x) => x.start + x.seconds)), left = 40;
    const X = (t) => left + (t / end) * (W - left - 4), Y = (v) => 78 - 66 * Math.min(1, v);
    const svg = h("svg", { class: "time", viewBox: `0 0 ${W} ${H}`, height: H, role: "img", "aria-label": `How near its closest ceiling the run was, in ${L.length} stretches of time` });
    for (const v of [0, 0.5, 1]) svg.append(h("line", { x1: left, x2: W - 4, y1: Y(v), y2: Y(v), stroke: "var(--grid)" }), h("text", { x: left - 6, y: Y(v) + 4, "text-anchor": "end" }, 100 * v + "%"));
    for (const x of L) {
      const w = X(x.start + x.seconds) - X(x.start), say = `${cap(x.name)}, from ${spent({ seconds: x.start }) === "–" ? 0 : spent({ seconds: x.start })} for ${spent(x)}: ${x.what ? pct(Math.min(1, x.share)) + " of " + x.what : "no limit known"}`;
      svg.append(h("rect", { class: side(x.limit) + (x.id === on || on === "whole" ? "" : " faint"), x: X(x.start), y: Y(x.share || 0), width: Math.max(1, w - (w > 5 ? 2 : 0)), height: 78 - Y(x.share || 0), onclick: () => choose(x.id), onpointermove: (e) => tip(e, say), onpointerleave: (e) => tip(e, "") }));
    }
    svg.append(h("text", { x: left, y: H - 3 }, "0"), h("text", { x: W - 4, y: H - 3, "text-anchor": "end" }, spent({ seconds: end })));
    return [h("h3", {}, "Over time: how near its closest ceiling"), h("div", { class: "plot" }, svg), h("div", { class: "key" }, h("span", {}, mark("memory"), "A memory's bandwidth is closest"), h("span", {}, mark("arithmetic"), "Arithmetic is closest"))];
  }

  /* ---- tables ---- */
  function points() {
    const rows = D.points.map((p) => { const t = p.reading.limits[0]; return h("tr", { tabindex: 0, class: p.id === chosen().id ? "on" : "", onclick: () => choose(p.id), onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); choose(p.id, true); } } },
      h("td", {}, cap(p.name) + (p.line && !p.name.includes("line") ? `, line ${p.line}` : "")), h("td", {}, spent(p)), h("td", {}, p.rate ? big(p.rate, "op/s") : "–"), h("td", {}, few(p.intensity[level])), h("td", { style: "text-align:left" }, t ? cap(t.what) : "–"), h("td", {}, t ? reached(t.share) : "–")); });
    return [h("h3", {}, "Points"), h("div", { class: "wrap" }, h("table", { class: "t" }, h("thead", {}, h("tr", {}, ["What", "Time", "Rate", level ? `Operations a byte, ${levelName(level)}` : "Operations a byte", "Closest limit", "Reached"].map((x, i) => h("th", { scope: "col", style: i === 4 ? "text-align:left" : null }, x)))), h("tbody", {}, rows)))];
  }
  const changes = () => [h("h3", {}, "Before and after"), h("div", { class: "changes" }, C.points.flatMap((q) => [h("p", {}, h("b", {}, cap(q.name) + ": "), q.says), q.changes.length ? h("ul", {}, q.changes.map((x) => h("li", {}, x))) : null]), C.notes.map((x) => h("p", { class: "muted" }, x)))];

  /* ---- the chosen point ---- */
  function details() {
    const p = chosen(), r = p.reading, list = (name, rows) => (rows.length ? [h("h3", {}, name), h("ul", {}, rows.map((x) => h("li", {}, rich(x))))] : []);
    const sourced = (x) => { const c = x.ceiling_source.map((s) => (WORDS[s] || s).toLowerCase()).join(" and "); return `Count ${(WORDS[x.count] || x.count).toLowerCase()}, ceiling ${c || "not known"}` + (x.notes && x.notes.length ? ". " + x.notes.join(" ") : ""); };
    $("side").replaceChildren(...[
      h("div", { class: "picked" }, h("h2", {}, cap(p.name)), h("p", { class: "muted" }, [spent(p) === "–" ? "No time" : spent(p), p.share != null ? pct(p.share) + " of the whole" : null, p.rate ? big(p.rate, "op/s") : null].filter(Boolean).join(" · "))),
      ...(r.limits.length ? [h("h3", {}, "Its limits, closest first"), ...r.limits.map((x) => h("div", { class: "limit" }, h("div", { class: "row" }, h("b", {}, pct(x.share)), h("span", {}, cap(x.what))), h("div", { class: "bar" }, h("i", { class: side(x.id), style: `width:${100 * Math.min(1, x.share)}%` })), h("div", { class: "muted" }, sourced(x))))] : []),
      ...(r.steps.length ? [h("h3", {}, "What to go after, in order"), h("ol", {}, r.steps.map((s) => h("li", {}, h("b", {}, rich(s.do)), h("span", { class: "muted" }, (s.most ? `At most ${times(s.most)}` : "How much it gives isn't known") + (s.if ? (s.most ? ", if " : ", and only if ") + s.if : "."))))) ] : []),
      ...list("Certain", r.certain), ...list("Not certain", r.uncertain),
      h("details", {}, h("summary", {}, "Counts"), h("dl", { class: "facts" }, ...Object.entries(p.ops || {}).flatMap(([k, v]) => [h("dt", {}, k.split(".").join(" ")), h("dd", {}, Math.round(v).toLocaleString("en-US") + " operations")]),
        ...(p.whole_number ? [h("dt", {}, "Whole numbers"), h("dd", {}, `${p.whole_number.toLocaleString("en-US")} instructions, not counted as operations`)] : []),
        ...(p.beside ? [h("dt", {}, "Shuffles and the like"), h("dd", {}, `${p.beside.toLocaleString("en-US")} instructions that take a floating-point unit and do no operation`)] : []),
        ...Object.entries(p.bytes || {}).flatMap(([k, b]) => [h("dt", {}, levelName(k)), h("dd", {}, b.read == null ? "Not known" : `${b.read.toLocaleString("en-US")} bytes read, ${(b.written || 0).toLocaleString("en-US")} written `, b.read == null ? null : kind(b.source))]))),
      D.chip.ceilings.length ? h("details", {}, h("summary", {}, `Ceilings of the ${D.chip.name}`), ceilings()) : null,
      D.notes.length ? h("details", { open: true }, h("summary", {}, "Notes"), h("ul", {}, D.notes.map((x) => h("li", {}, rich(x))))) : null].filter(Boolean));
  }
  function ceilings() {
    const c = D.chip, rows = c.ceilings.filter((x) => x.cores === D.cores), scope = c.scopes.find((s) => s.id === D.cores);
    return h("div", {}, h("p", { class: "note" }, `For ${scope ? scope.name : "the whole chip"}. `, c.page ? h("a", { href: c.page }, "All facts of this chip") : null),
      h("table", { class: "t ceils" }, h("tbody", {}, rows.map((x) => h("tr", {}, h("td", {}, cap(x.kind === "arithmetic" ? x.name : `${levelName(x.level)}, ${x.mix}`), h("div", { class: "from" }, x.from)), h("td", {}, big(x.value, x.kind === "arithmetic" ? "op/s" : "B/s")), h("td", {}, kind(x.source)))))),
      c.unknown.length ? h("ul", {}, c.unknown.slice(0, 12).map((x) => h("li", {}, x.why))) : null);
  }

  /* ---- the whole page ---- */
  function draw() {
    if (!D) return;
    const p = chosen(), scope = D.chip.scopes.find((s) => s.id === D.cores);
    $("say").replaceChildren(h("p", { class: "lead" }, p.reading.says), h("p", { class: "muted" }, [cap(p.name), D.title, D.on + (scope ? ", " + scope.name : ""), D.n ? `n = ${D.n.toLocaleString("en-US")}` : null].filter(Boolean).join(" · ")));
    const levels = D.chip.levels.filter((x) => D.points.some((q) => q.intensity[x.id])), others = S.kept.filter((x) => x.id !== D.id);
    $("controls").hidden = false;
    $("controls").replaceChildren(...[
      D.chart && levels.length ? h("label", {}, "Bytes counted at", h("select", { class: "field", "aria-label": "Bytes counted at", onchange: (e) => { level = e.target.value; draw(); } }, levels.map((x) => h("option", { value: x.id, selected: x.id === level }, x.name)))) : null,
      others.length ? h("label", {}, "Before", h("select", { class: "field", "aria-label": "Compare with an earlier result", onchange: (e) => before(e.target.value) }, h("option", { value: "" }, "Nothing"), others.map((x) => h("option", { value: x.id, selected: B && B.id === x.id }, `${x.title} on ${x.on}, ${new Date(1000 * x.when).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}`)))) : null].filter(Boolean));
    const top = $("out").scrollTop;
    $("out").replaceChildren(...[D.chart ? [chart(), legend()] : h("p", { class: "note" }, "There is no chart for this one: nothing says how many operations it does. Its limits are listed as parts of its time."), C ? changes() : [], D.log.length ? strip() : [], points()].flat(2).filter(Boolean));
    $("out").scrollTop = top;
    details();
  }
  function choose(id, keep) { if (!D.points.some((p) => p.id === id)) return; on = id; pickLevel(); draw(); place(); if (keep) { const r = $("out").querySelector("tr.on"); if (r) r.focus(); } }
  function pickLevel() {                 // the level that holds the point, else the farthest one that has bytes
    const p = chosen(), has = (id) => p.intensity[id], lim = p.reading.limits.find((x) => has(x.id)), all = D.chip.levels.map((x) => x.id).filter(has);
    level = lim ? lim.id : all[all.length - 1] || level || (D.chip.levels[0] || {}).id;
  }
  const place = () => history.replaceState(null, "", "#" + [B ? "before=" + encodeURIComponent(B.id) : null, "id=" + encodeURIComponent(D.id), on !== first().id ? "at=" + on : null].filter(Boolean).join("&"));
  function fail(err) { $("say").replaceChildren(h("div", { class: "error", role: "alert" }, err.message)); }
  async function load(body, at, from) {
    const mine = ++turn; $("busy").hidden = false;
    try {
      const got = await call("make", body); if (mine !== turn) return;
      D = got; B = C = null; on = at && D.points.some((p) => p.id === at) ? at : first().id; pickLevel();
      S = await call("state"); if (mine !== turn) return;
      menu(); draw(); place(); if (from) await before(from);
    } catch (err) { if (mine === turn) fail(err); } finally { if (mine === turn) $("busy").hidden = true; }
  }
  async function before(id) {
    if (!id) { B = C = null; draw(); place(); return; }
    try { const [b, c] = [await call("make", { id }), await call("compare", { before: id, after: D.id })]; B = b; C = c; draw(); place(); } catch (err) { fail(err); }
  }
  function menu() {
    const g = (label, rows) => { const e = document.createElement("optgroup"); e.label = label; e.append(...rows); return e; };
    $("pick").replaceChildren(h("option", { value: "" }, D ? D.title : "Choose…"), g("Examples", S.examples.map((x) => h("option", { value: "example:" + x.id, title: x.what }, x.title))), ...(S.kept.length ? [g("Kept here", S.kept.map((x) => h("option", { value: "id:" + x.id }, `${x.title}, ${new Date(1000 * x.when).toLocaleDateString()}`)))] : []));
    $("pick").value = "";
  }
  const pickOne = (v) => { const [k, ...rest] = v.split(":"); if (v) load({ [k]: rest.join(":") }); };
  $("pick").addEventListener("change", (e) => pickOne(e.target.value));
  $("open").addEventListener("click", () => $("file").click());
  const send = (f) => { const r = new FileReader(); r.onload = () => load({ data: r.result.split(",")[1] || "", name: f.name }); r.readAsDataURL(f); };
  $("file").addEventListener("change", (e) => { if (e.target.files[0]) send(e.target.files[0]); e.target.value = ""; });
  addEventListener("dragover", (e) => e.preventDefault());
  addEventListener("drop", (e) => { e.preventDefault(); if (e.dataTransfer.files[0]) send(e.dataTransfer.files[0]); });
  function help() {
    $("about").replaceChildren(h("div", { class: "help" }, h("h2", {}, "How to read this"),
      h("p", {}, "Up is faster. Right means more arithmetic for each byte brought in. The slanted line is the most a memory's bandwidth allows, the flat ones the most the arithmetic units do. No point can be above both."),
      h("p", {}, "A point near the slanted line needs fewer bytes. One near a flat line needs better instructions, or a higher line. One far below both is waiting for something, and that comes first."),
      h("p", {}, "Opening a C or C++ file here compiles and runs one of its functions on this Mac. Everything else is read from recordings, reports or an emulator."),
      h("p", { class: "muted" }, "Every number says whether it was measured, counted, published, modelled or simulated. docs/ROOFLINE.md has the rest."), h("button", { class: "btn", onclick: () => $("about").close() }, "Close")));
    $("about").showModal();
  }
  $("help").addEventListener("click", help);
  const commands = KX.palette(() => [["Open a file", () => $("file").click()], ["Switch between light and dark", KX.flip], ["Help", help], ...S.examples.map((x) => ["Example: " + x.title, () => pickOne("example:" + x.id)])]);
  $("commands").addEventListener("click", commands);
  KX.keys({ "mod+k": commands, "?": help });
  KX.splitter($("divide"), { get: () => store.get("roofline.w", 0.64), set: (f) => { store.set("roofline.w", f); $("main").style.setProperty("--w", 100 * f + "%"); if (D) draw(); } });
  KX.theme();
  let late = 0; addEventListener("resize", () => { cancelAnimationFrame(late); late = requestAnimationFrame(draw); });
  function open() {
    const q = new URLSearchParams(location.hash.slice(1)), id = q.get("id"), example = q.get("example");
    if (id) return load({ id }, q.get("at"), q.get("before"));
    if (example) return load({ example });
    return load({ example: "particles" });              // the one that runs nothing
  }
  addEventListener("hashchange", () => { const q = new URLSearchParams(location.hash.slice(1)); if (!D || q.get("id") !== D.id) open(); });
  call("state").then((s) => { S = s; menu(); return open(); }).catch(fail);
})();
