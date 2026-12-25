// view.js: where the power goes: over the run, by kind, and by line of the source. docs/CHIP_POWER.md says what is counted.
const STYLE = `
.pow { container-type: inline-size; } .pow h4 { margin: 18px 0 2px; font-weight: 600; } .pow p { margin: 0 0 8px; color: var(--muted); max-width: 76ch; } .pow .key { display: flex; flex-wrap: wrap; gap: 4px 16px; color: var(--muted); font-size: 12px; margin: 0 0 8px; }
.pow .key i { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 6px; vertical-align: -1px; }
.pow .plot { position: relative; height: 140px; } .pow .plot svg { position: absolute; inset: 0; width: 100%; height: 100%; display: block; overflow: visible; } .pow .plot .line { fill: none; stroke: var(--s1); stroke-width: 2; stroke-linejoin: round; vector-effect: non-scaling-stroke; }
.pow .plot .wash { fill: var(--s1); opacity: .1; } .pow .plot .grid { stroke: var(--grid); stroke-width: 1; vector-effect: non-scaling-stroke; } .pow .plot .cross { position: absolute; top: 0; bottom: 0; width: 1px; background: var(--muted); } .pow .plot:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
.pow .plot span { position: absolute; left: 0; font-size: 12px; color: var(--muted); line-height: 1; } .pow .axis { display: flex; justify-content: space-between; color: var(--muted); font-size: 12px; margin-top: 3px; }
.pow .rows { display: grid; gap: 1px; } .pow .row { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 34%) 78px; gap: 12px; align-items: center; min-height: 26px; padding: 1px 4px; border: 0; background: none; text-align: left; font: inherit; color: inherit; border-radius: var(--r1); }
.pow button.row { cursor: pointer; } .pow .row:hover, .pow .row:focus-visible { background: var(--chip); outline: none; } .pow .row > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } .pow .row .n { text-align: right; } .pow .row code { font: 12px var(--code); } .pow .row small { color: var(--info); font-size: 12px; margin-right: 8px; }
.pow .bar { display: flex; gap: 2px; height: 12px; } .pow .bar i { height: 12px; } .pow .bar i:last-child { border-radius: 0 4px 4px 0; } .pow .bar .a { background: var(--s1); } .pow .bar .b { background: var(--s2); }
@container (max-width: 620px) { .pow .row { grid-template-columns: minmax(0, 1fr) 78px; padding: 4px; } .pow .row .bar { grid-column: 1 / -1; grid-row: 2; } }
@media (pointer: coarse) { .pow .row { min-height: 40px; } }`;
const UNITS = [[1, "W"], [1e-3, "mW"], [1e-6, "µW"], [1e-9, "nW"], [1e-12, "pW"]];

