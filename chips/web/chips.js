/* chips.js: what a chip is made of, drawn from chips/FORMAT.md alone, and questions to the chip in this Mac.
   Where you are is in the address: /chips/ID#u=unit&k=kind&q=words. */
"use strict";
(async () => {
  const { $, h, call } = KX;
  KX.theme();
  const ROOT = "/chips/", KIND = { measured: "Measured", documented: "Documented", modelled: "Modelled", unknown: "Not known" }, COLORS = ["var(--s1)", "var(--s2)", "var(--muted)"];
  const CORE = { P: "Performance cores", E: "Efficiency cores" };
  const facts = $("facts").querySelector(".body"), tree = $("tree").querySelector(".body"), askBody = $("ask").querySelector(".body");
  let about = null, doc = null, seq = 0;

  const size = (n) => { for (const [k, u] of [[2 ** 30, "GB"], [2 ** 20, "MB"], [2 ** 10, "KB"]]) if (n >= k && (n * 4) % k === 0) return `${n / k} ${u}`; return `${n.toLocaleString("en")} bytes`; };
  const num = (x) => (typeof x !== "number" ? String(x) : Number.isInteger(x) ? x.toLocaleString("en") : Math.abs(x) >= 1000 ? Math.round(x).toLocaleString("en") : String(+x.toPrecision(4)));
  const amount = (f) => (f.value == null ? "Not known" : typeof f.value === "number" && f.unit_of === "bytes" && Number.isInteger(f.value) ? size(f.value) : num(f.value) + (f.unit_of && typeof f.value === "number" ? " " + (f.value === 1 && !/^[numpµ]?s$/.test(f.unit_of) && /^[a-z ]*[^s]s$/i.test(f.unit_of) ? f.unit_of.slice(0, -1) : f.unit_of) : ""));

  function where() { return { ...Object.fromEntries(new URLSearchParams(location.hash.slice(1))), id: decodeURIComponent(location.pathname.slice(ROOT.length)) }; }
  function to(change, replace) {
    const { id, ...rest } = { ...where(), ...change }, hash = new URLSearchParams(Object.entries(rest).filter(([, v]) => v)).toString();
    const url = ROOT + encodeURIComponent(id) + (hash && "#" + hash);
    if (url !== location.pathname + location.hash) history[replace ? "replaceState" : "pushState"](null, "", url);
    show();
  }

  /* ---------------- charts: one line a series, both axes logarithmic where the numbers span far */
  function chart({ title, x, y, series, note, wide = 640 }) {
    const all = series.flatMap((s) => s.points), xs = all.map((p) => p[0]), ys = all.map((p) => p[1]);
    const W = wide, H = 220, L = 48, R = 20, T = 12, B = 34, lx = Math.min(...xs) > 0 && Math.max(...xs) / Math.min(...xs) >= 32, ly = Math.min(...ys) > 0 && Math.max(...ys) / Math.min(...ys) >= 20;
    const fx = lx ? Math.log2 : (v) => v, fy = ly ? Math.log10 : (v) => v;
    const x0 = fx(Math.min(...xs)), x1 = fx(Math.max(...xs)) || 1, y0 = ly ? Math.floor(fy(Math.min(...ys)) * 2) / 2 : 0, y1 = fy(Math.max(...ys)) * (ly ? 1 : 1.08) || 1;
    const px = (v) => L + ((fx(v) - x0) / (x1 - x0 || 1)) * (W - L - R), py = (v) => H - B - ((fy(v) - y0) / (y1 - y0 || 1)) * (H - T - B);
    const say = (v) => (x === "bytes" ? size(v) : num(v)), svg = h("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${title}. The table below has every number.` });
    const nice = (top) => { const e = 10 ** Math.floor(Math.log10(top / 4 || 1)); return [1, 2, 5, 10].map((m) => m * e).find((s) => top / s <= 5); };
    const yt = []; if (ly) { for (let e = Math.floor(y0); e <= Math.ceil(y1); e++) for (const m of [1, 3]) { const v = m * 10 ** e; if (fy(v) >= y0 && fy(v) <= y1) yt.push(v); } } else for (let v = 0, s = nice(y1); v <= y1; v += s) yt.push(+v.toPrecision(6));
    for (const v of yt) svg.append(h("line", { x1: L, x2: W - R, y1: py(v), y2: py(v), stroke: "var(--grid)" }), h("text", { x: L - 8, y: py(v) + 4, "text-anchor": "end" }, num(v)));
    const xt = []; if (lx) { const s = Math.max(1, Math.ceil((x1 - x0) / (W / 90))); for (let e = Math.ceil(x0); e <= x1; e += s) xt.push(2 ** e); } else { const s = nice(x1 - x0) || 1; for (let v = Math.ceil(x0 / s) * s; v <= x1; v += s) xt.push(+v.toPrecision(6)); }
    for (const v of xt) svg.append(h("text", { x: px(v), y: H - 14, "text-anchor": "middle" }, say(v)));
    const every = [...new Set(xs)].sort((a, b) => a - b);
    series.forEach((s, i) => {
      const c = COLORS[Math.min(i, 2)];
      if (s.band) svg.append(h("path", { d: s.band.map((p, j) => `${j ? "L" : "M"}${px(p[0])},${py(p[2])}`).join("") + [...s.band].reverse().map((p) => `L${px(p[0])},${py(p[1])}`).join("") + "Z", fill: c, opacity: 0.18 }));
      svg.append(h("path", { d: s.points.map((p, j) => `${j && every.indexOf(p[0]) - every.indexOf(s.points[j - 1][0]) < 3 ? "L" : "M"}${px(p[0])},${py(p[1])}`).join(""), fill: "none", stroke: c, "stroke-width": 2, "stroke-linejoin": "round" }));
      if (s.points.length <= 40) for (const p of s.points) svg.append(h("circle", { cx: px(p[0]), cy: py(p[1]), r: 3.5, fill: s.loose?.has(p[0]) ? "var(--bg)" : c, stroke: s.loose?.has(p[0]) ? c : "var(--bg)", "stroke-width": 1.5 }));
    });
    const mark = h("line", { y1: T, y2: H - B, stroke: "var(--muted)", "stroke-dasharray": "2 3", visibility: "hidden" });
    svg.append(mark);
    const at = (s, v) => s.points.find((p) => p[0] === v);
    svg.addEventListener("pointermove", (e) => {
      const box = svg.getBoundingClientRect(), mx = ((e.clientX - box.left) / box.width) * W, v = every.reduce((a, b) => (Math.abs(px(b) - mx) < Math.abs(px(a) - mx) ? b : a));
      mark.setAttribute("x1", px(v)); mark.setAttribute("x2", px(v)); mark.setAttribute("visibility", "visible");
      KX.tip(e, `${say(v)}\n` + series.filter((s) => at(s, v)).map((s) => `${s.name ? s.name + ": " : ""}${num(at(s, v)[1])} ${y}`).join("\n"));
    });
    svg.addEventListener("pointerleave", (e) => { mark.setAttribute("visibility", "hidden"); KX.tip(e, null); });
    return h("div", { class: "curve" }, h("h4", {}, title),
      h("div", { class: "legend" }, h("span", {}, `${y[0].toUpperCase() + y.slice(1)}${ly ? ", on a log scale" : ""}, by ${x}`), series.length > 1 && series.map((s, i) => h("span", {}, h("i", { style: `border-top:2px solid ${COLORS[Math.min(i, 2)]}` }), s.name)), series.some((s) => s.loose?.size) && h("span", {}, "Hollow: didn't hold still")),
      svg, note && h("p", { class: "muted" }, note),
      h("details", {}, h("summary", {}, "Numbers"), h("table", { class: "t" }, h("thead", {}, h("tr", {}, h("th", {}, x), series.map((s) => h("th", {}, s.name || y)))), h("tbody", {}, every.map((v) => h("tr", {}, h("td", {}, say(v)), series.map((s) => h("td", {}, at(s, v) ? num(at(s, v)[1]) : "–"))))))));
  }

  /* ---------------- facts */
  const other = (f, short) => KX.elsewhere(f, doc.name, short);            // a number about another chip says so beside it
  function source(f) {
    const s = f.source, on = f.kind === "measured" && h("small", {}, [!other(f) && f.on, f.when].filter(Boolean).join(", "));
    if (/^https?:\/\/\S+$/.test(s)) return [h("a", { href: s, target: "_blank", rel: "noreferrer" }, new URL(s).hostname.replace(/^www\./, "")), on];
    const mine = here() && /^python3 explorer\.py ask /.test(s);
    return [s.length > 44 ? h("details", {}, h("summary", {}, mine ? "The question asked" : s.slice(0, 40) + "…"), h("code", {}, s)) : h("code", {}, s), on];
  }
  function row(f) {
    return h("tr", {}, h("td", {}, f.name, f.note && f.value != null && h("small", {}, f.note), f.instructions && h("div", { class: "links" }, f.instructions.map((x) => h("a", { href: "/atlas/" + x.split("/").map(encodeURIComponent).join("/"), target: "isa", class: "code" }, x.slice(x.indexOf("/") + 1))))),
      h("td", { class: "v " + f.kind }, h("b", {}, f.bound && f.bound[0].toUpperCase() + f.bound.slice(1) + " ", amount(f)), other(f) && h("small", {}, other(f)), f.spread && h("small", {}, `${num(f.spread[0])} to ${num(f.spread[1])}`), f.weak && h("small", {}, "weak source"), f.value == null && h("small", {}, f.note)), h("td", {}, h("span", { class: "k " + f.kind }, KIND[f.kind] || f.kind)), h("td", {}, source(f)));
  }
  const kids = (id) => doc.units.filter((u) => u.parent === id), order = (id = null, deep = 0) => kids(id).flatMap((u) => [{ u, deep }, ...order(u.id, deep + 1)]);
  const here = () => about.here && doc && about.here.id === doc.id;

  /* ---------------- memory levels and the parts of a core: a row each, that opens to every value with its source */
  const COLUMNS = { memory: [["size", "Size"], ["line", "Line"], ["ways", "Ways"], ["shared_by", "Shared by"], ["latency", "Latency"]], pipeline: [["count", "How many"], ["size", "Places"], ["width", "In a cycle"], ["latency", "Latency"]], work: [["latency", "Latency"], ["rate", "Started in a cycle"]] };
  const NEXT = { memory: "Then asks", pipeline: "Hands on to" }, STAGE = { front: "Front: until it is known what it is", middle: "Middle: until it has its place", back: "Back: until its result is there", end: "End: until it is gone" };
  const WHAT = { cache: "Cache", scratchpad: "Memory the program fills itself", buffer: "Buffer", tlb: "Address cache", main: "Main memory", width: "Width", queue: "Queue", unit: "Does the work", predictor: "Predictor", table: "Table", rule: "Rule" };
  const opened = new Set();
  function parts(s, open) {
    const cols = COLUMNS[s.list].filter(([k]) => s.rows.some((r) => r.facts.some((f) => f.of === k))), wide = cols.length + 1 + (NEXT[s.list] ? 1 : 0);
    let stage = null;
    const body = s.rows.flatMap((r) => {
      const key = doc.id + s.id + r.id, isOpen = open || opened.has(key), first = r.stage && r.stage !== stage && s.rows.some((x) => x.stage !== r.stage), id = `row-${s.id.slice(1)}-${r.id}`;
      stage = r.stage;
      const more = h("tr", { class: "more", id, hidden: !isOpen }, h("td", { colspan: wide }, r.facts.length ? table(r.facts) : h("p", { class: "muted" }, "No values yet.")));
      const btn = h("button", { class: "link", "aria-expanded": String(isOpen), "aria-controls": id, onclick: () => { const on = more.hidden; more.hidden = !on; btn.setAttribute("aria-expanded", String(on)); opened[on ? "add" : "delete"](key); } }, r.name);
      const cell = (k) => { const f = r.facts.find((x) => x.of === k); return h("td", { class: f ? "v " + f.kind : "" }, f && h("span", { class: "k " + f.kind, title: `${KIND[f.kind] || f.kind}. ${f.source}` }, f.value == null ? "Not known" : (f.bound ? f.bound + " " : "") + amount(f) + (f.weak ? ", weak source" : "")), f && other(f) && h("small", {}, other(f, true))); };
      return [first && h("tr", { class: "stage" }, h("th", { colspan: wide }, STAGE[r.stage] || r.stage)),
        h("tr", {}, h("td", {}, btn, h("small", {}, [WHAT[r.what] || r.what, r.about].filter(Boolean).join(". "))), cols.map(([k]) => cell(k)), NEXT[s.list] && h("td", {}, r.next.join(", "))), more].filter(Boolean);
    });
    return h("section", { class: "unit parts", id: "unit-" + s.id }, h("h3", {}, s.name), h("p", {}, "Open a row for all its values and their sources.", Object.entries(KIND).map(([k, t]) => h("span", { class: "k " + k }, t))),
      h("table", { class: "t wide" }, h("thead", {}, h("tr", {}, h("th", {}, s.list === "memory" ? "Level" : s.list === "work" ? "Work" : "Part"), cols.map(([, t]) => h("th", {}, t)), NEXT[s.list] && h("th", {}, NEXT[s.list]))), h("tbody", {}, body)));
  }
  const table = (list) => h("table", { class: "t" }, h("thead", {}, h("tr", {}, h("th", {}, "Fact"), h("th", {}, "Value"), h("th", {}, "Kind"), h("th", {}, "Source"))), h("tbody", {}, list.map(row)));

  function draw() {
    const w = where(), words = (w.q || "").toLowerCase().split(/\s+/).filter(Boolean), name = Object.fromEntries(doc.units.map((u) => [u.id, u.name]));
    const text = (f) => [f.name, amount(f), f.on, f.note, f.series, KIND[f.kind], name[f.unit] || "whole chip"].join(" ").toLowerCase();
    const fits = (f) => (!w.k || f.kind === w.k) && words.every((x) => text(f).includes(x));
    const all = order(), inside = new Set(); (function add(id) { inside.add(id); kids(id).forEach((u) => add(u.id)); })(w.u || null);
    const got = doc.facts.filter(fits), lines = (doc.curves || []).filter(fits), filtered = !!(w.k || words.length);
    const secs = doc.sections.map((s) => ({ ...s, rows: s.rows.map((r) => ({ ...r, facts: filtered ? r.facts.filter((f) => (!w.k || f.kind === w.k) && words.every((x) => (r.name + " " + text(f)).toLowerCase().includes(x))) : r.facts })).filter((r) => !filtered || r.facts.length) }));
    tree.replaceChildren(h("ul", {}, h("li", {}, h("button", { style: "--deep:0", "aria-current": String(!w.u), onclick: () => to({ u: "" }) }, "Whole chip", h("span", {}, got.length))),
      all.map(({ u, deep }) => { const n = got.filter((f) => f.unit === u.id).length; return h("li", {}, h("button", { style: `--deep:${deep}`, class: filtered && !n ? "none" : "", "aria-current": String(w.u === u.id), title: u.about, onclick: () => to({ u: u.id }) }, u.name, u.count > 1 && h("small", { class: "muted" }, `× ${u.count}`), h("span", {}, n || ""))); }),
      secs.map((s, i) => h("li", { class: i ? "" : "first" }, h("button", { style: "--deep:0", class: s.rows.length ? "" : "none", "aria-current": String(w.u === s.id), onclick: () => to({ u: s.id }) }, s.name, h("span", {}, s.rows.length || ""))))));
    const has = [...doc.facts, ...doc.sections.flatMap((s) => s.rows.flatMap((r) => r.facts))], kinds = Object.keys(KIND).map((k) => [k, has.filter((f) => f.kind === k).length]).filter(([, n]) => n);
    const section = (u) => {
      const mine = got.filter((f) => f.unit === u.id), curves = lines.filter((c) => c.unit === u.id);
      if ((filtered || u.id === null) && !mine.length && !curves.length) return null;
      const groups = Object.values(curves.reduce((o, c) => { (o[c.name] ??= []).push(c); return o; }, {}));
      return h("section", { class: "unit", id: "unit-" + u.id }, h("h3", {}, u.name, u.count > 1 && h("span", {}, `${num(u.count)}${u.parent ? ` in each ${name[u.parent].toLowerCase()}` : ""}`), u.count == null && h("span", {}, "How many isn't known")), u.about && h("p", {}, u.about),
        u.find && h("div", { class: "links" }, h("a", { href: `/atlas/#q=${encodeURIComponent(u.find)}`, target: "isa" }, "Its instructions")),
        mine.length > 0 && table(mine),
        groups.map((g) => chart({ title: g[0].name, x: g[0].x, y: g[0].y, series: g.map((c) => ({ name: c.series, points: c.points })), note: [[KIND[g[0].kind], g[0].on, g[0].when].filter(Boolean).join(", ") + ".", ...g.filter((c) => c.note).map((c) => (c.series ? c.series + ": " : "") + c.note)].join(" ") })));
    };
    const units = all.map(({ u }) => u).filter((u) => inside.has(u.id)).map(section).filter(Boolean);
    const whole = w.u ? null : section({ id: null, name: "Whole chip", count: 1 });
    if (whole) units.unshift(whole);
    units.push(...secs.filter((s) => s.rows.length && (!w.u || w.u === s.id)).map((s) => parts(s, filtered)));
    const chip = (c) => h("a", { href: ROOT + encodeURIComponent(c.id) }, c.name);
    facts.replaceChildren(h("div", { class: "about" }, h("h2", {}, doc.name), h("p", {}, `${doc.maker}. ` + (kinds.length ? kinds.map(([k, n]) => `${n} ${KIND[k].toLowerCase()}`).join(", ") + "." : "")), doc.about && h("p", {}, doc.about),
        doc.die && h("p", {}, "Made from: ", chip(doc.die), ". The die has everything that is on the silicon. The chip that is sold can have some of it switched off, so its counts can be lower."), doc.made_from_it?.length > 0 && h("p", {}, "This is the whole piece of silicon. Made from this die: ", doc.made_from_it.flatMap((c, i) => [i ? ", " : "", chip(c)]), ", where some of it can be switched off."),
        doc.notes?.length > 0 && h("details", {}, h("summary", {}, "Notes on the sources"), doc.notes.map((n) => h("p", {}, n)))),
      ...(units.length ? units : [h("div", { class: "empty" }, h("b", {}, "Nothing matches"), "Try fewer words or all kinds of facts. ", h("button", { class: "link", onclick: () => to({ q: "", k: "", u: "" }) }, "Show everything"))]));
  }

  function list() {
    facts.replaceChildren(h("div", { class: "chips" }, h("p", {}, "What each chip is made of, and how big, how fast and how many of each part. Every number says whether it was measured, documented or modelled, and where it comes from.", about.here && " For the chip in this Mac you can also measure the cost of any instruction."), about.chips.length ? h("table", { class: "t" }, h("thead", {}, h("tr", {}, ["Chip", "Maker", "Parts", "Facts"].map((x) => h("th", {}, x)))),
      h("tbody", {}, about.chips.map((c) => h("tr", {}, h("td", {}, h("a", { href: ROOT + encodeURIComponent(c.id) }, c.name), about.here?.id === c.id && h("small", { class: "muted" }, " in this Mac"), c.die_of && h("small", { class: "muted die" }, c.die_of.length ? `The silicon of the ${c.die_of.join(" and ")}, with nothing switched off` : "A piece of silicon, with nothing switched off")), h("td", {}, c.maker), h("td", {}, c.units + c.levels + c.parts), h("td", {}, Object.entries(c.facts).map(([k, n]) => `${n} ${KIND[k].toLowerCase()}`).join(", ")))))) : h("div", { class: "empty" }, h("b", {}, "No chips yet"), "chips/FORMAT.md says how to add one."),
      Object.entries(about.broken).map(([f, why]) => h("div", { class: "error" }, `${f} can't be read: ${why}`))));
  }

  async function show() {
    const w = where(), mine = ++seq;
    try {
      if (w.id && doc?.id !== w.id) { const got = await call("chip", { id: w.id }); if (mine !== seq) return; doc = got; facts.scrollTop = 0; if (got.id !== w.id) return to({ id: got.id }, true); }
    } catch (err) { if (mine === seq) { doc = null; layout(); facts.replaceChildren(h("div", { class: "error" }, err.message)); } return; }
    if (!w.id) doc = null;
    layout();
    if ($("q").value !== (w.q || "") && document.activeElement !== $("q")) $("q").value = w.q || "";
    $("kind").value = w.k || "";
    if (!doc) return list();
    const y = facts.scrollTop, was = facts.dataset.at, at = [doc.id, w.u, w.k, w.q].join("|");
    draw(); facts.dataset.at = at; facts.scrollTop = was === at ? y : 0;
  }
  function layout() {
    $("tree").hidden = !doc; $("ask").hidden = !here(); $("main").className = !doc ? "list" : here() ? "asks" : "";
    $("chip").value = doc?.id || ""; for (const id of ["q", "kind"]) $(id).hidden = !doc;
    $("explorer").hidden = !doc?.page; if (doc?.page) $("explorer").href = doc.page;
    document.title = doc ? `${doc.name} · Chip facts` : "Chip facts";
  }

  /* ---------------- ask */
  let asking = false;
  function askForm() {
    const E = about.examples, f = {}, field = (k, label, ph) => h("label", {}, label, (f[k] = h("input", { class: "field", autocomplete: "off", spellcheck: "false", placeholder: ph })));
    const say = h("p", {}), answer = h("div", { class: "answer", role: "status" });
    const put = (e) => { for (const k of ["code", "setup", "sweep", "size", "step", "copies"]) f[k].value = e[k] ?? ""; f.cores.value = e.cores || "PE"; say.textContent = e.say || ""; more.open = !!(e.setup || e.copies); };
    const pick = h("select", { class: "field", "aria-label": "Example question", onchange: () => { put(E[+pick.value]); answer.replaceChildren(); } }, E.map((e, i) => h("option", { value: i }, e.title)));
    f.code = h("textarea", { rows: 4, spellcheck: "false", autocapitalize: "off", "aria-label": "Instructions" });
    const go = h("button", { class: "btn main", type: "submit" }, "Measure"), state = h("span", { class: "muted" });
    f.setup = h("textarea", { rows: 2, spellcheck: "false" });
    f.cores = h("select", { class: "field" }, [["PE", "Both"], ["P", "Performance"], ["E", "Efficiency"]].map(([v, t]) => h("option", { value: v }, t)));
    const more = h("details", {}, h("summary", {}, "More"), h("label", {}, "Run once before the loop", f.setup), h("div", { class: "row" }, field("copies", "Copies in a pass", "enough for 96"), h("label", {}, "Cores", f.cores)), 
      h("p", {}, "x1 is the memory, x2 its size less 1 and x3 its size. x0 is an offset into it. The memory is a ring in random order: each place holds the offset of the next. x4 to x15, x17, x19 to x28 and v0 to v31 hold ones."));
    const form = h("form", { onsubmit: (e) => { e.preventDefault(); run(false); } }, h("label", {}, "Question", pick), say, h("label", {}, "Instructions", f.code), field("sweep", "Sweep a number written {n}", "n=1..64 or n=100..800:50"),
      h("div", { class: "row" }, field("size", "Memory size", "16K..64M"), field("step", "Step", "128")), more, h("div", { class: "go" }, go, state));
    form.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); run(false); } });
    async function run(anyway) {
      if (asking) return;
      asking = true; go.disabled = true; state.textContent = "Measuring. This takes a few seconds, more on a busy Mac."; answer.replaceChildren();
      try {
        const got = await call("ask", { ...Object.fromEntries(["code", "setup", "sweep", "size", "step", "copies"].map((k) => [k, f[k].value.trim()])), cores: f.cores.value, anyway });
        answer.replaceChildren(...result(got));
      } catch (err) {
        answer.replaceChildren(h("div", { class: "error" }, err.message), /with anyway/.test(err.message) ? h("button", { class: "btn", onclick: () => run(true) }, "Show the numbers anyway") : "");
      }
      asking = false; go.disabled = false; state.textContent = "";
    }
    put(E[0]);
    askBody.replaceChildren(form, answer);
  }
  function result(d) {
    const cores = Object.entries(d.cores), x = d.sweep && (["size", "step"].includes(d.sweep.name) ? "bytes" : d.sweep.name), show = (v) => (x === "bytes" ? size(v) : v);
    const body = d.sweep ? [chart({ title: "Cycles for one copy", wide: 380, x, y: "cycles", series: cores.map(([c, g]) => ({ name: CORE[c], points: g.points.map((p) => [p.x, p.cycles]), band: g.points.map((p) => [p.x, p.low, p.high]), loose: new Set(g.points.filter((p) => !p.steady).map((p) => p.x)) })), note: "The band holds 8 in 10 samples." }),
        ...cores.flatMap(([c, g]) => g.jumps.map((j) => h("p", {}, `${CORE[c]}: from ${show(j.from)} to ${show(j.to)} it goes from ${num(j.cycles[0])} to ${num(j.cycles[1])} cycles.`)))]
      : [h("div", { class: "big" }, cores.map(([c, g]) => h("div", {}, CORE[c], h("b", {}, `${g.points[0].cycles.toFixed(2)} cycles`), `${g.points[0].low.toFixed(2)} to ${g.points[0].high.toFixed(2)}`)))];
    return [...d.warnings.map((w) => h("p", { class: "warn" }, (d.trusted ? "" : "Don't trust this: ") + w[0].toUpperCase() + w.slice(1) + ".")), ...body,
      h("p", { class: "muted" }, `Measured on this ${d.chip}, ${cores.map(([c, g]) => `${CORE[c].toLowerCase()} at ${g.ghz} GHz`).join(", ")}. Other programs kept ${Math.round(d.busy * 100)}% of the cores busy.`), h("p", { class: "code" }, d.again)];
  }

  function help() {
    const row = (t, d) => [h("dt", {}, t), h("dd", {}, d)];
    $("about").replaceChildren(h("div", { class: "help" }, h("h2", {}, "Chip facts"), h("p", {}, "Choose a chip, then a part of it on the left. Each fact has its value, how it is known and its source. Search for words such as latency or L2, or keep one kind of fact."),
      h("h3", {}, "How a fact is known"), h("dl", {}, row("Measured", "It was run on that chip on the day shown. Under it: the lowest and highest it came out."), row("Documented", "A maker's manual or someone's published measurement says so."), row("Modelled", "Worked out, not observed."), row("Not known", "Nobody says. The reason is there.")),
      about.here && [h("h3", {}, "Ask this chip"), h("p", {}, "On the page of the chip in this Mac you can write a few instructions and measure what they cost. It takes a few seconds and costs nothing.")],
      h("h3", {}, "Keys"), h("dl", {}, row("/", "Search this chip"), row("⌘K", "Commands"), row("?", "This help"))));
    $("about").showModal();
  }

  /* ---------------- start */
  try { about = await call("about"); } catch (err) { facts.replaceChildren(h("div", { class: "error" }, err.message)); return; }
  $("chip").append(h("option", { value: "" }, "All chips"), ...about.chips.map((c) => h("option", { value: c.id }, c.name)));
  $("chip").addEventListener("change", () => to({ id: $("chip").value, u: "", q: "", k: "" }));
  $("home").addEventListener("click", (e) => { if (e.metaKey || e.ctrlKey) return; e.preventDefault(); to({ id: "", u: "", q: "", k: "" }); });
  $("kind").addEventListener("change", () => to({ k: $("kind").value }));
  $("q").addEventListener("input", () => to({ q: $("q").value.trim() }, true));
  addEventListener("popstate", show); addEventListener("hashchange", show);
  const palette = KX.palette(() => [...about.chips.map((c) => ["Open " + c.name, () => to({ id: c.id, u: "", q: "", k: "" })]), ...(doc ? [...doc.units, ...doc.sections].map((u) => ["Go to " + u.name, () => to({ u: u.id })]) : []), ["Switch light and dark", KX.flip], ["Help", help, "?"]]);
  $("help").addEventListener("click", help);
  $("commands").addEventListener("click", palette);
  KX.keys({ "mod+k": palette, "/": () => !$("q").hidden && $("q").focus(), "?": help, "shift+?": help });
  if (about.here) askForm();
  show();
})();
