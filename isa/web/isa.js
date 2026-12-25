/* isa.js: the instruction atlas. Search on the left, the forms of one instruction in the middle, one form taken apart on the right.
   It draws what isa/FORMAT.md describes and names no hardware. Where you are is in the address (/atlas/SET/ID#f=form&x=bytes&q=search),
   so Back undoes a changed bit and a link keeps its place. */
"use strict";
(async () => {
  const { $, h, call, store, kind } = KX;
  KX.theme();
  const ROOT = "/atlas/", SOURCES = ["measured", "sampled", "translated", "modelled", "simulated", "recorded", "documented"];
  const S = { set: store.get("isa.set", ""), hits: [], at: 0, page: null, form: null, line: null, seq: 0, sent: 0 };
  let about = { sets: [], broken: {} };
  const setOf = (id) => about.sets.find((s) => s.id === id), name = (id) => setOf(id)?.title || id;
  const num = (x) => (x == null ? "–" : String(+x.toFixed(2)));
  const link = (text, go, cls) => h("button", { class: "link " + (cls || ""), onclick: go }, text);
  const words = (list) => list.map((x) => (typeof x === "string" ? x : x.any.join(" or ")).replaceAll("+", " and "));
  const homes = () => [...new Set(about.sets.map((s) => s.home).filter(Boolean))].map((at) => [at, about.sets.filter((s) => s.home === at).map((s) => s.title).join(" and ")]);
  const cap = (s) => s[0].toUpperCase() + s.slice(1);
  /* An entry that names a chip replaces the one for all that is about the same thing. */
  const holds = (rows, chip, same) => { const key = (x) => JSON.stringify(same.map((k) => x[k] ?? null)), mine = (rows || []).filter((x) => x.chips?.includes(chip)), named = new Set(mine.map(key)); return (rows || []).filter((x) => (x.chips ? x.chips.includes(chip) : !named.has(key(x)))); };
  const only = (x) => (x.chips ? h("span", { class: "muted" }, ` on ${x.chips.map((c) => chipName(c)).join(", ")}`) : "");
  const chipName = (c) => setOf(S.page?.set)?.chips.find((x) => x.id === c)?.title || c;

  /* ---------------- where we are */
  function where() {
    const [set, id] = location.pathname.slice(ROOT.length).split("/").map(decodeURIComponent);
    return { ...Object.fromEntries(new URLSearchParams(location.hash.slice(1))), set, id };
  }
  function to({ set, id, ...rest }, replace) {
    const hash = new URLSearchParams(Object.entries(rest).filter(([, v]) => v)).toString();
    const url = ROOT + (id ? `${encodeURIComponent(set)}/${encodeURIComponent(id)}` : "") + (hash && "#" + hash);
    if (url === location.pathname + location.hash) return show();
    history[replace ? "replaceState" : "pushState"](null, "", url);
    return show();
  }
  const open = (set, id, form, code) => to({ set, id, f: form, x: code, q: $("q").value.trim() });
  const search = (q) => { $("q").value = q; return to({ q }); };

  async function show() {
    const w = where(), seq = ++S.seq;
    if (w.q != null && $("q").value.trim() !== w.q) $("q").value = w.q;
    try {
      if (w.line) {                                             // a line from an explorer: find its form, then settle on the address of that
        $("q").value = w.line;
        find();
        const got = await call("look", { text: w.line, set: w.isa });
        if (seq === S.seq) return got.id ? to({ set: got.set, id: got.id, f: got.form, x: got.code, q: w.line }, true) : fail(`The atlas has no page for this line: ${got.text}`);
        return;
      }
      if (S.q !== $("q").value.trim() + "|" + S.set) find();
      if (w.record) return await record(w.record, seq);
      if (!w.id) { S.page = S.form = null; return start(); }
      if (!S.page || S.page.set !== w.set || S.page.id !== w.id) {
        const got = await call("page", { set: w.set, id: w.id });
        if (seq !== S.seq) return;
        S.page = got; S.filter = ""; drawPage();
      }
      const id = w.f || S.page.forms[0].id;
      const [form, line] = await Promise.all([S.form && S.form.id === id && S.form.set === S.page.set ? S.form : call("form", { set: S.page.set, id }), w.x ? (S.line && S.line.code === w.x && S.line.form === id ? S.line : call("change", { set: S.page.set, code: w.x, form: id }).catch((e) => ({ bad: e.message }))) : null]);
      if (seq !== S.seq) return;
      S.form = form; S.line = line && line.form === id ? line : form.line;
      document.title = `${S.page.id} · Instructions`;
      $("main").classList.remove("alone");
      mark(); drawDetail();
    } catch (e) { if (seq === S.seq) fail(e.message); }
  }
  function fail(text) { $("main").classList.add("alone"); S.page = S.form = null; $("page").replaceChildren(h("div", { class: "error" }, text), h("div", { class: "start" }, link("Back to the start", () => search("")))); }

  /* ---------------- search */
  async function find() {
    const q = $("q").value.trim(), sent = ++S.sent;
    S.q = q + "|" + S.set;
    S.hits = [];
    if (!q) { $("found").textContent = "Type to search. / puts the cursor there."; $("hits").replaceChildren(); return; }
    let got;
    try { got = await call("find", { q, set: S.set || null }); } catch (e) { if (sent === S.sent) { $("found").textContent = e.message; $("hits").replaceChildren(); } return; }
    if (sent !== S.sent) return;
    const l = got.line, n = got.total, from = Object.values(got.times_from || {});
    S.hits = [...(l && l.id ? [{ set: l.set, id: l.id, form: l.form, code: l.code, say: l.say, line: l.text, match: 1 }, ...(l.others || []).map((x) => ({ ...x, line: x.text, match: 1, say: x.say || "The same bytes here" }))] : []), ...got.hits];
    S.at = 0;
    $("found").replaceChildren(got.without ? h("div", {}, "Nothing has all of these words. Without ", h("b", {}, got.without.join(" and ")), ":") : "", l ? "One line, taken apart" : n ? h("span", {}, h("b", {}, n.toLocaleString("en-US")), n === 1 ? " instruction, " : " instructions, ", h("b", {}, got.forms.toLocaleString("en-US")), got.forms === 1 ? " form" : " forms", n > got.hits.length && `. The first ${got.hits.length} are shown`, from.length > 0 && h("span", { title: Object.entries(got.times_from).map(([s, v]) => `${name(s)}: ${v} times`).join("\n") }, `, by ${[...new Set(from)].join(" and ")} times`))
      : h("span", {}, got.said || "Nothing matches.", !(got.near || []).length && !got.said && " Try what it does, such as square root.", (got.near || []).length > 0 && [" Close: ", ...got.near.map((x) => [link(x, () => search(x), "code"), " "])].flat()));
    $("hits").replaceChildren(...S.hits.map((x, i) => h("li", { role: "option", id: "hit-" + i, onclick: () => { S.at = i; pick(); } },
      h("div", { class: "n" }, h("b", {}, x.line || x.id), h("span", {}, name(x.set)), h("span", {}, x.line ? "" : x.match === 1 ? "1 form" : `${x.match} forms`)), h("p", {}, x.why ? x.why + ". " : "", x.say || ""))));
    mark();
  }
  const pick = () => { const x = S.hits[S.at]; if (x) return open(x.set, x.id, x.line || x.why || x.match < (x.n || 1) ? x.form : null, x.code); };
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
    const i = S.page ? S.hits.findIndex((x) => x.set === S.page.set && x.id === S.page.id) : -1;
    if (i >= 0) S.at = i;
    cursor();
    for (const r of document.querySelectorAll(".forms tbody tr[data-op]")) {
      const on = !!S.form && r.dataset.op === S.form.id, b = r.querySelector("button");
      r.classList.toggle("on", on);
      if (on) { b.setAttribute("aria-current", "true"); r.scrollIntoView({ block: "nearest" }); } else b.removeAttribute("aria-current");
    }
  }

  /* ---------------- the start page */
  function start() {
    document.title = "Instructions";
    $("main").classList.add("alone");
    const sets = about.sets.filter((s) => !S.set || s.id === S.set), rows = [...new Set(sets.flatMap((s) => Object.keys(s.counts)))], kinds = [...new Set(sets.flatMap((s) => s.kinds || []))].filter((k) => !["nothing", "other"].includes(k.toLowerCase()));
    const by = (s) => Object.values(s.sources).map((x) => h("li", {}, x.url ? h("a", { href: x.url, target: "_blank", rel: "noreferrer" }, x.title) : x.title, h("span", { class: "muted" }, x.version ? `, ${x.version}` : "", x.detail ? `. ${x.detail}` : "")));
    $("page").replaceChildren(h("div", { class: "body" }, h("div", { class: "start" }, h("h2", {}, "Look up an instruction"),
      h("p", { class: "muted" }, "Its forms, its bits, what it reads and writes, how long it takes, and where each of those comes from."),
      sets.some((s) => s.try?.length) && [h("h3", {}, "Try"), h("div", { class: "links" }, sets.flatMap((s) => (s.try || []).map(([q, what]) => h("span", {}, link(q, () => search(q), "code"), h("span", { class: "muted" }, " " + what)))))],
      kinds.length > 0 && [h("h3", {}, "By what it does"), h("div", { class: "links" }, kinds.map((k) => link(cap(k), () => search("kind:" + k.replaceAll(" ", "-")))))],
      h("h3", {}, "Covered"), h("div", { class: "wide" }, h("table", { class: "t" }, h("thead", {}, h("tr", {}, h("th", {}), sets.map((s) => h("th", {}, s.title)))), h("tbody", {}, rows.map((r) => h("tr", {}, h("td", {}, r), sets.map((s) => h("td", {}, s.counts[r] == null ? "–" : s.counts[r].toLocaleString("en-US")))))))),
      sets.map((s) => [h("h3", {}, s.title), h("p", {}, s.about || ""), h("ul", { class: "from" }, by(s), (s.caveats || []).map((c) => h("li", {}, c)))]).flat(),
      Object.entries(about.broken).map(([k, v]) => h("p", { class: "said" }, `${k} doesn't load: ${v}`)),
      homes().length > 0 && h("p", {}, homes().map(([at, title]) => [h("a", { href: at }, `Your own code for ${title}`), "  "]).flat()),
      h("h3", {}, "From a performance answer"), h("p", {}, link("Look up the costliest lines of the last one", () => to({ record: "last" })), h("span", { class: "muted" }, ", from ", KX.me, " why")))));
  }

  /* The costliest lines of a saved answer, with the instructions each becomes. */
  async function record(id, seq) {
    $("main").classList.add("alone");
    S.page = S.form = null;
    document.title = "Instructions";
    $("page").replaceChildren(h("div", { class: "start" }, h("p", { class: "muted" }, "Building the file to find its costliest lines…")));
    const got = await call("record", { id });
    if (seq !== S.seq) return;
    $("page").replaceChildren(h("div", { class: "title" }, h("h2", {}, got.file.split("/").pop()), h("p", { class: "muted" }, `The costliest lines. ${got.how} ${got.note || ""}`)), h("div", { class: "body" }, got.lines.map((l) => h("div", {},
      h("div", { class: "strip" }, h("b", {}, `Line ${l.line}`), `${Math.round(l.share * 100)}% of the time`, h("span", { class: "code" }, l.source)),
      h("table", { class: "t forms" }, h("thead", {}, h("tr", {}, ["Instruction", "Times", "Latency", "One every", "What it does"].map((x) => h("th", {}, x)))),
        h("tbody", {}, l.rows.map((x) => h("tr", { class: x.id ? "" : "no", onclick: () => x.id && to({ isa: got.set, line: x.text }) }, h("td", {}, h("button", { class: "name" }, x.text)), h("td", {}, x.times), h("td", {}, brief(x.brief, "latency")), h("td", {}, brief(x.brief, "every")), h("td", {}, x.say || "")))))))));
  }

  /* ---------------- one instruction's forms */
  const brief = (b, what) => (!b || b[what] == null ? "–" : ({ most: "≤", least: "≥" }[b.bound?.[what]] || "") + num(b[what]));
  function drawPage() {
    const p = S.page, set = setOf(p.set);
    const ways = [...new Map(p.forms.flatMap((f) => f.brief).map((b) => [b.chip + "|" + b.source, b])).entries()].sort(([, a], [, b]) => SOURCES.indexOf(a.source) - SOURCES.indexOf(b.source) || set.chips.findIndex((c) => c.id === a.chip) - set.chips.findIndex((c) => c.id === b.chip));
    if (!ways.some(([k]) => k === S.chip)) S.chip = ways[0]?.[0];
    const alias = p.also?.find((a) => a.id.toLowerCase() === (p.asked || "").toLowerCase() && a.id !== p.id);
    const chip = ways.length > 0 && h("select", { class: "field", "aria-label": "Times from", onchange: (e) => { S.chip = e.target.value; rows(); } }, ways.map(([k, b]) => h("option", { value: k, selected: k === S.chip }, `${chipName(b.chip)}, ${b.source}`)));
    const many = p.forms.length > 3, text = many && h("input", { class: "field", type: "search", placeholder: "Filter forms", "aria-label": "Filter forms", oninput: (e) => { S.filter = e.target.value; rows(); } });
    const some = p.forms.some((f) => f.here) && p.forms.some((f) => f.here === false);
    const mine = some && h("label", {}, h("input", { type: "checkbox", onchange: (e) => { S.mine = e.target.checked; rows(); } }), "This computer's");
    S.mine = false;
    const count = h("span", {}), body = h("tbody", {}), head = h("tr", {}), needs = p.forms.some((f) => f.needs?.length), from = p.forms.some((f) => f.by), where = p.forms.some((f) => f.absent?.length);
    const on = (f) => { const gone = new Set([...(p.absent || []), ...(f.absent || [])]), have = set.chips.filter((c) => !gone.has(c.id)), none = set.chips.filter((c) => gone.has(c.id)); return !none.length ? "All" : (have.length <= none.length ? have : ["not", ...none]).map((c) => c.title || c).join(", ").replace("not, ", "Not "); };
    function rows() {
      const want = (S.filter || "").toLowerCase().split(/\s+/).filter(Boolean);
      const list = p.forms.filter((f) => (!S.mine || f.here) && want.every((w) => `${f.text} ${words(f.needs || []).join(" ")} ${f.id} ${f.width || ""} ${where ? on(f) : ""}`.toLowerCase().includes(w)));
      const uops = p.forms.some((f) => f.brief.some((b) => b.uops != null));
      count.replaceChildren(h("b", {}, list.length), list.length === 1 ? " form" : " forms");
      head.replaceChildren(...[h("th", {}, "Form"), where && h("th", {}, "On"), ways.length > 0 && h("th", { title: "Cycles from an input to the result. ≤ means it could only be bounded." }, "Latency"), ways.length > 0 && h("th", { title: "A new one can start this often, in cycles, when none waits for another." }, "One every"), uops && h("th", {}, "Micro-ops"), needs && h("th", {}, "Needs"), from && h("th", {}, "From")].filter(Boolean));
      body.replaceChildren(...list.map((f) => { const b = f.brief.find((x) => x.chip + "|" + x.source === S.chip);
        return h("tr", { "data-op": f.id, class: f.here === false && S.chip?.endsWith("|measured") ? "no" : "", onclick: () => open(p.set, p.id, f.id) }, h("td", {}, h("button", { class: "name", title: f.id }, f.text)), where && h("td", {}, on(f)), ways.length > 0 && [h("td", {}, brief(b, "latency")), h("td", {}, brief(b, "every"))], uops && h("td", {}, b?.uops ?? "–"), needs && h("td", {}, words(f.needs || []).join(", ") || "–"), from && h("td", {}, set.sources[f.by]?.title || "–")); }));
      if (!list.length) body.append(h("tr", {}, h("td", { colspan: 7, class: "muted" }, "No form matches the filter.")));
      mark();
    }
    const near = new Map();
    for (const x of p.near || []) if (x.close !== "partly") near.set(x.set, [...(near.get(x.set) || []), x]);
    const facts = [p.unit?.length && `Carried out by ${p.unit.join(", ")}`, p.issued_by?.length && `issued by ${p.issued_by.join(", ")}`, p.absent?.length && `not on ${p.absent.map(chipName).join(", ")}`].filter(Boolean).join(", ");
    $("page").replaceChildren(h("div", { class: "title" }, h("h2", {}, p.id), h("span", { class: "muted" }, `${set.title}, `, link(p.kind, () => search("kind:" + p.kind.replaceAll(" ", "-")))), h("p", {}, p.say),
      alias && h("p", {}, h("b", { class: "code" }, alias.id), ` is written with it. ${alias.say || ""}`),
      (p.detail || "").split("\n\n").filter(Boolean).map((x) => h("p", {}, x)),
      facts && h("p", { class: "muted" }, cap(facts) + "."),
      p.also?.length > 0 && h("p", { class: "muted links" }, "Also written", p.also.slice(0, 12).map((a) => (a.code ? link(a.id, () => example(a), "code") : h("span", { class: "code" }, a.id)))),
      [...near].map(([s, xs]) => h("p", { class: "muted links" }, `Nearest on ${name(s)}`, xs.slice(0, 6).map((x) => h("span", { title: x.say || "" }, setOf(s) ? link(x.id, () => open(s, x.id), "code") : x.id)))), !near.size && about.sets.length > 1 && h("p", { class: "muted" }, "We know of no near instruction in another set."),
      p.ref && /^https:/.test(p.ref) && h("p", {}, h("a", { href: p.ref, target: "_blank", rel: "noreferrer" }, set.sources[p.by]?.title || "Where this comes from"))),
      h("div", { class: "strip" }, count, text, mine, chip || h("span", { class: "muted" }, "No times known")), h("div", { class: "body" }, h("table", { class: "t forms" }, h("thead", {}, head), body)));
    rows();
  }
  /* Another name's example is one form's bytes: read them, then go to that form. */
  async function example(a) { try { const got = await call("change", { set: S.page.set, code: a.code }); await to({ set: got.set, id: got.id, f: got.form, x: got.code }); } catch (e) { fail(e.message); } }

  /* ---------------- one form */
  async function change(body, focus) {
    const at = S.line;
    try {
      const got = await call("change", { set: at.set, code: at.code, form: S.form.id, ...body });
      S.line = got; S.focus = focus;
      if (!got.id) return drawDetail();                           // not an instruction, so there is no address for it; the bits stay to be put right
      await open(got.set, got.id, got.form, got.code);
    } catch (e) { S.said = e.message; drawDetail(); }
  }
  async function typed(text) {
    try { const got = await call("look", { text, set: S.form.set }); if (!got.id) throw new Error("The atlas has no page for that one."); S.line = got; S.focus = "line"; await open(got.set, got.id, got.form, got.code); } catch (e) { S.said = e.message; S.typed = text; S.focus = "line"; drawDetail(); }
  }
  const light = (id, on) => document.querySelectorAll(`[data-f="${id}"]`).forEach((e) => e.classList.toggle("lit", on));
  const hover = (id) => ({ "data-f": id, onmouseenter: () => light(id, true), onmouseleave: () => light(id, false) });
  function moveBits(e) {
    const all = [...e.currentTarget.querySelectorAll(".bit")], by = { ArrowLeft: -1, ArrowRight: 1, Home: -999, End: 999 }[e.key];
    if (!by || !e.target.classList.contains("bit")) return;
    e.preventDefault();
    const x = all[Math.max(0, Math.min(all.length - 1, all.indexOf(e.target) + by))];
    all.forEach((b) => (b.tabIndex = b === x ? 0 : -1)); x.focus();
  }
  const spans = (bits) => bits.reduce((o, b) => { const l = o.at(-1); if (l && l[1] === b + 1) l[1] = b; else o.push([b, b]); return o; }, []).map(([a, b]) => (a === b ? a : `${a}:${b}`)).join(", ");
  const bitsOf = (f) => f.bits || Array.from({ length: f.width }, (_, i) => f.low + f.width - 1 - i);
  function setter(label, id, f, send) {
    const names = Object.entries(f.values || {}), most = 2 ** bitsOf(f).length - 1;
    if (names.length > 1 && names.length <= 32) return h("select", { class: "field", id, "aria-label": label, onchange: (e) => send(Number(e.target.value), id) }, names.some(([v]) => Number(v) === f.value) ? "" : h("option", { value: f.value, selected: true }, String(f.value)), names.map(([v, say]) => h("option", { value: v, selected: Number(v) === f.value }, `${v} ${say}`)));
    const i = h("input", { class: "field", value: f.value, inputmode: "numeric", "aria-label": label, title: `0 to ${most}`, id, onkeydown: (e) => { if (e.key === "Enter") e.target.blur(); if (e.key === "Escape") { e.target.value = f.value; e.target.blur(); } } });
    i.addEventListener("change", () => { const v = Number(i.value); if (i.value.trim() === "" || !Number.isInteger(v)) { S.said = `${label} takes a whole number.`; return drawDetail(); } send(v, id); });
    return i;
  }
  /* The bits as buttons, in parts: one word for a set with a fixed size, or each run of bytes. The arrows move, Enter or a click flips. */
  function bitRows(l) {
    const set = setOf(l.set), size = set.encoding.bits, bytes = l.code.match(/../g) || [];
    const parts = size ? [{ code: l.code, order: set.encoding.order, fields: l.fields || [] }] : l.parts || [], fixed = l.fixed ? BigInt("0x" + l.fixed.mask) : null;
    const strips = parts.map((p, k) => {
      const own = p.code.match(/../g), high = p.order === "little" ? [...own].reverse() : own, n = own.length * 8, of = new Map(), at = (b) => (parseInt(high[(n - 1 - b) >> 3], 16) >> (b & 7)) & 1;
      p.fields?.forEach((f, i) => bitsOf(f).forEach((b) => of.set(b, i)));
      const groups = [];
      for (let b = n - 1; b >= 0; b--) { const f = of.has(b) ? of.get(b) : size && fixed != null ? ((fixed >> BigInt(b)) & 1n ? "fixed" : "free") : "none", g = groups.at(-1); g && g.f === f && !(!size && b % 8 === 7 && f === "none") ? g.bits.push(b) : groups.push({ f, bits: [b] }); }
      const what = { fixed: "names the instruction", free: "can change", none: size ? "in no field" : `in ${p.name}` };
      return h("div", { class: "run" }, !size && h("div", { class: "head3", ...hover(`${k}`) }, h("b", { class: "code" }, own.join(" ")), ` ${p.name}`),
        h("div", { class: "bits", role: "group", "aria-label": size ? `The ${n} bits, highest first` : p.name, onkeydown: moveBits }, groups.map((g) => { const f = p.fields?.[g.f], id = `${k}-${g.f}`;
          return h("div", { class: "g" + (f ? " f" : "") }, h("div", {}, g.bits.map((b) => h("button", { class: "bit", id: size ? "bit-" + b : `bit-${k}-${b}`, tabindex: -1, "aria-label": `Bit ${b}, ${f ? "in " + f.name : what[g.f]}, ${at(b)}`, title: `${b}, ${f ? "in " + f.name : what[g.f]}`, ...(f ? hover(id) : {}), onclick: (e) => change({ part: k, bit: b }, e.target.id) }, at(b)))),
            h("small", { style: `max-width:${g.bits.length * 19}px`, title: f ? f.name : "" }, f ? f.name : g.f === "free" ? "free" : "\u00a0")); })));
    });
    const table = parts.flatMap((p, k) => [!size && p.fields?.length > 0 && h("div", { class: "part" }, p.name, h("span", {}, p.say ? `, ${p.say}` : "")), ...(p.fields || []).flatMap((f, i) => { const id = size ? "set-" + f.name.replace(/\W+/g, "-") : `set-${k}-${f.name.replace(/\W+/g, "-")}`;
      return [h("span", { class: "code", ...hover(`${k}-${i}`) }, f.name), h("span", { class: "muted" }, spans(bitsOf(f))), f.fixed != null ? h("span", { class: "code", title: "Always this here. Flip its bits to reach another instruction." }, f.fixed) : setter(size ? f.name : `${p.name} ${f.name}`, id, f, (v, x) => change({ part: k, field: f.name, value: v }, x)),
        h("span", { class: f.means ? "" : "muted" }, f.means && !(f.values && Object.keys(f.values).length > 1) ? h("span", { class: "code" }, f.means) : "", f.say ? h("span", { class: "muted" }, f.means ? " " : "", f.say) : "")]; })]).filter(Boolean);
    return [h("div", { class: size ? "" : "runs" }, strips), table.length > 0 && h("div", { class: "fields" }, ["Field", "Bits", "Value", ""].map((x) => h("span", { class: "head2" }, x)), table)];
  }

  /* ---------------- what a form says */
  const said = (rows, how) => { const xs = rows.filter((x) => x.how === how || x.how === "both"); return xs.length ? xs.flatMap((x, i) => [i ? ", " : "", h("span", { class: x.implicit || /[A-Z ]/.test(x.name) || x.name.length > 5 ? "" : "code" }, x.name), x.role === "address" ? h("span", { class: "muted" }, " (for the address)") : x.implicit ? h("span", { class: "muted" }, " (not written in the line)") : "", x.when ? h("span", { class: "muted" }, ` when ${x.when}`) : "", only(x)]) : h("span", { class: "muted" }, "Nothing"); };
  const off = (t) => (t.spread == null ? "" : t.spread >= 0.005 ? `Runs differed by ${(t.spread * 100).toFixed(1)}%` : "Runs agreed within 0.5%");
  const amount = (t) => (t.value == null ? t.text || "–" : h("span", {}, { most: "≤", least: "≥" }[t.bound] || "", num(t.value), t.high != null && h("span", { class: "muted" }, " to " + num(t.high))));
  const WHAT = { latency: "Latency", every: "One every", uops: "Micro-ops" };
  const has = (t) => t.value != null || t.text != null;
  function times(f) {
    const set = setOf(f.set), out = [], all = f.times || [], label = (t) => WHAT[t.what] || set.times?.[t.what]?.title || t.what;
    const why = [...new Set(all.filter((t) => !has(t) && t.why && t.source !== "modelled").map((t) => t.why))];
    if (why.length) out.push(h("section", {}, h("h3", {}, "Time here"), why.map((w) => h("p", { class: "muted" }, w))));
    if (!all.length) out.push(h("section", {}, h("h3", {}, "Time"), h("p", { class: "muted" }, "Not documented, and nobody has measured it for this atlas.")));
    for (const source of SOURCES) for (const by of new Set(all.filter((t) => t.source === source && has(t)).map((t) => t.by))) {
      const mine = all.filter((t) => t.source === source && t.by === by && has(t)), from = set.sources[by], chips = [...new Set(mine.flatMap((t) => t.chips || []))];
      const general = mine.some((t) => !t.chips), cols = general ? set.chips.map((c) => c.id) : set.chips.map((c) => c.id).filter((c) => chips.includes(c)), foot = [];
      let table;
      if (cols.length > 3) {                                      // many chips: a row for each
        const extra = Object.keys(set.times || {}).filter((k) => mine.some((t) => t.what === k)), differs = new Map((f.differs || []).filter((d) => d[4] === source).map((d) => [d[1] + d[0], d[2]]));
        table = h("table", { class: "t" }, h("thead", {}, h("tr", {}, ["Chip", "Latency", "One every", "Micro-ops"].map((x) => h("th", {}, x)))), h("tbody", {}, set.chips.filter((c) => cols.includes(c.id)).map((c) => { const rows = holds(all.filter((t) => t.source === source && t.by === by), c.id, ["what", "input", "output", "where", "when", "source"]), get = (w) => rows.find((t) => t.what === w && !t.input && has(t)), early = rows.filter((t) => t.what === "latency" && t.input && has(t)), none = rows.find((t) => !has(t) && t.why);
          return h("tr", { class: [...differs.keys()].some((k) => k.startsWith(c.id)) ? "off" : "" }, h("td", { title: c.detail || "" }, c.title), none && !get("latency") ? h("td", { colspan: 3 }, none.why) : [h("td", { title: early.map((t) => `${t.input}: ${num(t.value)}`).join("; ") }, get("latency") ? amount(get("latency")) : "–", early.length > 0 && h("span", { class: "muted" }, ` (${num(Math.min(...early.map((t) => t.value)))} from ${early.map((t) => t.input).join(", ")})`)), h("td", { title: extra.map((k) => `${label({ what: k })}: ${get(k)?.text || "–"}`).join("\n") }, get("every") ? amount(get("every")) : "–"), h("td", {}, get("uops") ? amount(get("uops")) : "–")]); })));
        for (const [w, c, m] of (f.differs || []).filter((d) => d[4] === source)) foot.push(`For ${chipName(c)}, ${WHAT[w].toLowerCase()} measured ${num(m)}, so this ${source} number is far off.`);
      } else {
        const wheres = [...new Set(mine.map((t) => t.where || ""))], perChip = !wheres.some(Boolean) && cols.length > 1, heads = perChip ? cols : wheres, rows = new Map();
        for (const t of mine) { const k = [t.what, t.input, t.output, t.when].join("|"); rows.set(k, rows.get(k) || t); }
        table = h("table", { class: "t" }, h("thead", {}, h("tr", {}, h("th", {}, "Cycles"), heads.map((w) => h("th", {}, perChip ? chipName(w) : w ? cap(w) : cols.length === 1 ? chipName(cols[0]) : "")))), h("tbody", {}, [...rows.entries()].map(([k, t]) => h("tr", {}, h("td", { title: set.times?.[t.what]?.about || "" }, t.input || t.output ? `${t.input || "Any input"} to ${t.output || "the result"}` : label(t), t.when && h("span", { class: "muted" }, `, ${t.when}`)),
          heads.map((w) => { const same = (x) => [x.what, x.input, x.output, x.when].join("|") === k, x = perChip ? holds(all.filter((t) => t.source === source && t.by === by), w, ["what", "input", "output", "where", "when", "source"]).find(same) : mine.find((x) => same(x) && (x.where || "") === w); return h("td", { title: x ? [off(x), x.why].filter(Boolean).join(". ") : "" }, x && has(x) ? [amount(x), x.unit && x.unit !== "cycles" && h("span", { class: "muted" }, " " + x.unit)] : "–"); })))));
        foot.push(...new Set(mine.filter((t) => t.why).map((t) => t.why + ".")));
        if (mine.some((t) => t.bound === "most")) foot.push("≤ is a bound: the true number is at most this.");
        if (mine.some((t) => t.bound === "least")) foot.push("≥ is a bound: the true number is at least this.");
        if (mine.some((t) => t.high)) foot.push("A number with “to” wasn't the same each time.");
      }
      out.push(h("section", {}, h("h3", {}, cols.length === 1 ? `Time on ${chipName(cols[0])}` : "Time", kind(source)), table, [...new Set(foot)].map((x) => h("p", { class: "why" }, x)), from && h("p", { class: "why" }, from.title, from.version ? `, ${from.version}` : "", from.detail ? `. ${from.detail}` : "")));
    }
    return out;
  }
  const EFFECT = { stalls: "The hardware waits", old: "Reads the old value", undefined: "Undefined", hangs: "Can hang" };
  const rules = (f) => f.rules?.length > 0 && h("section", {}, h("h3", {}, "Order to keep"), h("table", { class: "t rules" }, h("thead", {}, h("tr", {}, ["After", "Before", "Too soon", "Put between"].map((x) => h("th", {}, x)))), h("tbody", {}, f.rules.map((r) => h("tr", {}, h("td", {}, r.after), h("td", {}, r.before, only(r)), h("td", { class: r.effect === "stalls" ? "" : "bad" }, EFFECT[r.effect]), h("td", {}, r.need || (r.effect === "stalls" ? "Nothing" : "–")))))), f.rules.filter((r) => r.say).map((r) => h("p", { class: "why" }, r.say)));
  const notes = (f) => f.notes?.length > 0 && h("section", {}, h("h3", {}, "Worth knowing"), h("dl", { class: "flow" }, f.notes.flatMap((n) => [h("dt", { title: setOf(f.set).notes[n.id]?.about || "" }, setOf(f.set).notes[n.id]?.title || n.id), h("dd", {}, h("b", { class: "v " + n.level }, cap(n.verdict)), only(n), n.say ? `. ${n.say}` : "", n.evidence ? h("span", { class: "muted" }, ` ${n.evidence}`) : "")])));
  function code(f) {
    const here = f.near?.filter((x) => setOf(x.set)) || [];
    const source = (x) => h("div", { class: "c" }, x.say, only(x), x.needs && h("span", {}, "  " + x.needs), x.lines && h("span", {}, "\n    " + x.lines.join("\n    ")));
    return [f.code_from?.length > 0 && h("section", {}, h("h3", {}, "Source that becomes it"), f.code_from.slice(0, 10).map(source), f.code_from.length > 10 && h("details", {}, h("summary", { class: "muted" }, `${f.code_from.length - 10} more`), f.code_from.slice(10).map(source))),
      here.length > 0 && h("section", {}, h("h3", {}, "Nearest elsewhere"), here.map((x) => h("div", { class: "c" }, link(x.text || x.id, () => (x.text ? to({ isa: x.set, line: x.text }) : open(x.set, x.id)), "code"), h("span", {}, `  ${name(x.set)}${x.say ? "\n    " + x.say : ""}`))))];
  }

  function drawDetail() {
    const f = S.form, l = S.line;
    if (!f || !l) return;
    const set = setOf(l.set), input = h("input", { class: "field", id: "line", value: S.typed ?? l.text, spellcheck: "false", autocomplete: "off", "aria-label": "The instruction. Edit it and press Enter", placeholder: "Not an instruction", onkeydown: (e) => { if (e.key === "Enter") { e.preventDefault(); typed(e.target.value); } if (e.key === "Escape") { e.target.value = l.text; e.target.blur(); } } });
    const pairs = l.code.match(/../g) || [], text = S.said || l.bad;
    S.said = S.typed = null;
    const keep = $("detail").querySelector(".body")?.scrollTop, same = S.drawn === f.id, need = words(f.needs || []);
    S.drawn = f.id;
    $("detail").replaceChildren(h("div", { class: "body" }, ...[
      h("section", {}, input, h("div", { class: "under" }, h("span", {}, set.encoding.bits ? [h("span", { class: "code" }, "0x" + (set.encoding.order === "little" ? [...pairs].reverse() : pairs).join("")), ", in memory "] : "Bytes ", h("span", { class: "code" }, pairs.join(" "))), h("span", { class: "code", title: "This form's name" }, l.id ? f.id : "")), (l.others || []).filter((x) => x.say).map((x) => h("p", { class: "muted" }, x.say + ": ", link(x.text, () => open(x.set, x.id, x.form, x.code), "code"))), text && h("p", { class: "said", role: "alert" }, text)),
      h("section", {}, h("h3", {}, "Bits", h("span", { class: "muted", style: "font-weight:400" }, "Click one to flip it")), bitRows(l)),
      ...(!l.id ? [] : [h("section", {}, h("h3", {}, "Reads and writes"), h("dl", { class: "flow" }, h("dt", {}, "Reads"), h("dd", {}, said(l.state || f.state || [], "read")), h("dt", {}, "Writes"), h("dd", {}, said(l.state || f.state || [], "write")), ...(need.length || f.here != null ? [h("dt", {}, "Needs"), h("dd", {}, need.join(", ") || "Nothing extra", f.here != null && h("span", { class: "muted" }, f.here ? ". This computer has it." : ". This computer can't run it."))] : []))),
        rules(f), ...times(f), notes(f), ...code(f)])].filter(Boolean)));
    if (same && keep) $("detail").querySelector(".body").scrollTop = keep;
    const first = $(S.focus) || null, bits = $("detail").querySelector(".bit");
    for (const run of $("detail").querySelectorAll(".bits")) run.querySelector(".bit").tabIndex = 0;
    if (first?.classList.contains("bit")) { first.closest(".bits").querySelector(".bit").tabIndex = -1; first.tabIndex = 0; }
    if (first && bits) first.focus({ preventScroll: true });
    S.focus = null;
  }

  /* ---------------- keys, start */
  let timer;
  $("q").addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(find, 70); });
  $("q").addEventListener("keydown", async (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); step(e.key === "ArrowDown" ? 1 : -1); }
    if (e.key === "Enter") { e.preventDefault(); clearTimeout(timer); if (S.q !== $("q").value.trim() + "|" + S.set) await find(); pick(); }
    if (e.key === "Escape") $("q").blur();
  });
  const setSet = (a) => { S.set = a; $("set").value = a; store.set("isa.set", a); find(); if (!S.page && !location.hash.includes("record")) start(); };
  $("set").onchange = (e) => setSet(e.target.value);
  const forms = (by) => { const all = [...document.querySelectorAll(".forms tbody tr[data-op]")]; if (!S.page || !all.length) return step(by); const i = all.findIndex((r) => r.classList.contains("on")); all[Math.max(0, Math.min(all.length - 1, i + by))].click(); };
  const help = () => {
    const states = [...new Set(about.sets.flatMap((s) => (s.states || []).map((x) => x.title || x.id)))].slice(0, 6).join(", ");
    $("about").replaceChildren(h("div", { class: "help" }, h("h2", {}, "Instructions"), h("p", {}, "Search by name, by what an instruction does, or by a property. Paste a line of assembly or its bytes to take it apart."),
      h("h3", {}, "Properties you can type"), h("dl", {}, [["reads flags, writes flags", `What it touches. Some names: ${states}`], ["latency>4, every<1, uops>1", "Times, from the best source each set has. Add measured, documented or modelled to choose"], ["needs NAME", "An extension"], ["on this computer, not on this computer", "Whether this chip runs it"], ["unit:NAME, issued by NAME, chip:NAME, note:VERDICT", "Where it runs and what is said of it, for sets that say"], ["width 256, from memory, to memory", "Shape"], ["kind:divide", "A group from the start page"], ["disagrees", "A stated time is far from the measured one"], [about.sets.slice(0, 2).map((s) => "isa:" + s.id).join(", "), "Only one set"]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("h3", {}, "Where times come from"), h("dl", {}, [["measured", "Timed on that chip."], ["documented", "The vendor's own statement. Nobody here checked it."], ["modelled", "From a tool's table or a calculation. Nothing ran."], ["simulated", "From a simulator of the chip."]].flatMap(([k, v]) => [h("dt", {}, kind(k)), h("dd", {}, v)])),
      h("h3", {}, "Keys"), h("dl", {}, [["/", "Search"], ["↑ ↓, Enter", "Move through results and open one"], ["J, K", "Next and previous form"], ["← →, Enter", "Move along the bits and flip one"], ["⌘[", "Back, which also undoes a change"], ["⌘K", "Commands"], ["?", "This help"]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("form", { method: "dialog", style: "margin-top:16px;text-align:right" }, h("button", { class: "btn" }, "Close"))));
    $("about").showModal();
  };
  $("help").onclick = help;
  const toSearch = () => { $("q").focus(); $("q").select(); };
  const palette = KX.palette(() => [["Search", toSearch, "/"], ["Edit the instruction", () => $("line")?.focus()], ["Go to the bits", () => $("detail").querySelector(".bit[tabindex='0']")?.focus()], ["Next form", () => forms(1), "J"], ["Previous form", () => forms(-1), "K"],
    ["Copy a link to this", () => navigator.clipboard.writeText(location.href)], ["Copy the bytes", () => S.line && navigator.clipboard.writeText(S.line.code)], ["Search all sets", () => setSet("")], ...about.sets.map((s) => [`Search ${s.title} only`, () => setSet(s.id)]), ["Look up the costliest lines of the last performance answer", () => to({ record: "last" })], ["Start page", () => search("")], ["Switch light and dark", KX.flip], ["Help", help, "?"]]);
  $("commands").onclick = palette;
  KX.keys({ "/": toSearch, j: () => forms(1), k: () => forms(-1), "mod+k": palette, "?": help, "shift+?": help });
  window.addEventListener("popstate", show);
  if (!location.hash && location.pathname === ROOT) toSearch();
  try { about = await call("about"); } catch (e) { return fail(e.message); }
  $("set").append(...about.sets.map((s) => h("option", { value: s.id }, s.title)));
  if (!setOf(S.set)) S.set = "";
  $("set").value = S.set;
  await show();
})();