export default async function draw(host, { result, goTo, KX }) {
  const h = KX.h, data = result.data, svg = (tag, props) => { const e = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const [k, v] of Object.entries(props)) e.setAttribute(k, v); return e; };
  if (!data?.watts) return;
  const watts = (w) => { const [by, unit] = UNITS.find(([b]) => w >= b) || UNITS[4]; return `${KX.num(w / by)} ${unit}`; }, share = (w) => `${(100 * w / data.watts).toFixed(1)}%`;
  const tip = (text) => ({ onpointermove: (e) => KX.tip(e, text), onpointerleave: () => KX.tip(null, ""), onfocus: (e) => { const r = e.target.getBoundingClientRect(); KX.tip({ clientX: r.left, clientY: r.top }, text); }, onblur: () => KX.tip(null, "") });
  const out = [h("style", {}, STYLE)], assumed = data.assumed ? " Switching is assumed, not simulated." : "";

  // --- over the run
  const ws = data.windows || [];
  if (ws.length > 1) {
    const top = nice(Math.max(...ws.map((w) => w.watts))), n = ws.length, x = (i) => 100 * i / n, y = (w) => 100 - 100 * w / top;
    const line = ws.map((w, i) => `${i ? "L" : "M"}${x(i)},${y(w.watts)}L${x(i + 1)},${y(w.watts)}`).join("");
    const cross = h("div", { class: "cross", hidden: true }), box = svg("svg", { viewBox: "0 0 100 100", preserveAspectRatio: "none", "aria-hidden": "true" });
    for (const g of [0, 50]) box.append(svg("line", { class: "grid", x1: 0, x2: 100, y1: g, y2: g }));
    box.append(svg("path", { class: "wash", d: `${line}L100,100L0,100Z` }), svg("path", { class: "line", d: line }), svg("line", { class: "grid", x1: 0, x2: 100, y1: 100, y2: 100 }));
    let at = -1;
    const show = (i, e) => { at = Math.max(0, Math.min(n - 1, i)); const w = ws[at]; cross.hidden = false; cross.style.left = `${x(at + .5)}%`; const r = plot.getBoundingClientRect(); KX.tip(e || { clientX: r.left + r.width * (at + .5) / n, clientY: r.top + 20 }, `${watts(w.watts)}\ncycles ${w.first.toLocaleString("en-US")} to ${w.last.toLocaleString("en-US")}`); };
    const hide = () => { cross.hidden = true; KX.tip(null, ""); };
    const plot = h("div", { class: "plot", tabindex: 0, role: "img", "aria-label": `Power over the run, from ${watts(Math.min(...ws.map((w) => w.watts)))} to ${watts(Math.max(...ws.map((w) => w.watts)))}. Left and right arrows step through it.`,
      onpointermove: (e) => { const r = plot.getBoundingClientRect(); show(Math.floor((e.clientX - r.left) / r.width * n), e); }, onpointerleave: hide, onblur: hide,
      onkeydown: (e) => { const d = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (d) { e.preventDefault(); show(at + d); } } }, box, h("span", { style: "top:3px" }, watts(top)), h("span", { style: "top:calc(50% + 3px)" }, watts(top / 2)), cross);
    out.push(h("h4", {}, "Power over the run"), h("p", {}, `Each step is the average of ${(ws[0].last - ws[0].first).toLocaleString("en-US")} cycles or so.`), plot,
      h("div", { class: "axis" }, h("span", {}, `cycle ${ws[0].first.toLocaleString("en-US")}`), h("span", {}, ws[n - 1].last.toLocaleString("en-US"))));
  }

  // --- by kind
  const kinds = data.kinds.filter((k) => k.watts > 0), most = Math.max(...kinds.map((k) => k.watts));
  out.push(h("h4", {}, "By kind"), h("p", {}, `Clock: what the registers use at each edge even when their value stays${data.wires === "routed" ? ", and the tree that brings it to them" : ". The clock's tree isn't built yet, so it is not here"}.${assumed}`),
    h("div", { class: "rows" }, ...kinds.map((k) => h("div", { class: "row", tabindex: 0, ...tip(`${watts(k.watts)}, ${share(k.watts)}\n${k.name}`) }, h("span", {}, k.name), h("span", { class: "bar" }, h("i", { class: "a", style: `width:${100 * k.watts / most}%` })), h("span", { class: "n" }, watts(k.watts))))));

  // --- by line
  const lines = data.lines.slice(0, 14), wide = Math.max(...lines.map((l) => l.watts), 0);
  if (lines.length) out.push(h("h4", {}, "The lines that use the most"), h("p", {}, `${share(data.watts - data.untold)} of the power belongs to one line each. The rest is shared, or was added by the layout.`),
    h("div", { class: "key" }, h("span", {}, h("i", { style: "background:var(--s1)" }), "its registers' clock"), h("span", {}, h("i", { style: "background:var(--s2)" }), "values that change, and leakage")),
    h("div", { class: "rows" }, ...lines.map((l) => h("button", { type: "button", class: "row", onclick: () => goTo(l.file, l.line), ...tip(`${watts(l.watts)}, ${share(l.watts)}\n${l.file}:${l.line}, ${l.cells} cells\nclock ${watts(l.clock)}, leakage ${watts(l.leakage)}`) },
      h("span", {}, h("small", {}, `${l.file}:${l.line}`), h("code", {}, l.source)), h("span", { class: "bar" }, ...[["a", l.clock], ["b", l.watts - l.clock]].filter(([, w]) => w > 0.002 * wide).map(([c, w]) => h("i", { class: c, style: `width:${100 * w / wide}%` }))), h("span", { class: "n" }, watts(l.watts))))));
  host.replaceChildren(h("div", { class: "pow" }, ...out));
}
function nice(x) { const p = 10 ** Math.floor(Math.log10(x)); return [1, 2, 4, 6, 8, 10].find((m) => m * p >= x) * p; }
