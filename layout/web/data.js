/* The data page: which data a program waits for, drawn over its cache lines. Everything shown comes from layout_api.py. */
"use strict";
(() => {
  const { h, call, store } = KX, $ = (id) => document.getElementById(id);
  let D = null, ID = null, at = 0, shape = "now", field = null, busy = 0, S = { examples: [], kept: [] };
  const whole = (n) => Math.round(n).toLocaleString("en-US");
  const part = (x) => x == null ? "–" : x > 0 && x < 0.01 ? "under 1%" : Math.round(x * 100) + "%";
  const bytes = (n) => { for (const u of ["bytes", "KB", "MB"]) { if (n < 1024) return (u === "bytes" || n >= 10 || n % 1 === 0 ? Math.round(n) : n.toFixed(1)) + " " + u; n /= 1024; } return n.toFixed(1) + " GB"; };
  const time = (s) => s >= 1 ? s.toFixed(2) + " s" : s >= 1e-3 ? (s * 1e3).toPrecision(3) + " ms" : (s * 1e6).toPrecision(3) + " µs";
  const KIND = { measured: "Measured", recorded: "Recorded", modelled: "Modelled", translated: "Read from the build" };
  const kind = (k) => h("span", { class: "kind " + k }, KIND[k] || k);
  const meter = (x) => h("span", { class: "meter", "aria-hidden": "true" }, h("i", { style: `width:${Math.max(0, Math.min(1, x)) * 100}%` }));
  const head = (cols) => h("thead", {}, h("tr", {}, cols.map((c) => h("th", { scope: "col", class: c.left ? "left" : null }, c.left ? c.left : Array.isArray(c) ? [c[0], h("br"), kind(c[1])] : c))));
  const table = (cols, rows) => h("div", { class: "wrap" }, h("table", { class: "t" }, head(cols), h("tbody", {}, rows)));
  const row = (cells, i) => h("tr", i == null ? {} : { tabindex: 0, "data-i": i, class: i === at ? "on" : "", "aria-selected": i === at, onclick: () => choose(i), onkeydown: (e) => {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); choose(i); }
    const to = { ArrowDown: "nextElementSibling", ArrowUp: "previousElementSibling" }[e.key];
    if (to && e.currentTarget[to]) { e.preventDefault(); e.currentTarget[to].focus(); }
  } }, cells.map((c) => c && c.wide ? h("td", { class: "long" }, c.wide) : h("td", {}, c)));
  const uses = (f) => (f.reads || 0) + (f.writes || 0);
  const says = (n, top) => !top ? "" : !n ? "never used" : n > top / 2 ? "used most" : n > top / 8 ? "used often" : n > top / 64 ? "used now and then" : "used rarely";
  const step = (n, top) => !n || !top ? 0 : n > top / 2 ? 4 : n > top / 8 ? 3 : n > top / 64 ? 2 : 1;

  /* fields: [{name, at, bytes, reads?, writes?}] of one thing of `size` bytes, drawn on lines of `wide` */
  function drawing(fields, size, { wide = 128, top = 0, counted = true, again = false, mark = null } = {}) {
    const lines = Math.max(1, Math.ceil(size / wide)), host = h("div", { class: "lines", role: "group", "aria-label": "Fields over cache lines" }), touched = (l) => fields.some((f) => f.at < (l + 1) * wide && f.at + f.bytes > l * wide && (!counted || uses(f)));
    let quiet = 0;
    const flush = () => { if (quiet) host.append(h("div", { class: "skip" }, `${quiet} line${quiet > 1 ? "s" : ""} nothing touches`)); quiet = 0; };
    host.append(h("div", { class: "ruler", "aria-hidden": "true" }, [0, wide / 4, wide / 2, wide * 3 / 4, wide].map((x) => h("span", {}, x))));
    for (let l = 0; l < lines; l++) {
      if (lines > 6 && counted && !touched(l)) { quiet++; continue; }
      if (lines > 40 && l > 24) { host.append(h("div", { class: "skip" }, `and ${lines - l} lines more`)); quiet = 0; break; }
      flush();
      const from = l * wide, to = from + wide, line = h("div", { class: "line" });
      const put = (a, b, cls, label, tip, f) => {
        const w = (b - a) / wide * 100;
        line.append(h(f ? "button" : "span", { class: `box ${cls}${w < 5 ? " tiny" : ""}${f && f.name === mark ? " on" : ""}`, style: `flex:0 0 ${w}%`, ...(f ? { "aria-label": tip, onclick: () => { field = field === f.name ? null : f.name; close(); } } : {}), onpointermove: (e) => KX.tip(e, tip), onpointerleave: (e) => KX.tip(e, "") }, label));
      };
      let end = from;
      for (const f of [...fields].filter((f) => f.bytes && f.at < to && f.at + f.bytes > from).sort((a, b) => a.at - b.at)) {
        const a = Math.max(f.at, end), b = Math.min(to, f.at + f.bytes);
        if (b <= a) continue;
        if (a > end) put(end, a, "hole", "", `Hole, ${a - end} bytes`);
        const n = uses(f), s = counted ? step(n, top) : 0;
        put(a, b, s ? "u" + s : "", f.name, `${f.name}, ${f.bytes} bytes from ${f.at}` + (counted ? `: ${whole(f.reads || 0)} reads, ${whole(f.writes || 0)} writes, ${says(n, top)}` : ""), f);
        end = b;
      }
      const stop = Math.min(to, size);
      if (stop > end) { put(end, stop, "hole", "", `Hole, ${stop - end} bytes`); end = stop; }
      if (again && l === lines - 1) for (let k = 0; end + 1 <= to && k < 16; k++) { const b = Math.min(to, end + size); put(end, b, "other", k ? "" : "the next one", "The next element of the array"); end = b; }
      host.append(h("div", { class: "no" }, `Line ${l + 1}`), line);
    }
    flush();
    return host;
  }
  const scale = (counted) => h("div", { class: "scale" }, counted ? [["u4", "Used most"], ["u3", "Often"], ["u2", "Now and then"], ["u1", "Rarely"], ["", "Never"]].map(([c, t]) => h("span", {}, h("i", { style: c ? `background:var(--${c})` : "" }), t)) : null,
    h("span", {}, h("i", { style: "background:repeating-linear-gradient(45deg,var(--hole) 0 2px,transparent 2px 5px)" }), "Hole"));

  const source = (file, line) => { const t = (D.source_lines || {})[file]; return t && line ? (t[line - 1] || "").trim() : ""; };
  const spot = (x) => x.file && x.line ? `${x.file}:${x.line}` : "";
  const text = (s) => String(s || "").split(/`([^`]*)`/).map((x, i) => i % 2 ? h("code", {}, x) : x);
  const todo = (list) => list.length ? h("ul", { class: "todo" }, list.map((n) => h("li", { class: n.id === "failed" ? "stop" : "" }, h("b", {}, text(n.try)), h("span", {}, text(n.why)), " ", n.at_most != null && n.source === "modelled" ? h("p", {}, `At most ${part(n.at_most)} of the program's time.`) : null, n.at_most != null && n.source === "measured" ? h("p", {}, `At most ${part(n.at_most)} of the script's time.`) : null, (n.careful || []).slice(0, 3).map((c) => h("p", {}, "Careful: " + c)), h("p", {}, kind(n.source)))))
    : h("p", { class: "note" }, "Nothing to change was found.");
  const notes = () => [h("h3", {}, "Good to know"), h("ul", { class: "plainlist muted" }, D.notes.map((n) => h("li", {}, text(n))))];

  /* The left side of each kind of answer, and its closer look */
  const VIEW = {
    data: {
      lead: () => [`${whole(D.accesses)} loads and stores, ${D.threads.length > 1 ? D.threads.length + " threads" : "one thread"}. `, D.plain.cycles ? `${whole(D.plain.cycles)} cycles without recording.` : ""],
      items: () => D.objects.filter((o) => o.accesses),
      left(items) {
        return [h("h3", {}, "What to try"), todo(D.next), h("h3", {}, "Data, by its share of the waiting"),
          table(["", ["Of the waiting", "modelled"], ["Of a line used", "recorded"], ["First-cache misses", "modelled"], ["Accesses", "recorded"]], items.slice(0, 24).map((o, i) => row([[o.name, h("span", { class: "sub" }, [o.type !== o.name && o.type, o.peak_bytes ? bytes(o.peak_bytes) : "what has no name of its own", spot(o)].filter(Boolean).join(", "))],
            [part(o.wait), meter(o.wait)], part(o.line_use), whole(o.l1_misses), whole(o.accesses)], i))),
          ...(D.fights.length ? [h("h3", {}, "Lines that threads take from each other"), table(["One side", "The other", ["Times taken", "modelled"], "Same bytes"], D.fights.slice(0, 10).map((f) => row([side(f.mine), side(f.theirs), whole(f.times), f.false ? "no: false sharing" : "yes"])))] : []),
          ...turned(), ...notes()];
      },
      right(o) {
        const T = D.tried.filter((t) => t.object === o.id && t.parts), t = T[shape], now = !t, top = Math.max(0, ...o.fields.map(uses)), by = new Map(o.fields.map((f) => [f.name, f]));
        const life = [["Blocks", whole(o.blocks)], ["Most at once", whole(o.peak_blocks)], o.life != null && ["A block lives for", part(o.life) + " of the run"], o.never_read != null && ["Written or set aside, never read", bytes(o.never_read) + " of " + bytes(o.bytes)], o.error != null && o.error > 0 && ["Its accesses, sampled", "± " + part(o.error)]].filter(Boolean);
        return [h("h2", {}, o.name), h("p", { class: "note" }, [o.type && o.type !== o.name ? `${o.type}. ` : "", o.elements > 1 ? `${whole(o.elements)} of ${o.element} bytes each. ` : `${bytes(o.bytes)}. `, o.kind === "heap" ? `Made in ${o.function || "?"}, ${spot(o) || "by a library"}. ` : `${o.kind === "stack" ? "On the stack" : "Global"}, ${spot(o)}. `, `Known by ${o.how}.`]),
          ...(o.fields.length ? [T.length ? h("div", { class: "pickers", role: "group", "aria-label": "Layout drawn" }, h("button", { class: "btn", "aria-pressed": String(now), onclick: () => { shape = "now"; close(); } }, "As it is"), T.map((x, i) => h("button", { class: "btn", "aria-pressed": String(x === t), title: x.what, onclick: () => { shape = i; close(); } }, ({ order: "Reordered", split: "Split", arrays: "An array each", pad: "Lines of its own", apart: "Apart" }[x.id] || x.id) + (T.filter((y) => y.id === x.id).length > 1 ? " " + (T.slice(0, i).filter((y) => y.id === x.id).length + 1) : "")))) : null,
            ...(now ? [drawing(o.fields, o.element, { top, again: o.elements > 1 && o.element < 128, mark: field })] : [h("p", { class: "note" }, kind("modelled"), ` ${t.what[0].toUpperCase() + t.what.slice(1)}. The program's waiting would be ${part(t.waiting)} of what it is: ${t.verdict === "no difference" ? "no real difference" : t.verdict}.` + (t.changeable ? "" : " It can't be changed safely: " + t.against.filter((a) => a.stops).map((a) => a.why).join(" "))),
              ...t.parts.filter((p) => p.fields.length).slice(0, 12).flatMap((p) => [h("h3", {}, `${p.name}, ${p.bytes} bytes`), drawing(p.fields.map((f) => ({ ...by.get(f.name), ...f })), p.bytes, { top, again: o.elements > 1 && p.bytes < 128, mark: field })])]), scale(true)] : !(o.elements > 1 && o.line_use) ? [] : [drawing(plainLine(o), 128, { top: 1 }), h("p", { class: "note" }, `One cache line of it. ${part(o.line_use)} of each line fetched is used.`)]),
          ...(o.fields.length ? [h("h3", {}, "Fields"), table(["", ["Reads", "recorded"], ["Writes", "recorded"], ["Of the waiting", "modelled"], "At byte"], o.fields.map((f) => { const r = row([[f.name, h("span", { class: "sub" }, `${f.type}, ${says(uses(f), top)}`)], whole(f.reads), whole(f.writes), part(f.wait), f.at]); if (f.name === field) r.classList.add("on"); return r; }))] : []),
          ...(o.together.length ? [h("h3", {}, "Used together"), table(["Fields one visit uses", ["Of the visits", "recorded"]], o.together.slice(0, 6).map((t) => row([t.fields.join(", ") || "only padding", [part(t.share), meter(t.share)]])))] : []),
          ...(o.places.length ? [h("h3", {}, "Lines of code"), table(["", ["Of the waiting", "modelled"], ["Step", "recorded"], ["Accesses", "recorded"]], o.places.map((p) => row([{ wide: [spot(p) || p.function || "a library", p.fields.length ? h("span", { class: "sub" }, `${p.writes ? "writes" : "reads"} ${p.fields.join(", ")}`) : null, h("span", { class: "sub" }, h("code", {}, source(p.file, p.line)))].filter(Boolean) }, part(p.wait), p.step, whole(p.accesses)])))] : []),
          h("h3", {}, "Its life"), table(["", ["", "recorded"]], life.map((x) => row(x)))];
      } },
    arrays: {
      lead: () => [`The script's lines took ${time(D.seconds)}, checks included. A whole run without them, starting Python too, takes ${time(D.plain_seconds)}. Python ${D.python}, NumPy ${D.numpy}.`],
      items: () => D.sites,
      left: (items) => [h("h3", {}, "What to try"), todo(D.next), h("h3", {}, "Operations, the slowest first"), table(["", ["Of the time", "measured"], ["Times", "measured"], "Of a line used", ["Copied", "measured"]], items.slice(0, 30).map((s, i) => row([{ wide: [h("code", {}, s.text), h("span", { class: "sub" }, `line ${s.line}`)] }, [part(s.share), meter(s.share)], whole(s.times), part(s.line_use), s.copied ? bytes(s.copied) : "–"], i))), ...notes()],
      right(s) {
        const w = s.worst, t = s.tried && s.tried.in_order ? s.tried : null;
        return [h("h2", {}, h("code", {}, s.text)), h("p", { class: "note" }, `Line ${s.line}, ${whole(s.times)} time${s.times === 1 ? "" : "s"}, ${time(s.seconds)} in all.`),
          ...(w ? [drawing(strided(w), 128, { top: 1 }), h("p", { class: "note" }, `One cache line of its widest-spread array. ${part(w.line_use)} of it is used: values are ${whole(w.step)} bytes apart.`)] : []),
          ...(s.in.length ? [h("h3", {}, "Arrays it reads"), table(["Shape", "Type", "Strides", "Order", "Size"], s.in.map((a) => row([a.shape.join(" × ") || "one value", { wide: a.dtype }, a.strides.map(whole).join(", ") || "–", a.order, bytes(a.bytes)])))] : []),
          ...(t ? [h("h3", {}, "The same values side by side"), table(["", ["Time", "measured"]], [row(["As it is", time(t.as_is)]), row(["Side by side", time(t.in_order)]), row(["Making the copy", time(t.copy)])])] : [])];
      } },
    launch: {
      lead: () => [`${D.function} in ${D.file}, recorded on an NVIDIA ${D.gpu}.` + (D.made ? " MADE UP, for a test." : "")],
      items: () => D.arrays,
      left: (items) => [h("h3", {}, "What to try"), todo(D.next), h("h3", {}, "Arrays in device memory"), table(["", ["Of a sector used", "measured"], ["Of a line used", "measured"], "Bytes apart"], items.map((a, i) => row([a.name, [part(a.used), meter(a.used)], part(a.line_used), a.element], i))),
        h("h3", {}, "Kinds of memory"), table(["", ["Accesses", "measured"], ["Bytes touched", "measured"], ["Of their sectors used", "measured"]], D.spaces.map((s) => row([s.name, whole(s.accesses), bytes(s.bytes), part(s.sector_use)]))), ...notes()],
      right(a) {
        const top = Math.max(0, ...a.fields.map(uses));
        return [h("h2", {}, a.name), h("p", { class: "note" }, a.aos ? `Neighbouring lanes read ${a.element} bytes apart, so it is an array of structs of that size.` : "Neighbouring lanes read values side by side, or in no fixed step."),
          ...(a.aos ? [drawing(a.fields, a.element, { top, again: a.element < 128, mark: field }), scale(true)] : []), h("h3", {}, "Instructions"), table(["", ["Of its sectors used", "measured"], ["Step", "measured"], ["Times run", "measured"]], a.rows.map((r) => row([{ wide: [h("code", {}, `#${r.row} ${r.text}`), h("span", { class: "sub" }, r.line ? "line " + r.line : "")] }, part(r.used), r.step ? `${whole(r.step)} bytes` : "none", whole(r.runs)]))),
          h("p", { class: "note" }, h("a", { href: "/launch/" }, "The Launch page"), " shows its warps, lanes and caches.")];
      } },
    layout: {
      lead: () => [`Read from what the compiler built. Nothing ran, so use isn't known.`],
      items: () => D.structs,
      left: (items) => [h("h3", {}, "Structs"), table(["", ["Bytes", "translated"], ["Lost to holes", "translated"], "Lines", "A better order"], items.map((s, i) => row([[s.name, h("span", { class: "sub" }, s.file && s.line ? `${s.file.split("/").pop()}:${s.line}` : s.language)], s.bytes, s.lost, s.lines, s.better ? s.changeable ? `${s.better.bytes} bytes` : "can't be changed" : "–"], i))), ...notes()],
      right(s) {
        const at_ = (x) => s.fields.map((f) => ({ ...f, at: x[f.name] ?? f.at })), now = shape === "now" || !s.better;
        return [h("h2", {}, `${s.kind} ${s.name}`), s.better ? h("div", { class: "pickers", role: "group", "aria-label": "Layout drawn" }, [["now", `As it is, ${s.bytes} bytes`], ["order", `Reordered, ${s.better.bytes} bytes`]].map(([k, t]) => h("button", { class: "btn", "aria-pressed": String((k === "now") === now), onclick: () => { shape = k; close(); } }, t))) : null,
          drawing(now ? s.fields : at_(s.better.at), now ? s.bytes : s.better.bytes, { counted: false, again: (now ? s.bytes : s.better.bytes) < 128, mark: field }), scale(false),
          ...(s.against.length ? [h("h3", {}, s.changeable ? "Before you change it" : "Why it can't be changed safely"), h("ul", { class: "plainlist" }, s.against.map((a) => h("li", {}, a.why)))] : []), s.note ? h("p", { class: "note" }, s.note) : null,
          h("h3", {}, "Fields"), table(["", "At byte", "Bytes", "Line"], s.fields.map((f) => { const r = row([[f.name, h("span", { class: "sub" }, f.type)], f.at, f.bits == null ? f.bytes : `${f.bits} bits`, f.lines[0] === f.lines[1] ? f.lines[0] + 1 : `${f.lines[0] + 1} and ${f.lines[1] + 1}`]); if (f.name === field) r.classList.add("on"); return r; }))];
      } },
    loop: {
      lead: () => [`${whole(D.turns)} turns in ${whole(D.entries)} ${D.entries === 1 ? "time" : "times"}. True for the inputs that ran, not for every input.`],
      items: () => [],
      left: () => [...[["In the way", D.stops], ["To take care of", D.needs]].filter(([, l]) => l.length).flatMap(([t, l]) => [h("h3", {}, t), table(["", { left: "What" }, "From"], l.map((s) => row([s.what, { wide: (s.how ? s.how[0].toUpperCase() + s.how.slice(1) + ". " : "") + s.why[0].toUpperCase() + s.why.slice(1) + "." }, s.source === "recorded" ? kind("recorded") : "The source"])))]),
        ...(D.next.length ? [h("h3", {}, "Next"), h("ul", { class: "plainlist" }, D.next.map((n) => h("li", {}, n)))] : []), ...notes()],
      right: () => { const t = (D.source_lines || {})[D.file] || []; return [h("h2", {}, `${D.file}:${D.line}`), h("pre", { class: "code note", style: "max-width:none;overflow-x:auto;color:var(--fg)" }, t.slice(D.line - 1, D.last_line).join("\n") || "The source isn't here any more.")]; } },
  };
  const side = (s) => [`${s.name}${s.element ? `[${s.element}]` : ""}${s.field ? "." + s.field : ""}`, h("span", { class: "sub" }, s.who)];
  const plainLine = (o) => strided({ item: o.element, step: o.line_use ? Math.max(o.element, Math.min(128, o.element / o.line_use)) : o.element });
  function strided(a) { const out = []; for (let x = 0; x < 128 && out.length < 32; x += Math.max(a.step, a.item, 4)) out.push({ name: out.length ? "" : "used", at: Math.round(x), bytes: Math.min(a.step <= a.item ? Math.max(a.item, 4) : a.item, 128 - x), reads: 1 }); return out; }
  function turned() {
    const no = D.tried.filter((t) => t.verdict !== "better");
    return no.length ? [h("h3", {}, "Tried in the model and turned down"), table(["", ["The waiting would be", "modelled"], "So it is"], no.slice(0, 12).map((t) => row([{ wide: [t.name, h("span", { class: "sub" }, t.what)] }, part(t.waiting), t.verdict])))] : [];
  }

  function close() { const v = VIEW[D.kind], items = v.items(), x = items[at]; $("close").replaceChildren(...(x || !items.length && D.kind === "loop" ? v.right(x).filter(Boolean) : [h("p", { class: "empty" }, "Nothing to look at more closely.")])); }
  function choose(i) { at = i; shape = "now"; field = null; for (const r of $("out").querySelectorAll("tr[data-i]")) { const on = +r.dataset.i === i; r.classList.toggle("on", on); r.setAttribute("aria-selected", on); } close(); $("close").scrollTop = 0; if (matchMedia("(max-width: 900px)").matches) $("right").scrollIntoView({ block: "start" }); }
  function show(got) {
    D = got.doc; ID = got.id; at = 0; shape = "now"; field = null;
    const v = VIEW[D.kind];
    document.title = got.title + " · Data";
    $("say").replaceChildren(h("p", { class: "lead" }, D.answer ? text(D.answer) : `${D.structs.length} struct${D.structs.length === 1 ? "" : "s"}, ${D.structs.filter((s) => s.better && s.changeable).length} with a better order.`), h("p", { class: "muted" }, v.lead()));
    $("out").replaceChildren(...(D.failed ? [h("p", { class: "warnline" }, D.failed.says || "The program failed.")] : []), ...v.left(v.items()).filter(Boolean)); $("out").scrollTop = 0; close();
    if (location.hash.slice(1) !== ID) history.replaceState(null, "", "#" + ID);
    list();
  }
  function list() {
    const o = (x, t) => h("option", { value: x, selected: x === ID }, t);
    $("pick").replaceChildren(h("optgroup", { label: "Kept here" }, S.kept.map((k) => o(k.id, k.title))), h("optgroup", { label: "Examples, run again" }, S.examples.map((e) => o("example:" + e.id, e.title))));
  }
  async function go(name, body, what) {
    if (busy) return;
    busy = 1; $("busy").hidden = false; $("ask").disabled = $("pick").disabled = true;
    if (what) $("say").replaceChildren(h("p", { class: "lead" }, what), h("p", { class: "muted" }, "It takes some seconds: the program is built twice, run, recorded and played back."));
    try { const got = await call(name, body); S = await call("state"); show(got); store.set("data.last", got.id); }
    catch (e) { $("say").replaceChildren(h("p", { class: "error", role: "alert" }, e.message)); if (!D) $("out").replaceChildren(welcome()); list(); }
    finally { busy = 0; $("busy").hidden = true; $("ask").disabled = $("pick").disabled = false; }
  }
  const example = (id) => go("run", { example: id }, `Running the example “${(S.examples.find((e) => e.id === id) || {}).title || id}”…`);
  const welcome = () => h("div", { class: "form" }, h("h2", {}, "Start with an example"), h("div", { class: "ex" }, S.examples.map((e) => h("button", { onclick: () => example(e.id) }, e.title, h("small", {}, e.what)))));
  function ask() {
    const f = $("form"), last = store.get("data.form", {}), box = (id, label, hint, extra) => h("label", {}, h("div", {}, label, " ", h("span", {}, hint)), h("input", { class: "field", id: "f-" + id, value: last[id] || "", autocomplete: "off", spellcheck: "false", ...extra }));
    const what = h("select", { class: "field", id: "f-what", onchange: () => { $("f-line").closest("label").hidden = what.value !== "loop"; } }, [["data", "Which data it waits for"], ["structs", "Its structs, without running it"], ["loop", "Whether a loop can run in parallel"]].map(([v, t]) => h("option", { value: v, selected: v === last.what }, t)));
    f.replaceChildren(h("form", { class: "form", method: "dialog", onsubmit: (e) => {
      e.preventDefault(); const v = Object.fromEntries(["files", "args", "flags", "line"].map((k) => [k, $("f-" + k).value.trim()])); v.what = what.value; store.set("data.form", v); f.close();
      go("run", { ...v, line: parseInt(v.line, 10) || null }, `Looking at ${v.files.split("/").pop()}…`);
    } }, h("h2", {}, "Look at a program"), box("files", "File", "the whole path: .c, .cpp, .rs, .swift with a main, .py, or a recorded launch", { required: true, placeholder: "/path/to/program.c" }), h("label", {}, "Question", what), box("line", "Line", "where the loop begins", { inputmode: "numeric" }),
      box("args", "Arguments", "of the program, if it takes any"), box("flags", "Compiler flags", "-O2 if left empty"), h("div", { class: "row" }, h("button", { class: "btn", type: "button", onclick: () => f.close() }, "Cancel"), h("button", { class: "btn main" }, "Look")), h("p", { class: "muted" }, "It is built and run on this Mac, without a network, and can write only to a temporary folder.")));
    f.showModal(); $("f-line").closest("label").hidden = what.value !== "loop"; $("f-files").focus();
  }
  function help() {
    $("about").replaceChildren(h("div", { class: "help" }, h("h2", {}, "Data"), h("p", {}, "Other views say which line is slow. This one says which data: the array, the struct and the field, where it was made, and what another layout would do."),
      h("h3", {}, "The drawing"), h("p", {}, "Each bar is a cache line of 128 bytes, the least this Mac fetches from memory. A box is a field. The stronger its blue, the more it is used. A field that is never used but shares a line with a busy one is fetched for nothing."),
      h("h3", {}, "Where numbers come from"), h("dl", {}, h("dt", {}, kind("recorded")), h("dd", {}, "Every load and store of one run, or an even sample of them."), h("dt", {}, kind("modelled")), h("dd", {}, "This Mac's caches, played in software with the recorded addresses. No hardware counter is read."), h("dt", {}, kind("measured")), h("dd", {}, "Timed here, or seen by the GPU."), h("dt", {}, kind("translated")), h("dd", {}, "What the compiler laid out.")),
      h("h3", {}, "Keys"), h("dl", {}, h("dt", {}, "⌘K"), h("dd", {}, "Every command"), h("dt", {}, "↑ ↓, Return"), h("dd", {}, "Move in a table, and look closer")), h("div", { class: "form", style: "padding:14px 0 0" }, h("div", { class: "row" }, h("button", { class: "btn", onclick: () => $("about").close() }, "Close")))));
    $("about").showModal();
  }
  KX.theme();
  KX.splitter($("divide"), { get: () => store.get("data.w", 0.56), set: (f) => { store.set("data.w", f); $("main").style.setProperty("--w", f * 100 + "%"); }, min: 0.3, max: 0.75 });
  const openPalette = KX.palette(() => [["Look at a program…", ask], ...S.examples.map((e) => ["Example: " + e.title, () => example(e.id)]), ...S.kept.map((k) => ["Open: " + k.title, () => go("open", { id: k.id })]), ["Light or dark", KX.flip], ["Help", help, "?"]]);
  KX.keys({ "mod+k": openPalette, "?": help, "shift+?": help, escape: () => { if (D && field) { field = null; close(); } } });
  $("commands").onclick = openPalette; $("help").onclick = help; $("ask").onclick = ask;
  $("pick").onchange = (e) => { const v = e.target.value; v.startsWith("example:") ? example(v.slice(8)) : go("open", { id: v }); };
  addEventListener("hashchange", () => { const id = location.hash.slice(1); if (id && id !== ID) go("open", { id }); });
  call("state").then((s) => {
    S = s; list();
    const id = location.hash.slice(1) || store.get("data.last", null);
    if (id && (location.hash || s.kept.some((k) => k.id === id))) go("open", { id });
    else { $("say").replaceChildren(h("p", { class: "lead" }, "Which data does a program wait for?"), h("p", { class: "muted" }, "Look at one of yours, or start with an example.")); $("out").replaceChildren(welcome()); $("close").replaceChildren(); }
  }, (e) => $("say").replaceChildren(h("p", { class: "error", role: "alert" }, e.message)));
})();
