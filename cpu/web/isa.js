/* isa.js: the instruction atlas. Search on the left, the forms of one instruction in the middle, one form taken apart on the right.
   Where you are is in the address (#a=arm64&p=fmla&f=FMLAv4f32&x=20cc224e&q=...), so Back undoes a changed bit and a link keeps its place. */
"use strict";
(async () => {
  const { $, h, call, store, kind } = KX;
  KX.theme();
  const ARCH = { arm64: "ARM", x86_64: "x86" }, S = { arch: store.get("isa.arch", ""), hits: [], at: 0, page: null, form: null, line: null, seq: 0, sent: 0 };
  const cyc = (x) => (x == null ? "–" : String(+x.toFixed(2)));
  const link = (text, go, cls) => h("button", { class: "link " + (cls || ""), onclick: go }, text);
  const asked = () => Object.fromEntries(new URLSearchParams(location.hash.slice(1)));

  /* ---------------- where we are */
  function to(where, replace) {
    const hash = "#" + new URLSearchParams(Object.entries(where).filter(([, v]) => v));
    if (hash === location.hash) return show();
    history[replace ? "replaceState" : "pushState"](null, "", hash);
    return show();
  }
  const open = (arch, name, op, hex) => to({ a: arch, p: name, f: op, x: hex, q: $("q").value.trim() });
  const search = (q) => { $("q").value = q; return to({ q }); };

  async function show() {
    const w = asked(), seq = ++S.seq;
    if (w.q != null && $("q").value.trim() !== w.q) $("q").value = w.q;
    try {
      if (w.line) {                                             // a line from the CPU explorer: find its form, then settle on the address of that
        $("q").value = w.line;
        find();
        const got = await call("isa_look", { text: w.line, arch: w.a });
        if (seq === S.seq) return got.page ? to({ a: got.arch, p: got.page, f: got.op, x: got.hex, q: w.line }, true) : fail(`LLVM reads this line, but the atlas has no page for it: ${got.text}`);
        return;
      }
      if (S.q !== $("q").value.trim() + "|" + S.arch) find();
      if (w.record) return await record(w.record, seq);
      if (!w.p) { S.page = S.form = null; return start(); }
      if (!S.page || S.page.arch !== w.a || S.page.name !== w.p) {
        const got = await call("isa_page", { arch: w.a, name: w.p });
        if (seq !== S.seq) return;
        S.page = got; S.filter = ""; drawPage();
      }
      const op = w.f || S.page.start;
      const [form, line] = await Promise.all([S.form && S.form.op === op && S.form.arch === S.page.arch ? S.form : call("isa_form", { arch: S.page.arch, op }), w.x ? (S.line && S.line.hex === w.x ? S.line : call("isa_change", { arch: S.page.arch, hex: w.x })) : null]);
      if (seq !== S.seq) return;
      S.form = form; S.line = line && (line.op === op || line.bad) ? line : form.line;
      document.title = `${S.page.name}, instruction atlas`;
      $("main").classList.remove("alone");
      mark(); drawDetail();
    } catch (e) { if (seq === S.seq) fail(e.message); }
  }
  function fail(text) { $("main").classList.add("alone"); S.page = S.form = null; $("page").replaceChildren(h("div", { class: "error" }, text), h("div", { class: "start" }, link("Back to the start", () => search("")))); }

  /* ---------------- search */
  async function find() {
    const q = $("q").value.trim(), sent = ++S.sent;
    S.q = q + "|" + S.arch;
    let got;
    try { got = await call("isa_find", { q: q || "kind:multiply-and-add", arch: S.arch || null }); } catch (e) { if (sent === S.sent) { $("found").textContent = e.message; $("hits").replaceChildren(); } return; }
    if (sent !== S.sent) return;
    const l = got.line;
    S.hits = [...(l && l.page ? [{ arch: l.arch, name: l.page, op: l.op, hex: l.hex, say: l.say, line: l.text, match: 1, brief: l.brief }] : []), ...got.hits];
    if (!q) S.hits = [];
    S.at = 0;
    const n = got.total;
    $("found").replaceChildren(!q ? "Type to search. / puts the cursor there." : l ? "One line, taken apart" : n ? h("span", {}, h("b", {}, n.toLocaleString("en-US")), n === 1 ? " instruction, " : " instructions, ", h("b", {}, got.forms.toLocaleString("en-US")), got.forms === 1 ? " form" : " forms", n > got.hits.length && `. The first ${got.hits.length} are shown`)
      : h("span", {}, got.said || "Nothing matches.", (got.near || []).length > 0 && [" Close: ", ...got.near.map((x) => [link(x, () => search(x), "code"), " "])].flat()));
    $("hits").replaceChildren(...S.hits.map((x, i) => h("li", { role: "option", id: "hit-" + i, onclick: () => { S.at = i; pick(); } },
      h("div", { class: "n" }, h("b", {}, x.line || x.name), h("span", {}, ARCH[x.arch]), h("span", {}, x.line ? "" : x.match === 1 ? "1 form" : `${x.match} forms`)), h("p", {}, x.why ? x.why + ". " : "", x.say || ""))));
    mark();
  }
  const pick = () => { const x = S.hits[S.at]; if (x) return open(x.arch, x.name, x.line ? x.op : x.match < (x.n || 1) ? x.op : null, x.hex); };
  function step(by) {
    if (!S.hits.length) return;
    S.at = (S.at + by + S.hits.length) % S.hits.length;
    cursor();
  }
  function cursor() {
    [...$("hits").children].forEach((li, i) => li.setAttribute("aria-selected", i === S.at));
    $("q").setAttribute("aria-activedescendant", S.hits.length ? "hit-" + S.at : "");
    $("hits").children[S.at]?.scrollIntoView({ block: "nearest" });
  }
  function mark() {
    const i = S.page ? S.hits.findIndex((x) => x.arch === S.page.arch && x.name === S.page.name) : -1;
    if (i >= 0) S.at = i;
    cursor();
    for (const r of document.querySelectorAll(".forms tbody tr")) {
      const on = !!S.form && r.dataset.op === S.form.op + ((S.page.forms.some((f) => f.op === S.form.op && f.variant === S.line?.variant) && S.line.variant) || "");
      r.classList.toggle("on", on);
      if (on) { r.querySelector("button").setAttribute("aria-current", "true"); r.scrollIntoView({ block: "nearest" }); } else r.querySelector("button").removeAttribute("aria-current");
    }
  }

  /* ---------------- the start page */
  const TRY = [["fmla v0.4s, v1.4s, v2.4s", "a line"], ["c4 e2 75 b8 c2", "bytes"], ["_mm256_fmadd_ps", "an intrinsic"], ["rotate right", "what it does"], ["reads flags", "a property"], ["more than 4 cycles on this mac", "a measured time"], ["needs avx512 compare", "an extension"], ["disagrees", "where LLVM's table is far from this Mac"]];
  async function start() {
    document.title = "Instruction atlas";
    $("main").classList.add("alone");
    S.about = S.about || (await call("isa_about"));
    const { arches, kinds, measured } = S.about;
    const row = (label, f) => h("tr", {}, h("td", {}, label), Object.values(arches).map((a) => h("td", {}, f(a).toLocaleString("en-US"))));
    $("page").replaceChildren(h("div", { class: "body" }, h("div", { class: "start" }, h("h2", {}, "Every ARM and x86-64 instruction LLVM knows"),
      h("p", { class: "muted" }, "Its forms, its bits, what it reads and writes, how long it takes, and the C that becomes it."),
      h("h3", {}, "Try"), h("div", { class: "links" }, TRY.map(([q, what]) => h("span", {}, link(q, () => search(q), "code"), h("span", { class: "muted" }, " " + what)))),
      h("h3", {}, "By what it does"), h("div", { class: "links" }, kinds.map((k) => link(k[0].toUpperCase() + k.slice(1), () => search("kind:" + k.replaceAll(" ", "-"))))),
      h("h3", {}, "Covered"), h("table", { class: "t" }, h("thead", {}, h("tr", {}, h("th", {}), Object.values(arches).map((a) => h("th", {}, a.title)))), h("tbody", {}, row("Instructions", (a) => a.names), row("Forms", (a) => a.forms), row("Forms this Mac runs", (a) => a.here), row("Forms measured", (a) => a.measured), row("Intrinsics compiled", (a) => a.intrinsics))),
      ...measured.map((m) => h("p", { class: "muted", style: "margin-top:8px" }, `Measured on ${m.chip} with ${m.os}, ${m.date}. Every other chip's times come from LLVM ${arches.arm64.llvm}'s tables and are marked as modelled.`)),
      h("h3", {}, "From a performance answer"), h("p", {}, link("Look up the costliest lines of the last one", () => to({ record: "last" })), h("span", { class: "muted" }, ", from python3 explorer.py why")))));
  }

  /* The costliest lines of a saved answer, with the instructions each becomes. */
  async function record(id, seq) {
    $("main").classList.add("alone");
    S.page = S.form = null;
    document.title = "Instruction atlas";
    $("page").replaceChildren(h("div", { class: "start" }, h("p", { class: "muted" }, "Building the file to find its costliest lines…")));
    const got = await call("isa_record", { id });
    if (seq !== S.seq) return;
    $("page").replaceChildren(h("div", { class: "title" }, h("h2", {}, got.file.split("/").pop()), h("p", { class: "muted" }, `The costliest lines, built with ${got.flags}. ${got.note}`)), h("div", { class: "body" }, got.lines.map((l) => h("div", {},
      h("div", { class: "strip" }, h("b", {}, `Line ${l.line}`), `${Math.round(l.share * 100)}% of the time`, h("span", { class: "code" }, l.source)),
      h("table", { class: "t forms" }, h("thead", {}, h("tr", {}, h("th", {}, "Instruction"), h("th", {}, "Times"), h("th", {}, "Latency"), h("th", {}, "One every"), h("th", {}, "What it does"))),
        h("tbody", {}, l.instructions.map((x) => h("tr", { class: x.page ? "" : "no", "data-op": "", onclick: () => x.page && to({ a: got.arch, line: x.text }) }, h("td", {}, h("button", { class: "name" }, x.text)), h("td", {}, x.times), h("td", {}, late(x.brief)), h("td", {}, cyc(x.brief && x.brief[2])), h("td", {}, x.say || "")))))))));
  }

  /* ---------------- one instruction's forms */
  const late = (b) => (!b ? "–" : b[1] != null ? cyc(b[1]) : b[4] != null ? "≤" + cyc(b[4]) : "–");
  const HERE = "here";
  function drawPage() {
    const p = S.page, chips = Object.entries(p.chips), arm = p.forms.some((f) => f.brief);
    S.chip = arm ? HERE : chips.some(([c]) => c === S.chip) ? S.chip : (chips.find(([c]) => c === (p.arch === "arm64" ? "neoverse-v2" : "sapphirerapids")) || chips[0])[0];
    const alias = p.also.find((a) => a.name === p.asked);
    const chip = h("select", { class: "field", "aria-label": "Times from", onchange: (e) => { S.chip = e.target.value; rows(); } }, arm && h("option", { value: HERE }, `${(S.about?.measured || []).find((m) => m.here)?.chip || "This Mac"}, measured`), chips.map(([c, x]) => h("option", { value: c, selected: c === S.chip }, `${x.label}, modelled`)));
    const text = h("input", { class: "field", type: "search", placeholder: "Filter forms", "aria-label": "Filter forms", oninput: (e) => { S.filter = e.target.value; rows(); } });
    const some = p.forms.some((f) => f.here) && p.forms.some((f) => f.here === false);
    const mine = some && h("label", {}, h("input", { type: "checkbox", onchange: (e) => { S.mine = e.target.checked; rows(); } }), "This Mac's");
    S.mine = false;
    const count = h("span", {}), body = h("tbody", {}), head = h("tr", {});
    function rows() {
      const words = (S.filter || "").toLowerCase().split(/\s+/).filter(Boolean), here = S.chip === HERE;
      const list = p.forms.filter((f) => (!S.mine || f.here) && words.every((w) => `${f.text} ${f.needs.join(" ")} ${f.op} ${f.w}`.toLowerCase().includes(w)));
      count.replaceChildren(h("b", {}, list.length), list.length === 1 ? " form" : " forms");
      head.replaceChildren(h("th", {}, "Form"), h("th", { title: "Cycles from the input to the result. ≤ means the loop could only bound it." }, "Latency"), h("th", { title: "A new one can start this often, in cycles, when none waits for another." }, "One every"), h("th", {}, "Micro-ops"), h("th", {}, "Needs"));
      body.replaceChildren(...list.map((f) => { const m = f.model[S.chip], b = f.brief, t = here ? [late(b), cyc(b && b[2]), b && b[3] != null ? b[3] : "–"] : m && m[0] >= 0 ? [m[0], cyc(m[1]), m[2]] : ["–", "–", "–"];
        return h("tr", { "data-op": f.op + (f.variant || ""), class: here && f.here === false ? "no" : "", onclick: () => open(p.arch, p.name, f.op, f.variant && f.hex) }, h("td", {}, h("button", { class: "name", title: f.op }, f.text)), t.map((x) => h("td", {}, x)), h("td", {}, f.needs.join(", ") || "–")); }));
      if (!list.length) body.append(h("tr", {}, h("td", { colspan: 5, class: "muted" }, "No form matches the filter.")));
      mark();
    }
    const near = [...new Set([...p.same.filter((x) => x.names.length === 1).map((x) => x.names[0]), ...p.like])].slice(0, 6), other = p.arch === "arm64" ? "x86_64" : "arm64";
    $("page").replaceChildren(h("div", { class: "title" }, h("h2", {}, p.name), h("span", { class: "muted" }, `${ARCH[p.arch]}, `, link(p.kind, () => search("kind:" + p.kind.replaceAll(" ", "-")))), h("p", {}, p.say),
      alias && h("p", {}, h("b", { class: "code" }, alias.name), ` is written with it. ${alias.say || ""}`),
      p.also.length > 0 && h("p", { class: "muted links" }, "Also written", p.also.slice(0, 12).map((a) => link(a.name, () => to({ a: p.arch, line: a.text }), "code"))),
      near.length > 0 && h("p", { class: "muted links" }, `Nearest on ${ARCH[other]}`, near.map((n) => link(n, () => open(other, n), "code"))) || h("p", { class: "muted links" }, `We know of no near instruction on ${ARCH[other]}.`)),
      h("div", { class: "strip" }, count, text, mine, chip), h("div", { class: "body" }, h("table", { class: "t forms" }, h("thead", {}, head), body)));
    rows();
  }

  /* ---------------- one form */
  async function change(body, focus) {
    const at = S.line;
    try {
      const got = await call("isa_change", { arch: at.arch, hex: at.hex, ...body });
      S.line = got; S.focus = focus;
      if (got.bad || !got.page) return drawDetail();              // not an instruction, so there is no address for it; the bits stay to be put right
      await open(got.arch, got.page, got.op, got.hex);
    } catch (e) { S.said = e.message; drawDetail(); }
  }
  async function typed(text) {
    try { const got = await call("isa_look", { text, arch: S.form.arch }); if (!got.page) throw new Error("The atlas has no page for that one."); S.line = got; S.focus = "line"; await open(got.arch, got.page, got.op, got.hex); } catch (e) { S.said = e.message; S.typed = text; S.focus = "line"; drawDetail(); }
  }
  const light = (id, on) => document.querySelectorAll(`[data-f="${id}"]`).forEach((e) => e.classList.toggle("lit", on));
  const hover = (id) => ({ "data-f": id, onmouseenter: () => light(id, true), onmouseleave: () => light(id, false) });
  /* Bits as buttons: the arrows move, Enter or a click flips. n is the bit's number for the server, v its value. */
  const bit = (n, v, about, id) => h("button", { class: "bit", id: "bit-" + n, "data-n": n, tabindex: -1, "aria-label": `Bit ${about}, ${v}`, title: about, ...(id == null ? {} : hover(id)), onclick: () => change({ flip: n }, "bit-" + n) }, v);
  function moveBits(e) {
    const all = [...e.currentTarget.querySelectorAll(".bit")], by = { ArrowLeft: -1, ArrowRight: 1, Home: -999, End: 999 }[e.key];
    if (!by || !e.target.classList.contains("bit")) return;
    e.preventDefault();
    const x = all[Math.max(0, Math.min(all.length - 1, all.indexOf(e.target) + by))];
    all.forEach((b) => (b.tabIndex = b === x ? 0 : -1)); x.focus();
  }
  const spans = (bits) => bits.reduce((o, b) => { const l = o.at(-1); if (l && l[1] === b + 1) l[1] = b; else o.push([b, b]); return o; }, []).map(([a, b]) => (a === b ? a : `${a}:${b}`)).join(", ");
  const setter = (label, value, max, send) => { const i = h("input", { class: "field", value, inputmode: "numeric", "aria-label": label, title: max == null ? "" : `0 to ${max}`, id: "set-" + label.replace(/\W+/g, "-"), onkeydown: (e) => { if (e.key === "Enter") e.target.blur(); if (e.key === "Escape") { e.target.value = value; e.target.blur(); } } });
    i.addEventListener("change", () => { const v = Number(i.value); if (i.value.trim() === "" || !Number.isInteger(v)) { S.said = `${label} takes a whole number.`; return drawDetail(); } send(v, i.id); }); return i; };

  function armBits(l) {
    const word = parseInt(l.word, 16) >>> 0, of = new Map();
    l.fields.forEach((f, i) => f.bits.forEach((b) => of.set(b, i)));
    const groups = [];
    for (let b = 31; b >= 0; b--) { const f = of.has(b) ? of.get(b) : l.free.includes(b) ? "free" : "fixed", g = groups.at(-1); g && g.f === f ? g.bits.push(b) : groups.push({ f, bits: [b] }); }
    const strip = h("div", { class: "bits", role: "group", "aria-label": "The 32 bits, highest first", onkeydown: moveBits }, groups.map((g) => { const f = l.fields[g.f];
      return h("div", { class: "g" + (f ? " f" : "") }, h("div", {}, g.bits.map((b) => bit(b, (word >>> b) & 1, `${b}, ${f ? "in " + f.name : g.f === "free" ? "can change" : "names the instruction"}`, f && g.f))), h("small", { style: `max-width:${g.bits.length * 19}px`, title: f ? f.name : "" }, f ? f.name : g.f === "free" ? "free" : "\u00a0")); }));
    return [strip, l.fields.length > 0 && h("div", { class: "fields" }, ["Field", "Bits", "Value", ""].map((x) => h("span", { class: "head2" }, x)), l.fields.flatMap((f, i) => [h("span", { class: "code", ...hover(i) }, f.name), h("span", { class: "muted" }, spans(f.bits)), setter(f.name, f.value, 2 ** f.bits.length - 1, (v, id) => change({ field: f.name, value: v }, id)), h("span", { class: "code" }, f.means || "")]))];
  }
  function x86Bits(l) {
    const data = l.hex.match(/../g).map((x) => parseInt(x, 16));
    const strip = h("div", { class: "bits x", role: "group", "aria-label": "The bytes, first to last", onkeydown: moveBits }, l.parts.flatMap((p, k) => p.hex.match(/../g).map((x, j) => { const at = p.at + j;
      return h("div", { class: "g f" }, h("div", { class: "byte" }, x), h("div", {}, [7, 6, 5, 4, 3, 2, 1, 0].map((b) => bit(at * 8 + b, (data[at] >> b) & 1, `${b} of byte ${at}, in ${p.name}`, k))), h("small", { title: p.name }, j ? "\u00a0" : p.name)); })));
    const wide = (p) => p.hex.length <= 8 && !p.fields.length && /displacement|immediate/.test(p.name);
    const value = (p) => p.hex.match(/../g).reverse().reduce((v, x) => v * 256 + parseInt(x, 16), 0);
    return [strip, h("div", { class: "fields" }, l.parts.flatMap((p, k) => [h("div", { class: "part", ...hover(k) }, h("span", { class: "code" }, p.hex.match(/../g).join(" ")), ` ${p.name} `, h("span", {}, p.about || "")),
      ...(wide(p) ? [h("span", { class: "code" }, "value"), h("span", { class: "muted" }, `${p.hex.length * 4} bits`), setter(p.name, value(p), 2 ** (p.hex.length * 4) - 1, (v, id) => change({ part: k, value: v }, id)), h("span", {})] : []),
      ...p.fields.flatMap(([name, hi, lo, v, about]) => [h("span", { class: "code" }, name), h("span", { class: "muted" }, hi === lo ? hi : `${hi}:${lo}`), setter(`${p.name} ${name}`, v, 2 ** (hi - lo + 1) - 1, (x, id) => change({ part: k, field: name, value: x }, id)), h("span", { class: "muted" }, about)])]))];
  }

  const words = (rows) => (rows.length ? rows.map(([x, how], i) => [i ? ", " : "", h("span", { class: /^[a-z]+\d|sp|zr/.test(x) ? "code" : "" }, x), how ? h("span", { class: "muted" }, how === "address" ? " (for the address)" : " (not written in the line)") : ""]).flat() : h("span", { class: "muted" }, "Nothing"));
  const off = (v) => (v && v[1] >= 0.005 ? `Runs differed by ${(v[1] * 100).toFixed(1)}%` : "Runs agreed within 0.5%");

  function times(f, l) {
    const out = [];
    for (const all of f.measured) {
      const m = { ...all, ...(all.variants?.[l.variant] || {}) };
      if (m.why) { out.push(h("h3", {}, "Time on " + m.chip), h("p", { class: "muted" }, `Not measured: ${m.why}.`)); continue; }
      const cell = (v, most) => h("td", { title: v ? off(v) : "" }, v ? [(most ? "≤" : "") + cyc(v[0]), v[1] >= 0.1 && h("span", { class: "muted" }, " to " + cyc(v[0] * (1 + v[1])))] : "–");
      out.push(h("h3", {}, "Time on " + m.chip, kind("measured")), h("table", { class: "t" }, h("thead", {}, h("tr", {}, h("th", {}, "Cycles"), h("th", {}, "Performance core"), h("th", {}, "Efficiency core"))), h("tbody", {},
        m.lat.map((x) => h("tr", {}, h("td", {}, `${x.from} to ${x.to}`, x.data && h("span", { class: "muted" }, ", other numbers")), cell(x.P, x.atmost), cell(x.E, x.atmost))),
        h("tr", {}, h("td", {}, "One every"), cell(m.each.P), cell(m.each.E)), m.hard && h("tr", {}, h("td", {}, "One every", h("span", { class: "muted" }, ", other numbers")), cell(m.hard.P), cell(m.hard.E)),
        m.uops && Object.keys(m.uops).length > 0 && h("tr", {}, h("td", {}, "Micro-ops"), h("td", {}, m.uops.P ?? "–"), h("td", {}, m.uops.E ?? "–")))));
      if (m.variants && Object.keys(m.variants).length) out.push(h("p", { class: "why" }, "Timed as ", h("span", { class: "code" }, m.text || f.text), ". The other ways to write this form are rows of their own in the table."));
      const with_ = [...new Set(m.lat.filter((x) => x.atmost).map((x) => x.with))];
      if (with_.length) out.push(h("p", { class: "why" }, `≤ is a bound. The loop needs ${with_.join(" or ")} to carry the result back, and that move's own time can't be taken out.`));
      if (m.lat.some((x) => x.data) || m.hard) out.push(h("p", { class: "why" }, "This kind can depend on the numbers, so an easy and a hard case were both timed."));
      if ([...m.lat, m.each, m.hard || {}].some((x) => ["P", "E"].some((c) => x[c] && x[c][1] >= 0.1))) out.push(h("p", { class: "why" }, "A number with “to” wasn't the same each time the loop ran. The first is the fastest seen, and the core often settles into the slower one."));
      if (m.unsure) out.push(h("p", { class: "why" }, `Left out because it never settled: ${m.unsure.join(", ")}.`));
      out.push(h("p", { class: "why" }, `${m.date}, with loads from the first cache. Hover a number for its spread.`));
    }
    if (!f.measured.length) out.push(h("h3", {}, "Time here"), h("p", { class: "muted" }, f.why_none));
    return h("section", {}, out);
  }
  function modelled(f, l) {
    const differs = new Map((f.differs[l.variant || ""] || []).map(([what, mine]) => [what, mine]));
    const apple = f.modelled.find((m) => m.cpu === "apple-m3");
    return h("section", {}, h("h3", {}, "Time on other chips", kind("modelled")), h("table", { class: "t" }, h("thead", {}, h("tr", {}, ["From LLVM's table for", "Latency", "One every", "Micro-ops"].map((x) => h("th", {}, x)))), h("tbody", {}, f.modelled.map((x) => ({ ...x, ...(x.variants[l.variant] || {}) })).map((m) => h("tr", { class: m.cpu === "apple-m3" && differs.size ? "off" : "" },
      h("td", { title: m.same.length ? "LLVM uses the same table for " + m.same.join(", ") : "" }, m.label), m.why ? h("td", { colspan: 3 }, m.why) : [h("td", { title: m.early.length ? "Later is fine for " + m.early.map(([r, c]) => `${r}, ${cyc(c)} cycles from it`).join("; ") : "" }, cyc(m.latency), m.early.length > 0 && h("span", { class: "muted" }, ` (${cyc(Math.min(...m.early.map((e) => e[1])))} from ${m.early.map((e) => e[0]).join(", ")})`)), h("td", { title: m.ports.map((p) => p.join(" × ")).join(", ") }, cyc(m.each)), h("td", {}, m.uops)])))),
      apple && h("p", { class: "why" }, differs.size ? `LLVM's Apple row doesn't match this Mac: ${[...differs].map(([w, v]) => `the ${w} measured ${cyc(v)}`).join(" and ")}. ` : "", "LLVM uses one table, written for the A7, for every Apple chip up to the M5."),
      h("p", { class: "why" }, "Nobody measured these for this page. Hover a chip to see which others share its table."));
  }
  function code(f) {
    const other = f.arch === "arm64" ? "x86_64" : "arm64", c = f.c, one = (x) => h("div", { class: "c" }, x.c, x.rows.length > 1 && h("span", {}, "\n    " + x.rows.join("\n    ")));
    return [(c.plain.length > 0 || c.functions.length > 0) && h("section", {}, h("h3", {}, "C that becomes it"), c.plain.slice(0, 4).map(one), c.functions.slice(0, 6).map(one), h("p", { class: "why" }, `Compiled with the installed clang.${c.functions.length ? ` The functions need ${[...new Set(c.functions.slice(0, 6).map((x) => `<${x.header}>`))].join(" or ")}.` : ""}${c.more ? ` ${c.more} more.` : ""}`)),
      f.same.length > 0 && h("section", {}, h("h3", {}, `The same C on ${ARCH[other]}`), f.same.map((x) => h("div", { class: "c" }, x.rows.map((r, i) => [i ? "\n" : "", link(r, () => to({ a: other, line: r }), "code")]).flat(), h("span", {}, "\n    " + x.c))))];
  }

  function drawDetail() {
    const f = S.form, l = S.line;
    if (!f || !l) return;
    const input = h("input", { class: "field", id: "line", value: S.typed ?? l.text, spellcheck: "false", autocomplete: "off", "aria-label": "The instruction. Edit it and press Enter", placeholder: "Not an instruction", onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); typed(e.target.value); } if (e.key === "Escape") { e.target.value = l.text; e.target.blur(); } } });
    const pairs = l.hex.match(/../g).join(" "), said = S.said || l.bad;
    S.said = S.typed = null;
    const keep = $("detail").querySelector(".body")?.scrollTop, same = S.drawn === f.op;
    S.drawn = f.op;
    $("detail").replaceChildren(h("div", { class: "body" },
      h("section", {}, input, h("div", { class: "under" }, h("span", {}, l.arch === "arm64" ? [h("span", { class: "code" }, "0x" + l.word), ", in memory "] : "Bytes ", h("span", { class: "code" }, pairs)), h("span", { class: "code", title: "LLVM's name for this form" }, l.bad ? "" : f.op)), said && h("p", { class: "said", role: "alert" }, said)),
      h("section", {}, h("h3", {}, "Bits", h("span", { class: "muted", style: "font-weight:400" }, "Click one to flip it")), l.arch === "arm64" ? armBits(l) : x86Bits(l)),
      ...(l.bad ? [] : [h("section", {}, h("h3", {}, "Reads and writes"), h("dl", { class: "flow" }, h("dt", {}, "Reads"), h("dd", {}, words((l.flow || f.line.flow).reads)), h("dt", {}, "Writes"), h("dd", {}, words((l.flow || f.line.flow).writes)), h("dt", {}, "Needs"), h("dd", {}, f.needs.join(", ") || "Nothing extra", f.here != null && f.arch === "arm64" && h("span", { class: "muted" }, f.here ? ". This Mac has it." : ". This Mac doesn't have it."), f.by === "rule" && f.needs.length > 0 && h("span", { class: "muted" }, " (worked out from its encoding, not confirmed by a compiler)")))),
        times(f, l), modelled(f, l), ...code(f)])));
    if (same && keep) $("detail").querySelector(".body").scrollTop = keep;
    const first = $(S.focus) || null, bits = $("detail").querySelector(".bit");
    if (bits) ((first && first.classList.contains("bit") && first) || bits).tabIndex = 0;
    if (first) first.focus({ preventScroll: true });
    S.focus = null;
  }

  /* ---------------- keys, start */
  let timer;
  $("q").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(find, 70); });
  $("q").addEventListener("keydown", async (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); step(e.key === "ArrowDown" ? 1 : -1); }
    if (e.key === "Enter") { e.preventDefault(); clearTimeout(timer); if (S.q !== $("q").value.trim() + "|" + S.arch) await find(); pick(); }
    if (e.key === "Escape") $("q").blur();
  });
  const setArch = (a) => { S.arch = a; store.set("isa.arch", a); for (const b of $("arch").children) b.setAttribute("aria-pressed", b.dataset.a === a); if (S.q != null) find(); };
  for (const b of $("arch").children) b.onclick = () => setArch(b.dataset.a);
  setArch(S.arch);
  const forms = (by) => { const all = [...document.querySelectorAll(".forms tbody tr[data-op]")]; if (!S.page || !all.length) return step(by); const i = all.findIndex((r) => r.classList.contains("on")); all[Math.max(0, Math.min(all.length - 1, i + by))].click(); };
  const about = () => {
    $("about").replaceChildren(h("div", { class: "help" }, h("h2", {}, "Instruction atlas"), h("p", {}, "Search by name, by what an instruction does, or by a property. Paste a line of assembly or its bytes to take it apart."),
      h("h3", {}, "Properties you can type"), h("dl", {}, [["reads flags, writes flags", "The condition flags"], ["latency>4, each<1, uops>1", "Times measured here for ARM. For x86, LLVM's for Sapphire Rapids or the first chip that has it"], ["needs avx512, needs dotprod", "An extension"], ["on this mac, not on this mac", "Whether this chip runs it"], ["width 256, atomic, from memory, to memory", "Shape"], ["kind:divide", "A group from the start page"], ["disagrees", "LLVM's Apple table is far from the measurement"]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("h3", {}, "Where times come from"), h("dl", {}, h("dt", {}, kind("measured")), h("dd", {}, "Loops of the instruction, timed on this Mac's cores and kept only if two runs agreed."), h("dt", {}, kind("modelled")), h("dd", {}, "LLVM's scheduling tables. Nothing ran. x86 is never timed here, because the Mac would translate it first.")),
      h("h3", {}, "Keys"), h("dl", {}, [["/", "Search"], ["↑ ↓, Enter", "Move through results and open one"], ["J, K", "Next and previous form"], ["← →, Enter", "Move along the bits and flip one"], ["⌘[", "Back, which also undoes a change"], ["⌘K", "Commands"], ["?", "This help"]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("form", { method: "dialog", style: "margin-top:16px;text-align:right" }, h("button", { class: "btn" }, "Close"))));
    $("about").showModal();
  };
  $("help").onclick = about;
  const toSearch = () => { $("q").focus(); $("q").select(); };
  const palette = KX.palette(() => [["Search", toSearch, "/"], ["Edit the instruction", () => $("line")?.focus()], ["Go to the bits", () => $("detail").querySelector(".bit[tabindex='0']")?.focus()], ["Next form", () => forms(1), "J"], ["Previous form", () => forms(-1), "K"],
    ["Copy a link to this", () => navigator.clipboard.writeText(location.href)], ["Copy the bytes", () => S.line && navigator.clipboard.writeText(S.line.hex)], ["Look up the costliest lines of the last performance answer", () => to({ record: "last" })], ["Start page", () => search("")], ["Switch light and dark", KX.flip], ["Open the CPU explorer", () => (location.href = "/cpu/")], ["Help", about, "?"]]);
  $("commands").onclick = palette;
  KX.keys({ "/": toSearch, j: () => forms(1), k: () => forms(-1), "mod+k": palette, "?": about, "shift+?": about });
  window.addEventListener("popstate", show);
  if (!location.hash) toSearch();
  call("isa_about").then((a) => { S.about = a; }).catch(() => {});
  await show();
})();
