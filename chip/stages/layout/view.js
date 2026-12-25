// view.js: the layout, drawn on a canvas: the cells by block or by kind, the wires by layer, or a map of how full each part is, after each step of the run. Only what is in sight is
// drawn, from an index by place. Layout checks uses the same drawing and adds what broke a rule. docs/CHIP_LAYOUT.md says what is shown.
const STYLE = `
.lay { border: 1px solid var(--border); border-radius: var(--r1); --l1: #338ced; --l2: #e76624; --l3: #00a888; --l4: #d28e05; --l5: #e24d8b; --l6: #0aac23; --l7: #9887ef; --l8: #eb6263; --rest: #6b7078; --rows: #ffffff0a; }
:root[data-theme="light"] .lay { --l1: #257de0; --l2: #f47230; --l3: #00b894; --l4: #f2a600; --l5: #ee7fac; --l6: #008a17; --l7: #6a4ce2; --l8: #ec4647; --rest: #a9adb5; --rows: #00000008; }
.lay .bar { display: flex; flex-wrap: wrap; gap: 6px 8px; align-items: center; padding: 6px 10px; background: var(--panel); border-bottom: 1px solid var(--border); } .lay .bar :is(.btn, .field) { height: 26px; }
.lay .btn[aria-pressed="true"] { background: var(--hit); border-color: var(--accent); } .lay .set { display: flex; } .lay .set .btn { border-radius: 0; margin-left: -1px; } .lay .set .btn:first-child { border-radius: var(--r1) 0 0 var(--r1); margin: 0; } .lay .set .btn:last-child { border-radius: 0 var(--r1) var(--r1) 0; }
.lay .find { flex: 1 1 130px; max-width: 230px; } .lay .push { margin-left: auto; }
.lay .sheet { position: relative; height: 500px; background: var(--bg); } .lay canvas { position: absolute; inset: 0; width: 100%; height: 100%; touch-action: none; cursor: crosshair; } .lay canvas:focus-visible { outline: 2px solid var(--accent); outline-offset: -2px; }
.lay .tip { position: absolute; pointer-events: none; max-width: 280px; padding: 5px 8px; background: var(--panel); border: 1px solid var(--border); border-radius: var(--r1); font-size: 12px; overflow-wrap: anywhere; z-index: 1; }
.lay .key { display: flex; flex-wrap: wrap; gap: 4px 6px; align-items: center; padding: 6px 10px; border-top: 1px solid var(--border); font-size: 12px; min-height: 35px; }
.lay .key button.k { display: inline-flex; gap: 6px; align-items: center; height: 24px; padding: 0 8px; border: 1px solid var(--border); border-radius: var(--r1); background: none; cursor: pointer; font-size: 12px; } .lay .key button.k[aria-pressed="false"] { color: var(--muted); }
.lay .key button.k[aria-pressed="false"] i { background: none !important; } .lay .key i { width: 11px; height: 11px; border: 1.5px solid; border-radius: 2px; } .lay .ramp { width: 150px; height: 11px; border-radius: 2px; } .lay .key small, .lay .key span { color: var(--muted); }
.lay .foot { padding: 7px 10px; border-top: 1px solid var(--border); min-height: 54px; font-size: 12px; line-height: 1.6; color: var(--muted); overflow-wrap: anywhere; } .lay .foot b { color: var(--fg); } .lay .foot button { border: 0; background: none; padding: 0; color: var(--info); cursor: pointer; font: inherit; } .lay .foot button:hover { text-decoration: underline; }
.lay .foot .bad { color: var(--bad); font-weight: 600; }
@media (max-width: 800px) { .lay .sheet { height: 380px; } } @media (pointer: coarse) { .lay .bar .btn, .lay .key button.k { min-height: 36px; } .lay .foot button { min-height: 28px; } }`;
const RAMP = ["#cce3fd", "#b6d5f8", "#9dc8f7", "#84b9f3", "#6aabf1", "#519ced", "#338ced", "#257de0", "#2370cd", "#1b64be", "#1757ac", "#0f4a96", "#0e3d7e"];
const SIDE = 64;                                                        // tiles of the index, along each side
const short = (t) => t.replace(/^sky130_fd_sc_hd__/, "").replace(/_ASAP7_75t_R$/, "");

