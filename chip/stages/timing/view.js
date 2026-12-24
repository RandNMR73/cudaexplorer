// view.js: how much time the registers have to spare, the slowest paths step by step, and when the clock reaches the registers. docs/CHIP_TIMING.md says what each means.
const STYLE = `
.tim { container-type: inline-size; } .tim h4 { margin: 18px 0 2px; font-weight: 600; } .tim p { margin: 0 0 8px; color: var(--muted); max-width: 76ch; } .tim select.field { max-width: 100%; margin: 0 0 10px; }
.tim .hist { display: flex; align-items: flex-end; gap: 2px; height: 120px; border-bottom: 1px solid var(--border); position: relative; } .tim .hist .col { flex: 1 1 0; max-width: 24px; height: 100%; display: flex; align-items: flex-end; border: 0; padding: 0; background: none; }
.tim .hist .col i { display: block; width: 100%; background: var(--s1); border-radius: 4px 4px 0 0; } .tim .hist .col.late i { background: var(--bad); } .tim .hist .col:hover, .tim .hist .col:focus-visible { background: var(--hit); outline: none; }
.tim .hist .zero { position: absolute; top: -4px; bottom: 0; border-left: 1.5px dashed var(--muted); pointer-events: none; } .tim .hist .zero span { position: absolute; top: -2px; left: 4px; font-size: 12px; line-height: 1; color: var(--muted); white-space: nowrap; }
.tim .hist { margin-top: 10px; } .tim .axis { display: flex; justify-content: space-between; color: var(--muted); font-size: 12px; margin-top: 3px; }
.tim .key { display: flex; flex-wrap: wrap; gap: 4px 16px; color: var(--muted); font-size: 12px; margin: 0 0 8px; } .tim .key i { display: inline-block; width: 10px; height: 10px; border-radius: 2px; margin-right: 6px; vertical-align: -1px; }
.tim .steps { display: grid; gap: 1px; } .tim .step { display: grid; grid-template-columns: minmax(0, 190px) minmax(0, 1fr) 62px minmax(0, 130px); gap: 10px; align-items: center; min-height: 24px; padding: 1px 4px; border-radius: var(--r1); } .tim .step:hover, .tim .step:focus-visible { background: var(--chip); outline: none; }
.tim .step > * { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; } .tim .step .n { text-align: right; } .tim .step button { border: 0; background: none; padding: 0; color: var(--info); cursor: pointer; text-align: left; font: inherit; } .tim .step small { color: var(--muted); font-size: 12px; }
.tim .rail { position: relative; height: 12px; overflow: visible !important; } .tim .rail i { position: absolute; top: 0; height: 12px; min-width: 1px; } .tim .rail i.cell { background: var(--s1); } .tim .rail i.wire { background: var(--s2); } .tim .rail i.other { background: var(--muted); }
@container (max-width: 620px) { .tim .step { grid-template-columns: minmax(0, 1fr) 58px minmax(0, 104px); padding: 4px; } .tim .step .rail { grid-column: 1 / -1; grid-row: 2; } }
@media (pointer: coarse) { .tim .step { min-height: 40px; } }`;

