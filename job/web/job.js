/* job.js: one job on many devices: a grid of devices by steps, a map of them, the links between them, and the timeline of those that matter. */
"use strict";
(() => {
  const { $, h, call, store, tip, me, command } = KX, MAKE = `python3 ${me} job FOLDER`;
  const LEFT = 74, TOP = 20;
  const GRID = [["own", "own time in the step"], ["wait", "waiting for a late rank"], ["compute", "computing"], ["moving", "moving data"], ["input", "waiting for a batch"], ["host", "the host's work"], ["copy", "copies"], ["idle", "nothing recorded"]];
  const MAP = [["caused", "how long others waited for it"], ["compute", "computing"], ["wait", "waiting for a late rank"], ["moving", "moving data"], ["unsplit", "exchanging, not split"], ["input", "waiting for a batch"], ["host", "the host's work"], ["copy", "copies"], ["idle", "nothing recorded"], ["memory", "most memory used"], ["remote", "memory on another node"]];
  const LINKS = [["speed", "slowest transfer"], ["bytes", "bytes moved"]];
  const KIND = [["compute", "computing"], ["comm", "exchanging data"], ["input", "waiting for a batch"], ["host", "host"], ["copy", "copy"]];
  let J = null, view = "grid", grid = null, order = [], range = [0, 1], cells = [], cursor = [0, 0], lines = null, tab = "fix", ink = {}, queued = false, token = 0;
  const measures = { grid: "own", map: "caused", links: "speed" };
  const plot = $("plot"), g = plot.getContext("2d"), lc = $("lines"), l = lc.getContext("2d");
  const span = (ns) => { if (ns == null || Number.isNaN(ns)) return "not known"; for (const [u, one] of [["s", 1e9], ["ms", 1e6], ["µs", 1e3]]) if (Math.abs(ns) >= one) return +(ns / one).toPrecision(3) + " " + u; return +ns.toPrecision(3) + " ns"; };
  const size = (n) => { if (n == null) return "not known"; for (const [u, one] of [["TB", 1e12], ["GB", 1e9], ["MB", 1e6], ["kB", 1e3]]) if (n >= one) return +(n / one).toPrecision(3) + " " + u; return Math.round(n) + " bytes"; };
  const part = (x) => (x == null ? "–" : x > 0 && x < 0.001 ? "<0.1%" : (100 * x).toFixed(x < 0.0995 ? 1 : 0) + "%");
  const n0 = (x) => x.toLocaleString("en-US");
  const D = () => J.devices, count = () => D().rank.length, dev = (i) => `Rank ${D().rank[i]}` + (D().device[i] ? `, ${D().device[i]}` : "") + (D().node[i] ? ` on ${D().node[i]}` : "");
  const stepName = (c) => `step ${J.columns.steps[c]}` + (new Set(J.columns.loops).size > 1 ? ` of ${J.columns.loops[c]}` : "");

  function paint() {
    const css = getComputedStyle(document.documentElement), v = (n) => css.getPropertyValue(n).trim(), rgb = (c) => [1, 3, 5].map((i) => parseInt(c.slice(i, i + 2), 16));
    ink = { fg: v("--fg"), muted: v("--muted"), border: v("--border"), accent: v("--accent"), warn: v("--warn"), gap: v("--gap"), hole: rgb(v("--hole")), low: rgb(v("--low")), high: rgb(v("--high")), sans: v("--sans") || "sans-serif", kind: Object.fromEntries(KIND.map(([k]) => [k, v("--c-" + k)])) };
  }
  const shade = (x) => (x == null || Number.isNaN(x) ? ink.hole : ink.low.map((a, i) => Math.round(a + (ink.high[i] - a) * Math.min(1, Math.max(0, x)))));
  const css = (c) => `rgb(${c[0]},${c[1]},${c[2]})`;
  function sized(c, x, w, t) { const k = devicePixelRatio; c.width = Math.round(w * k); c.height = Math.round(t * k); c.style.width = w + "px"; c.style.height = t + "px"; x.setTransform(k, 0, 0, k, 0, 0); x.clearRect(0, 0, w, t); x.font = `11px ${ink.sans}`; x.textBaseline = "middle"; }
  function later() { if (!queued) { queued = true; requestAnimationFrame(() => { queued = false; draw(); }); } }

  /* ends of the colour scale: from the 2nd to the largest, so that one slow device keeps the strongest colour */
  function ends(values) {
    const some = [], every = Math.max(1, Math.floor(values.length / 20000));
    let most = -Infinity;
    for (let i = 0; i < values.length; i++) { const x = values[i]; if (x == null || Number.isNaN(x)) continue; if (x > most) most = x; if (i % every === 0) some.push(x); }
    if (!some.length) return [0, 0];
    some.sort((a, b) => a - b);
    return [some[Math.floor(some.length * 0.02)], most];
  }
  const inside = (x, [a, b]) => (x == null || Number.isNaN(x) ? NaN : b > a ? (x - a) / (b - a) : 0);
  function scale(a, b, say) { $("scale").replaceChildren(...(b == null ? [] : [say(a), h("i"), say(b)])); }

  async function setGrid() {
    const mine = ++token, got = await call("grid", { id: J.id, measure: measures.grid });
    if (mine !== token) return;
    const raw = Uint8Array.from(atob(got.data), (c) => c.charCodeAt(0));
    grid = new Float32Array(raw.buffer);
    later();
  }

  function drawGrid(w, t) {
    const cols = J.columns.steps.length, [r0, r1] = range, rows = r1 - r0;
    if (!cols || !grid) { empty(cols ? "" : "The recordings hold no steps, so there is no grid. The map shows whole devices."); return; }
    const box = { x: LEFT, y: TOP, w: w - LEFT - 10, h: t - TOP - 18 }, tall = Math.min(26, box.h / rows), wide = Math.min(90, box.w / cols), e = ends(grid);
    box.w = wide * cols; box.h = tall * rows;
    const k = devicePixelRatio, pw = Math.max(1, Math.round(box.w * k)), ph = Math.max(1, Math.round(box.h * k));
    const iw = Math.min(cols, pw), ih = Math.min(rows, ph), worst = new Float32Array(iw * ih).fill(NaN);          // less than a pixel each: the pixel shows the worst of them
    for (let r = 0; r < rows; r++) {
      const at = order[r0 + r] * cols, y = Math.floor((r * ih) / rows) * iw;
      for (let c = 0; c < cols; c++) { const v = grid[at + c], i = y + Math.floor((c * iw) / cols); if (!Number.isNaN(v) && !(worst[i] >= v)) worst[i] = v; }
    }
    const img = new ImageData(iw, ih);
    for (let i = 0; i < worst.length; i++) { const c = shade(inside(worst[i], e)); img.data.set([c[0], c[1], c[2], 255], i * 4); }
    const off = document.createElement("canvas");
    off.width = iw; off.height = ih;
    off.getContext("2d").putImageData(img, 0, 0);
    g.imageSmoothingEnabled = false;
    g.drawImage(off, box.x, box.y, box.w, box.h);
    if (tall < 4) {                                   // rows thinner than the eye sees: the strong cells get 4 pixels, while they are few enough to mean something
      const strong = [];
      for (let i = 0; i < worst.length; i++) if (inside(worst[i], e) > 0.5) strong.push(i);
      if (strong.length < worst.length * 0.03) for (const i of strong) { g.fillStyle = css(shade(inside(worst[i], e))); g.fillRect(box.x + ((i % iw) * box.w) / iw, box.y + ((Math.floor(i / iw) + 0.5) * box.h) / ih - 2, box.w / iw + 0.5, 4); }
    }
    if (tall >= 6 && wide >= 6) { g.fillStyle = getComputedStyle(document.body).backgroundColor; for (let r = 1; r < rows; r++) g.fillRect(box.x, box.y + r * tall - 0.5, box.w, 1); for (let c = 1; c < cols; c++) g.fillRect(box.x + c * wide - 0.5, box.y, 1, box.h); }
    g.fillStyle = ink.muted; g.textAlign = "right";
    const each = Math.max(1, Math.ceil(13 / tall));
    const rowY = (r) => box.y + (r + 0.5) * tall, named = [];              // the rows the findings name keep their label at any size
    for (const f of J.findings) for (const x of f.ranks.slice(0, 8)) { const r = order.indexOf(D().rank.indexOf(x)) - r0; if (r >= 0 && r < rows && named.every((o) => Math.abs(rowY(o) - rowY(r)) >= 12)) named.push(r); }
    for (let r = 0; r < rows; r += each) if (named.every((o) => Math.abs(rowY(o) - rowY(r)) >= 12)) g.fillText(`rank ${D().rank[order[r0 + r]]}`, LEFT - 8, rowY(r));
    g.fillStyle = ink.fg;
    for (const r of named) g.fillText(`rank ${D().rank[order[r0 + r]]}`, LEFT - 8, rowY(r));
    g.fillStyle = ink.muted;
    g.textAlign = "center";
    const gap = Math.max(1, Math.ceil(46 / wide));
    for (let c = 0; c < cols; c += gap) g.fillText(J.columns.steps[c], box.x + (c + 0.5) * wide, 10);
    const [cr, cc] = cursor;
    if (cr >= r0 && cr < r1) { g.strokeStyle = ink.fg; g.lineWidth = 1.5; g.strokeRect(box.x + cc * wide, box.y + (cr - r0) * tall, Math.max(3, wide), Math.max(3, tall)); }
    cells = [{ box, tall, wide, rows, cols, named }];
    scale(e[0], e[1], (x) => span(x * 1000));
  }

  function drawMap(w, t) {
    const m = measures.map, values = D()[m], e = m === "caused" || m === "memory" ? [0, ends(values)[1]] : [0, Math.max(ends(values)[1], 1e-9)], hosts = new Map();
    values.forEach((_, i) => { const n = String(D().node[i]); if (!hosts.has(n)) hosts.set(n, []); hosts.get(n).push(i); });
    if (values.every((x) => x == null)) { empty("The recordings don't say this."); return; }
    const most = Math.max(...[...hosts.values()].map((x) => x.length)), across = Math.max(1, most <= 4 ? most : Math.ceil(Math.sqrt(most * 1.6))), down = Math.ceil(most / across);
    let cell = 64;
    const fit = (c) => { const label = c >= 14 ? 16 : 0, gap = Math.max(1, Math.min(10, c * 0.4)), bw = across * c + gap, bh = down * c + label + gap, per = Math.floor((w - 20) / bw); return per >= 1 && Math.ceil(hosts.size / per) * bh <= t - 16 ? { c, label, gap, bw, bh, per } : null; };
    let L = null;
    while (cell > 1 && !(L = fit(cell))) cell -= cell > 12 ? 2 : 0.5;
    if (!L) L = { c: 1, label: 0, gap: 1, bw: across + 1, bh: down + 1, per: Math.max(1, Math.floor((w - 20) / (across + 1))) };
    cells = [];
    let k = 0;
    for (const [name, list] of hosts) {
      const x = 10 + (k % L.per) * L.bw, y = 8 + Math.floor(k / L.per) * L.bh;
      if (L.label) { g.fillStyle = ink.muted; g.textAlign = "left"; g.save(); g.beginPath(); g.rect(x, y, L.bw - L.gap, 14); g.clip(); g.fillText(name === "null" ? "one machine" : name, x, y + 7); g.restore(); }
      list.forEach((i, j) => {
        const cx = x + (j % across) * L.c, cy = y + L.label + Math.floor(j / across) * L.c, s = L.c > 4 ? L.c - 1 : L.c, c = shade(inside(values[i], e));
        g.fillStyle = css(c); g.fillRect(cx, cy, s, s);
        if (L.c >= 30) { g.fillStyle = c[0] * 0.3 + c[1] * 0.6 + c[2] * 0.1 > 140 ? "#111" : "#fff"; g.textAlign = "center"; g.fillText(D().rank[i], cx + s / 2, cy + s / 2); }
        if (order[cursor[0]] === i) { g.strokeStyle = ink.fg; g.lineWidth = 1.5; g.strokeRect(cx - 1, cy - 1, s + 2, s + 2); }
        cells.push([cx, cy, s, i]);
      });
      k++;
    }
    scale(e[0], e[1], m === "caused" ? span : m === "memory" ? size : part);
  }

  function drawLinks(w, t) {
    const K = J.links, m = measures.links, at = m === "speed" ? 4 : 2;
    if (!K.cells.length) { empty("No sends between two ranks were recorded. An all-reduce or all-gather doesn't say which links carried it, so its speed is shown for each group of ranks: see Exchanges."); return; }
    const n = K.names.length, box = Math.min(w - LEFT - 20, t - TOP - 20), c = Math.min(30, box / n), v = K.cells.map((x) => x[at]), e = ends(v);
    g.strokeStyle = ink.border; g.strokeRect(LEFT, TOP, c * n, c * n);
    cells = [];
    for (const x of K.cells) {
      const f = inside(x[at], e), s = Math.max(1.5, c > 4 ? c - 1 : c);
      g.fillStyle = css(shade(m === "speed" ? 1 - f : f)); g.fillRect(LEFT + x[1] * c, TOP + x[0] * c, s, s);          // the slow ones in the strong colour
      cells.push([LEFT + x[1] * c, TOP + x[0] * c, s, x]);
    }
    const each = Math.max(1, Math.ceil(14 / c));
    g.fillStyle = ink.muted;
    for (let i = 0; i < n; i += each) { g.textAlign = "right"; g.fillText(String(K.names[i]).slice(0, 10), LEFT - 8, TOP + (i + 0.5) * c); if (c * each >= 24 || i % (each * 4) === 0) { g.textAlign = "center"; g.fillText(String(K.names[i]).slice(0, 6), LEFT + (i + 0.5) * c, 10); } }
    if (m === "speed") scale(e[1], e[0], (x) => size(x) + "/s"); else scale(e[0], e[1], size);
  }
  function empty(why) { plot.hidden = true; $("none").hidden = false; $("none").textContent = why; scale(); }

  function draw() {
    if (!J) return;
    plot.hidden = false; $("none").hidden = true;
    const w = $("stage").clientWidth, t = $("stage").clientHeight;
    sized(plot, g, w, t);
    ({ grid: drawGrid, map: drawMap, links: drawLinks })[view](w, t);
    $("all").hidden = view !== "grid" || range[1] - range[0] === count();
    drawLines();
  }

  /* ---- the ranks that matter, over one step ---- */
  function drawLines() {
    const show = lines && lines.ranks.some((r) => r.pieces.length);
    $("lineshead").hidden = !show && !(lines && lines.why && lines.why.length);          // why there is none is said where it would be
    $("linesbox").hidden = $("legend").hidden = !show;
    if (!show) return;
    const rows = lines.ranks.filter((r) => r.pieces.length), w = $("left").clientWidth, tall = 20, t = rows.length * (tall + 5) + 24;
    sized(lc, l, w, t);
    const known = rows.filter((r) => r.start != null), a = Math.min(...known.map((r) => r.start)), b = Math.max(...known.map((r) => r.end)), X = (x) => LEFT + ((x - a) / (b - a || 1)) * (w - LEFT - 12);
    lines.hit = [];
    rows.forEach((r, i) => {
      const y = 4 + i * (tall + 5);
      l.fillStyle = ink.muted; l.textAlign = "right"; l.fillText(`rank ${r.rank}`, LEFT - 8, y + tall / 2);
      if (r.start == null) { l.textAlign = "left"; l.fillText("no exchange ties its clock to the others", LEFT, y + tall / 2); return; }
      for (const p of r.pieces) {
        const x = X(p[1]), wide = Math.max(0.6, X(p[2]) - x);
        if (p[0] === "comm") { l.fillStyle = ink.kind.comm; l.globalAlpha = p[4] < 0.5 ? 0.45 : 1; l.fillRect(x, y, wide > 3 ? wide - 1 : wide, tall); l.globalAlpha = 1; }
        else {                                        // the order inside isn't kept, so the kinds lie on top of each other, by their shares
          const all = Object.values(p[4] || {}).reduce((s, v) => s + v, 0), long = Math.max(p[2] - p[1], all, 1);
          let up = y + tall;
          l.fillStyle = ink.gap; l.fillRect(x, y + tall - 2, wide, 2);
          for (const [k] of KIND) { const v = p[4] && p[4][k]; if (v) { const s = (v / long) * tall; up -= s; l.fillStyle = ink.kind[k]; l.fillRect(x, up, wide > 3 ? wide - 1 : wide, s); } }
        }
        lines.hit.push([x, y, wide, tall, r, p]);
      }
    });
    const err = Math.max(...known.map((r) => r.error || 0)), y = t - 9;
    l.fillStyle = ink.muted; l.textAlign = "left"; l.fillText("0", LEFT, y); l.textAlign = "right"; l.fillText(span(b - a), w - 12, y);
    if (err) { const wide = Math.min((w - LEFT) / 2, (err / (b - a || 1)) * (w - LEFT - 12)); l.fillStyle = ink.warn; l.fillRect(LEFT + 14, y - 1, Math.max(2, wide), 2); l.textAlign = "left"; l.fillText(`clocks may be off by up to ${span(err)}`, LEFT + 22 + Math.max(2, wide), y); }
  }
  async function openLines(col, first) {
    const loop = J.columns.loops[col], step = J.columns.steps[col], late = J.step_late.find((s) => s[0] === loop && s[1] === step);
    const ranks = [...new Set([first, late && late[2], ...J.hold_up_others.slice(0, 3).map((x) => x.rank), ...((J.when && J.when.ranks) || []).map((r) => r.rank)].filter((r) => r != null))].slice(0, 6);
    let got;
    try { got = await call("lines", { id: J.id, loop, step, ranks }); } catch (e) { got = { ranks: [], why: [e.message] }; }
    setLines(got, `Step ${step}: the ranks that matter`);
    if (got.why && got.why.length && !got.ranks.length) setLines(got, `Step ${step}: ${got.why[0]}`);
  }
  function setLines(x, title) { lines = x; $("linestitle").textContent = title; later(); }

  /* ---- pointing ---- */
  function under(e) {
    const b = plot.getBoundingClientRect(), x = e.clientX - b.left, y = e.clientY - b.top;
    if (view === "grid") {
      const c = cells[0];
      if (!c || !c.box) return null;
      const col = Math.floor((x - c.box.x) / c.wide), at = Math.floor((y - c.box.y) / c.tall), near = c.tall < 4 && c.named.find((r) => Math.abs((r + 0.5) * c.tall - (y - c.box.y)) <= 4), row = near === false || near === undefined ? at : near;          // a thin row that is drawn thicker is also hit that way
      return col >= 0 && col < c.cols && row >= 0 && row < c.rows ? { row: row + range[0], col } : null;
    }
    const hit = cells.find((c) => x >= c[0] && x < c[0] + c[2] && y >= c[1] && y < c[1] + c[2]);
    return hit ? { item: hit[3] } : null;
  }
  function said(p) {
    if (view === "grid") { const i = order[p.row], v = grid[i * J.columns.steps.length + p.col]; return [h("b", {}, dev(i)), h("div", {}, `${stepName(p.col)}: ${span(v * 1000)} ${GRID.find((m) => m[0] === measures.grid)[1]}`)]; }
    if (view === "map") { const i = p.item, m = measures.map, v = D()[m][i]; return [h("b", {}, dev(i)), h("div", {}, `${MAP.find((x) => x[0] === m)[1]}: ${v == null ? "not known" : m === "caused" ? span(v) : m === "memory" ? size(v) : part(v)}`), h("div", {}, `computing ${part(D().compute[i])}, waiting ${part(D().wait[i])}`)]; }
    const [a, b, bytes, s, speed] = p.item, w = J.links.of === "ranks" ? "rank " : "";
    return [h("b", {}, `${w}${J.links.names[a]} to ${w}${J.links.names[b]}`), h("div", {}, `${size(bytes)} in ${span(s * 1e9)}; the slowest size and operation went at ${size(speed)}/s`)];
  }
  const box = h("div", { class: "tip", hidden: true, style: "position:fixed;z-index:9;pointer-events:none;max-width:340px;padding:7px 10px;border:1px solid var(--border);border-radius:6px;background:var(--panel);color:var(--fg);box-shadow:0 4px 18px #0005" });
  document.body.append(box);
  function show(e, kids) { box.hidden = !kids; if (!kids) return; box.replaceChildren(...kids); const w = box.offsetWidth, t = box.offsetHeight; box.style.left = Math.min(innerWidth - w - 8, e.clientX + 14) + "px"; box.style.top = Math.min(innerHeight - t - 8, e.clientY + 14) + "px"; }
  plot.addEventListener("pointermove", (e) => { const p = J && under(e); show(e, p && said(p)); });
  plot.addEventListener("pointerleave", () => show(null, null));
  plot.addEventListener("click", (e) => {
    const p = J && under(e);
    if (!p) return;
    if (view === "map") { cursor[0] = order.indexOf(p.item); later(); openLines(worstStep(p.item), D().rank[p.item]); return; }
    if (view !== "grid") return;
    if (cells[0].tall < 5) { const n = Math.max(16, Math.floor((range[1] - range[0]) / 12)), a = Math.max(0, Math.min(count() - n, p.row - (n >> 1))); range = [a, Math.min(count(), a + n)]; }
    cursor = [p.row, p.col]; later(); openLines(p.col, D().rank[order[p.row]]);
  });
  plot.addEventListener("keydown", (e) => {
    const by = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] }[e.key];
    if (by) { e.preventDefault(); cursor = [Math.max(range[0], Math.min(range[1] - 1, cursor[0] + by[0])), Math.max(0, Math.min(J.columns.steps.length - 1, cursor[1] + by[1]))]; later(); }
    else if (e.key === "Enter" && J.columns.steps.length) openLines(cursor[1], D().rank[order[cursor[0]]]);
  });
  lc.addEventListener("pointermove", (e) => {
    const b = lc.getBoundingClientRect(), x = e.clientX - b.left, y = e.clientY - b.top, q = lines && lines.hit && lines.hit.find((c) => x >= c[0] && x < c[0] + Math.max(2, c[2]) && y >= c[1] && y < c[1] + c[3]);
    show(e, q && [h("b", {}, `Rank ${q[4].rank}, ${span(q[5][2] - q[5][1])}`), h("div", {}, q[5][0] === "comm" ? `${q[5][3].replaceAll("_", "-")} of ${size(q[5][5])}, ${part(1 - q[5][4])} of it behind computing` : Object.entries(q[5][4] || {}).filter((x) => x[1] > 0).map(([k, v]) => `${(KIND.find((z) => z[0] === k) || [k, k])[1]} ${span(v)}`).join(", ") || "nothing recorded")]);
  });
  lc.addEventListener("pointerleave", () => show(null, null));
  function worstStep(i) { const n = J.columns.steps.length; let best = 0; if (grid) for (let c = 1; c < n; c++) if (grid[i * n + c] > (grid[i * n + best] || 0)) best = c; return best; }

  /* ---- the details ---- */
  const NONE = new Set(["–", "0 ns"]);                  // a column that says nothing for any row is left out
  const table = (head, all, open) => { const keep = head.map((_, i) => i).filter((i) => all.some((r) => !NONE.has(String(r.cells[i])))); return drawn(keep.map((i) => head[i]), all.map((r) => ({ ...r, cells: keep.map((i) => r.cells[i]) })), open); };
  const drawn = (head, rows, open) => h("div", { class: "wide" }, h("table", { class: "t" }, h("thead", {}, h("tr", {}, head.map((x) => h("th", {}, x)))), h("tbody", {}, rows.map((r) => { const go = open && (() => open(r)); return h("tr", go ? { tabindex: 0, onclick: go, onkeydown: (e) => { if (e.key === "Enter") go(); } } : {}, r.cells.map((x) => h("td", {}, String(x)))); }))));
  function goRank(rank) { const i = D().rank.indexOf(rank); if (i < 0) return; cursor[0] = order.indexOf(i); const c = worstStep(i); cursor[1] = c; if (cursor[0] < range[0] || cursor[0] >= range[1]) range = [0, count()]; later(); if (J.columns.steps.length) openLines(c, rank); }
  const bar = (name, v, most) => h("div", { class: "bar" }, h("span", {}, name), h("i", { style: `width:${Math.max(0.3, (100 * v) / (most || 1))}%` }), h("b", {}, part(v)));
  const TABS = {
    fix: () => [
      ...J.findings.map((f) => h("div", { class: "find" }, h("h2", {}, f.title, h("span", { class: "muted" }, f.at_most == null ? "" : `at most ${part(f.at_most)}`)), h("p", {}, f.said, f.sure ? "" : " This isn't certain."), h("p", { class: "muted" }, f.try), f.ranks.length ? h("button", { class: "btn", onclick: () => goRank(f.worst ?? f.ranks[0]) }, `Show rank ${f.worst ?? f.ranks[0]}`) : null)),
      J.findings.length ? h("p", { class: "muted", style: "padding:10px 16px;max-width:84ch" }, "“At most” is what the run would lose along its longest chain if this alone were gone. It is worked out from the recording, not predicted.") : h("p", { class: "empty", style: "padding:16px" }, "Nothing between the devices stands out.")],
    time: () => { const t = Object.entries(J.time).sort((a, b) => b[1] - a[1]), c = Object.entries(J.chain.time), m = Math.max(...t.map((x) => x[1])), e = J.efficiency; return [h("h3", {}, "All devices' time"), ...t.filter((x) => x[1] > 0).map(([k, v]) => bar(J.names[k], v, m)), h("h3", {}, `The longest chain, through ${n0(J.chain.ranks)} rank${J.chain.ranks === 1 ? "" : "s"}`), ...c.map(([k, v]) => bar(J.names[k] || k, v, 1)),
      e.parallel == null ? null : h("h3", {}, "Efficiency on this many devices"), e.parallel == null ? null : h("p", { style: "padding:0 16px 16px" }, `${part(e.parallel)} = ${part(e.balance)} load balance × ${part(e.communication)} communication`)]; },
    talk: () => [table(["Exchange", "Size", "Usual speed", "Moving", "Waiting", "Not split", "Behind computing", "Where", "Times"], J.exchanges.map((o) => ({ cells: [o.op.replaceAll("_", "-"), size(o.bytes), o.speed ? `${size(o.speed.bytes_per_second)}/s` + (o.speed.limit ? ` of ${size(o.speed.limit)}/s` : "") + (o.speed.source.startsWith("modelled") ? " (modelled bytes)" : "") : "–", span(o.moving_s * 1e9), span(o.waiting_s * 1e9), span(o.not_split_s * 1e9), part(o.hidden_behind_computing), o.link, n0(o.count)] }))),
      J.groups.length ? h("h3", {}, "Groups of ranks, the slowest first") : null, J.groups.length ? table(["Ranks", "Exchange", "Size", "Speed"], J.groups.slice(0, 60).map((r) => ({ cells: [who(r.who), r.op.replaceAll("_", "-"), size(r.bytes), size(r.speed) + "/s"] }))) : null],
    ranks: () => { const d = D(), some = order.slice().sort((a, b) => d.caused[b] - d.caused[a] || a - b).slice(0, 200); return [h("p", { class: "muted", style: "padding:10px 16px" }, count() > 200 ? `The 200 the others waited for longest, of ${n0(count())}.` : "The ones the others waited for longest come first."), table(["Rank", "Device", "Host", "Others waited", "Computing", "Waiting", "Moving", "Input", "Memory"], some.map((i) => ({ i, cells: [d.rank[i], d.device[i] || "–", d.node[i] || "–", span(d.caused[i]), part(d.compute[i]), part(d.wait[i]), part(d.moving[i] + d.unsplit[i]), part(d.input[i]), d.memory[i] == null ? "–" : size(d.memory[i])] })), (r) => goRank(d.rank[r.i]))]; },
    notes: () => [h("ul", {}, J.keep_in_mind.map((x) => h("li", {}, x)))],
  };
  function who(text) { if (!text.startsWith("[")) return text.replace(/^named (.*)$/, "group “$1”"); const all = JSON.parse(text).flatMap(([a, n, s]) => (n === 1 ? [a] : s === 1 ? [`${a}–${a + n - 1}`] : [`${a}, ${a + s}, … ${a + (n - 1) * s}`])); return all.slice(0, 6).join(", ") + (all.length > 6 ? " …" : ""); }
  function details(id) { tab = id; if (J) $("out").replaceChildren(...TABS[id]().filter(Boolean)); }

  function setView(id) {
    view = id;
    $("measure").replaceChildren(...{ grid: GRID, map: MAP, links: LINKS }[id].map(([k, t]) => h("option", { value: k }, t)));
    $("measure").value = measures[id];
    show(null, null);
    later();
  }
  function use(got) {
    J = got; grid = null; cursor = [0, 0];
    order = D().rank.map((_, i) => i); range = [0, count()];
    $("tools").hidden = false;
    $("say").replaceChildren(h("p", { class: "lead" }, J.answer), h("p", { class: "muted" }, J.made_up ? h("span", { class: "madeup" }, "Made up, for testing. ") : null, `${J.name}: ${n0(J.ranks)} of ${n0(J.world)} ranks, ${n0(J.steps)} steps, ${span(J.wall)}, recorded with ${J.recorded_with.join(" and ")}`));
    document.title = `${J.name} · Many devices`;
    details(tab); setView(view); setGrid().catch(bad);
    if (J.when && J.when.ranks) { setLines({ ranks: J.when.ranks }, `Step ${J.when.step}, where the others waited longest`); const c = J.columns.steps.findIndex((s, i) => s === J.when.step && J.columns.loops[i] === J.when.loop); cursor = [Math.max(0, D().rank.indexOf(J.when.ranks[0] && J.when.ranks[0].rank)), Math.max(0, c)]; } else setLines(null, "");
  }
  const bad = (e) => $("say").replaceChildren(h("p", { class: "lead" }, e.message));
  async function open(what) { try { use(await call("open", what)); } catch (e) { bad(e); } }

  /* ---- start ---- */
  KX.theme();
  paint();
  new MutationObserver(() => { paint(); later(); }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  new ResizeObserver(later).observe($("stage"));
  $("legend").append(...KIND.map(([k, t]) => h("span", {}, h("i", { class: "sw", style: `background:var(--c-${k})` }), t)));
  $("measure").addEventListener("change", (e) => { measures[view] = e.target.value; if (view === "grid") setGrid().catch(bad); else later(); });
  $("all").addEventListener("click", () => { range = [0, count()]; later(); });
  $("help").addEventListener("click", () => $("about").showModal());
  $("about").append(h("h2", {}, "One job on many devices"), h("p", {}, "Each row of the grid is a device and each column a step. A device that holds up the others has a row in the strong colour. Click a cell for the timeline of that step."),
    h("p", {}, "Make a job from a folder with one recording for each process or device:"), command(MAKE), h("form", { method: "dialog" }, h("button", { class: "btn main" }, "Close")));
  KX.splitter($("divide"), { get: () => store.get("job.w", 0.66), set: (f) => { store.set("job.w", f); $("main").style.setProperty("--w", 100 * f + "%"); later(); }, min: 0.3, max: 0.85 });
  KX.tabs($("views"), [["grid", "Devices by step"], ["map", "Map"], ["links", "Links"]], (id) => { view = id; if (J) setView(id); }, "job.view");
  KX.tabs($("tabs"), [["fix", "What to fix"], ["time", "Time"], ["talk", "Exchanges"], ["ranks", "Ranks"], ["notes", "Keep in mind"]], details, "job.tab");
  (async () => {
    let s;
    try { s = await call("state"); } catch (e) { bad(e); return; }
    const p = new URLSearchParams(location.hash.slice(1)), path = p.get("path");
    $("pick").replaceChildren(...(path ? [h("option", { value: "" }, "This job")] : []), ...s.examples.map((x) => h("option", { value: x.id }, x.title)));
    $("pick").addEventListener("change", (e) => open(e.target.value ? { example: e.target.value } : { path }));
    const want = s.examples.find((x) => x.id === p.get("example")) || s.examples[0];
    if (path) open({ path }); else if (want) { $("pick").value = want.id; open({ example: want.id }); }
    else $("say").replaceChildren(h("p", { class: "empty" }, "Make a job from a folder of recordings:"), command(MAKE));
  })();
})();
