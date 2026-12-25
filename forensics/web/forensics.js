/* forensics.js: which die a chip is, as a floor grid with the parts that are off left hollow, and the evidence beside it. */
"use strict";
(() => {
  const { $, h, call, kind: tag } = KX;
  KX.theme();
  let S = null, now = null;                         // the state; {die, chip, verdict, paint}
  const KIND = { read: "Read", measured: "Measured", documented: "Documented", inferred: "Inferred" };
  const kind = (k) => h("span", { class: "kind " + k }, KIND[k] || k);
  const said = (s) => (s.link ? h("a", { href: s.link, target: "_blank", rel: "noreferrer" }, s.text) : s.text);
  const many = (lv, n) => S.levels[lv][n === 1 ? 0 : 1];
  const SMALL = new Set(["sm", "cu"]), SKIP = /_mb$|_bits$|^rop$/;

  function list() {
    const q = $("q").value.toLowerCase().split(/\s+/).filter(Boolean), out = [];
    S.here.chips.forEach((c, i) => out.push(i ? null : h("h2", {}, "This computer"), h("button", { "aria-current": String(now && now.chip === c), onclick: () => chip(S.here, i) },
      h("span", {}, c.name || c.die_name || "Unknown chip"), h("small", {}, c.sure === "unknown" ? "" : c.sure + " certainty"))));
    let maker = "";
    for (const d of S.dies) {
      if (!q.every((w) => [d.name, d.maker, d.family, ...d.products].join(" ").toLowerCase().includes(w))) continue;
      if (d.maker !== maker) out.push(h("h2", {}, maker = d.maker));
      out.push(h("button", { "aria-current": String(!!now && !now.chip && now.die && now.die.id === d.id), title: d.products.join(", "), onclick: () => (location.hash = "die=" + d.id) },
        h("span", {}, d.name), h("small", {}, d.count ? `${d.count} ${d.of}` : ""), h("small", { class: "p" }, d.products.join(", "))));
    }
    $("list").replaceChildren(...(out.length ? out.filter(Boolean) : [h("p", { class: "note" }, "Nothing has that name.")]));
  }

  /* What each leaf of the grid is: on, off (its place is known), guess (off, but only the number is known) or none (no such slot). */
  function leaves(die, paint) {
    const { levels, each, short } = die.layout, per = each.slice(1).reduce((a, b) => a * b, 1);
    if (paint.groups) {
      const at = levels.indexOf(paint.groups.level), below = each.slice(at + 1).reduce((a, b) => a * b, 1);
      const slots = Math.max(each[at], ...paint.groups.groups.map((g) => (g || []).length));
      return paint.groups.groups.map((g) => (g || Array(slots).fill(0)).flatMap((x) => Array(below).fill(x ? "on" : "off")));
    }
    const top = each[0], all = Array.from({ length: top }, () => Array(per).fill("on"));
    const leaf = levels[levels.length - 1], n = paint.on && paint.on[leaf], flat = [];
    if (short) for (let i = 0, k = top * per - die.design[leaf].n; i < k; i++) all[top - 1][per - 1 - i] = "none";
    for (const b of all) for (let j = 0; j < per; j++) if (b[j] !== "none") flat.push([b, j]);
    if (n != null) for (const [b, j] of flat.slice(n)) b[j] = "guess";
    return all;
  }

  function floor(die, paint) {
    const { levels, each } = die.layout, units = leaves(die, paint), leaf = levels[levels.length - 1], pair = levels.length > 2 && each[each.length - 1] === 2;
    const cell = (s, extra) => h("i", { class: "cell " + (extra || "") + (s === "on" ? "" : " " + s) });
    const cols = (n) => (n <= 5 ? n : n <= 8 ? 4 : n <= 12 ? 5 : n <= 20 ? 5 : n <= 40 ? 10 : 14);
    const blocks = units.map((cells, i) => {
      const on = cells.filter((s) => s === "on").length;
      const groups = pair ? Array.from({ length: cells.length / 2 }, (_, j) => h("div", { class: "duo" }, cell(cells[2 * j]), cell(cells[2 * j + 1]))) : cells.map((s) => cell(s));
      const c = cols(groups.length);
      return h("div", { class: "block" + (on ? "" : " off") }, h("span", {}, `${S.levels[levels[0]][0]} ${i}`.replace("line of Tensix", die.id === "blackhole" ? "column" : "row")),
        h("div", { class: "in", style: `grid-template-columns: repeat(${pair ? Math.min(c, 4) : c}, max-content)` }, groups));
    });
    const beside = Object.keys(die.design).filter((k) => !levels.includes(k) && !SKIP.test(k) && die.design[k].n <= 40 && !["sa", "wgp", "tpc", "gpc", "ccx"].includes(k)).map((k) => {
      const full = paint.full && paint.full[k] != null ? paint.full[k] : die.design[k].n, on = paint.on && paint.on[k] != null ? paint.on[k] : null;
      return h("div", { class: "block" }, h("span", {}, on != null && on < full ? `${on} of ${full} ${many(k, full)}` : `${full} ${many(k, full)}` + (paint.on && on == null ? " in the design" : "")),
        h("div", { class: "in", style: `grid-template-columns: repeat(${Math.min(full, 8)}, max-content)` }, Array.from({ length: full }, (_, i) => cell(on != null && i >= on ? "guess" : "on", k === "e_core" ? "e" : k === "p_core" ? "" : "x"))));
    });
    const flat = units.flat(), n = (s) => flat.filter((x) => x === s).length, has = (s) => n(s) > 0;
    const label = `${die.name}: ${n("on")} ${many(leaf, n("on"))} on, ${n("off") + n("guess")} off`;
    return h("figure", { style: "margin:0" }, h("div", { class: "floor" + (flat.length <= 20 ? " big" : ""), role: "img", "aria-label": label }, h("div", { class: "blocks" }, blocks), beside.length ? h("div", { class: "beside" }, beside) : null),
      h("figcaption", {}, h("div", { class: "key" }, h("span", {}, cell("on"), "On"), has("off") ? h("span", {}, cell("off"), "Off, and the hardware says which") : null,
        has("guess") || beside.some((b) => b.querySelector(".guess")) ? h("span", {}, cell("guess"), "Off, but which ones isn't known: drawn last") : null),
      h("p", { class: "muted", style: "margin-top:8px" }, "A diagram of how many there are and how they are grouped. It doesn't show where anything sits on the silicon.", has("none") ? " Two of the slots don't exist in this design; which GPCs are smaller isn't published." : "")));
  }

  function unitTable(rows) {
    return h("div", { class: "wrap" }, h("table", { class: "t units" }, h("thead", {}, h("tr", {}, ["Unit", "On", "Full design", "Off", "Where the numbers come from"].map((x) => h("th", { scope: "col" }, x)))),
      h("tbody", {}, rows.map((r) => h("tr", { class: r.off > 0 ? "gone" : "", title: r.about }, h("td", {}, r.many[0].toUpperCase() + r.many.slice(1)), h("td", {}, r.on ?? "–"), h("td", {}, r.full ?? "–"), h("td", {}, r.off ?? "–"),
        h("td", {}, r.from))))));
  }

  const compare = (die) => {
    const keys = Object.keys(S.levels).filter((k) => k in die.design || die.products.some((p) => k in p.on));
    const show = (part, k) => (part[k] ? h("td", { title: (part[k].source.kind === "inferred" ? "Worked out: " : "") + part[k].source.text }, String(part[k].n) + (part[k].source.kind === "inferred" ? "*" : "")) : h("td", { class: "muted" }, "–"));
    return [h("h3", {}, "What is cut from it"), h("div", { class: "wrap" }, h("table", { class: "t" }, h("thead", {}, h("tr", {}, h("th", {}, ""), keys.map((k) => h("th", { scope: "col" }, many(k, 2))))),
      h("tbody", {}, h("tr", {}, h("td", {}, "The full design"), keys.map((k) => show(die.design, k))), die.products.map((p) => h("tr", {}, h("td", {}, p.name), keys.map((k) => show(p.on, k))))))),
    h("p", { class: "muted" }, "– not stated by the sources used here. * worked out, not stated. Point at a number for its source.")];
  };

  const disputes = (die) => die.disputes.flatMap((x) => [h("h3", {}, "Sources disagree: " + x.what), h("ul", { class: "plain" }, x.values.map((v) => h("li", {}, h("b", {}, String(v.n)), ": ", said(v.source)))), h("p", { style: "margin-top:6px" }, x.note)]);

  const sources = (die) => {
    const all = new Map();
    for (const part of [die.design, ...die.products.map((p) => p.on)]) for (const v of Object.values(part)) if (v.source.kind !== "inferred") all.set(v.source.text, v.source);
    return [h("h3", {}, "Sources"), h("ul", { class: "plain" }, [...all.values()].map((s) => h("li", {}, said(s))))];
  };

  function timing(t) {
    if (!t) return [h("h3", {}, "Measured"), h("p", { class: "muted" }, "Not timed yet. This takes about a minute and adds what the cores themselves show:"), KX.command(`${KX.me} forensics --time`)];
    const c = t.clusters, near = (a, b) => c.groups && c.groups.some((g) => g.includes(a) && g.includes(b)), at = new Map(c.pairs.map(([a, b, ns]) => [`${a} ${b}`, ns]));
    const grid = h("table", { class: "pairs", "aria-label": "Round trip between cores in nanoseconds" }, h("tr", {}, h("th", {}, "ns"), c.cores.map((x) => h("th", {}, x))),
      c.cores.map((a) => h("tr", {}, h("th", {}, a), c.cores.map((b) => { const ns = at.get(`${Math.min(a, b)} ${Math.max(a, b)}`); return h("td", { class: a !== b && near(a, b) ? "near" : "" }, a === b ? "" : ns == null ? "?" : Math.round(ns)); }))));
    const curves = [["fast", "Performance core", "var(--s1)"], ["slow", "Efficiency core", "var(--s2)"]].filter(([k]) => t.sizes[k] && t.sizes[k].points.length);
    const all = curves.flatMap(([k]) => t.sizes[k].points), X = (b) => 44 + ((Math.log2(b) - 14) / 13) * 440, top = Math.max(...all.map((p) => p[1]), 1), Y = (ns) => 200 - (Math.log10(ns) / Math.log10(top * 1.15)) * 180;
    const ticks = [1, 3, 10, 30, 100, 300].filter((v) => v < top * 1.15), sizes = [16384, 131072, 1048576, 8388608, 67108864];
    const svg = h("svg", { viewBox: "0 0 500 230", role: "img", "aria-label": "Time of one load by how much memory is used" }, ticks.map((v) => [h("line", { x1: 44, x2: 484, y1: Y(v), y2: Y(v), stroke: "var(--grid)" }), h("text", { x: 38, y: Y(v) + 4, "text-anchor": "end" }, v + " ns")]).flat(),
      sizes.map((b) => h("text", { x: X(b), y: 220, "text-anchor": "middle" }, KX.size(b))), curves.map(([k, , colour]) => h("path", { d: t.sizes[k].points.map(([b, ns], i) => (i ? "L" : "M") + X(b).toFixed(1) + " " + Y(Math.max(1, ns)).toFixed(1)).join(""), fill: "none", stroke: colour, "stroke-width": 2 })));
    return [h("h3", {}, "Measured, without asking the system"), h("p", {}, c.why, ` Taken ${t.when}, with a load of ${t.load_before} on the computer.`), h("div", { class: "times", style: "margin-top:10px" },
      h("div", {}, h("p", { class: "muted", style: "margin-bottom:6px" }, "Round trip of one cache line between two cores"), grid),
      h("div", { class: "chart", style: "padding:0" }, h("div", { class: "legend" }, curves.map(([, name, colour]) => h("span", {}, h("i", { style: "border-color:" + colour }), name))), svg, h("p", { class: "muted" }, "Time of one load, by how much memory the chain goes through"))),
      h("p", { class: "muted", style: "margin-top:10px" }, "This shows how the cores that are on are grouped, and roughly how big their caches are. A core that is off never runs, so timing can't show it.")];
  }

  function picker(die, extra) {
    const opts = [...extra, ["The full design", {}], ...die.products.map((p) => [p.name, { on: Object.fromEntries(Object.entries(p.on).map(([k, v]) => [k, v.n])) }])];
    const box = h("div", {}), row = h("div", { class: "pick", role: "group", "aria-label": "Shown in the diagram" });
    const pick = (i) => { box.replaceChildren(floor(die, opts[i][1])); [...row.children].forEach((b, j) => b.setAttribute("aria-pressed", String(i === j))); };
    row.append(...opts.map(([name], i) => h("button", { class: "btn", onclick: () => pick(i) }, name)));
    pick(0);
    return [row, box];
  }

  async function chip(v, i) {
    const c = v.chips[i];
    now = { chip: c, die: null };
    if (location.hash) history.replaceState(null, "", location.pathname);
    list();
    const out = [], die = c.die && (await call("die", { id: c.die }));
    if (now.chip !== c) return;
    if (v.example) out.push(h("p", { class: "made" }, h("b", {}, "Made-up answers, for testing."), " This is not a real chip."));
    out.push(h("h2", {}, c.name || c.die_name || "Unknown chip"));
    const core = c.levels.find((r) => ["sm", "gpu_core", "cu", "tensix", "core"].includes(r.level) && r.on != null), fits = c.products.filter((p) => p.fits).map((p) => p.name);
    if (core) out.push(h("p", { style: "font-size:15px" }, core.full == null ? `${core.on} ${core.many} are on. How many the design has isn't known.` : core.off ? `${core.off} of the die's ${core.full} ${core.many} are switched off.` : `All ${core.full} ${core.many} in the design are on.`,
      c.die_name && c.die_name !== c.name ? ` The die is ${c.die_name}.` : ""));
    out.push(h("p", { style: "margin-top:6px" }, h("span", { class: "sure" }, `Certainty: ${c.sure}` + (["high", "medium"].includes(c.sure) ? ` ${c.scope}.` : ".")), h("span", { class: "muted" }, c.why)));
    for (const x of c.disagreements) out.push(h("p", { class: "error", style: "margin:10px 0 0" }, x));
    if (die) {
      const known = c.off.find((o) => die.layout.levels.includes(o.level));
      const paint = { groups: known && { level: known.level, groups: known.groups }, on: Object.fromEntries(c.levels.filter((r) => r.on != null).map((r) => [r.level, r.on])), full: Object.fromEntries(c.levels.filter((r) => r.full != null).map((r) => [r.level, r.full])) };
      out.push(...picker(die, [["This chip", paint]]));
      out.push(h("h3", {}, "Products with these counts"), h("p", {}, fits.length ? fits.join(", ") + (fits.length > 1 ? ". The counts can't tell them apart." : ".") : "None in the catalogue."));
    }
    out.push(h("h3", {}, "Units"), unitTable(c.levels.map((r) => ({ ...r, from: [r.on_kind ? "On: " + r.on_kind + ". " : "", r.full_kind ? "Full: " + r.full_kind : "", r.full_source && r.full_kind !== "read" ? [", ", said(r.full_source)] : ""].flat() }))));
    out.push(h("h3", {}, "Evidence"), h("ul", { class: "ev" }, c.evidence.map((e) => h("li", {}, kind(e.kind), h("span", {}, e.text)))));
    if (v === S.here && i === 0 && c.maker === "Apple") out.push(...timing(c.timing));
    if (c.notes.length) out.push(h("h3", {}, "Notes"), h("ul", { class: "plain" }, c.notes.map((x) => h("li", {}, x))));
    if (die) out.push(...disputes(die), ...compare(die), ...sources(die));
    $("page").replaceChildren(...out);
    $("page").scrollTop = 0;
  }

  async function die(id) {
    const d = await call("die", { id });
    now = { die: d, chip: null };
    list();
    $("page").replaceChildren(h("h2", {}, d.name), h("p", { class: "muted" }, `${d.maker}, ${d.family}. Counted for one ${d.per}.`), ...picker(d, []), ...compare(d), ...(d.notes.length ? [h("h3", {}, "Notes"), h("ul", { class: "plain" }, d.notes.map((x) => h("li", {}, x)))] : []), ...disputes(d), ...sources(d));
    $("page").scrollTop = 0;
  }

  const wrong = (err) => $("page").replaceChildren(h("p", { class: "error" }, err.message));
  const go = () => { const m = /^#die=([\w-]+)$/.exec(location.hash); (m ? die(m[1]) : S.here.chips.length ? chip(S.here, 0) : die(S.dies[0].id)).catch(wrong); };
  function help() {
    $("about").replaceChildren(h("h2", {}, "Chip forensics"), h("p", {}, "One die is sold as several products, with some of its units switched off. This page says which die a chip is, how many units the whole design has, and which are off here."),
      h("p", {}, "Read: the hardware or its driver said so. Measured: found by timing. Documented: a source says so. Inferred: worked out."), h("h3", {}, "Look at another computer"), ...reading(),
      h("p", {}, "Serial numbers and other numbers of your own unit are never read, shown or saved."), h("button", { class: "btn", onclick: () => $("about").close() }, "Close"));
    $("about").showModal();
  }
  /* what a reading is and how to get one: in the help, before a file is chosen, and beside a wrong one */
  const reading = () => [h("p", {}, "A reading is a small file with what a computer says of its own chips: names, counts and clocks, no serial numbers. Make it on that computer, bring the file here and open it. It is read on this computer and sent nowhere."),
    h("p", {}, "This Mac (on another one, use its own path to explorer.py):"), KX.command(KX.me + " forensics --save reading.json"), h("p", {}, "An NVIDIA card on Linux. The script needs nothing else, so copy it there:"), KX.command("python3 forensics/nvidia_probe.py > reading.json"),
    h("p", {}, "A Tenstorrent card, with tt-umd's tool:"), KX.command("topology -f reading.yaml")];
  function pickFile() {
    $("about").replaceChildren(h("h2", {}, "Open a reading"), ...reading(), h("p", {}, h("button", { class: "btn main", onclick: () => { $("about").close(); $("file").click(); } }, "Choose the file…"), " ", h("button", { class: "btn", onclick: () => $("about").close() }, "Cancel")));
    $("about").showModal();
  }
  $("open").addEventListener("click", pickFile);
  $("file").addEventListener("change", async () => {
    const f = $("file").files[0];
    $("file").value = "";
    if (!f) return;
    try { const v = await call("open", { text: await f.text() }); if (!v.chips.length) throw new Error("There is no chip in this reading."); await chip(v, 0); } catch (err) { wrong(err); $("page").append(h("h3", {}, "How to make a reading"), ...reading()); }
  });
  $("q").addEventListener("input", () => S && list());
  $("help").addEventListener("click", help);
  const palette = KX.palette(() => [["This computer", () => { history.replaceState(null, "", location.pathname); go(); }], ["Open a reading", pickFile], ["Find a die or product", () => $("q").focus(), "/"], ...(S ? S.dies.map((d) => ["Show " + d.name, () => (location.hash = "die=" + d.id)]) : []), ["Switch light and dark", KX.flip], ["Help", help, "?"]]);
  $("commands").addEventListener("click", palette);
  KX.keys({ "mod+k": palette, "/": () => $("q").focus(), "?": help, "shift+?": help });
  addEventListener("hashchange", go);
  call("state").then((s) => { S = s; go(); }).catch(wrong);
})();