export default async function draw(host, { result, output, goTo, KX }) {
  const h = KX.h, data = result.data, ns = (x) => `${(+x).toFixed(3)} ns`, tip = (text) => ({ onpointermove: (e) => KX.tip(e, text), onpointerleave: () => KX.tip(null, ""), onfocus: (e) => { const r = e.target.getBoundingClientRect(); KX.tip({ clientX: r.left, clientY: r.top }, text); }, onblur: () => KX.tip(null, "") });
  if (!data) return;
  const out = [h("style", {}, STYLE)];
  const round = (x, step) => +x.toFixed(Math.max(0, Math.ceil(-Math.log10(step) + 1e-9)));

  // --- how many registers have how much to spare
  function columns(bins, from, step, late, unit, what) {
    const most = Math.max(...bins), label = (i) => `${round(from + i * step, step)} to ${round(from + (i + 1) * step, step)} ${unit}`;
    return [h("div", { class: "hist", style: `max-width:${26 * bins.length}px`, role: "group", "aria-label": what }, ...bins.map((n, i) => h("button", { type: "button", class: "col" + (late && from + i * step < -1e-9 ? " late" : ""), "aria-label": `${n} from ${label(i)}`, ...tip(`${n} from ${label(i)}`) },
      h("i", { style: `height:${n ? Math.max(2, 100 * n / most) : 0}%` }))), late && from < 0 && from + bins.length * step > 0 && h("div", { class: "zero", style: `left:calc(${100 * -from / step / bins.length}% - 2px)` }, h("span", {}, "0"))), h("div", { class: "axis", style: `max-width:${26 * bins.length}px` }, h("span", {}, `${round(from, step)}`), h("span", {}, `${round(from + bins.length * step, step)} ${unit}`))];
  }
  const g = data.histogram;
  if (g) {
    const slack = g.of === "slack", late = slack ? g.bins.reduce((s, n, i) => s + (g.from + i * g.step < -1e-9 ? n : 0), 0) : 0;
    out.push(h("h4", {}, slack ? "Time to spare at each register (setup slack)" : "The clock period each register needs"),
      h("p", {}, slack ? (late ? "Left of zero is too late. Those are drawn in red." : "Nothing is left of zero, so every value arrives in time.") : "The one furthest right sets the fastest clock. With a period, this shows who is late."),
      ...columns(g.bins, g.from, g.step, slack, "ns", "Registers by time"));
  }

  // --- a path, step by step
  const paths = [...data.paths.max.map((p) => [p, ""]), ...data.paths.min.map((p) => [p, "too fast? "])];
  if (paths.length) {
    const sheet = h("div", {});
    const name = ([p, way]) => `${way}${p.from.text} to ${p.to.text}: ${p.slack == null || !data.period ? `needs ${ns(p.needs)}` : `${ns(p.slack)} to spare`}`;
    const show = (i) => {
      const [p, way] = paths[i], rows = [];
      let at = 0;
      if (p.launch_ns > 1e-6) rows.push({ name: p.from.port ? "before the design" : "the clock's way there", type: "", parts: [["other", p.launch_ns]], at: p.from.at });
      for (const s of p.steps) rows.push({ name: s.label || s.signal || s.name, type: s.cell, parts: [["wire", s.wire_ns], ["cell", s.cell_ns]], at: s.at, more: `${s.name}, pin ${s.pin}: ${s.loads} ${s.loads === 1 ? "load" : "loads"}, ${KX.num(s.load_fF, 1)} fF, edge ${ns(s.edge_ns)}` });
      if (p.last_wire_ns >= 0.0005) rows.push({ name: "wire to the end", type: "", parts: [["wire", p.last_wire_ns]], at: p.to.at });
      if (!way && p.check_ns > 0) rows.push({ name: p.to.port ? "after the design" : "must be there before the edge", type: "", parts: [["other", p.check_ns]], at: p.to.at });
      const all = rows.reduce((s, r) => s + r.parts.reduce((a, x) => a + x[1], 0), 0) || 1;
      sheet.replaceChildren(h("div", { class: "steps" }, ...rows.map((r) => {
        const bars = [], time = r.parts.reduce((a, x) => a + x[1], 0);
        for (const [kind, t] of r.parts) { if (t > 0) bars.push(h("i", { class: kind, style: `left:${100 * at / all}%;width:${100 * t / all}%` })); at += t; }
        const said = [`${ns(time)}: ${r.name}`, r.type, ...r.parts.filter((x) => x[0] !== "other").map(([k, t]) => `${k} ${ns(t)}`), r.more].filter(Boolean).join("\n");
        return h("div", { class: "step", tabindex: 0, ...tip(said) }, h("span", {}, r.name, " ", h("small", {}, short(r.type))), h("span", { class: "rail" }, ...bars), h("span", { class: "n" }, time.toFixed(3)),
          r.at ? h("button", { type: "button", onclick: () => goTo(r.at[0], r.at[1]) }, `${r.at[0]}:${r.at[1]}`) : h("small", {}, r.type ? "no single line" : ""));
      })));
    };
    out.push(h("h4", {}, "The slowest paths, step by step"), h("p", {}, `Each bar starts where the one above ends. ${data.wires_said}`),
      h("select", { class: "field", "aria-label": "Path", onchange: (e) => show(+e.target.value) }, ...paths.map((p, i) => h("option", { value: i }, name(p)))),
      h("div", { class: "key" }, h("span", {}, h("i", { style: "background:var(--s1)" }), "in the cell, ns"), h("span", {}, h("i", { style: "background:var(--s2)" }), "in the wire before it"), h("span", {}, h("i", { style: "background:var(--muted)" }), "outside the logic")), sheet);
    show(0);
  }

  // --- the clock's tree
  const t = data.tree;
  if (t) out.push(h("h4", {}, "When the clock reaches each register"), h("p", {}, `${t.cells} cells carry it to ${t.registers} registers: first ${t.first_at} at ${ns(t.first)}, last ${t.last_at} at ${ns(t.last)}. The difference, ${ns(t.last - t.first)}, is the skew.`),
    ...columns(t.bins, t.first, t.step, false, "ns", "Registers by when the clock arrives"));
  host.replaceChildren(h("div", { class: "tim" }, ...out));
}
const short = (t) => t.replace(/^sky130_fd_sc_hd__/, "").replace(/_ASAP7_75t_R$/, "");
