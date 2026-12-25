/* timeline.js: every place (an SM, a core, a thread) as a row over time, down to one wait and what probably ended it. */
"use strict";
(() => {
  const { $, h, call, store, tip } = KX;
  const WORK = 0, WAIT = 1, GAP = 2, SIX = 6;          // a piece is six numbers: start, end, stage, state, worker, its number in that worker
  const LABEL = 118, RULER = 24, STATE = ["working", "waiting", "between stages"];
  let T = null, rows = [], tall = 0, from = 0, to = 1, picked = null, hover = null, focus = -1, showChain = false, order = "name", tab = "stages", colours = [], lined = [], ink = {}, queued = false, stripes = {};
  const plot = $("plot"), map = $("map"), host = $("scroll"), g = plot.getContext("2d"), m = map.getContext("2d");
  const span = (ns) => { for (const [u, one] of [["s", 1e9], ["ms", 1e6], ["µs", 1e3]]) if (ns >= one) return +(ns / one).toPrecision(ns / one >= 100 ? 4 : 3) + " " + u; return +ns.toPrecision(3) + " ns"; };
  const part = (x) => (x > 0 && x < 0.001 ? "<0.1%" : (100 * x).toFixed(x < 0.0995 ? 1 : 0) + "%");
  const saves = (s) => (!s ? "–" : Math.round(100 * s.low) === Math.round(100 * s.high) ? Math.round(100 * s.low) + "%" : `${Math.round(100 * s.low)}–${Math.round(100 * s.high)}%`);
  const plural = (n, w) => (n === 1 ? w : /s$/.test(w) ? w + "es" : w + "s"), worker = (i) => T.workers[i], stage = (i) => (i < 0 ? "no stage" : T.stages[i].name);
  const alone = () => T.workers.length === T.places.length;
  const whose = (i) => (alone() || worker(i).name === worker(i).place ? worker(i).place : `${worker(i).name} on ${worker(i).place}`);

  /* colours: the eight stages with the most time have their own. The next eight have the same with a thin line along them, and only what is left shares grey */
  function paint() {
    const css = getComputedStyle(document.documentElement), v = (n) => css.getPropertyValue(n).trim();
    ink = { fg: v("--fg"), muted: v("--muted"), bg: v("--bg"), panel: v("--panel"), border: v("--border"), gap: v("--gap"), accent: v("--accent"), warn: v("--warn"), grid: v("--grid"), sans: v("--sans") || "sans-serif", all: Array.from({ length: 9 }, (_, i) => v("--c" + i)) };
    stripes = {};
    if (!T) return;
    const near = (i) => Math.round(T.stages[i].share * 1000), leaf = T.stages.map((_, i) => i).sort((a, b) => near(b) - near(a) || a - b).filter((i) => !T.stages.some((s) => s.parent === i && s.share > 0.9 * T.stages[i].share));
    const big = leaf.slice(0, 16), at = T.stages.map((_, i) => big.indexOf(i));
    colours = at.map((k) => ink.all[k < 0 ? 8 : k % 8]); lined = at.map((k) => k >= 8);
  }
  const colour = (s) => (s < 0 ? ink.gap : colours[s]);
  function striped(c) {
    if (stripes[c]) return stripes[c];
    const k = devicePixelRatio, n = Math.round(6 * k), box = document.createElement("canvas"), x = box.getContext("2d");
    box.width = box.height = n;
    x.globalAlpha = 0.16; x.fillStyle = c; x.fillRect(0, 0, n, n); x.globalAlpha = 0.85; x.strokeStyle = c; x.lineWidth = 1.2 * k;
    x.beginPath(); for (const d of [-n, 0, n]) { x.moveTo(d, n); x.lineTo(d + n, 0); } x.stroke();
    const p = g.createPattern(box, "repeat");
    p.setTransform(new DOMMatrix().scale(1 / k));
    return (stripes[c] = p);
  }
  const lit = (s) => { for (let i = s; i != null && i >= 0; i = T.stages[i].parent) if (i === focus) return true; return focus < 0; };

  function layout() {
    const by = { name: () => 0, last: (a, b) => b.last - a.last, wait: (a, b) => b.wait - a.wait, work: (a, b) => b.work - a.work }[order];
    let y = RULER;
    rows = [...T.places].sort(by).map((p) => {
      const n = p.lanes.length, each = p.open ? 18 : n === 1 ? 20 : Math.max(3, Math.min(10, 30 / n)), r = { p, y: y + 3, each, tall: each * n };
      y += r.tall + 6;
      return r;
    });
    tall = y + 6;
    $("tall").style.height = tall + "px";
    later();
  }
  const wide = () => host.clientWidth, X = (t) => LABEL + ((t - from) / (to - from)) * (wide() - LABEL - 8), when = (x) => from + ((x - LABEL) / (wide() - LABEL - 8)) * (to - from);
  /* the first piece of a lane that ends after t */
  function first(lane, t) { let a = 0, b = lane.length / SIX; while (a < b) { const k = (a + b) >> 1; if (lane[k * SIX + 1] > t) b = k; else a = k + 1; } return a; }

  function later() { if (!queued) { queued = true; requestAnimationFrame(() => { queued = false; draw(); }); } }
  function fitCanvas(c, x, w, t) { const k = devicePixelRatio; if (c.width !== Math.round(w * k) || c.height !== Math.round(t * k)) { c.width = Math.round(w * k); c.height = Math.round(t * k); c.style.width = w + "px"; c.style.height = t + "px"; } x.setTransform(k, 0, 0, k, 0, 0); }

  function ticks() {
    const want = (to - from) / Math.max(3, (wide() - LABEL) / 110), ten = 10 ** Math.floor(Math.log10(want)), step = [1, 2, 5, 10].map((k) => k * ten).find((s) => s >= want), out = [];
    for (let t = Math.ceil(from / step) * step; t <= to; t += step) out.push(t);
    return out;
  }
  function lane(l, y, tallness) {
    const right = wide() - 8;
    let i = first(l, from), px = -1, sums = null;                 // pieces under a pixel wide are added up, and the pixel gets the one with the most time
    const flush = () => {
      if (!sums) return;
      let best = null;
      for (const s of sums.values()) if (!best || s.t > best.t) best = s;
      bar(px, 1, best.stage, best.state, y, tallness);
      sums = null;
    };
    for (; i * SIX < l.length; i++) {
      const o = i * SIX, a = Math.max(LABEL, X(l[o])), b = Math.min(right, X(l[o + 1]));
      if (a >= right) break;
      if (b - a < 1) {
        const at = Math.floor(a);
        if (at !== px) { flush(); px = at; }
        sums = sums || new Map();
        const key = l[o + 2] * 4 + l[o + 3], s = sums.get(key) || { t: 0, stage: l[o + 2], state: l[o + 3] };
        s.t += b - a; sums.set(key, s);
        continue;
      }
      flush(); px = -1;
      bar(a, b - a, l[o + 2], l[o + 3], y, tallness, l[o] < from ? false : b - a > 3);
      if (tallness >= 14 && b - a > 34 && l[o + 3] !== GAP) {
        const said = l[o + 3] === WAIT ? "wait" : stage(l[o + 2]);
        g.font = `600 11px ${ink.sans}`;
        const room = b - a - 10, full = g.measureText(said).width;
        const text = full <= room ? said : said.slice(0, Math.floor((said.length * room) / full) - 1) + "…";
        if (text === said || (text.length > 3 && l[o + 3] === WORK)) { g.globalAlpha = lit(l[o + 2]) ? 1 : 0.3; if (l[o + 3] === WAIT) { const w = g.measureText(text).width; g.fillStyle = ink.bg; g.fillRect(a + 3, y + 2, w + 5, tallness - 4); } g.fillStyle = l[o + 3] === WAIT ? ink.fg : dark(colour(l[o + 2])) ? "#fff" : "#111"; g.fillText(text, a + 5, y + tallness / 2 + 4); g.globalAlpha = 1; }
      }
    }
    flush();
  }
  const dark = (c) => { const n = parseInt(c.slice(1), 16), f = (v) => ((v /= 255) <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4); return 0.2126 * f(n >> 16) + 0.7152 * f((n >> 8) & 255) + 0.0722 * f(n & 255) < 0.183; };
  function bar(x, w, s, state, y, t, split) {
    g.globalAlpha = lit(s) ? 1 : 0.13;
    if (state === GAP || s < 0) { g.fillStyle = ink.gap; g.fillRect(x, y + t / 2 - 0.75, w, 1.5); }
    else { g.fillStyle = state === WAIT ? striped(colour(s)) : colour(s); g.fillRect(x, y, split ? w - 1 : w, t > 5 ? t - 1 : t - 0.5); if (lined[s] && t > 5) { g.fillStyle = ink.bg; g.fillRect(x, y + t - 5, split ? w - 1 : w, 1.5); } }
    g.globalAlpha = 1;
  }
  function placeOf(w) {                                       // where a worker's lane is drawn
    for (const r of rows) { if (r.p.name !== worker(w).place) continue; const n = r.p.at.get(w); return { y: r.y + n * r.each, t: r.each, row: r }; }
    return null;
  }
  function draw() {
    if (!T) return;
    const w = wide(), t = host.clientHeight, top = host.scrollTop;
    fitCanvas(plot, g, w, t);
    g.clearRect(0, 0, w, t);
    g.save(); g.translate(0, -top);
    const marks = ticks();
    g.strokeStyle = ink.grid; g.lineWidth = 1; g.beginPath();
    for (const x of marks) { g.moveTo(Math.round(X(x)) + 0.5, top + RULER); g.lineTo(Math.round(X(x)) + 0.5, top + t); }
    g.stroke();
    for (const r of rows) {
      if (r.y + r.tall < top || r.y > top + t) continue;
      r.p.lanes.forEach((l, i) => lane(l, r.y + i * r.each, r.each));
      g.font = `500 12px ${ink.sans}`; g.fillStyle = ink.fg; g.textAlign = "right";
      const more = r.p.lanes.length > 1 ? (r.p.open ? "▾ " : "▸ ") : "", name = more + r.p.name;
      g.save(); g.beginPath(); g.rect(0, r.y - 3, LABEL - 6, r.tall + 6); g.clip();
      g.fillText(g.measureText(name).width > LABEL - 14 ? more + "…" + r.p.name.slice(-13) : name, LABEL - 10, r.y + Math.min(r.tall / 2, 60) + 4); g.restore(); g.textAlign = "left";
      if (r.p.open) { g.strokeStyle = ink.border; g.beginPath(); g.moveTo(0, r.y + r.tall + 3); g.lineTo(w, r.y + r.tall + 3); g.stroke(); }
    }
    g.save(); g.beginPath(); g.rect(LABEL, top + RULER, w - LABEL, t); g.clip();
    if (showChain && T.chain) chainOver();
    if (picked) {
      box(picked, ink.fg, 2);
      if (picked.wait && picked.wait.by.length) for (const b of picked.wait.by) { box(b, ink.accent, 2); link(b.worker, b.end, picked.worker, picked.wait.at, ink.accent); }
    }
    if (hover && !(picked && hover.worker === picked.worker && hover.piece === picked.piece)) box(hover, ink.muted, 1);
    g.restore();
    if (drag && drag.b != null) { const a = X(Math.min(drag.a, drag.b)), b = X(Math.max(drag.a, drag.b)); g.fillStyle = ink.accent; g.globalAlpha = 0.18; g.fillRect(a, top + RULER, b - a, t); g.globalAlpha = 1; label(span(Math.abs(drag.b - drag.a)), (a + b) / 2, top + RULER + 14); }
    g.fillStyle = ink.panel; g.fillRect(0, top, w, RULER); g.fillStyle = ink.border; g.fillRect(0, top + RULER - 1, w, 1);
    g.font = `11px ${ink.sans}`; g.fillStyle = ink.muted; g.textAlign = "center";
    for (const x of marks) if (X(x) > LABEL - 1 && X(x) < w - 24) g.fillText(x === 0 ? "0" : exact(x, marks[1] - marks[0]), X(x), top + 16);
    g.textAlign = "left"; g.fillText(T.aligned ? "" : "own clocks", 8, top + 16);
    g.restore();
    overview();
    $("range").textContent = from <= 0 && to >= T.ns ? `Whole run, ${span(T.ns)}` : `Showing ${span(to - from)} from ${span(Math.max(0, from))}`;
  }
  const exact = (t, step) => { const [u, one] = T.ns >= 1e9 ? ["s", 1e9] : T.ns >= 1e6 ? ["ms", 1e6] : T.ns >= 1e4 ? ["µs", 1e3] : ["ns", 1]; return (t / one).toFixed(Math.max(0, Math.min(6, -Math.floor(Math.log10(step / one) + 1e-9)))) + " " + u; };
  function label(text, x, y) { g.font = `600 11.5px ${ink.sans}`; const w = g.measureText(text).width; g.fillStyle = ink.panel; g.fillRect(x - w / 2 - 5, y - 11, w + 10, 16); g.fillStyle = ink.fg; g.fillText(text, x - w / 2, y + 1); }
  function box(p, c, k) { const at = placeOf(p.worker); if (!at) return; const a = X(p.start), b = X(p.end); g.strokeStyle = c; g.lineWidth = k; g.strokeRect(a - 0.5, at.y - 1, Math.max(3, b - a), at.t + 1); }
  function link(w1, t1, w2, t2, c) {
    const a = placeOf(w1), b = placeOf(w2);
    if (!a || !b) return;
    const y1 = a.y + a.t / 2, y2 = b.y + b.t / 2, x1 = X(t1), x2 = X(t2);
    g.strokeStyle = c; g.lineWidth = 1.5; g.beginPath(); g.moveTo(x1, y1); g.lineTo(x2, y2); g.stroke();
    g.fillStyle = c; g.beginPath(); g.arc(x1, y1, 2.5, 0, 7); g.fill();
  }
  function chainOver() {
    let last = null;
    for (const [w, a, b, , state, by] of T.chain.steps) {
      if (last && last[0] !== w) link(last[0], last[2], w, a, ink.fg);
      last = [w, a, b];
      if (b < from || a > to) continue;
      box({ worker: w, start: a, end: b }, state === WORK ? ink.fg : ink.warn, 1.5);
    }
  }
  /* the strip at the top: how many places were working at each moment, and which part is shown */
  function overview() {
    const w = wide(), t = 34;
    fitCanvas(map, m, w, t);
    m.clearRect(0, 0, w, t);
    const x = (v) => LABEL + (v / T.ns) * (w - LABEL - 8), n = T.busy.length;
    m.fillStyle = ink.all[0]; m.globalAlpha = 0.55;
    T.busy.forEach((v, i) => m.fillRect(x((i * T.ns) / n), t - 3 - v * (t - 8), (w - LABEL - 8) / n + 0.5, v * (t - 8)));
    m.globalAlpha = 1; m.font = `11px ${ink.sans}`; m.fillStyle = ink.muted; m.textAlign = "right"; m.fillText("At work", LABEL - 10, 21);
    m.fillStyle = ink.bg; m.globalAlpha = 0.65; m.fillRect(LABEL, 0, x(from) - LABEL, t); m.fillRect(x(to), 0, w - x(to), t); m.globalAlpha = 1;
    m.strokeStyle = ink.accent; m.lineWidth = 1.5; m.strokeRect(x(from), 1, Math.max(3, x(to) - x(from)), t - 3);
  }
  /* the share of the lanes at work in each of 400 slices of the run */
  function busy() {
    const n = 400, out = new Float64Array(n), each = T.ns / n;
    let lanes = 0;
    for (const p of T.places) for (const l of p.lanes) {
      lanes++;
      for (let o = 0; o < l.length; o += SIX) if (l[o + 3] === WORK) for (let i = Math.floor(l[o] / each); i < n && i * each < l[o + 1]; i++) out[i] += Math.max(0, Math.min(l[o + 1], (i + 1) * each) - Math.max(l[o], i * each)) / each;
    }
    return Array.from(out, (v) => Math.min(1, v / (lanes || 1)));
  }

  function view(a, b, quiet) {
    const least = Math.max(T.ns * 1e-7, 0.5), size = Math.min(T.ns, Math.max(least, b - a));
    a = Math.max(0, Math.min(T.ns - size, a + (b - a - size) / 2));
    from = a; to = a + size;
    later();
    if (!quiet) { clearTimeout(view.wait); view.wait = setTimeout(() => { address(); if (tab === "stages") panel(); }, 200); }
  }
  const zoom = (k, at = (from + to) / 2) => view(at - (at - from) * k, at + (to - at) * k), pan = (k) => { const d = (to - from) * k, a = Math.max(0, Math.min(T.ns - (to - from), from + d)); view(a, a + to - from); };
  const whole = () => view(0, T.ns);
  function showPiece(p, close) {
    const at = placeOf(p.worker);
    if (close) { const half = Math.max(p.end - p.start, T.ns * 1e-5); view(p.start - half * 0.6, p.end + half * 0.6); }
    else if (p.end < from || p.start > to) { const s = (to - from) / 2, c = (p.start + p.end) / 2; view(c - s, c + s); }
    if (at && (at.y < host.scrollTop + RULER || at.y + at.t > host.scrollTop + host.clientHeight)) host.scrollTop = at.y - host.clientHeight / 2;
  }
  function find(w, piece) {
    for (const l of T.places.find((p) => p.name === worker(w).place).lanes) for (let o = 0; o < l.length; o += SIX) if (l[o + 4] === w && l[o + 5] === piece) return asPiece(l, o);
    return null;
  }
  const asPiece = (l, o) => ({ start: l[o], end: l[o + 1], stage: l[o + 2], state: l[o + 3], worker: l[o + 4], piece: l[o + 5], lane: l, o });
  async function pick(p, close) {
    picked = p;
    if (p) showPiece(p, close);
    detail(); later();
    if (p && p.state === WAIT && !p.wait) {
      const id = T.id;
      try { p.wait = await call("wait", { id, worker: p.worker, piece: p.piece }); } catch (err) { p.failed = err.message; }
      if (picked === p) { detail(); later(); }
    }
  }
  function under(e) {
    const r = plot.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top + host.scrollTop, row = e.clientY - r.top > RULER && rows.find((k) => y >= k.y - 2 && y <= k.y + k.tall + 2);
    if (!row) return { x };
    const l = row.p.lanes[Math.max(0, Math.min(row.p.lanes.length - 1, Math.floor((y - row.y) / row.each)))], t = when(x), i = first(l, t), o = i * SIX;
    if (x < LABEL) return { x, row };
    if (o < l.length && l[o] <= t) return { x, row, piece: asPiece(l, o) };
    const near = [i - 1, i].filter((k) => k >= 0 && k * SIX < l.length).map((k) => asPiece(l, k * SIX)).find((p) => Math.min(Math.abs(X(p.start) - x), Math.abs(X(p.end) - x)) < 3);
    return { x, row, piece: near };
  }

  const go = (p, text) => h("button", { class: "link", onclick: () => { const f = find(p.worker, p.piece); if (f) pick(f); } }, text);
  function detail() {
    const p = picked, out = $("picked");
    if (!p) return out.replaceChildren(h("h2", {}, "Nothing chosen"), h("p", { class: "muted" }, "Click a piece of the timeline to see how long it took, and for a wait, what probably ended it. Drag across it to zoom in."));
    const s = p.stage >= 0 ? T.stages[p.stage] : null, long = p.end - p.start, facts = [["Took", `${span(long)}, ${part(long / T.ns)} of the run`], ["When", `${span(p.start)} to ${span(p.end)}`], [T.kind[0].toUpperCase() + T.kind.slice(1), whose(p.worker)]];
    if (p.state === WORK && s && s.count > 1 && s.longest) facts.push(["The others", `${s.count.toLocaleString("en-US")} pieces of ${s.name}: half take ${span(s.median)} or less, the longest ${span(s.longest.ns)}`]);
    if (p.state === WAIT) {
      const w = p.wait;
      facts.push(["Ended by", p.failed ? p.failed : !w ? "Looking…" : !T.aligned ? "Can't be told: every row here counts from its own start." : !T.complete && !T.linked ? `Can't be told: this may not hold every ${T.kind} of the run, so the one that ended it could be missing.` : !w.by.length ? `Can't be told: no other ${T.kind} finished anything during this wait.` :
        [...w.by.map((b, i) => [i ? h("br") : null, go(b, `${b.stage || "work"} on ${whose(b.worker)}`)]).flat(), w.others ? ` and ${w.others} more at the same moment` : "",
          h("div", { class: "muted" }, `Probably. It is the last work that finished before the wait ended, ${p.end - w.at < 0.5 ? "at the same moment" : span(p.end - w.at) + " earlier"}. The file doesn't say.`)]]);
    }
    out.replaceChildren(h("h2", {}, p.state === WAIT ? `Waiting in ${stage(p.stage)}` : p.state === GAP || !s ? "Between stages" : s.name), h("dl", {}, facts.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("div", { class: "row" }, h("button", { class: "btn", onclick: () => pick(p, true) }, "Zoom to it"), h("button", { class: "btn", onclick: () => step(-1) }, "Previous"), h("button", { class: "btn", onclick: () => step(1) }, "Next")));
  }
  function step(d) { if (!picked) return; const o = picked.o + d * SIX; if (o >= 0 && o < picked.lane.length) pick(asPiece(picked.lane, o)); }

  const row = (on, act, ...cells) => h("tr", { tabindex: 0, class: on ? "on" : "", onclick: act, onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); act(); } } }, cells.map((c) => h("td", {}, c)));
  const table = (heads, body, extra = "") => h("div", { class: "wrap" }, h("table", { class: "t " + extra }, h("thead", {}, h("tr", {}, heads.map((x) => h("th", { scope: "col" }, x)))), h("tbody", {}, body)));
  const sw = (i, state) => h("i", { class: "sw" + (state === WAIT ? " wait" : state === GAP ? " gap" : ""), style: state ? "" : `background:${lined[i] ? `linear-gradient(${colour(i)} 0 6px, var(--bg) 6px 8px, ${colour(i)} 8px)` : colour(i)}` });
  function inView() {
    const got = new Map(); let all = 0;
    for (const p of T.places) for (const l of p.lanes) for (let i = first(l, from); i * SIX < l.length && l[i * SIX] < to; i++) {
      const o = i * SIX, d = Math.min(to, l[o + 1]) - Math.max(from, l[o]);
      all += d;
      for (let s = l[o + 2]; s != null && s >= 0; s = T.stages[s].parent) got.set(s, (got.get(s) || 0) + d);
    }
    return (i) => (all ? (got.get(i) || 0) / all : 0);
  }
  const highlight = (i) => { focus = focus === i ? -1 : i; legend(); panel(); later(); };
  function panel() {
    const out = $("out");
    if (tab === "stages") {
      const near = to - from < T.ns * 0.999 ? inView() : null, depth = (i) => (T.stages[i].parent == null ? 0 : 1 + depth(T.stages[i].parent));
      out.replaceChildren(T.stages.length ? table(["Stage", "Working", ...(near ? ["In view"] : []), "Others waited for it", "If twice as fast"], T.stages.map((s, i) => row(focus === i, () => highlight(i),
        [h("span", { style: `padding-left:${depth(i) * 14}px` }), sw(i, WORK), s.name], part(s.work), ...(near ? [part(near(i))] : []), s.held ? part(s.held) : "–", s.saves ? "saves " + saves(s.saves) : "–"))) : h("p", { class: "note" }, "This file names no stages."),
      h("p", { class: "note" }, (T.lived ? `Shares are of the time the ${T.places.length} ${plural(T.places.length, T.place)} lived, so one that ended early doesn't count as idle. ` : `Shares are of the whole run, averaged over ${T.places.length} ${plural(T.places.length, T.place)}. `) + (T.stages.some((s) => s.held) ? `A wait counts for the stage that kept the others waiting, not for the one they waited in. ` : "") + (near ? "In view is the share of what is shown now. " : "") + (T.stages.some((s) => s.saves) ? "What a faster stage would save is modelled by replaying the run, not measured." : "What a faster stage would save can't be worked out for this file.")));
    } else if (tab === "waits") {
      const held = T.blockers.length ? [table(["What the others waited for", "Took", "Held up"], T.blockers.map((b) => row(picked && picked.worker === b.worker && picked.piece === b.piece, () => { const p = find(b.worker, b.piece); if (p) { pick(p, true); panel(); } },
        [h("b", {}, b.stage || "work"), h("div", { class: "muted" }, whose(b.worker))], [span(b.end - b.start), h("div", { class: "muted" }, "median " + span(b.median))], [span(b.held), h("div", { class: "muted" }, `in ${b.waits.toLocaleString("en-US")} wait${b.waits === 1 ? "" : "s"}`)])), "left"),
        h("p", { class: "note" }, "Held up is the waiting of all the others added up, so it can be longer than the run. Who ended a wait is worked out from the times.")] : [];
      out.replaceChildren(...held, T.waits.length ? table(["Longest waits", "Took", "Probably ended by"], T.waits.map((w) => row(picked && picked.worker === w.worker && picked.piece === w.piece, () => { const p = find(w.worker, w.piece); if (p) { p.wait = w; pick(p, true); panel(); } },
        [h("b", {}, whose(w.worker)), h("div", { class: "muted" }, "in " + (w.stage || "no stage"))], span(w.end - w.start), w.by.length ? [whose(w.by[0].worker), h("div", { class: "muted" }, (w.by[0].stage || "work") + (w.by.length + w.others > 1 ? `, and ${w.by.length + w.others - 1} more` : ""))] : "Can't be told")), "left")
        : h("p", { class: "note" }, "This file marks no waits. A tool that records them shows here which ones were longest."));
    } else if (tab === "chain") {
      out.replaceChildren(...(T.chain ? [h("p", { class: "note" }, T.linked ? "Follow the run back from its end: from each kernel or copy to the one it had to wait for, or to the call that started it, and on through what that thread did. What is on this chain set the run's length, and making anything else faster would save little. The file links each call to the work it started; where a wait has no link, the last thing that ended before it is taken." : "Follow the run back from its end: at each wait, go on to the work that probably ended it. What is on this chain set the run's length, and making anything else faster would save little. Worked out from the times, not recorded."),
        table(["On the chain", "Took", "Of the run"], T.chain.by.slice(0, 14).map((r) => { const i = T.stages.findIndex((s) => s.name === r.stage); return h("tr", {}, h("td", {}, sw(i, r.state === "work" ? WORK : r.state === "wait" ? WAIT : GAP), r.state === "work" ? r.stage : r.state === "wait" ? "waiting in " + r.stage : r.state === "before" ? "before the first stage" : "between stages"), h("td", {}, span(r.ns)), h("td", {}, part(r.share))); })),
        table(["Step", "What", "Took"], T.chain.steps.slice(0, 400).map(([w, a, b, s, state, by]) => row(false, () => { showChain = true; chainButton(); showPiece({ worker: w, start: a, end: b }, true); },
          span(a), [state === WORK ? stage(s) : STATE[state] + (s >= 0 ? " in " + stage(s) : ""), h("div", { class: "muted" }, whose(w))], span(b - a))), "left steps"), T.chain.steps.length > 400 ? h("p", { class: "note" }, `The first 400 of ${T.chain.steps.length.toLocaleString("en-US")} steps.`) : ""]
        : [h("p", { class: "note" }, T.answer + " Without that, the waits can't be followed back.")]));
    } else if (tab === "places") {
      out.replaceChildren(table([T.place, "Working", "Waiting", "Idle", "Finished"], rows.map((r) => row(false, () => { host.scrollTop = r.y - 60; if (r.p.lanes.length > 1) { r.p.open = !r.p.open; layout(); } }, r.p.name, part(r.p.work), part(r.p.wait), part(r.p.gap), span(r.p.last)))),
        h("p", { class: "note" }, `Waiting counts only the time when no ${T.kind} of the ${T.place} was working.`));
    } else out.replaceChildren(h("ul", {}, T.caveats.map((c) => h("li", {}, c))));
  }
  function legend() {
    const used = T.stages.map((s, i) => [s, i]).filter(([, i]) => T.drawn.has(i));
    $("legend").replaceChildren(...used.slice(0, 40).map(([s, i]) => h("button", { "aria-pressed": String(focus === i), title: "Show only this stage", onclick: () => highlight(i) }, sw(i, WORK), s.name)),
      ...(T.waits.length ? [h("span", {}, sw(0, WAIT), "Waiting")] : []), h("span", {}, sw(0, GAP), "Between stages"));
  }
  const chainButton = () => { $("chain").setAttribute("aria-pressed", String(showChain)); later(); };
  const toggleChain = () => { if (T && T.chain) { showChain = !showChain; chainButton(); } };

  function address() { if (!T) return; const q = new URLSearchParams(T.link); if (from > 0 || to < T.ns) q.set("t", `${from.toFixed(1)}-${to.toFixed(1)}`); history.replaceState(null, "", "#" + q); }
  async function open(body, link) {
    $("busy").hidden = false;
    try {
      const got = await call("open", body);
      const q = new URLSearchParams(link || { open: got.id });
      T = { ...got, link: Object.fromEntries([...q].filter(([k]) => k !== "t")) };
      T.drawn = new Set();
      for (const p of T.places) { p.at = new Map(); p.lanes.forEach((l, i) => { for (let o = 0; o < l.length; o += SIX) { p.at.set(l[o + 4], i); T.drawn.add(l[o + 2]); } }); }
      T.busy = busy(); picked = hover = null; focus = -1; showChain = false;
      const t = /^([\d.]+)-([\d.]+)$/.exec(q.get("t") || "");
      from = 0; to = T.ns;
      $("tools").hidden = false; $("chain").disabled = !T.chain; $("chain").title = T.chain ? "Outline the chain of work that set the run's length (C)" : T.answer;
      const who = [T.tool === T.machine ? "" : T.tool, T.machine, T.detail].filter(Boolean).join(", "), many = (n, w) => `${n.toLocaleString("en-US")} ${plural(n, w)}`;
      $("say").replaceChildren(h("p", { class: "lead" }, T.answer), T.untried ? h("p", { class: "warnline" }, T.untried) : "", h("p", { class: "muted" }, T.made ? h("span", { class: "madeup" }, "Made up, to show the page. ") : null, `${T.title}. ${who}. ${many(T.places.length, T.place)}` + (alone() ? "" : `, ${many(T.workers.length, T.kind)}`) + (T.runs.length > 1 ? `. The middle one of ${T.runs.length} runs, which took ${span(Math.min(...T.runs))} to ${span(Math.max(...T.runs))}` : "") + "."),
        ...(T.closer || []).map((c) => h("p", { class: "muted" }, h("a", { href: c.page }, "Look inside a launch"), ` ${c.text}.`)),
        T.aligned ? "" : h("p", { class: "warnline" }, `Each row starts at its own zero, because this file doesn't line the ${plural(2, T.place)} up. Compare lengths between rows, not positions.`));
      document.title = `${T.title} · Timeline`;
      paint(); layout(); legend(); detail(); chainButton(); panel(); host.scrollTop = 0;
      if (t) view(+t[1], +t[2], true);
      address(); choices();
    } catch (err) { if (T) { $("say").prepend(h("p", { class: "error" }, err.message)); setTimeout(() => { const e = $("say").querySelector(".error"); if (e) e.remove(); }, 9000); } else $("say").replaceChildren(h("p", { class: "error" }, err.message)); }
    $("busy").hidden = true;
  }
  let S = { examples: [], records: [] };
  /* a saved answer's name: what ran, where, how long and when; to the second where two would read alike */
  function saved(r) {
    const say = (r, more) => `${r.file}${r.function ? ":" + r.function : ""} on ${r.target}, ${r.ns ? span(r.ns) + ", " : ""}${new Date(r.when * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", ...more })}`;
    return say(r, S.records.some((x) => x !== r && say(x) === say(r)) ? { second: "2-digit" } : {});
  }
  function choices() {
    const now = T ? new URLSearchParams(T.link).toString() : "", o = (v, text) => h("option", { value: v, selected: v === now }, text);
    const known = [...S.examples.map((e) => "example=" + e.id), ...S.records.map((r) => "record=" + r.id)].includes(now);
    $("pick").replaceChildren(...(T && !known ? [o(now, T.title)] : []), h("optgroup", { label: "Examples" }, S.examples.map((e) => o("example=" + e.id, e.title + (e.made ? " (made up)" : " (real)")))),
      ...(S.records.length ? [h("optgroup", { label: "Your saved answers" }, S.records.map((r) => o("record=" + r.id, saved(r))))] : []));
  }
  const follow = (q) => open(q.get("open") ? { id: q.get("open") } : q.get("record") ? { record: q.get("record") } : { example: q.get("example") || "layers" }, q.get("open") || q.get("record") ? q : { example: q.get("example") || "layers", ...(q.get("t") ? { t: q.get("t") } : {}) });
  async function files(list) {
    if (!list.length) return;
    $("busy").hidden = false;
    const read = (f) => new Promise((yes, no) => { const r = new FileReader(); r.onload = () => yes({ name: f.name, data: r.result.slice(r.result.indexOf(",") + 1) }); r.onerror = () => no(r.error); r.readAsDataURL(f); });
    await open({ files: await Promise.all([...list].map(read)) });
  }

  /* pointer: drag to zoom, click to choose, wheel to move and with ⌘ or a pinch to zoom */
  let drag = null;
  plot.addEventListener("pointerdown", (e) => { if (!T || e.button) return; const u = under(e); host.focus({ preventScroll: true }); if (u.x < LABEL) { if (u.row && u.row.p.lanes.length > 1) { u.row.p.open = !u.row.p.open; layout(); } return; } drag = { a: when(u.x), x: e.clientX, b: null, on: u.piece }; plot.setPointerCapture(e.pointerId); });
  plot.addEventListener("pointermove", (e) => {
    if (!T) return;
    if (drag) { if (Math.abs(e.clientX - drag.x) > 4 || drag.b != null) { drag.b = Math.max(from, Math.min(to, when(e.clientX - plot.getBoundingClientRect().left))); tip(e); later(); } return; }
    const u = under(e), was = hover;
    hover = u.piece || null;
    plot.classList.toggle("point", !!hover || !!(u.row && u.x < LABEL && u.row.p.lanes.length > 1));
    tip(e, hover ? `${hover.state === WAIT ? "Waiting in " + stage(hover.stage) : hover.state === GAP ? "Between stages" : stage(hover.stage)}, ${span(hover.end - hover.start)}. ${whose(hover.worker)}, from ${span(hover.start)}` : "");
    if (!was !== !hover || (was && (was.o !== hover.o || was.lane !== hover.lane))) later();
  });
  plot.addEventListener("pointerup", () => { if (!drag) return; const d = drag; drag = null; if (d.b != null) view(Math.min(d.a, d.b), Math.max(d.a, d.b)); else pick(d.on || null); });
  plot.addEventListener("pointercancel", () => { drag = null; later(); });
  plot.addEventListener("pointerleave", (e) => { hover = null; tip(e); later(); });
  plot.addEventListener("dblclick", (e) => { const u = under(e); if (u.piece) pick(u.piece, true); });
  host.addEventListener("wheel", (e) => {
    if (!T) return;
    if (e.ctrlKey || e.metaKey) { e.preventDefault(); zoom(Math.exp(Math.max(-60, Math.min(60, e.deltaY)) * 0.01), when(Math.max(LABEL, e.clientX - plot.getBoundingClientRect().left))); }
    else if (e.shiftKey || Math.abs(e.deltaX) > Math.abs(e.deltaY)) { e.preventDefault(); pan((e.deltaX || e.deltaY) / wide()); }
  }, { passive: false });
  host.addEventListener("scroll", later);
  map.addEventListener("pointerdown", (e) => {
    if (!T) return;
    const box = map.getBoundingClientRect(), at = (v) => ((v.clientX - box.left - LABEL) / (box.width - LABEL - 8)) * T.ns, t = at(e), size = to - from, off = t >= from && t <= to ? t - from : size / 2, move = (v) => { const a = Math.max(0, Math.min(T.ns - size, at(v) - off)); view(a, a + size); };
    map.setPointerCapture(e.pointerId); move(e);
    map.addEventListener("pointermove", move);
    for (const x of ["pointerup", "pointercancel"]) map.addEventListener(x, () => map.removeEventListener("pointermove", move), { once: true });
  });
  document.addEventListener("dragover", (e) => { e.preventDefault(); document.body.classList.add("drop"); });
  document.addEventListener("dragleave", (e) => { if (!e.relatedTarget) document.body.classList.remove("drop"); });
  document.addEventListener("drop", (e) => { e.preventDefault(); document.body.classList.remove("drop"); files(e.dataTransfer.files); });

  function help() {
    $("about").className = "help";
    $("about").replaceChildren(h("h2", {}, "Timeline"), h("p", {}, "Each row is one SM, core or thread, from the start of the run to its end. Solid is work, striped is waiting, and a thin line is time between stages."),
      h("dl", {}, [["Drag across", "Zoom to that part"], ["W, S or ⌘ scroll", "Zoom in and out"], ["A, D or shift scroll", "Move along"], ["0", "The whole run"], ["Click", "Choose a piece, and see what ended a wait"], ["[ and ]", "The piece before and after"], ["Enter", "Zoom to the chosen piece"], ["C", "Show what set the run's length"]].flatMap(([a, b]) => [h("dt", {}, a), h("dd", {}, b)])),
      h("h3", {}, "What it opens"), h("p", {}, "Megakernels' .mkprof, Helion's timeline, Intra-Kernel Profiler's trace (choose its _summary.json with it), PyTorch's profiler, Nsight Systems' SQLite export, any other Chrome trace, and any saved answer that kept its times. A file you open is read on this computer and sent nowhere."),
      h("p", { style: "margin-top:12px" }, h("button", { class: "btn", onclick: () => $("about").close() }, "Close")));
    $("about").showModal();
  }
  $("fit").addEventListener("click", whole); $("less").addEventListener("click", () => zoom(1.6)); $("more").addEventListener("click", () => zoom(0.625));
  $("chain").addEventListener("click", toggleChain); $("help").addEventListener("click", help);
  $("order").addEventListener("change", () => { order = $("order").value; layout(); panel(); });
  $("pick").addEventListener("change", () => follow(new URLSearchParams($("pick").value)));
  $("open").addEventListener("click", () => $("file").click());
  $("file").addEventListener("change", () => { files($("file").files).catch((err) => { $("busy").hidden = true; $("say").prepend(h("p", { class: "error" }, String(err))); }); $("file").value = ""; });
  const has = (f) => () => { if (T) f(); };
  const palette = KX.palette(() => [["Open a file", () => $("file").click()], ["Whole run", has(whole), "0"], ["What set the run's length", has(toggleChain), "C"], ["Go to the longest wait", has(() => { const w = T.waits[0]; if (w) pick(find(w.worker, w.piece), true); })], ...S.examples.map((e) => ["Example: " + e.title, () => follow(new URLSearchParams("example=" + e.id))]), ["Switch light and dark", KX.flip], ["Help", help, "?"]]);
  $("commands").addEventListener("click", palette);
  KX.keys({ "mod+k": palette, "?": help, "shift+?": help, w: has(() => zoom(0.7)), s: has(() => zoom(1.43)), a: has(() => pan(-0.2)), d: has(() => pan(0.2)), 0: has(whole), c: toggleChain, "[": has(() => step(-1)), "]": has(() => step(1)), escape: has(() => pick(null)) });
  host.addEventListener("keydown", (e) => { const f = { Enter: () => picked && pick(picked, true), ArrowLeft: () => pan(-0.2), ArrowRight: () => pan(0.2), "+": () => zoom(0.7), "=": () => zoom(0.7), "-": () => zoom(1.43) }[e.key]; if (f && T) { e.preventDefault(); f(); } });
  KX.splitter($("divide"), { get: () => store.get("timeline.w", 0.7), set: (f) => { store.set("timeline.w", f); $("main").style.setProperty("--w", 100 * f + "%"); later(); }, min: 0.4, max: 0.85 });
  KX.tabs($("tabs"), [["stages", "Stages"], ["waits", "Waits"], ["chain", "What set the length"], ["places", "Units"], ["notes", "Notes"]], (id) => { tab = id; if (T) panel(); }, "timeline.tab");
  new ResizeObserver(later).observe(host);
  new MutationObserver(() => { paint(); if (T) { legend(); panel(); later(); } }).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  KX.theme();
  addEventListener("hashchange", () => follow(new URLSearchParams(location.hash.slice(1))));
  call("state").then((s) => { S = s; choices(); }).catch(() => {});
  follow(new URLSearchParams(location.hash.slice(1)));
})();