// An index by place: for each tile of the die, the boxes that begin in it. `far` is the longest box of the small ones; the long ones are kept in a list of their own
function index(n, box, die) {
  const w = Math.max(1, (die[2] - die[0]) / SIDE), h = Math.max(1, (die[3] - die[1]) / SIDE), of = new Int32Array(n), start = new Int32Array(SIDE * SIDE + 1), long = [], b = [0, 0, 0, 0];
  let fx = 0, fy = 0;
  const clip = (v) => Math.max(0, Math.min(SIDE - 1, Math.floor(v)));
  for (let i = 0; i < n; i++) {
    box(i, b);
    const bw = b[2] - b[0], bh = b[3] - b[1];
    if (bw > 2 * w || bh > 2 * h) { of[i] = -1; long.push(i); continue; }
    fx = Math.max(fx, bw); fy = Math.max(fy, bh);
    start[(of[i] = clip((b[1] - die[1]) / h) * SIDE + clip((b[0] - die[0]) / w)) + 1]++;
  }
  for (let t = 0; t < SIDE * SIDE; t++) start[t + 1] += start[t];
  const at = start.slice(), list = new Int32Array(n);
  for (let i = 0; i < n; i++) if (of[i] >= 0) list[at[of[i]]++] = i;
  return (x1, y1, x2, y2, each) => {                                    // each box that may reach into this area
    for (const i of long) { box(i, b); if (b[0] <= x2 && b[2] >= x1 && b[1] <= y2 && b[3] >= y1) each(i, b); }
    for (let r = clip((y1 - fy - die[1]) / h), last = clip((y2 - die[1]) / h); r <= last; r++) {
      for (let k = start[r * SIDE + clip((x1 - fx - die[0]) / w)], end = start[r * SIDE + clip((x2 - die[0]) / w) + 1]; k < end; k++) {
        const i = list[k];
        box(i, b);
        if (b[0] <= x2 && b[2] >= x1 && b[1] <= y2 && b[3] >= y1) each(i, b);
      }
    }
  };
}

export default (host, page) => layout(host, { ...page, marks: page.result.data?.marks });

const before = new Map();                                               // the page draws a stage again whenever it reads the design again: what was loaded, chosen and in sight stays

