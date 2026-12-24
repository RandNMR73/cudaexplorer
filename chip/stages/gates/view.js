// view.js: the gates, drawn. A block is shown as its parts (registers, source lines, memories, blocks inside), a part as its cells, and a signal as the cells behind it.
// No drawing has more than MOST cells: where one ends, the signal's name is a button that goes on from there. docs/CHIP_GATES.md says what is drawn.
const MOST = 70, NEAR = 40, H = 15;
const STYLE = `
.gates { border: 1px solid var(--border); border-radius: var(--r1); } .gates .bar { display: flex; flex-wrap: wrap; gap: 6px 8px; align-items: center; padding: 6px 10px; background: var(--panel); border-bottom: 1px solid var(--border); }
.gates .bar .btn, .gates .bar .field { height: 26px; } .gates .bar .btn[aria-pressed="true"] { background: var(--hit); } .gates .bar b { font-weight: 600; } .gates .bar .field { flex: 1 1 120px; max-width: 220px; }
.gates .sheet { overflow: auto; max-height: 480px; padding: 8px; } .gates svg { display: block; } .gates svg text { font: 11px var(--sans); fill: var(--fg); } .gates svg .pin { fill: var(--muted); font-size: 9.5px; }
.gates .cell rect { fill: var(--panel); stroke: var(--border); } .gates .cell.state rect { fill: var(--chip); } .gates .cell { cursor: pointer; } .gates .cell:hover rect, .gates .cell:focus-visible rect { stroke: var(--fg); outline: none; }
.gates .cell.path rect { stroke: var(--warn); stroke-width: 1.5; } .gates .cell.on rect { stroke: var(--accent); stroke-width: 2; } .gates .wire { fill: none; stroke: var(--muted); stroke-width: 1; opacity: .55; } .gates .wire.on { stroke: var(--accent); stroke-width: 1.75; opacity: 1; }
.gates .wire.path { stroke: var(--warn); stroke-width: 1.75; opacity: 1; } .gates .go { cursor: pointer; } .gates svg .go text { fill: var(--info); } .gates .go:hover text, .gates .go:focus-visible text { text-decoration: underline; outline: none; }
.gates .foot { padding: 7px 10px; border-top: 1px solid var(--border); min-height: 34px; font-size: 12px; color: var(--muted); overflow-wrap: anywhere; } .gates .foot b { color: var(--fg); } .gates .foot button, .gates .sheet .names button { border: 0; background: none; padding: 0; color: var(--info); cursor: pointer; }
.gates .parts { display: grid; gap: 1px; } .gates .parts button { display: grid; grid-template-columns: 62px minmax(0, 1fr) 84px 92px; gap: 10px; align-items: center; padding: 3px 6px; border: 0; background: none; text-align: left; cursor: pointer; position: relative; border-radius: var(--r1); }
.gates .parts button:hover { background: var(--chip); } .gates .parts span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; position: relative; } .gates .parts .n { text-align: right; } .gates .parts span:not(.n) { padding-bottom: 4px; } .gates .parts i { position: absolute; inset: auto auto 0 0; height: 2px; background: var(--accent); border-radius: 1px; }
.gates .parts small { color: var(--muted); font-size: 12px; } .gates .names { display: flex; flex-wrap: wrap; gap: 5px 14px; font: 12px var(--code); } .gates .sheet p { margin: 0 0 8px; }
.gates .times { display: flex; gap: 1px; height: 16px; margin: 0 0 10px; } .gates .times button { border: 0; padding: 0; min-width: 2px; background: var(--border); cursor: pointer; } .gates .times button:hover, .gates .times button.on { background: var(--accent); }
@media (pointer: coarse) { .gates .parts button { min-height: 40px; } .gates .bar .btn { min-height: 36px; } }`;
const title = (text) => { const e = document.createElementNS("http://www.w3.org/2000/svg", "title"); e.textContent = text; return e; };
const KIND = { block: "Block", memory: "Memory", register: "Register", line: "Line", shared: "Several", input: "Input", output: "Output" };

