/* chip.js: a saved Tenstorrent report closely. Everything drawn comes from /tt/api/, which only reads files. */
"use strict";
(() => {
  const { $, h, call, store, theme, tabs, splitter, tip, num, size, kind } = KX;
  const FAMILY = { compute: "work", scalar: "work", frontend: "work", transfer: "move", memory: "move", dependency: "wait", sync: "wait", unexplained: "unknown" };
  const LETTER = { compute: "C", dependency: "D", transfer: "T", launch: "L", imbalance: "E", memory: "M", sync: "S", scalar: "R", frontend: "F", unexplained: "?" };
  const TILE = { dram: ["D", "DRAM"], ethernet: ["E", "Ethernet"], pcie: ["P", "PCI Express"], arc: ["A", "ARC, board management"], security: ["S", "Security"], l2cpu: ["U", "L2CPU: four x280 processors"], "": ["", "A router with no tile"], tensix: ["", "Tensix"] };
  const WAIT = { front: "waiting for data", back: "waiting for room", sem: "waiting for another core", barrier: "waiting for the network", zone: "the program's own zone" };
  const at = { report: "", run: "", view: "grid", core: null, by: "limit", nets: "both", zoom: null, level: "l1", map: 0 };
  let data = null, names = [], pickTab = null, turn = 0;
  const pct = (x) => (x >= 0.995 ? "100%" : x < 0.0005 ? "0%" : (100 * x).toFixed(x < 0.1 ? 1 : 0) + "%");
  const many = (n, one) => `${n.toLocaleString("en-US")} ${one}${n === 1 ? "" : "s"}`;
  const cap = (s) => s[0].toUpperCase() + s.slice(1);

  /* The address holds the place, so a link leads to the same view. */
  function read() {
    const p = new URLSearchParams(location.hash.slice(1));
    at.report = p.get("report") || at.report; at.run = p.get("run") || ""; at.view = p.get("view") || at.view;
    const c = (p.get("core") || "").split(",").map(Number);
    at.core = c.length === 2 && c.every(Number.isInteger) ? c : null;
  }
  function write() {
    const p = new URLSearchParams({ report: at.report, view: at.view });
    if (at.run) p.set("run", at.run);
    if (at.core) p.set("core", at.core.join(","));
    history.replaceState(null, "", "#" + p.toString().replaceAll("%2C", ",").replaceAll("%40", "@").replaceAll("%2F", "/"));
  }

  const fail = (err) => { $("facts").replaceChildren(); $("tools").replaceChildren(); $("side").replaceChildren(); $("out").replaceChildren(h("div", { class: "error" }, err.message)); };

  async function load(report) {
    at.report = report;
    try {
      const got = await call("programs", { report });
      names = got.programs;
      if (![...$("report").options].some((o) => o.value === report)) $("report").prepend(h("option", { value: report }, report.split("/").slice(-2).join("/")));
      $("report").value = report;
      $("run").replaceChildren(...names.map((r) => h("option", { value: "@" + r.at }, r.cycles == null ? `${r.op}, operation ${r.id}` : `${r.op}, ${num(r.cycles, 0)} cycles` + (names.some((o) => o.chip !== r.chip) ? `, chip ${r.chip}` : ""))));
      $("run").hidden = !names.length;
      if (!names.length) { if (at.view !== "memory") at.view = "noc"; at.run = ""; }
      else if (names[0].cycles == null) { at.view = "memory"; if (!names.some((r) => "@" + r.at === at.run)) at.run = "@" + names.reduce((a, b) => (b.l1 > a.l1 ? b : a)).at; }
      else if (!names.some((r) => "@" + r.at === at.run)) at.run = "@" + names.reduce((a, b) => (b.cycles > a.cycles ? b : a)).at;
      $("run").value = at.run;
      pickTab(at.view);
    } catch (err) { $("report").value = report; fail(err); }
  }

  async function show() {
    const mine = ++turn;
    write();
    $("out").setAttribute("aria-busy", "true");
    try {
      const [x, y] = at.core || [];
      const got = await call(at.view, { report: at.report, run: at.run, x, y });
      if (mine !== turn) return;
      data = got; at.zoom = null; at.map = 0;
      if (at.view === "core") at.core = data.core;
      write(); draw();
    } catch (err) {
      if (mine !== turn) return;
      if (at.view === "core" && at.core) { at.core = null; return show(); }        // that core isn't in this program
      fail(err);
    } finally { $("out").removeAttribute("aria-busy"); }
  }

  function draw() {
    const r = data.run;
    $("facts").replaceChildren(kind("recorded"), h("span", {}, h("b", {}, data.name)), ...(r && r.cycles != null ? [h("span", {}, h("b", {}, num(r.seconds * 1e6, 1) + " µs"), ` ${r.cycles.toLocaleString("en-US")} cycles`), h("span", {}, `Chip ${r.chip}, ${num(data.clock / 1e9, 2)} GHz`)] : []),
      data.example ? h("span", {}, data.example + ". Not run here.") : h("span", { class: "where" }, data.report));
    ({ grid: drawGrid, core: drawCore, noc: drawNoc, memory: drawMemory })[at.view]();
  }

  const lacks = () => [data.notes.length && h("div", { class: "notes" }, data.notes.map((n) => h("p", {}, n))),
    data.record.length && h("section", { class: "lacks" }, h("h3", {}, "Not in this report"), h("dl", {}, data.record.flatMap((r) => [h("dt", {}, r.lacks), h("dd", {}, r.set && [h("span", {}, r.set.startsWith("python") ? "To record it, run" : "To record it, set"), h("code", {}, r.set)], r.note)])))].filter(Boolean);

  /* ---- the chip's tiles, drawn once for the grid and the networks */
  const S = 44, PAD = 22;
  function board(inside) {
    const [w, hh] = data.grid;
    const svg = h("svg", { viewBox: `0 0 ${w * S + PAD + 4} ${hh * S + PAD + 4}`, style: `max-width: ${Math.round((w * S + PAD) * 1.1)}px`, role: "group", "aria-label": `${data.name}'s ${w} by ${hh} grid of tiles` });
    for (let x = 0; x < w; x++) svg.append(h("text", { x: PAD + x * S + S / 2, y: 10 }, String(x)));
    for (let y = 0; y < hh; y++) svg.append(h("text", { x: 9, y: PAD + y * S + S / 2 }, String(y)));
    for (const t of data.tiles) {
      const made = inside(t, PAD + t.x * S, PAD + t.y * S);
      if (made) svg.append(made);
    }
    return svg;
  }
  const plain = (t, x, y, inset = 2, extra = "") => {
    const k = t.is === "tensix" ? "tile" : t.is ? "tile other" : "tile none";
    const text = `${t.x},${t.y}: ${TILE[t.is][1]}` + (t.is === "tensix" && extra ? `, ${extra}` : "");
    return h("g", { onmousemove: (e) => tip(e, text), onmouseleave: (e) => tip(e) }, h("rect", { class: k, x: x + inset, y: y + inset, width: S - 2 * inset, height: S - 2 * inset, rx: 5, "pointer-events": "all" }), h("text", { x: x + S / 2, y: y + S / 2 }, TILE[t.is][0]));
  };

  /* ---- the core grid */
  function drawGrid() {
    const cores = new Map(data.cores.map((c) => [c.x + "," + c.y, c]));
    const word = (id) => data.words[id] || id;
    const share = (c, id) => (id === "unexplained" ? c.unexplained : (c.causes.find((k) => k.id === id) || { share: 0 }).share);
    const total = new Map();
    for (const c of data.cores) for (const k of [...c.causes, { id: "unexplained", share: c.unexplained }]) total.set(k.id, (total.get(k.id) || 0) + k.share);
    const ids = [...total.keys()].sort((a, b) => total.get(b) - total.get(a));
    if (at.by !== "limit" && !ids.includes(at.by)) at.by = "limit";
    $("tools").replaceChildren(h("label", { class: "muted", for: "by" }, "Colour by"), h("select", { class: "field", id: "by", onchange: (e) => { at.by = e.target.value; drawGrid(); $("by").focus(); } },
      h("option", { value: "limit" }, "what took most time"), ids.map((i) => h("option", { value: i, selected: at.by === i }, "share " + word(i)))));
    const most = Math.max(0.0001, ...data.cores.map((c) => share(c, at.by)));
    const chosen = at.core && cores.get(at.core.join(","));
    const cells = new Map();
    const svg = board((t, x, y) => {
      const c = cores.get(t.x + "," + t.y);
      if (!c) return plain(t, x, y, 2, "not recorded");
      const shade = at.by !== "limit", s = share(c, shade ? at.by : c.limit);
      const words = `${c.x},${c.y}: ${word(shade ? at.by : c.limit)}, ${pct(s)} of the time`;
      const g = h("g", { class: "core " + (shade ? "shade" : FAMILY[c.limit] || "") + (c === chosen ? " on" : ""), role: "button", tabindex: c === (chosen || data.cores[0]) ? 0 : -1, "aria-label": words, onclick: () => choose(c),
        onmousemove: (e) => tip(e, words), onmouseleave: (e) => tip(e), ondblclick: () => over(c) },
      h("rect", { x: x + 2, y: y + 2, width: S - 4, height: S - 4, rx: 5, style: shade ? `fill: color-mix(in oklab, var(--work) ${Math.round(8 + 72 * s / most)}%, var(--bg))` : null }),
      h("text", { x: x + S / 2, y: y + S / 2 }, shade ? pct(s) : LETTER[c.limit] || "•"));
      cells.set(c, g);
      return g;
    });
    svg.addEventListener("keydown", (e) => {
      const step = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[e.key];
      const from = data.cores.find((c) => cells.get(c) === document.activeElement);
      if (!from) return;
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); return choose(from, true); }
      if (!step) return;
      e.preventDefault();
      for (let x = from.x + step[0], y = from.y + step[1]; x >= 0 && y >= 0 && x < data.grid[0] && y < data.grid[1]; x += step[0], y += step[1])
        if (cores.has(x + "," + y)) { cells.get(from).tabIndex = -1; cells.get(cores.get(x + "," + y)).tabIndex = 0; return cells.get(cores.get(x + "," + y)).focus(); }
    });
    const seen = [...new Set(data.cores.map((c) => c.limit))];
    $("out").replaceChildren(h("div", { class: "map" }, svg), h("div", { class: "keys" }, at.by === "limit" ? seen.map((i) => h("span", {}, h("i", { class: FAMILY[i] || "" }), `${LETTER[i] || "•"} ${cap(word(i))}, ${many(data.cores.filter((c) => c.limit === i).length, "core")}`)) : h("span", {}, `Stronger blue is more, up to ${pct(most)}`),
      h("span", {}, h("i", { class: "blank" }), "Tensix tile, not recorded"), h("span", { class: "muted" }, "D DRAM, E Ethernet, P PCI Express, A ARC" + (data.arch === "blackhole" ? ", S security, U L2CPU" : ""))), ...lacks());
    function choose(c, keep) { at.core = [c.x, c.y]; write(); drawGrid(); if (keep) document.querySelector(".core.on").focus(); }
    function over(c) { at.core = [c.x, c.y]; pickTab("core", true); }
    $("sidename").textContent = chosen ? `Core ${chosen.x},${chosen.y}` : "Cores";
    const rows = [...data.cores].sort((a, b) => b.end - a.end);
    $("side").replaceChildren(chosen ? h("div", {}, h("div", { class: "side-top" }, h("p", {}, `Kernels ran from cycle ${chosen.start.toLocaleString("en-US")} to ${chosen.end.toLocaleString("en-US")} of ${data.run.cycles.toLocaleString("en-US")}.`), h("button", { class: "btn", onclick: () => over(chosen) }, "Show over time")),
      h("div", { class: "parts" }, [...chosen.causes, ...(chosen.unexplained > 0.0005 ? [{ id: "unexplained", share: chosen.unexplained, source: "", evidence: "Nothing in this report says what this time went on." }] : [])].filter((k) => k.share >= 0.0005).map((k) => h("div", {},
        h("div", { class: "n" }, h("span", {}, cap(word(k.id))), h("span", {}, pct(k.share))), h("div", { class: "bar " + (FAMILY[k.id] || ""), style: `width: ${100 * k.share}%` }), h("small", {}, k.source === "modelled" ? "Modelled. " : "", k.evidence))))) : h("p", { class: "note" }, "Pick a core to see what its time went on."),
    h("table", { class: "t" }, h("thead", {}, h("tr", {}, ["Core", "Ends at", "Most time", "Share"].map((x) => h("th", { scope: "col" }, x)))), h("tbody", {}, rows.map((c) => h("tr", { tabindex: 0, class: c === chosen ? "on" : null, onclick: () => choose(c), onkeydown: (e) => { if (e.key === "Enter") choose(c); } },
      h("td", {}, `${c.x},${c.y}`), h("td", {}, c.end.toLocaleString("en-US")), h("td", {}, word(c.limit)), h("td", {}, pct(share(c, c.limit))))))));
  }

  /* ---- one Tensix over time */
  function drawCore() {
    $("tools").replaceChildren(h("label", { class: "muted", for: "which" }, "Core"), h("select", { class: "field", id: "which", onchange: (e) => { at.core = e.target.value.split(",").map(Number); show(); } }, data.cores.map((c) => h("option", { value: c.join(","), selected: c.join() === data.core.join() }, c.join(",")))),
      h("button", { class: "btn", disabled: !at.zoom, onclick: () => { at.zoom = null; drawCore(); } }, "Whole program"));
    const [from, to] = at.zoom || [0, data.end];
    const W = Math.max(560, $("out").clientWidth - 32), L = 96, R = 14, ROW = 30, plot = W - L - R;
    const X = (t) => L + (Math.min(to, Math.max(from, t)) - from) / (to - from) * plot;
    const lanes = [...data.lanes.map((l) => ({ lane: l })), ...data.buffers.map((b) => ({ buffer: b }))];
    const H = 26 + lanes.length * ROW + 4;
    const svg = h("svg", { width: W, height: H, viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `Core ${data.core.join(",")} over time. The table beside it has the same numbers.` });
    const step = [1, 2, 5].flatMap((m) => Array.from({ length: 12 }, (_, i) => m * 10 ** i)).sort((a, b) => a - b).find((s) => (to - from) / s <= Math.max(3, plot / 110));
    for (let t = Math.ceil(from / step) * step; t <= to; t += step) svg.append(h("line", { class: "grid", x1: X(t), x2: X(t), y1: 20, y2: H - 4 }), h("text", { x: X(t), y: 12, "text-anchor": "middle" }, t.toLocaleString("en-US")));
    const span = (s, e, y, tall, cls, words) => {
      if (e < from || s > to) return null;
      return h("rect", { class: cls, x: X(s), y, width: Math.max(1.5, X(e) - X(s)), height: tall, rx: tall > 8 ? 3 : 1, onmousemove: (ev) => tip(ev, `${words}: ${s.toLocaleString("en-US")} to ${e.toLocaleString("en-US")}, ${many(e - s, "cycle")}`), onmouseleave: (ev) => tip(ev) });
    };
    lanes.forEach(({ lane, buffer }, i) => {
      const y = 24 + i * ROW, put = (...e) => svg.append(...e.filter(Boolean));
      if (lane) {
        put(h("text", { class: "k", x: 0, y: y + 13 }, lane.name), h("text", { x: 26, y: y + 13 }, lane.job));
        if (lane.firmware) put(span(...lane.firmware, y, ROW - 8, "fw", `${lane.name} firmware`));
        if (lane.kernel) put(span(...lane.kernel, y, ROW - 8, "kernel", `${lane.name} kernel`));
        for (const z of lane.zones) put(span(z.start, z.end, y + 5, ROW - 18, "zone z-" + z.is, `${z.name}, ${WAIT[z.is]}` + (z.buffer == null ? "" : `, buffer ${z.buffer}`)));
        return;
      }
      const b = buffer, base = y + ROW - 8;
      put(h("text", { class: "k", x: 0, y: y + 13 }, "Buffer " + b.id));
      if (b.level) {
        const top = Math.max(1, ...b.level.map((p) => p[1])), Y = (n) => base - n / top * (ROW - 12);
        b.level.forEach(([t, n], j) => { const e = j + 1 < b.level.length ? b.level[j + 1][0] : data.end; if (n && e >= from && t <= to) put(h("rect", { class: "level", x: X(t), y: Y(n), width: Math.max(1, X(e) - X(t)), height: base - Y(n), onmousemove: (ev) => tip(ev, `Buffer ${b.id}: ${many(n, "push")}`.replace("pushs", "pushes") + " in it (modelled)"), onmouseleave: (ev) => tip(ev) })); });
      } else for (const [set, cls] of [[b.pushes, "zone"], [b.pops, "zone z-back"]]) set.forEach((t) => t >= from && t <= to && put(h("rect", { class: cls, x: X(t), y: y + 4, width: 2, height: ROW - 14 })));
      for (const [s, e, who] of b.too_empty) put(span(s, e, base - 3, 3, "zone z-front", `${who} waited: too little in buffer ${b.id}`));
      for (const [s, e, who] of b.too_full) put(span(s, e, y, 3, "zone z-back", `${who} waited: buffer ${b.id} full`));
    });
    /* Drag over a stretch to look closer. */
    svg.addEventListener("pointerdown", (e) => {
      const box = svg.getBoundingClientRect(), T = (ev) => from + Math.min(1, Math.max(0, (ev.clientX - box.left - L) / plot)) * (to - from), a = T(e);
      if (e.clientX - box.left < L || e.button) return;
      e.preventDefault();
      const mark = h("rect", { class: "pick", y: 20, height: H - 24, x: X(a), width: 0 });
      svg.append(mark);
      const move = (ev) => { const b = T(ev); mark.setAttribute("x", X(Math.min(a, b))); mark.setAttribute("width", Math.abs(X(b) - X(a))); tip(ev); };
      window.addEventListener("pointermove", move);
      window.addEventListener("pointerup", (ev) => { window.removeEventListener("pointermove", move); const b = T(ev); mark.remove(); if (Math.abs(X(b) - X(a)) > 6) { at.zoom = [Math.floor(Math.min(a, b)), Math.ceil(Math.max(a, b))]; drawCore(); } }, { once: true });
    });
    const has = (k) => data.lanes.some((l) => l.zones.some((z) => z.is === k));
    const key = (cls, text) => h("span", {}, h("i", { class: cls }), text);
    $("out").replaceChildren(h("div", { class: "line" }, svg), h("div", { class: "keys" }, key("fw", "Firmware"), key("kernel", "Kernel"), has("zone") && key("work", "The program's own zones"), (has("front") || has("sem")) && key("wait", "Waiting for data or a signal"), has("back") && key("", "Waiting for room"), has("barrier") && key("move", "Waiting for the network"),
      h("span", { class: "muted" }, "Cycles from the program's start. Drag to look closer.")),
      data.buffers.length ? h("div", { class: "notes" }, data.buffers.map((b) => h("p", {}, `Buffer ${b.id}: ${b.level_note}` + (b.level ? "" : " Blue marks are pushes, grey ones pops.")))) : "", ...lacks());
    $("sidename").textContent = `Core ${data.core.join(",")}`;
    const cyc = (p) => (p ? (p[1] - p[0]).toLocaleString("en-US") : "–");
    $("side").replaceChildren(h("table", { class: "t" }, h("thead", {}, h("tr", {}, ["RISC-V core", "Starts", "Ends", "Cycles", "Waited"].map((x) => h("th", { scope: "col" }, x)))), h("tbody", {}, data.lanes.map((l) => { const k = l.kernel || l.firmware; return h("tr", {}, h("td", {}, `${l.name}, ${l.job}`), h("td", {}, k[0].toLocaleString("en-US")), h("td", {}, k[1].toLocaleString("en-US")), h("td", {}, cyc(k)), h("td", {}, Object.keys(l.waited).length ? Object.values(l.waited).reduce((a, b) => a + b, 0).toLocaleString("en-US") : "not recorded")); }))),
      data.units.length ? h("div", { class: "parts" }, h("h3", {}, "Units, in all"), data.units.map((u) => h("div", {}, h("div", { class: "n" }, h("span", {}, u.name), h("span", {}, pct(u.busy / u.of))), h("div", { class: "bar work", style: `width: ${Math.min(100, 100 * u.busy / u.of)}%` }), h("small", {}, `${u.counter}: ${u.busy.toLocaleString("en-US")} of ${u.of.toLocaleString("en-US")} cycles`)))) : h("p", { class: "note" }, "This report doesn't say how busy the matrix unit, vector unit, unpackers and packer were."));
  }

  /* ---- the networks */
  function drawNoc() {
    $("tools").replaceChildren(...(data.links.length ? [h("select", { class: "field", id: "nets", "aria-label": "Network", onchange: (e) => { at.nets = e.target.value; drawNoc(); $("nets").focus(); } }, [["both", "Both networks"], ["0", "NoC 0"], ["1", "NoC 1"]].map(([v, t]) => h("option", { value: v, selected: at.nets === v }, t)))] : []));
    $("sidename").textContent = "Links";
    if (!data.links.length) { $("out").replaceChildren(h("p", { class: "empty" }, h("b", {}, "No transfers to draw"), data.notes[0]), ...lacks().slice(1)); $("side").replaceChildren(); return; }
    const links = data.links.filter((l) => at.nets === "both" || String(l.noc) === at.nets), most = Math.max(...data.links.map((l) => l.bytes)), lines = new Map();
    const from = new Set(data.flows.map((f) => f.x + "," + f.y));
    const svg = board((t, x, y) => { const g = plain(t, x, y, 11); g.classList.add("net"); if (from.has(t.x + "," + t.y)) g.firstChild.setAttribute("class", "src"); return g; });
    const under = svg.querySelector("g");                       // the lines go below the tiles, so a tile's letter stays readable
    for (const l of [...links].reverse()) {
      const [tx, ty] = l.to, side = l.noc ? 4 : -4, across = l.y === ty && l.x !== tx;
      const c = (v) => PAD + v * S + S / 2, wrap = across ? Math.abs(tx - l.x) > 1 : Math.abs(ty - l.y) > 1, dir = l.noc ? -1 : 1;
      const a = [c(l.x) + (across ? 0 : side), c(l.y) + (across ? side : 0)], b = across ? [wrap ? a[0] + dir * S / 2 : c(tx), a[1]] : [a[0], wrap ? a[1] + dir * S / 2 : c(ty)];
      const words = `NoC ${l.noc}, ${l.x},${l.y} to ${tx},${ty}: ${l.bytes.toLocaleString("en-US")} bytes` + (l.of_peak == null ? "" : `, ${pct(l.of_peak)} of a link's peak`);
      const ds = [`M${a}L${b}`];
      if (wrap) ds.push(across ? `M${c(tx) - dir * S / 2},${a[1]}L${c(tx)},${a[1]}` : `M${a[0]},${c(ty) - dir * S / 2}L${a[0]},${c(ty)}`);
      const line = h("path", { class: "link n" + l.noc, d: ds.join(""), "stroke-width": (1.5 + 5 * l.bytes / most).toFixed(1), "pointer-events": "none" });
      lines.set(l, line);
      under.before(h("path", { class: "hit", d: ds.join(""), onmousemove: (e) => tip(e, words), onmouseleave: (e) => tip(e) }), line);
    }
    $("out").replaceChildren(h("div", { class: "map" }, svg), h("div", { class: "keys" }, h("span", {}, h("i", { class: "work" }), "NoC 0, right then down"), h("span", {}, h("i", { class: "move" }), "NoC 1, up then left"), h("span", { class: "muted" }, `Thicker is more, up to ${size(most)}. Lines at an edge go on at the other side.`)), ...lacks());
    $("side").replaceChildren(h("div", { class: "side-top" }, h("p", {}, `${many(data.transfers, "transfer")}, ${size(data.bytes)}, in the ${data.cycles.toLocaleString("en-US")} cycles from the first to the last.`), ...data.flows.map((f) => h("p", { class: "muted" }, `Core ${f.x},${f.y} ${{ BRISC: "B", NCRISC: "NC" }[f.risc] || f.risc}: read ${size(f.read)}, wrote ${size(f.written)}.`))),
      h("table", { class: "t" }, h("thead", {}, h("tr", {}, ["Link", "Bytes", "Of its peak (modelled)"].map((x) => h("th", { scope: "col" }, x)))), h("tbody", {}, links.map((l) => h("tr", { onmouseenter: () => lines.get(l).classList.add("on"), onmouseleave: () => lines.get(l).classList.remove("on") }, h("td", {}, `NoC ${l.noc}  ${l.x},${l.y} → ${l.to.join(",")}`), h("td", {}, l.bytes.toLocaleString("en-US")), h("td", {}, l.of_peak == null ? "–" : pct(l.of_peak)))))));
  }

  /* ---- the memory levels, and what lies in L1 */
  const KINDS = { main: "Main memory", scratchpad: "Plain memory", cache: "Cache", buffer: "Buffer", tlb: "Address cache" };
  const FIELDS = [["size", "Size"], ["line", "Line or width"], ["banks", "Banks"], ["ways", "Ways"], ["sets", "Sets"], ["latency", "Latency"], ["bandwidth", "Bandwidth"], ["write", "Writes"], ["inclusive", "Holds what is above it"], ["replacement", "What it drops"], ["misses_in_flight", "Misses at once"], ["coherent", "Notices others' writes"], ["count", "On the chip"]];
  const PIECE = { tensor: "work", buffer: "move", free: "free", unknown: "unknown", system: "" };
  const bytes = (n) => n.toLocaleString("en-US");
  function says(v) {
    if (!v) return "–";
    if (v.value == null) return "Not known";
    if (v.unit === "bytes") return v.value >= 2 ** 30 ? num(v.value / 2 ** 30, 0) + " GB" : size(v.value);
    return typeof v.value === "boolean" ? (v.value ? "Yes" : "No") : `${typeof v.value === "number" ? v.value.toLocaleString("en-US") : v.value} ${v.unit || ""}`.trim();
  }
  function drawMemory() {
    $("tools").replaceChildren();
    const far = (m) => m.elsewhere, what = (m) => (m.registers ? "Registers" : KINDS[m.kind]), chosen = data.levels.find((m) => m.id === at.level) || data.levels[1];
    const pick = (m, keep) => { at.level = m.id; drawMemory(); if (keep) document.querySelector(".levels tr.on").focus(); };
    const row = (m) => h("tr", { tabindex: 0, class: m === chosen ? "on" : null, onclick: () => pick(m), onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(m, true); } } },
      h("td", {}, m.name + (m.each > 1 ? ` ×${m.each}` : "")), h("td", { class: m.kind === "cache" || m.kind === "tlb" ? "iscache" : "" }, what(m)), h("td", {}, says(m.size)), h("td", {}, says(m.latency)), h("td", {}, says(m.bandwidth)), h("td", {}, m.used == null ? "–" : `${pct(m.used)}${m.traffic.some((t) => t.busy != null) ? " busy" : ""}`));
    const table = (rows) => h("table", { class: "t levels" }, h("thead", {}, h("tr", {}, ["Level", "What it is", "Size", "Latency", "Bandwidth", "In use"].map((x) => h("th", { scope: "col" }, x)))), h("tbody", {}, rows.map(row)));
    const near = data.levels.filter((m) => !far(m)), away = data.levels.filter(far);
    $("out").replaceChildren(...inL1(), h("h3", { class: "over" }, "Every level a Tensix uses"), table(near), h("details", { class: "away", open: far(chosen) }, h("summary", {}, "Elsewhere on the chip"), table(away)), ...lacks());
    const flows = chosen.traffic;
    $("sidename").textContent = chosen.name;
    $("side").replaceChildren(h("div", { class: "side-top" }, h("p", {}, h("b", {}, what(chosen) + ". "), chosen.about), h("p", { class: "muted" }, `Used by: ${chosen.shared_by.note[0].toLowerCase() + chosen.shared_by.note.slice(1)}`)),
      flows.length ? h("div", { class: "parts" }, h("h3", {}, "In this program"), flows.map((t) => { const share = t.of_peak ?? t.busy; return h("div", {}, h("div", { class: "n" }, h("span", {}, t.name), h("span", {}, [t.bytes == null ? "" : size(t.bytes), share == null ? "" : pct(share)].filter(Boolean).join(", "))), share == null ? "" : h("div", { class: "bar " + (t.source === "modelled" ? "modelled" : "work"), style: `width: ${Math.min(100, 100 * share)}%` }), h("small", {}, `${cap(t.source)}. ${t.note}`)); }))
        : h("p", { class: "note" }, "This report has no traffic for this level."),
      h("dl", { class: "spec" }, FIELDS.filter(([k]) => chosen[k]).flatMap(([k, name]) => { const v = chosen[k]; return [h("dt", {}, name), h("dd", {}, h("b", {}, says(v)), " ", h("a", { href: v.source, target: "_blank", rel: "noreferrer", class: "src-link" }, v.kind === "modelled" ? "Worked out" : v.kind === "unknown" ? "Looked here" : "Documented"), v.note ? h("small", {}, v.note) : "")]; })));
  }
  function inL1() {
    if (!data.l1) {
      const here = data.sizes, l1 = data.levels.find((m) => m.id === "l1").size.value, k = data.known;
      if (!here.length) return [h("p", { class: "empty" }, h("b", {}, "No addresses in this report"), "It doesn't say what lies in L1.")];
      const part = (n, cls, words) => h("i", { class: cls, style: `width: ${100 * n / l1}%`, onmousemove: (e) => tip(e, words), onmouseleave: (e) => tip(e) });
      return [h("h3", { class: "over" }, "Known to be in one core's L1"), k ? h("div", { class: "l1" }, h("div", { class: "strip-l1", role: "img", "aria-label": `At most ${bytes(k.tensors + k.code)} of ${bytes(l1)} bytes known` }, part(k.tensors, "work", `Tensors: at most ${bytes(k.tensors)} bytes`), part(k.code, "code", `Kernels: at most ${bytes(k.code)} bytes`), part(l1 - k.tensors - k.code, "unknown", `Not recorded: ${bytes(l1 - k.tensors - k.code)} bytes`)),
        h("div", { class: "keys" }, h("span", {}, h("i", { class: "work" }), `This program's tensors, ${size(k.tensors)}`), h("span", {}, h("i", { class: "code" }), `Kernels, ${size(k.code)}`), h("span", {}, h("i", { class: "unknown" }), "Not recorded: circular buffers, other tensors, free space")),
        h("p", { class: "muted" }, `Modelled, at most ${pct((k.tensors + k.code) / l1)} of L1. Sizes only: this report has no addresses.`)) : "",
      h("table", { class: "t" }, h("thead", {}, h("tr", {}, ["What", "Where", "Shape", "All of it", "On one core"].map((x) => h("th", { scope: "col" }, x)))), h("tbody", {}, here.map((s) => h("tr", {}, h("td", {}, s.name), h("td", {}, s.kind === "code" ? "L1" : { l1: "L1", dram: "DRAM" }[s.place] || s.place), h("td", {}, s.shape ? `${s.shape.join(" × ")} ${s.format}` : s.format || "–"), h("td", {}, s.kind === "code" ? "–" : s.bytes == null ? "–" : size(s.bytes)), h("td", {}, s.kind === "code" ? size(s.bytes) : s.each ? size(s.each) : "–")))))];
    }
    const { maps, size: all, buffers } = data.l1, one = maps[Math.min(at.map, maps.length - 1)];
    const W = 1000, ROW = 26, X = (n) => n / all * W;
    const words = (p) => `${p.name}${p.role ? `, ${p.role}` : ""}: ${bytes(p.start)} to ${bytes(p.end)}, ${bytes(p.end - p.start)} bytes` + (p.over ? ", over what is before it" : "");
    const who = (m) => (m.cores.length === 1 ? "Core " + m.cores[0].join(",") : `${many(m.cores.length, "core")}, such as ${m.cores[0].join(",")}`);
    const choose = (i, keep) => { at.map = i; drawMemory(); if (keep) document.querySelectorAll(".core-map")[i].focus(); };
    const lines = maps.slice(0, 40).map((m, i) => h("button", { class: "core-map" + (m === one ? " on" : ""), "aria-pressed": String(m === one), onclick: () => choose(i, true) },
      h("span", {}, who(m)), h("svg", { viewBox: `0 0 ${W} ${ROW}`, preserveAspectRatio: "none", "aria-hidden": "true" }, m.pieces.map((p) => h("rect", { class: "p-" + p.kind, x: X(p.start), y: p.over ? 9 : 1, width: Math.max(1, X(p.end) - X(p.start) - 1), height: p.over ? 8 : ROW - 2, onmousemove: (e) => tip(e, words(p)), onmouseleave: (e) => tip(e) }))),
      h("span", {}, `${pct((m.bytes.tensor + m.bytes.buffer) / all)} used`)));
    const key = (cls, text) => h("span", {}, h("i", { class: cls }), text);
    return [h("h3", { class: "over" }, "L1 by address, from 0 to " + size(all)), h("div", { class: "maps" }, lines), h("div", { class: "keys" }, key("", "tt-metal's own, with the kernels"), key("move", "Circular buffer"), key("work", "Tensor"), buffers ? key("free", "Free") : key("unknown", "Free, or circular buffers"), maps.length > 40 ? h("span", { class: "muted" }, `${maps.length - 40} more kinds of core are in the command's --json.`) : ""),
      h("table", { class: "t" }, h("thead", {}, h("tr", {}, [who(one), "From", "To", "Bytes"].map((x) => h("th", { scope: "col" }, x)))), h("tbody", {}, one.pieces.map((p) => h("tr", {}, h("td", {}, p.name + (p.role ? `, ${p.role}` : ""), p.shape || p.format ? h("small", { class: "muted" }, ` ${p.shape} ${p.format}`) : ""), h("td", {}, bytes(p.start)), h("td", {}, bytes(p.end)), h("td", {}, bytes(p.end - p.start))))))];
  }

  /* ---- start */
  theme();
  splitter($("s1"), { get: () => store.get("tt.chip.split", 0.64), set: (f) => { store.set("tt.chip.split", f); document.documentElement.style.setProperty("--a", f + "fr"); document.documentElement.style.setProperty("--b", 1 - f + "fr"); if (data && at.view === "core") drawCore(); }, min: 0.35, max: 0.85 });
  read();
  const wanted = at.view;
  let ready = false;
  const VIEWS = [["grid", "Core grid"], ["core", "One core over time"], ["noc", "Network"], ["memory", "Memory"]];
  pickTab = tabs($("tabs"), VIEWS, (id) => { at.view = id; if (ready) show(); }, "tt.chip.view");
  at.view = ["grid", "core", "noc", "memory"].includes(wanted) && location.hash ? wanted : at.view;
  ready = true;
  function about() {
    $("about").replaceChildren(h("div", { class: "help" }, h("h2", {}, "Tenstorrent reports"),
      h("p", {}, "What each core of a Tenstorrent chip did in a recorded program: its time, its traffic on the network, and what lay in its memory. Open your own tt-metal report from the list at the top."),
      h("h3", {}, "Keys"), h("dl", {}, [["⌘K", "Commands"], ["1 to 4", "Views"], ["?", "This help"]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("form", { method: "dialog", style: "margin-top:16px;text-align:right" }, h("button", { class: "btn" }, "Close"))));
    $("about").showModal();
  }
  const palette = KX.palette(() => [...VIEWS.map(([id, t], i) => [t, () => pickTab(id), String(i + 1)]), ["Open a report…", () => $("open").showModal()], ["Write a kernel", () => { location.href = "./"; }], ["Switch light and dark", KX.flip], ["Help", about, "?"]]);
  $("commands").onclick = palette; $("help").onclick = about;
  KX.keys({ "mod+k": palette, "?": about, "shift+?": about, ...Object.fromEntries(VIEWS.map(([id], i) => [String(i + 1), () => pickTab(id)])) });
  addEventListener("resize", () => { if (data && at.view === "core") drawCore(); });
  addEventListener("hashchange", () => { read(); load(at.report); });
  call("reports").then((got) => {
    $("report").replaceChildren(...got.reports.map((r) => h("option", { value: r.report }, "Recorded: " + r.what)), h("option", { value: "…" }, "Open a report…"));
    $("report").onchange = () => { if ($("report").value === "…") { $("report").value = at.report; $("open").showModal(); return; } at.run = ""; at.core = null; load($("report").value); };
    $("run").onchange = () => { at.run = $("run").value; show(); };
    $("open").addEventListener("close", () => { if ($("open").returnValue === "go" && $("path").value.trim()) { at.run = ""; at.core = null; load($("path").value.trim()); } $("open").returnValue = ""; });
    load(at.report || got.reports[0].report);
  }, fail);
})();