export async function layout(host, { result, design, output, goTo, KX, marks = [], title = "The layout" }) {
  const h = KX.h, named = new Set((result.outputs || []).map((o) => o.file));
  if (!named.has("view.json")) return null;
  const id = `${design?.key} ${result.when} ${title}`, was = before.get(id) || { read: output("view.json").then(JSON.parse), steps: new Map(), wires: new Map() };
  if (!before.has(id)) { if (before.size > 1) before.delete(before.keys().next().value); before.set(id, was); }
  const v = await was.read, die = v.die, um = (n) => n / v.unit, W = die[2] - die[0], T = die[3] - die[1];
  const { steps, wires } = was, last = v.steps.at(-1).id, nets = new Map(), size = v.masters;
  const state = was.state ||= { step: last, show: v.blocks.length > 1 ? "blocks" : "kinds", block: null, on: new Set([...v.layers.map((l) => l.id), "vias"]), map: "all", pick: null };
  const canvas = h("canvas", { tabindex: "0", role: "img", "aria-label": "The layout. Arrow keys move it, plus and minus zoom, 0 shows all of it, Escape lets go of what is chosen" });
  const tip = h("div", { class: "tip", hidden: true }), sheet = h("div", { class: "sheet" }, canvas, tip), bar = h("div", { class: "bar" }), key = h("div", { class: "key" }), foot = h("div", { class: "foot", "aria-live": "polite" });
  const root = h("div", { class: "lay" }, bar, sheet, key, foot);
  host.replaceChildren(h("style", {}, STYLE), h("h3", {}, title), root);
  const g = canvas.getContext("2d"), kept = document.createElement("canvas");
  let s = 1, ox = 0, oy = 0, wide = 0, tall = 0, colour = {}, cost = 0, asked = 0, later = 0, fitted = true, frame = null;
  if (was.at) ({ s, ox, oy, fitted } = was.at);

  // --- reading: a step's cells and a layer's wires, the first time they are shown
  async function step(id) {
    if (!steps.has(id)) steps.set(id, (async () => {
      const d = JSON.parse(await output(`draw.${id}.json`)), read = (list, k, at) => {
        const n = list.length / k, box = (i, b) => { const p = i * k + at, m = size[list[p]], t = list[p + 3] & 2, x = list[p + 1], y = list[p + 2]; b[0] = x; b[1] = y; b[2] = x + (t ? m[2] : m[1]); b[3] = y + (t ? m[1] : m[2]); };
        return { n, list, box, near: index(n, box, die) };
      };
      const cells = read(Int32Array.from(d.cells), 5, 1), where = new Map();
      for (let i = 0; i < cells.n; i++) where.set(cells.list[i * 5], i);
      return { cells, idle: read(Int32Array.from(d.idle), 4, 0), where };
    })());
    return steps.get(id);
  }
  async function layer(id) {
    if (!wires.has(id)) wires.set(id, (async () => {
      const d = JSON.parse(await output(`wires.${id}.json`)), n = d.boxes.length / 4, list = new Int32Array(n * 4), net = new Int32Array(n), of = new Map();
      let x = 0, y = 0, i = 0;
      for (let k = 0; k < d.nets.length; k += 2) {
        of.set(d.nets[k], [i, i + d.nets[k + 1]]);
        for (let e = i + d.nets[k + 1]; i < e; i++) { x += d.boxes[i * 4]; y += d.boxes[i * 4 + 1]; list[i * 4] = x; list[i * 4 + 1] = y; list[i * 4 + 2] = x + d.boxes[i * 4 + 2]; list[i * 4 + 3] = y + d.boxes[i * 4 + 3]; net[i] = d.nets[k]; }
      }
      const from = (a) => (i, b) => { b[0] = a[i * 4]; b[1] = a[i * 4 + 1]; b[2] = a[i * 4 + 2]; b[3] = a[i * 4 + 3]; };
      const vn = d.vias.length / 4, holes = new Int32Array(vn * 4), vnet = new Int32Array(vn), vof = new Map();
      for (let k = 0; k < vn; k++) { const c = d.cuts[d.vias[k * 4 + 1]], vx = d.vias[k * 4 + 2], vy = d.vias[k * 4 + 3]; holes.set([vx + c[0], vy + c[1], vx + c[2], vy + c[3]], k * 4); vnet[k] = d.vias[k * 4]; (vof.get(vnet[k]) || vof.set(vnet[k], []).get(vnet[k])).push(k); }
      const power = Int32Array.from(d.power);
      return { n, net, of, box: from(list), near: index(n, from(list), die), vn, vnet, vof, vbox: from(holes), vnear: index(vn, from(holes), die), pnear: index(power.length / 4, from(power), die) };
    })().catch((e) => { wires.delete(id); throw e; }));
    return wires.get(id);
  }
  const here = was.here ||= { cells: null, layers: new Map() };                      // what is loaded for what is shown
  async function load() {
    const id = state.step, need = state.show === "wires" && id === last ? v.layers.filter((l) => state.on.has(l.id)) : [];
    const [cells, ...got] = await Promise.all([step(id), ...need.map((l) => layer(l.id).catch(() => null))]);
    if (id !== state.step) return;
    here.cells = cells;
    need.forEach((l, k) => here.layers.set(l.id, got[k]));
    here.lost = need.filter((l, k) => !got[k]).map((l) => l.id);
    paint();
  }

  // --- colours
  const area = v.blocks.map(() => 0);
  const biggest = () => v.blocks.map((_, i) => i).filter((i) => area[i]).sort((a, b) => area[b] - area[a] || a - b).slice(0, 3);
  let first = [];
  const state1 = (i, m) => (v.why[i] >= 0 ? 2 : size[m][3] === "state" ? 0 : 1), KINDS = ["Registers", "Logic", "Added by the layout"];
  const slot = (i, m) => (state.show === "kinds" ? state1(i, m) : first.indexOf(v.block[i]));
  const layerColour = (id) => colour.l[v.layers.findIndex((l) => l.id === id)] || colour.rest;
  function colours() {
    const c = getComputedStyle(root), get = (n) => c.getPropertyValue(n).trim();
    colour = { l: [1, 2, 3, 4, 5, 6, 7, 8].map((n) => get("--l" + n)), rest: get("--rest"), fg: get("--fg"), bg: get("--bg"), muted: get("--muted"), border: get("--border"), bad: get("--bad"), rows: get("--rows"), dark: document.documentElement.dataset.theme !== "light" };
  }
  const ramp = (x) => RAMP[Math.max(0, Math.min(12, Math.round((colour.dark ? 1 - x : x) * 12)))];

  // --- places: s pixels for a unit; ox, oy is the die's place at the canvas's lower left
  const X = (x) => (x - ox) * s, Y = (y) => tall - (y - oy) * s;
  function fit(box = die, room = 0.06) {
    s = Math.min(wide / (box[2] - box[0]), tall / (box[3] - box[1])) * (1 - 2 * room);
    s = Math.min(s, 40 / (v.unit / 100));
    ox = (box[0] + box[2]) / 2 - wide / 2 / s; oy = (box[1] + box[3]) / 2 - tall / 2 / s;
    fitted = box === die;
    paint();
  }
  function zoom(by, px = wide / 2, py = tall / 2) {
    const least = 0.5 * Math.min(wide / W, tall / T), next = Math.max(least, Math.min(40 / (v.unit / 100), s * by));
    ox += px / s - px / next; oy += (tall - py) / s - (tall - py) / next;
    s = next; fitted = false;
    paint(true);
  }

  // --- drawing
  const rect = (b, least = 1) => { const x = X(b[0]), y = Y(b[3]), w = (b[2] - b[0]) * s, t = (b[3] - b[1]) * s; g.fillRect(x, y, Math.max(least, w), Math.max(least, t)); };
  function paint(quick) {
    if (asked) return;
    asked = requestAnimationFrame(() => {
      asked = 0;
      if (!host.isConnected || !wide) return;
      clearTimeout(later);
      if (quick && cost > 28 && frame) {                                // a large drawing follows the hand as a picture, and is drawn again when the hand rests
        g.setTransform(1, 0, 0, 1, 0, 0); g.fillStyle = colour.bg; g.fillRect(0, 0, canvas.width, canvas.height);
        const k = s / frame.s, d = canvas.width / wide;
        g.drawImage(kept, X(frame.ox) * d, (Y(frame.oy) - tall * k) * d, kept.width * k, kept.height * k);
        later = setTimeout(() => paint(), 140);
        return;
      }
      const t = performance.now();
      scene();
      cost = performance.now() - t;
      frame = { s, ox, oy }; was.at = { s, ox, oy, fitted };
      if (cost > 28) { kept.width = canvas.width; kept.height = canvas.height; kept.getContext("2d").drawImage(canvas, 0, 0); }
    });
  }
  function scene() {
    const d = canvas.width / wide, see = [ox, oy, ox + wide / s, oy + tall / s], c = here.cells;
    let drawn = 0;
    g.setTransform(d, 0, 0, d, 0, 0); g.globalAlpha = 1; g.fillStyle = colour.bg; g.fillRect(0, 0, wide, tall);
    g.fillStyle = colour.rows; rect(v.rows);
    g.strokeStyle = colour.muted; g.lineWidth = 1; g.strokeRect(Math.round(X(die[0])) + 0.5, Math.round(Y(die[3])) + 0.5, W * s, T * s);
    if (!c) return;
    const map = state.show === "density" || state.show === "crowding", fine = 2 * s * v.unit > 5;
    if (map) tiles();
    if (state.on.has("fill")) { g.globalAlpha = 0.35; g.fillStyle = colour.border; c.idle.near(...see, (i, b) => { rect(b); drawn++; }); g.globalAlpha = 1; }
    const flat = map ? null : state.show === "wires" ? colour.rest : undefined;
    if (!map || fine) {
      g.globalAlpha = state.show === "wires" ? 0.28 : 0.9;
      c.cells.near(...see, (i, b) => {
        drawn++;
        const n = c.cells.list[i * 5], m = c.cells.list[i * 5 + 1];
        if (map) { g.strokeStyle = colour.dark ? "#ffffff26" : "#00000026"; g.strokeRect(X(b[0]), Y(b[3]), (b[2] - b[0]) * s, (b[3] - b[1]) * s); return; }
        const k = flat ? 0 : slot(n, m), on = state.show !== "blocks" || state.block == null || v.block[n] === state.block;
        g.fillStyle = flat || (on ? colour.l[k] || (state.block === v.block[n] ? colour.fg : colour.rest) : colour.border);
        const x = X(b[0]), y = Y(b[3]), w = (b[2] - b[0]) * s, t = (b[3] - b[1]) * s, gap = w > 5 ? 1 : 0;
        g.fillRect(x, y, Math.max(0.8, w - gap), Math.max(0.8, t - gap));
      });
      g.globalAlpha = 1;
    }
    if (state.show === "wires" && state.step === last) for (const l of v.layers) {
      const w = state.on.has(l.id) && here.layers.get(l.id);
      if (!w) continue;
      g.fillStyle = layerColour(l.id);
      if (state.on.has("power")) { g.globalAlpha = 0.22; w.pnear(...see, (i, b) => { rect(b); drawn++; }); }
      g.globalAlpha = 0.8;
      const skip = 0.6 / s;                                             // what is less than a pixel in both ways isn't drawn
      w.near(...see, (i, b) => { if (b[2] - b[0] > skip || b[3] - b[1] > skip) { rect(b, 0.7); drawn++; } });
      g.globalAlpha = 1;
    }
    if (state.show === "wires" && state.step === last && state.on.has("vias") && s * v.unit > 6) {
      g.fillStyle = colour.fg;
      for (const l of v.layers) if (state.on.has(l.id)) here.layers.get(l.id)?.vnear(...see, (i, b) => { rect(b); drawn++; });
    }
    for (const p of v.pins) if (p[1] !== "VDD" && p[1] !== "VSS" && v.steps.find((q) => q.id === state.step).pins === null) {
      const x = X((p[4] + p[6]) / 2), y = Y((p[5] + p[7]) / 2);
      g.fillStyle = colour.fg; g.fillRect(x - 2, y - 2, 4, 4);
      if (s * v.unit > 11 && x > 0 && x < wide && y > 0 && y < tall) { g.font = "11px sans-serif"; g.textAlign = x > wide / 2 ? "right" : "left"; g.fillText(p[0], x + (x > wide / 2 ? -5 : 5), y - 4); }
    }
    if (!map && state.show !== "wires" && s * v.unit > 14) label(see);
    chosen();
    for (const m of marks) mark(m);
    scale();
    root.dataset.drawn = drawn;
  }
  function label(see) {
    g.font = "10.5px sans-serif"; g.textAlign = "center"; g.textBaseline = "middle";
    here.cells.cells.near(...see, (i, b) => {
      const w = (b[2] - b[0]) * s, name = short(size[here.cells.cells.list[i * 5 + 1]][0]);
      if (w > name.length * 6 + 4) { g.fillStyle = "#000c"; if (colour.dark) g.fillStyle = "#000d"; g.fillText(name, X(b[0]) + w / 2, Y((b[1] + b[3]) / 2)); }
    });
    g.textBaseline = "alphabetic";
  }
  const values = () => (state.show === "density" ? v.map.steps[state.step] : state.map === "all" ? v.map.wires : v.map.layers[state.map]);
  function tiles() {
    if (state.show === "crowding" && state.step !== last) return;
    const m = v.map, list = values();
    for (let j = 0; j < m.ny; j++) for (let i = 0; i < m.nx; i++) {
      const q = list[j * m.nx + i];
      if (q == null) continue;
      const x = X(die[0] + i * m.w), y = Y(die[1] + (j + 1) * m.h);
      g.fillStyle = ramp(Math.min(1, q)); g.fillRect(x, y, m.w * s + 0.6, m.h * s + 0.6);
    }
  }
  function scale() {                                                    // a length to compare with, at the lower left
    const goal = 90 / s / v.unit, p = 10 ** Math.floor(Math.log10(goal)), n = [5, 2, 1].find((k) => k * p <= goal) * p, w = n * v.unit * s, text = `${+n.toPrecision(2)} µm`;
    g.font = "11px sans-serif"; g.textAlign = "left";
    g.fillStyle = colour.bg; g.globalAlpha = 0.8; g.fillRect(6, tall - 27, Math.max(w, 40) + 12, 22); g.globalAlpha = 1;
    g.fillStyle = colour.fg; g.fillText(text, 12, tall - 14); g.fillRect(12, tall - 9.5, w, 1.5);
  }
  function mark(m) {
    const q = m.box.map((x) => x * v.unit), x = X((q[0] + q[2]) / 2), y = Y((q[1] + q[3]) / 2), w = Math.max(12, (q[2] - q[0]) * s + 6), t = Math.max(12, (q[3] - q[1]) * s + 6), on = state.pick?.mark === m;
    if (x + w < 0 || x - w > wide || y + t < 0 || y - t > tall) return;
    g.strokeStyle = colour.bg; g.lineWidth = on ? 6 : 4; g.strokeRect(x - w / 2, y - t / 2, w, t);
    g.strokeStyle = colour.bad; g.lineWidth = on ? 3 : 1.75; g.strokeRect(x - w / 2, y - t / 2, w, t);
    g.lineWidth = 1;
  }

  // --- what is chosen: a cell with what it is joined to, or a net with its wires
  function joined(cell) {
    if (!nets.size) v.ends.forEach((ends, n) => ends.forEach((e, k) => { if (e >= 0) { const l = nets.get(e) || nets.set(e, []).get(e); if (!l.some((q) => q[0] === n)) l.push([n, k === 0]); } }));
    return nets.get(cell) || [];
  }
  const middle = (e, b = [0, 0, 0, 0]) => {
    if (e < 0) { const p = v.pins[-1 - e]; return [(p[4] + p[6]) / 2, (p[5] + p[7]) / 2]; }
    const i = here.cells.where.get(e);
    if (i == null) return null;
    here.cells.cells.box(i, b);
    return [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2];
  };
  function chosen() {
    const p = state.pick;
    if (!p || p.mark) return;
    g.globalAlpha = 0.55; g.fillStyle = colour.bg; g.fillRect(0, 0, wide, tall); g.globalAlpha = 1;
    const outline = (e, thick) => { const i = here.cells.where.get(e), b = [0, 0, 0, 0]; if (i == null) return; here.cells.cells.box(i, b); g.strokeStyle = colour.fg; g.lineWidth = thick; g.strokeRect(X(b[0]), Y(b[3]), Math.max(3, (b[2] - b[0]) * s), Math.max(3, (b[3] - b[1]) * s)); g.lineWidth = 1; };
    const show = p.net != null ? [p.net] : joined(p.cell).map((q) => q[0]).filter((n) => v.ends[n].length < 60);
    for (const n of show) {
      let real = false;
      if (state.step === last) for (const l of v.layers) {
        const w = here.layers.get(l.id), of = w && w.of.get(n), b = [0, 0, 0, 0];
        if (!w) continue;
        g.fillStyle = layerColour(l.id);
        if (of) for (let i = of[0]; i < of[1]; i++) { w.box(i, b); rect(b, 2); real = true; }
        for (const i of w.vof.get(n) || []) { w.vbox(i, b); g.fillStyle = colour.fg; if (s * v.unit > 6) rect(b); real = true; }
      }
      if (!real) {                                                      // no wires yet: straight lines from what drives it
        const from = v.ends[n].length && middle(v.ends[n][0]);
        g.strokeStyle = colour.muted; g.beginPath();
        if (from) for (const e of v.ends[n].slice(1)) { const to = middle(e); if (to) { g.moveTo(X(from[0]), Y(from[1])); g.lineTo(X(to[0]), Y(to[1])); } }
        g.stroke();
      }
      if (p.net != null) v.ends[n].forEach((e, k) => { if (e >= 0) outline(e, k ? 1 : 2.5); });
    }
    if (p.cell != null) outline(p.cell, 2.5);
  }
  async function choose(p, look) {
    state.pick = p;
    if (!p) find.value = "";
    if (p && !p.mark && state.step === last) {                          // its wires, whatever is shown
      say();
      const got = await Promise.all(v.layers.map((l) => layer(l.id).catch(() => null)));
      v.layers.forEach((l, k) => here.layers.set(l.id, got[k]));
      if (state.pick !== p) return;
    }
    if (look && p) see(p);
    say(); paint();
  }
  function see(p) {
    const pts = p.mark ? [p.mark.box.slice(0, 2), p.mark.box.slice(2)].map((q) => q.map((x) => x * v.unit)) : p.cell != null ? [middle(p.cell)] : v.ends[p.net].map((e) => middle(e));
    const got = pts.filter(Boolean), room = (p.mark ? 4 : 6) * v.unit;
    if (!got.length) return;
    const xs = got.map((q) => q[0]), ys = got.map((q) => q[1]);
    fit([Math.min(...xs) - room, Math.min(...ys) - room, Math.max(...xs) + room, Math.max(...ys) + room]);
  }
  const blockName = (i) => v.blocks[i].path || "the top";
  function line(cell) {
    const p = v.places[v.line[cell]], says = v.says[cell];
    if (says?.[1]) return ["from one of ", ...says[0].split(", ").flatMap((x, k) => { const m = x.match(/^(.*):(\d+)( …)?$/); return [k ? ", " : "", m ? h("button", { onclick: () => goTo(m[1], +m[2]) }, `${m[1]}:${m[2]}`) : x, m?.[3] || ""]; })];
    return p ? ["from ", h("button", { onclick: () => goTo(p[0], p[1]) }, `${p[0]}:${p[1]}`), says ? ` (${says[0]})` : ""] : v.why[cell] >= 0 ? [`added by the layout: it ${v.whys[v.why[cell]][0]}`.replace("it the clock tree", "part of the clock tree")] : ["its line isn't known"];
  }
  const netButton = (n) => h("button", { onclick: () => choose({ net: n }) }, v.nets[n]);
  const cellButton = (e) => (e < 0 ? `the port ${v.pins[-1 - e][0]}` : h("button", { onclick: () => choose({ cell: e }) }, v.names[e]));
  function say() {
    const p = state.pick;
    if (!p) return foot.replaceChildren(...(here.lost?.length ? [`Too many wires to draw: ${here.lost.join(", ")}. nets.csv has them all. `] : []), "Click a cell or a wire to see where it comes from. Drag to move. After a click in the drawing, scroll to zoom.");
    const free = [" ", h("button", { onclick: () => choose(null) }, "Let go")];
    if (p.mark) return foot.replaceChildren(h("span", { class: "bad" }, "▲ " + p.mark.rule), " ", h("b", {}, p.mark.text), ` At ${p.mark.box[0].toFixed(3)}, ${p.mark.box[1].toFixed(3)} µm. `, ...(p.mark.nets || []).slice(0, 4).filter((n) => v.nets.includes(n)).flatMap((n, k) => [k ? ", " : "The wires there: ", netButton(v.nets.indexOf(n))]), ...free);
    if (p.cell != null) {
      const i = here.cells.where.get(p.cell), b = [0, 0, 0, 0], all = joined(p.cell);
      if (i == null) return foot.replaceChildren(h("b", {}, v.names[p.cell]), " isn't there yet at this step.", ...free);
      here.cells.cells.box(i, b);
      const m = size[here.cells.cells.list[i * 5 + 1]][0], out = all.filter((q) => q[1]), ins = all.filter((q) => !q[1]), some = (l) => [...l.slice(0, 6).flatMap(([n], k) => [k ? ", " : "", netButton(n)]), l.length > 6 ? ` and ${l.length - 6} more` : ""];
      return foot.replaceChildren(h("b", {}, v.names[p.cell]), ` is a ${short(m)} in ${blockName(v.block[p.cell])}, `, ...line(p.cell), `. At ${um(b[0])}, ${um(b[1])} µm. `, ...(ins.length ? ["Reads ", ...some(ins), ". "] : []), ...(out.length ? ["Drives ", ...some(out), "."] : []), ...free);
    }
    const ends = v.ends[p.net], from = ends[0];
    foot.replaceChildren(h("b", {}, v.nets[p.net]), state.step === last ? ` is ${v.um[p.net]} µm of wire with ${v.vias[p.net]} vias` : " isn't a wire yet at this step", ...(ends.length ? [", from ", cellButton(from), ...(from >= 0 ? [" (", ...line(from), ")"] : []), ` to ${ends.length - 1}: `, ...ends.slice(1, 7).flatMap((e, k) => [k ? ", " : "", cellButton(e)]), ends.length > 7 ? " …" : ""] : []), ".", ...free);
  }

  // --- what is under the pointer
  function under(px, py) {
    const x = ox + px / s, y = oy + (tall - py) / s, near = 3 / s;
    for (const m of marks) { const q = m.box.map((n) => n * v.unit), r = 8 / s; if (x > q[0] - r && x < q[2] + r && y > q[1] - r && y < q[3] + r) return { mark: m }; }
    let got = null;
    if (state.show === "wires" && state.step === last) for (const l of v.layers.slice().reverse()) {
      const w = state.on.has(l.id) && here.layers.get(l.id);
      if (!w || got) continue;
      let best = near;
      w.near(x - near, y - near, x + near, y + near, (i, b) => { const d = Math.max(b[0] - x, x - b[2], b[1] - y, y - b[3], 0); if (d < best) { best = d; got = { net: w.net[i], layer: l.id }; } });
    }
    if (!got) here.cells?.cells.near(x, y, x, y, (i) => { got = { cell: here.cells.cells.list[i * 5] }; });
    return got;
  }
  function hover(px, py) {
    const q = here.cells && under(px, py), x = ox + px / s, y = oy + (tall - py) / s;
    let text = "";
    if (q?.mark) text = `${q.mark.rule}: ${q.mark.text}`;
    else if (q?.net != null) text = `${v.nets[q.net]}, on ${q.layer}`;
    else if (state.show === "density" || state.show === "crowding") {
      const m = v.map, i = Math.floor((x - die[0]) / m.w), j = Math.floor((y - die[1]) / m.h), n = i >= 0 && j >= 0 && i < m.nx && j < m.ny && (state.show === "density" || state.step === last) ? values()[j * m.nx + i] : null;
      if (n != null) text = `${Math.round(n * 100)}% ${state.show === "density" ? "covered by cells" : `of the tracks${state.map === "all" ? "" : " on " + state.map} in use`}`;
    }
    if (q?.cell != null && !text) text = `${v.names[q.cell]}, ${short(size[here.cells.cells.list[here.cells.where.get(q.cell) * 5 + 1]][0])}, in ${blockName(v.block[q.cell])}`;
    tip.hidden = !text;
    if (!text) return;
    tip.textContent = text;
    tip.style.left = Math.max(4, Math.min(px + 14, wide - tip.offsetWidth - 4)) + "px"; tip.style.top = (py + 18 + tip.offsetHeight > tall ? py - tip.offsetHeight - 10 : py + 18) + "px";
  }
  const hands = new Map();
  let moved = 0, apart = 0;
  const place = (e) => { const r = canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
  canvas.addEventListener("pointerdown", (e) => { canvas.setPointerCapture(e.pointerId); hands.set(e.pointerId, place(e)); if (hands.size === 1) moved = 0; apart = 0; tip.hidden = true; });
  canvas.addEventListener("pointermove", (e) => {
    const q = place(e), was = hands.get(e.pointerId);
    if (!was) return hover(...q);
    moved += Math.abs(q[0] - was[0]) + Math.abs(q[1] - was[1]);
    hands.set(e.pointerId, q);
    if (hands.size === 2) {
      const [a, b] = [...hands.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]);
      if (apart) zoom(d / apart, (a[0] + b[0]) / 2, (a[1] + b[1]) / 2);
      apart = d;
    } else if (moved > 4) { ox -= (q[0] - was[0]) / s; oy += (q[1] - was[1]) / s; fitted = false; paint(true); }
  });
  const up = (e) => { const one = hands.size === 1 && hands.has(e.pointerId); hands.delete(e.pointerId); apart = 0; if (e.type === "pointerup" && one && moved <= 4) { const q = under(...place(e)); choose(q && (q.mark ? { mark: q.mark } : q.net != null ? { net: q.net } : { cell: q.cell })); } };
  canvas.addEventListener("pointerup", up); canvas.addEventListener("pointercancel", up); canvas.addEventListener("pointerleave", () => { tip.hidden = true; });
  canvas.addEventListener("wheel", (e) => { if (document.activeElement !== canvas && !e.ctrlKey && !e.metaKey) return; e.preventDefault(); tip.hidden = true; zoom(Math.exp(-Math.max(-80, Math.min(80, e.deltaMode ? e.deltaY * 20 : e.deltaY)) * (e.ctrlKey ? 0.012 : 0.004)), ...place(e)); }, { passive: false });
  canvas.addEventListener("keydown", (e) => {
    const go = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, 1], ArrowDown: [0, -1] }[e.key];
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (go) { ox += go[0] * wide / 8 / s; oy += go[1] * tall / 8 / s; fitted = false; paint(true); } else if (e.key === "+" || e.key === "=") zoom(1.4); else if (e.key === "-") zoom(1 / 1.4); else if (e.key === "0") fit(); else if (e.key === "Escape" && state.pick) choose(null); else return;
    e.preventDefault();
  });

  // --- the bar and the key
  const set = (list, now, then) => h("div", { class: "set" }, ...list.map(([id, text]) => h("button", { class: "btn", "aria-pressed": String(now === id), onclick: () => then(id) }, text)));
  const change = (more) => { Object.assign(state, more); controls(); say(); return load(); };
  const SHOWN = [["blocks", "Blocks"], ["kinds", "Kinds"], ["wires", "Wires"], ["density", "Density"], ["crowding", "Crowding"]];
  const find = h("input", { class: "field find", placeholder: "Find a cell or wire", "aria-label": "Find a cell or a wire by its name" });
  find.addEventListener("change", () => {
    const q = find.value.trim().replace(/^\\/, ""), like = (l) => { const i = l.indexOf(q); return i >= 0 ? i : l.findIndex((x) => x.includes(q)); };
    if (!q) return;
    const port = v.pins.findIndex((p) => p[0] === q), said = Object.entries(v.says).find(([, x]) => !x[1] && x[0] === q), n = v.nets.indexOf(q), c = v.names.indexOf(q);
    if (c >= 0) choose({ cell: c }, true); else if (said) choose({ cell: +said[0] }, true); else if (n >= 0) choose({ net: n }, true); else if (port >= 0) choose({ net: v.nets.indexOf(v.pins[port][1]) }, true);
    else if (like(v.names) >= 0) choose({ cell: like(v.names) }, true); else if (like(v.nets) >= 0) choose({ net: like(v.nets) }, true); else foot.textContent = `No cell or wire is called ${q}.`;
  });
  function controls() {
    bar.replaceChildren(h("select", { class: "field", "aria-label": "Which step", onchange: (e) => change({ step: e.target.value }) }, ...v.steps.map((q) => h("option", { value: q.id, selected: q.id === state.step }, q.title))),
      set(SHOWN.filter(([id]) => id !== "blocks" || v.blocks.length > 1), state.show, (id) => change({ show: id })), find, h("button", { class: "btn push", "aria-label": "Zoom in", onclick: () => zoom(1.6) }, "+"), h("button", { class: "btn", "aria-label": "Zoom out", onclick: () => zoom(1 / 1.6) }, "−"), h("button", { class: "btn", onclick: () => fit() }, "All of it"));
    const swatch = (c) => { const i = h("i"); i.style.background = c; i.style.borderColor = c; return i; };
    const chip = (on, c, text, then, more) => h("button", { class: "k", "aria-pressed": String(on), onclick: then, title: more || "" }, ...(c ? [swatch(c)] : []), text);
    const flip = (id) => { state.on.has(id) ? state.on.delete(id) : state.on.add(id); change({}); }, fill = chip(state.on.has("fill"), null, "Fillers and taps", () => flip("fill"));
    if (state.show === "wires") {
      if (state.step !== last) return key.replaceChildren(h("span", {}, "There are no wires yet at this step. They come with routing."));
      return key.replaceChildren(...v.layers.map((l) => chip(state.on.has(l.id), layerColour(l.id), l.id, () => flip(l.id), `${l.wires.toLocaleString()} pieces, ${l.um.toLocaleString()} µm, ${l.way === "H" ? "left to right" : "up and down"}`)), chip(state.on.has("vias"), colour.fg, "Vias", () => flip("vias"), "Shown when near enough"), chip(state.on.has("power"), null, "Power grid", () => flip("power")), fill);
    }
    if (state.show === "density" || state.show === "crowding") {
      if (state.show === "crowding" && state.step !== last) return key.replaceChildren(h("span", {}, "There are no wires yet at this step. They come with routing."));
      const strip = h("div", { class: "ramp" });
      strip.style.background = `linear-gradient(90deg, ${(colour.dark ? RAMP.slice().reverse() : RAMP).join(",")})`;
      return key.replaceChildren(h("span", {}, "0%"), strip, h("span", {}, "100%"), h("span", {}, state.show === "density" ? "of each tile is covered by cells, without fillers" : "of each tile's wire tracks are in use, of those the power grid leaves"),
        ...(state.show === "crowding" ? [h("select", { class: "field", "aria-label": "Which layer", onchange: (e) => change({ map: e.target.value }) }, h("option", { value: "all" }, "All layers"), ...Object.keys(v.map.layers).map((n) => h("option", { value: n, selected: n === state.map }, n)))] : []));
    }
    if (state.show === "kinds") return key.replaceChildren(...KINDS.map((n, k) => h("span", { style: "display:inline-flex;gap:6px;align-items:center;margin-right:8px;color:var(--fg)" }, swatch(colour.l[k]), n)), fill);
    const rest = v.blocks.map((_, i) => i).filter((i) => area[i] && !first.includes(i)), only = (i) => change({ block: state.block === i ? null : i });
    key.replaceChildren(...first.map((i, k) => chip(state.block == null || state.block === i, colour.l[k], `${blockName(i)}${v.blocks[i].path ? "" : " itself"}`, () => only(i), `${v.blocks[i].title}. Click to see only this one`)),
      ...(rest.length ? [h("span", { style: "display:inline-flex;gap:6px;align-items:center" }, swatch(colour.rest), "Others:"), h("select", { class: "field", style: "height:26px;max-width:200px", "aria-label": "Another block", onchange: (e) => change({ block: e.target.value === "" ? null : +e.target.value }) }, h("option", { value: "" }, `${rest.length} more`), ...rest.map((i) => h("option", { value: String(i), selected: state.block === i }, blockName(i))))] : []), fill);
  }

  const measure = () => {
    const r = sheet.getBoundingClientRect(), d = window.devicePixelRatio || 1, had = wide;
    if (!r.width || (r.width === wide && r.height === tall)) return;
    const cx = ox + wide / 2 / s, cy = oy + tall / 2 / s;
    wide = r.width; tall = r.height; canvas.width = Math.round(wide * d); canvas.height = Math.round(tall * d);
    if (fitted) fit(); else if (!had) paint(); else { ox = cx - wide / 2 / s; oy = cy - tall / 2 / s; paint(); }
  };
  const box = new ResizeObserver(() => (host.isConnected ? measure() : box.disconnect())), dark = new MutationObserver(() => { if (!host.isConnected) return dark.disconnect(); colours(); controls(); paint(); });
  colours();
  const end = await step(last), b = [0, 0, 0, 0];
  for (let i = 0; i < end.cells.n; i++) { end.cells.box(i, b); area[v.block[end.cells.list[i * 5]]] += (b[2] - b[0]) * (b[3] - b[1]); }
  first = biggest();
  controls(); say(); measure(); await load();
  box.observe(sheet); dark.observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  const api = { state, choose, change, see: async (m) => { await change({ step: last, show: m.rule === "CELL" ? state.show : "wires" }); choose({ mark: m }, true); root.scrollIntoView({ block: "nearest" }); }, at: (e) => { const q = middle(e); return q && [X(q[0]), Y(q[1])]; }, view: v, fit, zoom, paint, cost: () => cost };
  root.layout = api;                                                    // for the tests of this page
  return api;
}