export default async function draw(host, { result, design, output, goTo, KX }) {
  const h = KX.h, data = result.data, um = (x) => KX.num(x) + " µm²";
  if (!data || !data.blocks) return;
  const blocks = JSON.parse(await output("blocks.json")), byModule = new Map(blocks.map((b) => [b.module, b])), files = new Map();
  const trail = [data.blocks.module];
  let picked = null, view = null;
  const sheet = h("div", { class: "sheet" }), bar = h("div", { class: "bar" }), foot = h("div", { class: "foot", "aria-live": "polite" });
  host.replaceChildren(h("style", {}, STYLE), h("h3", {}, "The gates"), h("div", { class: "gates" }, bar, sheet, foot));

  // --- a block's cells, with who drives each net and who reads it
  async function cells(module) {
    if (!files.has(module)) files.set(module, load(byModule.get(module)));
    return files.get(module);
  }
  async function load(block) {
    if (!block?.gates) return null;
    const g = JSON.parse(await output(block.gates)), driver = new Map(), readers = new Map(), clocks = new Set(g.clocks), named = new Map();
    g.gates.forEach(([, , ins, outs], i) => {
      outs.forEach((b, k) => { if (typeof b === "number") driver.set(b, [i, k]); });
      ins.forEach((b) => { if (typeof b === "number") (readers.get(b) || readers.set(b, []).get(b)).push(i); });
    });
    for (const [b, name] of Object.entries(g.nets)) if (!named.has(name)) named.set(name, +b);
    return { ...g, block, driver, readers, clocks, named, type: (i) => g.types[g.gates[i][0]], state: (i) => g.types[g.gates[i][0]][2] !== "logic", name: (b) => (typeof b === "number" ? g.nets[b] || null : b === "x" ? "anything" : `constant ${b}`) };
  }
  const short = (t) => t.replace(/^sky130_fd_sc_hd__/, "").replace(/_ASAP7_75t_R$/, "").replace(/^\$paramod\S*\\/, "");
  const lineButton = (file, line) => h("button", { onclick: () => goTo(file, line) }, `${file}:${line}`);
  const places = (g, i) => {
    const group = g.block.groups[g.gates[i][1]];
    if (group.kind === "line" || group.kind === "register" || group.kind === "memory" || group.kind === "block") return group.at ? [lineButton(...group.at)] : [];
    return group.name ? ["one of ", ...group.name.split(", ").flatMap((x, k) => { const m = x.match(/^(.*):(\d+)( …)?$/); return [k ? ", " : "", m ? lineButton(m[1], +m[2]) : x]; })] : ["its line isn't known"];
  };

  // --- which cells to draw
  function behind(g, net) {                                              // the cells a net depends on, nearest first, up to the registers
    const got = [], seen = new Set(), next = [net];
    while (next.length && got.length < NEAR) {
      const at = g.driver.get(next.shift());
      if (!at || seen.has(at[0])) continue;
      seen.add(at[0]);
      got.push(at[0]);
      if (!g.state(at[0]) || got.length === 1) for (const b of g.gates[at[0]][2]) if (typeof b === "number" && !g.clocks.has(b)) next.push(b);
    }
    return got;
  }

  // --- the drawing: cells in columns, from what they read at the left to what they drive at the right
  function schematic(g, chosen, path = []) {
    const has = new Set(chosen), onPath = new Set(path), col = new Map(), wide = new Set();
    for (const i of chosen) for (const b of g.gates[i][3]) if ((g.readers.get(b) || []).filter((j) => has.has(j)).length > 6) wide.add(b);
    // A line is drawn from logic to its reader. A register's own output, the clock and a net with many readers are written as names, as in a paper schematic
    const from = (b) => { const d = g.driver.get(b); return typeof b === "number" && d && has.has(d[0]) && (!g.state(d[0]) || onPath.has(d[0])) && (!wide.has(b) || onPath.has(d[0])) ? d[0] : null; };
    const place = (i, open = new Set()) => {
      if (col.has(i)) return col.get(i);
      if (open.has(i)) return 0;
      open.add(i);
      const c = 1 + Math.max(-1, ...(path[0] === i ? [] : g.gates[i][2]).map(from).filter((j) => j != null && j !== i).map((j) => place(j, open)));
      open.delete(i);
      col.set(i, c);
      return c;
    };
    chosen.forEach((i) => place(i));
    const cols = [];
    for (const i of chosen) (cols[col.get(i)] ||= []).push(i);
    for (let c = 0; c < cols.length; c++) cols[c] ||= [];
    const order = new Map(), rank = () => cols.forEach((x) => x.forEach((i, k) => order.set(i, k / Math.max(1, x.length))));
    rank();
    for (let n = 0; n < 6; n++) {                                       // each cell moves towards the middle of those it is joined to
      const near = (i) => { const all = n % 2 ? g.gates[i][3].flatMap((b) => (g.readers.get(b) || []).filter((j) => has.has(j) && from(b) === i)) : g.gates[i][2].map(from).filter((j) => j != null); return all.length ? all.reduce((a, j) => a + order.get(j), 0) / all.length : order.get(i); };
      cols.forEach((x) => { const at = new Map(x.map((i) => [i, near(i)])); x.sort((a, b) => at.get(a) - at.get(b)); });
      rank();
    }
    const at = new Map(), inputs = new Map(), W = 92, label = 118;
    let x = 4, tall = 0;
    for (const c of cols) {
      let y = 6;
      const names = c.some((i) => shown(i).some((p) => p.from == null));
      x += names ? label : 34;
      for (const i of c) {
        const n = Math.max(shown(i).length, outs(i).length, 1), tallness = n * H + 20;
        at.set(i, [x, y, W, tallness]);
        y += tallness + 12;
      }
      tall = Math.max(tall, y);
      x += W;
    }
    function shown(i) {
      if (!inputs.has(i)) {
        const [t, , ins] = g.gates[i], pins = g.types[t][3], rows = [];
        ins.forEach((b, k) => { if (!g.clocks.has(b)) rows.push({ b, pin: pins[k], from: from(b) }); });
        inputs.set(i, rows.length > 24 ? [...rows.slice(0, 24), { more: rows.length - 24, from: null }] : rows);
      }
      return inputs.get(i);
    }
    function outs(i) { return g.gates[i][3].map((b, k) => ({ b, k })).filter(({ b }) => typeof b === "number" && g.readers.has(b)).slice(0, 24); }
    for (const c of cols) { const all = Math.max(0, ...c.map((i) => at.get(i)[1] + at.get(i)[3])), shift = (tall - all) / 2; for (const i of c) at.get(i)[1] += Math.max(0, shift); }
    const wires = [], boxes = [], byGate = new Map(), touch = (i, w) => (byGate.get(i) || byGate.set(i, []).get(i)).push(w);
    const cut = (s, n) => (s.length > n ? "…" + s.slice(1 - n) : s);
    const key = (f) => ({ role: "button", tabindex: "0", onclick: f, onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); f(); } } });
    for (const i of chosen) {
      const [cx, cy, w, tallness] = at.get(i), t = g.type(i), kind = t[2], kids = [];
      shown(i).forEach((p, k) => {
        const y = cy + 20 + k * H + H / 2 - 4;
        if (p.more) { kids.push(h("text", { x: cx - 6, y: y + 4, "text-anchor": "end" }, `and ${p.more} more`)); return; }
        if (kind !== "block" && kind !== "macro") kids.push(h("text", { class: "pin", x: cx + 5, y: y + 3.5 }, p.pin));
        if (p.from != null) {
          const [fx, fy, fw] = at.get(p.from), slot = Math.max(0, outs(p.from).findIndex((o) => o.b === p.b)), sy = fy + 20 + slot * H + H / 2 - 4, sx = fx + fw, m = Math.max(14, (cx - sx) / 2);
          const next = path.indexOf(i), hot = next > 0 && path[next - 1] === p.from, line = h("path", { class: "wire" + (hot ? " path" : ""), d: `M${sx} ${sy}C${sx + m} ${sy} ${cx - m} ${y} ${cx} ${y}` });
          wires.push(line); touch(i, line); touch(p.from, line);
        } else {
          const d = g.driver.get(p.b), name = g.name(p.b) || (d ? `${short(g.type(d[0])[0])}'s ${g.type(d[0])[4][d[1]] || "output"}` : "nothing"), text = h("text", { x: cx - 8, y: y + 3.5, "text-anchor": "end" }, title(name), cut(name, 17));
          kids.push(h("line", { class: "wire", x1: cx - 5, x2: cx, y1: y, y2: y }), d ? h("g", { class: "go", ...key((e) => { e?.stopPropagation?.(); signal(p.b); }), "aria-label": `What is behind ${name}` }, text) : text);
        }
      });
      outs(i).forEach((o, k) => { const y = cy + 20 + k * H + H / 2 - 4; if (kind !== "block" && kind !== "macro") kids.push(h("text", { class: "pin", x: cx + w - 5, y: y + 3.5, "text-anchor": "end" }, t[4][o.k])); });
      const own = g.gates[i][4], box = h("g", { "data-cell": i, class: `cell ${kind === "logic" ? "" : "state"} ${onPath.has(i) ? "path" : ""}` },
        h("g", { ...key(() => pick(i)), "aria-label": `${short(t[0])}${own ? ", " + own : ""}` }, h("rect", { x: cx, y: cy, width: w, height: tallness, rx: 3 }), h("text", { x: cx + 5, y: cy + 12 }, title(own || t[0]), cut(own || short(t[0]), 15))), kids);
      boxes.push([i, box]);
    }
    const of = new Map(boxes);
    function pick(i) {
      for (const [j, b] of of) b.classList.toggle("on", j === i);
      for (const w of wires) w.classList.remove("on");
      for (const w of byGate.get(i) || []) w.classList.add("on");
      const [t, area, kind] = g.type(i), drives = g.gates[i][3].filter((b) => typeof b === "number").map(g.name).filter(Boolean), reads = new Set(g.gates[i][3].flatMap((b) => g.readers.get(b) || [])).size;
      foot.replaceChildren(h("b", {}, short(t)), area ? `, ${um(area)}, ` : ", ", ...places(g, i), drives.length ? `. It gives ${drives.slice(0, 4).join(", ")}${drives.length > 4 ? ` and ${drives.length - 4} more` : ""}` : "", `. ${reads} cell${reads === 1 ? " reads" : "s read"} it. `,
        kind === "block" && byModule.has(t) ? h("button", { onclick: () => open(t) }, "Open the block") : kind === "logic" || g.gates[i][2].length ? h("button", { onclick: () => signal(g.gates[i][3].find((b) => typeof b === "number"), i) }, "Show what is behind it") : "");
    }
    return h("svg", { width: x + 12, height: tall + 6, role: "group", "aria-label": `${chosen.length} cells` }, wires, boxes.map(([, b]) => b));
  }
  function show(i) {                                                     // the sheet scrolls to a cell, and the page stays where it is
    const cell = sheet.querySelector(`[data-cell="${i}"] rect`);
    if (!cell) return;
    const a = cell.getBoundingClientRect(), b = sheet.getBoundingClientRect();
    sheet.scrollBy({ left: a.left + a.width / 2 - b.left - b.width / 2, top: a.top + a.height / 2 - b.top - b.height / 2 });
  }
  const say = (...x) => foot.replaceChildren(...x);

  // --- what is on the sheet
  const module = () => trail[trail.length - 1];
  function crumbs() {
    const block = byModule.get(module()), buttons = trail.slice(0, -1).map((m, k) => h("button", { class: "btn", onclick: () => { trail.length = k + 1; parts(); } }, byModule.get(m).title, " ›"));
    const press = (id, label, f) => h("button", { class: "btn", "aria-pressed": String(view === id), onclick: f }, label);
    const list = "gate-signals", field = h("input", { class: "field", list, placeholder: "Signal", "aria-label": "Show what is behind a signal", onfocus: names, onchange: async (e) => { const g = await cells(module()), b = g?.named.get(e.target.value.trim()); if (b != null) signal(b); else say(`There is no signal ${e.target.value} among the cells. It may have been made simpler.`); } }), options = h("datalist", { id: list });
    async function names() { const g = await cells(module()); if (g && !options.childNodes.length) options.replaceChildren(...[...g.named.keys()].slice(0, 2000).map((n) => h("option", { value: n }))); }
    bar.replaceChildren(...buttons, h("b", {}, block.title), press("parts", "Parts", () => parts()), ...(block.gates && cellCount(block) <= MOST ? [press("all", "All cells", all)] : []), ...(data.paths.length ? [press("path", "Slowest path", () => slowest(0))] : []), ...(block.gates ? [field, options] : []));
  }
  const cellCount = (b) => b.groups.reduce((a, x) => a + x.cells, 0);
  const areas = new Map();
  (function sum(b) { areas.set(b.module, b.all.logic + b.all.registers + b.all.memories); b.inside.forEach(sum); })(data.blocks);
  function open(m) { trail.push(m); parts(); }
  function parts(all_) {
    view = "parts"; crumbs();
    const block = byModule.get(module()), rows = block.groups.map((x, k) => ({ ...x, k, size: x.opens ? areas.get(x.opens) || 0 : x.area })).filter((x) => x.kind !== "input" && x.kind !== "output").sort((a, b) => b.size - a.size || b.cells - a.cells);
    const most = Math.max(...rows.map((x) => x.size), 1e-9), some = all_ ? rows : rows.slice(0, 24);
    sheet.replaceChildren(h("div", { class: "parts" }, some.map((x) => h("button", { onclick: () => (x.opens && byModule.has(x.opens) ? open(x.opens) : part(x.k)) }, h("small", {}, KIND[x.kind]), h("span", { title: x.name }, text(x), h("i", { style: `width:${(100 * x.size) / most}%` })),
      h("span", { class: "n" }, x.opens ? "" : `${x.cells.toLocaleString("en-US")} cell${x.cells === 1 ? "" : "s"}`), h("span", { class: "n" }, x.size ? um(x.size) : ""))),
      rows.length > some.length ? h("button", { onclick: () => parts(true) }, h("small", {}, ""), h("span", {}, `And ${rows.length - some.length} smaller parts`)) : null));
    say(block.gates ? "Choose a part to see its cells, or a signal to see what is behind it." : "This block has too many cells to be drawn one by one. Choose a smaller block with the option top.");
  }
  const text = (x) => (x.kind === "shared" ? (x.name ? "from " + x.name : "its line isn't known") : x.name);
  async function part(k) {
    view = "part"; crumbs();
    const g = await cells(module());
    if (!g) return say("This block has too many cells to be drawn one by one.");
    const x = g.block.groups[k], mine = [];
    g.gates.forEach((r, i) => { if (r[1] === k) mine.push(i); });
    const title = h("p", {}, h("b", {}, `${KIND[x.kind]} `), x.at ? lineButtonIn(x) : text(x), `: ${mine.length.toLocaleString("en-US")} cell${mine.length === 1 ? "" : "s"}`);
    if (mine.length <= MOST) { sheet.replaceChildren(title, schematic(g, mine)); return say("Choose a cell for its line and what it drives. A blue name goes on to what is behind it."); }
    const by = new Map();
    for (const i of mine) for (const b of g.gates[i][3]) { const name = g.nets[b]; if (name) { const base = name.replace(/\[[^[]*\]$/, ""); (by.get(base) || by.set(base, []).get(base)).push([name, b]); } }
    const list = [...by].slice(0, 120);
    sheet.replaceChildren(title, h("p", { class: "muted" }, "Too many to read at once. Choose one of its signals to see the cells behind it."), h("div", { class: "names" }, list.length ? list.map(([base, all]) => (all.length === 1 ? h("button", { onclick: () => signal(all[0][1]) }, all[0][0]) : h("button", { onclick: () => bits(title, all) }, `${base}[…]`))) : h("button", { onclick: () => signal(g.gates[mine[mine.length - 1]][3][0]) }, "None has a name. Show one of the cells")));
    say(by.size > 120 ? `The first 120 of ${by.size} signals. The field above finds any.` : "");
  }
  const lineButtonIn = (x) => h("button", { class: "btn", onclick: () => goTo(...x.at) }, x.kind === "line" ? x.name : `${x.name}, ${x.at[0]}:${x.at[1]}`);
  function bits(title, all) { sheet.replaceChildren(title, h("div", { class: "names" }, all.map(([name, b]) => h("button", { onclick: () => signal(b) }, name)))); }
  async function signal(net, gate) {
    view = "signal"; crumbs();
    const g = await cells(module());
    if (!g.driver.has(net)) return say(`${g.name(net) || "This"} comes from outside the block.`);
    const got = behind(g, net);
    sheet.replaceChildren(h("p", {}, "Behind ", h("b", {}, g.name(net) || short(g.type(gate ?? g.driver.get(net)[0])[0])), got.length >= NEAR ? `: the nearest ${NEAR} cells` : `: ${got.length} cell${got.length === 1 ? "" : "s"}, back to the registers and inputs`), schematic(g, got));
    show(got[0]);
    say("Its driver is at the right. A blue name goes on to what is behind it.");
  }
  async function all() {
    view = "all"; crumbs();
    const g = await cells(module());
    sheet.replaceChildren(schematic(g, g.gates.map((_, i) => i)));
    say("Choose a cell for its line and what it drives.");
  }
  async function slowest(n) {
    view = "path";
    const p = data.paths[n], runs = [];
    p.steps.forEach((s, k) => { const last = runs[runs.length - 1]; if (last && last.block === s.block) last.steps.push([s, k]); else runs.push({ block: s.block, module: s.module, steps: [[s, k]] }); });
    trail.length = 1; crumbs();
    const choose = h("select", { class: "field", "aria-label": "Path", onchange: (e) => slowest(+e.target.value) }, data.paths.map((x, k) => h("option", { value: k, selected: k === n }, `to ${x.to}, ${KX.num(x.ps)} ps`)));
    bar.append(choose);
    const out = [h("p", {}, `From ${p.from.join(" or ")} to `, h("b", {}, p.to), `: ${KX.num(p.ps)} ps without wires`, p.exact ? "." : ". Followed back from the latest input at each cell, so another path may be as slow."),
      h("div", { class: "times", role: "group", "aria-label": "The time each cell adds" }, p.steps.map((s) => h("button", { style: `flex:${Math.max(s.adds, 0.5)}`, title: `${short(s.cell)} adds ${s.adds} ps`, "aria-label": `${short(s.cell)} adds ${s.adds} ps`, onclick: (e) => { tell(s); show(s.gate); for (const b of e.target.parentElement.children) b.classList.toggle("on", b === e.target); } })))];
    for (const r of runs) {
      const g = await cells(r.module), ids = r.steps.map(([s]) => s.gate);
      if (runs.length > 1) out.push(h("p", {}, h("b", {}, r.block || "The top"), ` ${r.steps.length} cell${r.steps.length === 1 ? "" : "s"}`));
      if (g) out.push(schematic(g, ids, ids));
    }
    sheet.replaceChildren(...out);
    function tell(s) { say(h("b", {}, short(s.cell)), ` adds ${s.adds} ps and is done at ${s.at} ps. It drives ${s.drives}. `, ...(s.lines.length ? [s.sure ? "" : "One of ", ...s.lines.flatMap(([f, l], k) => [k ? ", " : "", lineButton(f, l)])] : ["Its line isn't known."])); }
    say("The bar is the time each cell adds. Choose a piece of it, or a cell.");
  }
  if (byModule.get(module()).gates && cellCount(byModule.get(module())) <= MOST) await all(); else parts();
}
