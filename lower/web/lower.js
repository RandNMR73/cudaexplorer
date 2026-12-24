/* lower.js: every form a program takes on its way to the hardware, from one document (lower/FORMAT.md). It knows no hardware and no
   compiler: whatever a document names is what it shows. Built on shell.js and the page's tokens.

     const view = KXLower.mount(host, { controls, onClose, onPlace });
     view.show(doc, place)      place: {form, pass, view, beside}, each optional; pass counts from 1, view is "diff" or "text"
     view.wait(text) / view.fail(text) / view.commands()
     KXLower.query(place) and KXLower.place(params) turn a place into part of an address and back */
"use strict";
window.KXLower = (() => {
  const { h, store } = KX;
  const LINE = 19, FAR = 1500;                    // a line's height; the longest edit worth working out
  const ORIGIN = {
    emitted: ["Emitted", "The tool wrote this in the same build that made the final code"],
    recorded: ["Recorded", "Seen while the program ran"],
    decoded: ["Decoded", "Read back from the final code"],
    rebuilt: ["Rebuilt", "The tool wrote this in a separate build with the same inputs, which could differ"],
    matched: ["Matched", "Worked out by comparing, so it isn't certain"],
    published: ["Published example", "Copied from what the vendor has published. It wasn't made from your program"],
  };
  const TRUST = Object.keys(ORIGIN);              // the last one along a path decides what the path is worth
  const origin = (o) => h("span", { class: "origin " + o, title: ORIGIN[o][1] }, ORIGIN[o][0]);
  const split = (text) => { const all = text.split(/\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/); if (all.at(-1) === "") all.pop(); return all; };      // as Python's splitlines, which the links count by
  const count = (n, one, many) => `${n.toLocaleString("en-US")} ${n === 1 ? one : many || one + "s"}`;

  /* ---------------- colour: comments, strings, names and a few words */
  const WORDS = {
    c: "auto break case char const continue default do double else enum extern float for goto if inline int long register restrict return short signed sizeof static struct switch typedef union unsigned void volatile while bool class namespace template typename using constexpr noexcept nullptr true false",
    python: "False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield",
  };
  WORDS["c++"] = WORDS.c;
  const NOTES = { python: /#.*/, "llvm-ir": /;.*/, "llvm-mir": /^#.*|;.*/, asm: /(?:^|\s)(?:;|\/\/|##?\s).*/, c: /\/\/.*|\/\*.*?\*\// };
  NOTES["c++"] = NOTES.c;
  const inks = new Map();
  function ink(language) {
    if (!inks.has(language)) {
      const words = WORDS[language] ? `|\\b(?<k>${WORDS[language].replaceAll(" ", "|")})\\b` : "";
      inks.set(language, new RegExp(`(?<c>${(NOTES[language] || /(?:^|\s)(?:\/\/|;;).*/).source})|(?<s>"(?:\\\\.|[^"\\\\])*")|(?<v>[%@$][\\w.$-]+)${words}`, "g"));
    }
    return inks.get(language);
  }
  function paint(text, language, mark) {
    if (text.length > 4000) return [text];
    const out = [], put = (from, to, cls) => {    // mark: the part of a changed line that differs
      const cuts = mark ? [from, Math.min(to, Math.max(from, mark[0])), Math.min(to, Math.max(from, mark[1])), to] : [from, to];
      for (let i = 1; i < cuts.length; i++) if (cuts[i] > cuts[i - 1]) {
        const c = [cls, mark && i === 2 && "w"].filter(Boolean).join(" "), t = text.slice(cuts[i - 1], cuts[i]);
        out.push(c ? h("span", { class: c }, t) : t);
      }
    };
    let at = 0;
    for (const m of text.matchAll(ink(language))) {
      put(at, m.index);
      put(m.index, m.index + m[0].length, Object.keys(m.groups).find((k) => m.groups[k] != null));
      at = m.index + m[0].length;
    }
    put(at, text.length);
    return out;
  }

  /* ---------------- which lines differ: Myers' shortest edit, on whole lines */
  function difference(before, after) {
    const a = split(before), b = split(after), ids = new Map(), id = (t) => { if (!ids.has(t)) ids.set(t, ids.size); return ids.get(t); };
    const x = a.map(id), y = b.map(id);
    let s = 0, e = 0;
    while (s < x.length && s < y.length && x[s] === y[s]) s++;
    while (e < x.length - s && e < y.length - s && x[x.length - 1 - e] === y[y.length - 1 - e]) e++;
    const n = x.length - s - e, m = y.length - s - e, most = Math.min(n + m, FAR), trail = [], ops = [];
    const v = new Int32Array(2 * most + 3), mid = most + 1;
    let found = -1;
    for (let d = 0; d <= most && found < 0; d++) {
      trail.push(v.slice(mid - d - 1, mid + d + 2));
      for (let k = -d; k <= d; k += 2) {
        let i = k === -d || (k !== d && v[mid + k - 1] < v[mid + k + 1]) ? v[mid + k + 1] : v[mid + k - 1] + 1;
        while (i < n && i - k < m && x[s + i] === y[s + i - k]) i++;
        v[mid + k] = i;
        if (i >= n && i - k >= m) { found = d; break; }
      }
    }
    if (found < 0) {                              // too different to pair up: all of one, then all of the other
      for (let i = m; i-- > 0;) ops.push(["add", -1, s + i]);
      for (let i = n; i-- > 0;) ops.push(["del", s + i, -1]);
    } else for (let i = n, j = m, d = found; d >= 0; d--) {
      const old = trail[d], get = (k) => old[k + d + 1], k = i - j, down = k === -d || (k !== d && get(k - 1) < get(k + 1));
      const from = down ? k + 1 : k - 1, i0 = d ? get(from) : 0, j0 = d ? i0 - from : 0;
      while (i > i0 && j > j0) ops.push(["same", s + --i, s + --j]);
      if (d) ops.push(down ? ["add", -1, s + --j] : ["del", s + --i, -1]);
    }
    const all = [];
    for (let i = 0; i < s; i++) all.push(["same", i, i]);
    all.push(...ops.reverse());
    for (let i = e; i > 0; i--) all.push(["same", x.length - i, y.length - i]);
    return { a, b, all, added: all.filter((o) => o[0] === "add").length, removed: all.filter((o) => o[0] === "del").length };
  }
  /* The part of two versions of a line that differs, when they are alike enough for that to help. */
  function unlike(l, r) {
    let p = 0, q = 0;
    while (p < l.length && p < r.length && l[p] === r[p]) p++;
    while (q < l.length - p && q < r.length - p && l[l.length - 1 - q] === r[r.length - 1 - q]) q++;
    return p + q > Math.max(l.length, r.length) * 0.35 ? [[p, l.length - q], [p, r.length - q]] : [];
  }
  /* A difference as rows: three lines around each change, and the rest folded unless its start is in `open`. */
  function rows({ a, b, all }, open = new Set()) {
    const out = [], near = new Uint8Array(all.length);
    all.forEach((o, i) => { if (o[0] !== "same") near.fill(1, Math.max(0, i - 3), i + 4); });
    for (let i = 0; i < all.length;) {
      let to = i;
      if (all[i][0] === "same") {
        while (to < all.length && all[to][0] === "same" && near[to] === near[i]) to++;
        if (!near[i] && to - i > 3 && !open.has(i)) out.push({ gutter: ["", ""], text: `${to - i} lines that stayed the same`, kind: "fold", fold: i });
        else for (let j = i; j < to; j++) out.push({ gutter: [all[j][1] + 1, all[j][2] + 1], text: b[all[j][2]], kind: "" });
        i = to;
        continue;
      }
      const gone = [], came = [];
      for (; i < all.length && all[i][0] !== "same"; i++) (all[i][0] === "del" ? gone : came).push(all[i]);
      const marks = gone.length === came.length ? gone.map((g, j) => unlike(a[g[1]], b[came[j][2]])) : [];
      gone.forEach((g, j) => out.push({ gutter: [g[1] + 1, ""], text: a[g[1]], kind: "del", mark: marks[j]?.[0], first: !j }));
      came.forEach((c, j) => out.push({ gutter: ["", c[2] + 1], text: b[c[2]], kind: "add", mark: marks[j]?.[1], first: !j && !gone.length }));
    }
    return out;
  }

  /* ---------------- a view of lines. Only those on screen exist, so ten thousand cost what fifty do. */
  function lines(host, { onPoint, onFold, onStep }) {
    let all = [], language = "", lit = new Set(), at = -1, over = -1, drawn = "";
    const layer = h("div", { class: "lw-layer" }), size = h("div", { class: "lw-size" }, layer);
    const box = h("div", { class: "lw-lines", tabindex: "0", role: "region" }, size);
    host.append(box);
    function draw(force) {
      const from = Math.max(0, Math.floor(box.scrollTop / LINE) - 12), to = Math.min(all.length, from + Math.ceil(box.clientHeight / LINE) + 24), now = from + ":" + to;
      if (now === drawn && !force) return;
      drawn = now;
      layer.style.transform = `translateY(${from * LINE}px)`;
      layer.replaceChildren(...all.slice(from, to).map((r, i) => h("div", { class: ["l", r.kind, lit.has(from + i) && "hit", from + i === at && "cur"].filter(Boolean).join(" ") },
        r.gutter.map((g) => h("span", { class: "g" }, g)), r.kind != null && h("span", { class: "sign" }, { add: "+", del: "−", fold: "⋯" }[r.kind] || " "),
        h("span", {}, r.kind === "fold" ? r.text : paint(r.text, language, r.mark)))));
    }
    const row = (e) => { const n = Math.floor((e.clientY - box.getBoundingClientRect().top + box.scrollTop) / LINE); return n >= 0 && n < all.length ? n : -1; };
    const seen = (n) => n * LINE >= box.scrollTop && (n + 2) * LINE <= box.scrollTop + box.clientHeight;
    const middle = (n) => { if (!seen(n)) box.scrollTop = Math.max(0, n * LINE - box.clientHeight / 3); };
    function go(n) {
      at = Math.min(all.length - 1, Math.max(0, n));
      if (at * LINE < box.scrollTop) box.scrollTop = at * LINE; else if (!seen(at)) box.scrollTop = (at + 2) * LINE - box.clientHeight;
      draw(true); onPoint?.(at);
    }
    box.addEventListener("scroll", () => draw());
    box.addEventListener("pointermove", (e) => { const n = row(e); if (n !== over) { over = n; if (n >= 0) onPoint?.(n); } });
    box.addEventListener("pointerleave", () => { over = -1; onPoint?.(at); });
    box.addEventListener("click", (e) => { const n = row(e); if (n < 0 || !getSelection().isCollapsed) return; if (all[n].kind === "fold") onFold(all[n].fold); else go(n); });
    box.addEventListener("keydown", (e) => {
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      const page = Math.max(1, Math.floor(box.clientHeight / LINE) - 2), by = { ArrowUp: -1, ArrowDown: 1, PageUp: -page, PageDown: page, Home: -Infinity, End: Infinity }[e.key];
      if (by) { e.preventDefault(); go((at < 0 ? Math.ceil(box.scrollTop / LINE) - 1 : at) + by); }
      else if (e.key === "Enter" && all[at]?.kind === "fold") { e.preventDefault(); onFold(all[at].fold); }
      else if (e.key === "ArrowLeft" || e.key === "ArrowRight") { if (onStep(e.key === "ArrowLeft" ? -1 : 1)) e.preventDefault(); }
      else if (e.key === "n" || e.key === "p") {
        const step = e.key === "n" ? 1 : -1;
        for (let n = at + step; n >= 0 && n < all.length; n += step) if (all[n].first) { middle(n); go(n); break; }
      }
    });
    const watch = new ResizeObserver(() => draw(true));
    watch.observe(box);
    return {
      box,
      set(next, name, lang, keep) {
        all = next; language = lang; lit = new Set(); over = -1;
        if (!keep) { at = -1; box.scrollTop = box.scrollLeft = 0; }
        box.setAttribute("aria-label", name);
        size.style.height = all.length * LINE + 24 + "px";
        size.style.minWidth = `calc(${Math.min(all.reduce((m, r) => Math.max(m, r.text.length), 0), 20000) + 4}ch + ${(all[0]?.gutter.length || 1) * 50 + 20}px)`;
        draw(true);
      },
      light(set, scroll) { lit = set; if (scroll && set.size && ![...set].some(seen)) middle(Math.min(...set)); draw(true); },
      first() { const n = all.findIndex((r) => r.first); if (n >= 0) middle(n); },
      stop() { watch.disconnect(); },
    };
  }

  /* ---------------- which lines became which, across any two forms */
  function links(doc) {
    const near = new Map(doc.forms.map((f) => [f.id, []])), known = new Map();
    for (const k of doc.links) for (const back of [false, true]) near.get(back ? k.to : k.from).push({ to: back ? k.from : k.to, origin: k.origin, pairs: k.pairs, back });
    function path(from, to) {                     // the fewest links, and among those the ones to trust most
      const key = from + "\n" + to;
      if (known.has(key)) return known.get(key);
      const best = new Map([[from, { cost: 0, way: [] }]]), todo = [from];
      while (todo.length) {
        todo.sort((a, b) => best.get(a).cost - best.get(b).cost);
        const now = best.get(todo[0]);
        for (const k of near.get(todo.shift())) {
          const cost = now.cost + 10 + TRUST.indexOf(k.origin);
          if (!best.has(k.to) || best.get(k.to).cost > cost) { best.set(k.to, { cost, way: [...now.way, k] }); todo.push(k.to); }
        }
      }
      known.set(key, best.get(to)?.way || null);
      return known.get(key);
    }
    function goes(k) {                            // line -> the ranges it went to, made when first asked for
      if (!k.goes) {
        k.goes = new Map();
        for (const [p, q] of k.pairs) { const [from, to] = k.back ? [q, p] : [p, q]; for (let i = from[0]; i <= from[1]; i++) k.goes.set(i, [...(k.goes.get(i) || []), to]); }
      }
      return k.goes;
    }
    return (from, line, to) => {
      const way = path(from, to);
      if (!way) return null;
      let now = new Set([line]);
      for (const k of way) { const next = new Set(); for (const l of now) for (const [a, b] of goes(k).get(l) || []) for (let i = a; i <= b; i++) next.add(i); now = next; }
      return { lines: now, origin: way.map((k) => k.origin).sort((a, b) => TRUST.indexOf(b) - TRUST.indexOf(a))[0] || "emitted" };
    };
  }

  /* ---------------- a place in a document, as part of an address */
  const query = (p) => { const q = new URLSearchParams(); for (const k of ["form", "pass", "view", "beside"]) if (p[k] && (k !== "view" || p.pass)) q.set(k, p[k]); return q.toString(); };
  const place = (q) => (q.get("form") ? { form: q.get("form"), pass: +q.get("pass") || null, view: q.get("view"), beside: q.get("beside") } : null);

  /* ---------------- the whole view */
  function mount(host, { controls = [], onClose, onPlace } = {}) {
    let doc = null, across, P = {}, forms, steps, depth, order = [], sums, open = new Set(), text = "", only = store.get("lower.only", true), turn = 0, main = null, second = null;
    const rail = h("div", { class: "lw-rail", role: "tree", "aria-label": "Forms" }), body = h("div", { class: "lw-panes" }), said = h("div", { class: "lw-said", role: "status" }), heading = h("span", { class: "muted lw-target" });
    const menu = h("button", { class: "btn lw-menu", "aria-expanded": "false", onclick: () => drawer(!root.classList.contains("choosing")) }, "All forms");
    const root = h("div", { class: "lw" }, h("div", { class: "head" }, onClose && h("button", { class: "btn", onclick: onClose }, "Back"), h("h2", {}, "Compiler steps"), controls, menu, heading), h("div", { class: "lw-main" }, rail, h("div", { class: "lw-right" }, body, said)));
    host.replaceChildren(root);
    function drawer(on) { root.classList.toggle("choosing", on); menu.setAttribute("aria-expanded", on); if (on) rail.querySelector("[tabindex='0']")?.focus(); }
    const note = (...t) => said.replaceChildren(...t);
    const of = (id) => steps.get(id) || [];
    const lost = (id) => doc.missing[+(/^missing-(\d+)$/.exec(id || "")?.[1] || 0) - 1];
    const theirs = (f) => f.origin === "published";
    const sum = (s) => { if (!sums.has(s)) sums.set(s, difference(s.before, s.after)); return sums.get(s); };
    const change = (s) => [h("span", { class: "plus" }, "+" + sum(s).added), " ", h("span", { class: "minus" }, "−" + sum(s).removed)];
    /* What a form was after its pass number n: what the last pass that changed something left. Null when nobody knows. */
    function stood(id, n) {
      const all = of(id), was = all.slice(0, n).findLast((s) => s.changed), next = all.slice(n).find((s) => s.changed);
      return was ? was.after : next ? next.before : forms.get(id).text;
    }

    /* The program's own forms from the source on, each branch a step to the right; then what a vendor published. */
    function arrange() {
      const kids = new Map(), out = [];
      depth = new Map();
      for (const f of forms.values()) kids.set(f.from, [...(kids.get(f.from) || []), f]);
      const walk = (f, d) => { out.push(f); depth.set(f.id, d); const below = kids.get(f.id) || []; for (const k of below) walk(k, d + (below.length > 1 ? 1 : 0)); };
      const roots = kids.get(null) || [];
      for (const f of [...roots.filter((r) => !theirs(r)), ...roots.filter(theirs)]) walk(f, 0);
      return out;
    }
    const EXAMPLE = "The vendor's example, not your program";

    function drawRail() {
      const top = rail.scrollTop, items = [];
      const item = (cls, on, props, ...kids) => h("button", { class: "lw-item " + cls, role: "treeitem", "aria-selected": String(on), tabindex: on ? "0" : "-1", ...props }, ...kids);
      /* A form that can't be shown stands where it would come, when that is known. */
      const gone = (m, d) => { const id = "missing-" + (doc.missing.indexOf(m) + 1); return item("form off", P.form === id, { style: `--d:${d}`, "aria-level": d + 1, "data-form": id, onclick: () => go({ form: id, pass: null }) }, h("b", {}, m.title), h("small", { class: "why" }, "Can't be shown. " + m.why)); };
      const after = (f) => items.push(...doc.missing.filter((m) => m.after === f.id).map((m) => gone(m, depth.get(f.id))));
      for (const f of order) {
        const all = of(f.id), changed = all.filter((s) => s.changed).length, here = P.form === f.id, d = depth.get(f.id);
        if (theirs(f) && !items.example) { items.example = true; items.push(h("div", { class: "lw-part" }, EXAMPLE)); }
        items.push(item("form", here && !P.pass, { style: `--d:${d}`, "aria-level": d + 1, "aria-expanded": all.length ? String(here) : null, "data-form": f.id, onclick: () => go({ form: f.id, pass: null }) },
          h("b", {}, f.title), h("small", {}, origin(f.origin), all.length ? `${changed} of ${count(all.length, "pass", "passes")} changed it` : count(f.size, "line"))));
        if (!here || !all.length) { after(f); continue; }
        items.push(h("label", { class: "lw-only", style: `--d:${d}` }, h("input", { type: "checkbox", checked: only, onchange: (e) => { only = e.target.checked; store.set("lower.only", only); drawRail(); rail.querySelector(".lw-only input").focus(); } }), "Only passes that changed something"));
        all.forEach((s, i) => {
          if (only && !s.changed && P.pass !== i + 1) return;
          items.push(item("pass" + (s.changed ? "" : " still"), P.pass === i + 1, { style: `--d:${d}`, "aria-level": d + 2, "data-pass": i + 1, title: s.name + (s.changed ? "" : ". It changed nothing."), onclick: () => go({ pass: i + 1 }) },
            h("i", {}, i + 1), h("span", {}, s.name), s.seconds != null && h("small", {}, (s.seconds * 1000).toFixed(1) + " ms"),
            h("small", { class: "sum" }, s.before == null && s.after != null ? "made it" : sums.has(s) ? change(s) : "")));
        });
        after(f);
      }
      const rest = doc.missing.filter((m) => !forms.has(m.after));
      if (rest.length) items.push(h("div", { class: "lw-part" }, "Can't be shown"));
      items.push(...rest.map((m) => gone(m, 0)));
      rail.replaceChildren(...items);
      rail.scrollTop = top;
      rail.querySelector("[aria-selected='true']")?.scrollIntoView({ block: "nearest" });
      sizes();
    }
    /* How much each pass changed, worked out a little at a time so that nothing waits for it. */
    function sizes() {
      const mine = ++turn, todo = of(P.form).map((s, i) => [s, i + 1]).filter(([s]) => s.changed && s.before != null && s.after != null && !sums.has(s));
      const some = () => {
        const until = performance.now() + 8;
        while (todo.length && mine === turn && performance.now() < until) { const [s, n] = todo.shift(), got = change(s); rail.querySelector(`[data-pass="${n}"] .sum`)?.replaceChildren(...got); }
        if (todo.length && mine === turn) setTimeout(some, 0);
      };
      setTimeout(some, 0);
    }
    rail.addEventListener("keydown", (e) => {
      const all = [...rail.querySelectorAll(".lw-item")], i = all.indexOf(document.activeElement);
      if (i < 0 || e.metaKey || e.ctrlKey || e.altKey) return;
      if (e.key === "ArrowRight" && main) { e.preventDefault(); drawer(false); return main.box.focus(); }
      const to = { ArrowDown: all[i + 1], ArrowUp: all[i - 1], Home: all[0], End: all.at(-1), ArrowLeft: all[i].dataset.pass && rail.querySelector(`[data-form="${CSS.escape(P.form)}"]`) }[e.key];
      if (!to) return;
      e.preventDefault();
      go(to.dataset.pass ? { pass: +to.dataset.pass } : { form: to.dataset.form, pass: null }, true);
      rail.querySelector("[aria-selected='true']")?.focus();
    });

    /* The form or pass that was chosen, alone or with another form beside it. */
    function drawPanes() {
      const f = forms.get(P.form), off = lost(P.form);
      main?.stop(); second?.stop();
      main = second = null; text = "";
      body.classList.toggle("both", !!(P.beside && f));
      if (off) {
        body.replaceChildren(h("section", { class: "pane" }, h("div", { class: "head" }, h("h3", {}, off.title)), h("div", { class: "empty" }, h("b", {}, "This can't be shown"), h("p", {}, off.why), off.how && h("p", {}, off.how))));
        return note();
      }
      const all = of(f.id), step = P.pass ? all[P.pass - 1] : null, was = step ? stood(f.id, P.pass) : f.text, diff = !!step && P.view === "diff";
      const stops = all.map((s, i) => i + 1).filter((n) => all[n - 1].changed || !only);
      const next = (by) => (by > 0 ? stops.find((n) => n > (P.pass || 0)) : stops.findLast((n) => n < (P.pass || Infinity)));
      const hop = (by) => { const n = next(by); if (n) go({ pass: n }); };
      const seg = (id, name) => h("button", { "aria-pressed": String(P.view === id), onclick: () => go({ view: id }) }, name);
      const frame = h("div", { class: "lw-host" });
      body.replaceChildren(h("section", { class: "pane", "aria-label": f.title }, h("div", { class: "head" }, h("h3", {}, f.title), origin(f.origin),
        all.length ? h("span", { class: "lw-step" }, h("button", { class: "btn quiet", "aria-label": "The pass before", title: "The pass before", disabled: !next(-1), onclick: () => hop(-1) }, "‹"), h("button", { class: "btn quiet", "aria-label": "The next pass", title: "The next pass", disabled: !next(1), onclick: () => hop(1) }, "›")) : null,
        step && h("span", { class: "lw-seg", role: "group", "aria-label": "Show" }, seg("diff", "What changed"), seg("text", "All of it")), h("span", { class: "grow" }),
        h("label", { class: "lw-beside" }, "Beside it", chooser(P.beside, true)), h("button", { class: "btn", onclick: copy }, "Copy"), h("button", { class: "btn", onclick: save }, "Save")),
      h("div", { class: "strip" }, theirs(f) && h("b", { class: "lw-theirs" }, EXAMPLE + "."), step
        ? [h("b", { title: step.name }, `After ${step.name.length > 90 ? step.name.slice(0, 88) + "…" : step.name}`), h("span", {}, `pass ${P.pass} of ${all.length}`), h("span", {}, !step.changed ? "changed nothing" : step.before != null && step.after != null ? change(step) : ""), h("button", { class: "btn quiet", onclick: () => go({ pass: null }) }, "Show the finished form")]
        : [f.tool && h("span", {}, f.tool), h("span", {}, count(f.size, "line")), theirs(f) ? h("span", {}, f.note) : (f.command || f.note) && h("details", {}, h("summary", {}, "How it was made"), f.note && h("p", {}, f.note), f.command && h("p", {}, "To make it yourself: ", h("code", {}, f.command)))]), frame));
      const empty = (title, why) => frame.replaceChildren(h("div", { class: "empty" }, h("b", {}, title), why));
      if (step && !step.changed && diff) empty("This pass changed nothing", "It ran and left the function as it was. “All of it” shows the function as it stood then.");
      else if (step?.changed && step.after == null) empty("Only this pass's name is known", "It changed something, but its text wasn't kept.");
      else if (was == null) empty("Nothing to show yet", "This form hadn't been made when this pass ran.");
      else {
        const changes = diff && step.before != null, linked = !changes && was === f.text;       // links belong to the finished text
        main = lines(frame, { onPoint: linked ? (n) => point(main, n) : null, onFold: (i) => { open.add(i); fill(true); }, onStep: (by) => { if (P.pass) hop(by); return !!P.pass; } });
        main.id = linked ? f.id : null;
        const fill = (keep) => main.set(changes ? rows(sum(step), open) : split(was).map((t, i) => ({ gutter: [i + 1], text: t })), f.title + (step ? `, ${changes ? "what changed in" : "after"} ${step.name}` : ""), f.language, keep);
        fill();
        text = changes ? plain(sum(step), step.name) : was;
        if (changes) main.first();
      }
      if (P.beside) {
        const g = forms.get(P.beside), side = h("div", { class: "lw-host" });
        body.append(h("section", { class: "pane", "aria-label": g.title }, h("div", { class: "head" }, chooser(P.beside), origin(g.origin), h("span", { class: "grow" }), h("button", { class: "btn quiet", "aria-label": "Close this side", onclick: () => go({ beside: null }) }, "✕")),
          h("div", { class: "strip" }, theirs(g) && h("b", { class: "lw-theirs" }, EXAMPLE + "."), g.tool && h("span", {}, g.tool), h("span", {}, count(g.size, "line"))), side));
        second = lines(side, { onPoint: main?.id ? (n) => point(second, n) : null, onStep: () => false });
        second.id = g.id;
        second.set(split(g.text).map((t, i) => ({ gutter: [i + 1], text: t })), g.title, g.language);
      }
      note(second ? (main?.id ? "Point at a line to see what goes with it on the other side." : "To see which lines go together, show the finished form.") : diff && step.changed ? "← and → step through the passes. N and P go to the next and the last change." : "");
    }
    function chooser(value, none) {
      const put = (f) => h("option", { value: f.id, selected: f.id === value }, "\u00a0\u00a0".repeat(depth.get(f.id)) + f.title), example = order.filter(theirs);
      return h("select", { class: "field", "aria-label": none ? "Show another form beside this one" : "The form on this side", onchange: (e) => go({ beside: e.target.value || null }) }, none && h("option", { value: "" }, "nothing"), order.filter((f) => !theirs(f)).map(put),
        example.length ? h("optgroup", { label: EXAMPLE }, example.map(put)) : null, doc.missing.map((m) => h("option", { disabled: true }, m.title + " (can't be shown)")));
    }
    /* A line is pointed at: it and what goes with it light up, and the bar below says how that is known. */
    function point(from, n) {
      if (!second || !main) return;
      const to = from === main ? second : main, got = n < 0 ? null : across(from.id, n + 1, to.id), there = forms.get(to.id).title;
      from.light(new Set(n < 0 ? [] : [n]));
      to.light(new Set(got ? [...got.lines].map((l) => l - 1) : []), true);
      if (n < 0) note(); else if (!got) note("Nothing links these two forms.");
      else if (got.lines.size) note(`Line ${n + 1} goes with ${count(got.lines.size, "line")} of ${there}. `, origin(got.origin)); else note(`Line ${n + 1} has no known counterpart in ${there}.`);
    }

    const plain = ({ a, b, all }, name) => `--- before\n+++ after ${name}\n` + all.map(([k, i, j]) => (k === "same" ? " " + b[j] : k === "add" ? "+" + b[j] : "-" + a[i])).join("\n") + "\n";
    async function copy() {
      if (!text) return note("There is nothing here to copy.");
      try { await navigator.clipboard.writeText(text); } catch {
        const box = h("textarea", { style: "position:fixed;opacity:0" }); box.value = text; document.body.append(box); box.select();
        const did = document.execCommand("copy"); box.remove();
        if (!did) return note("The browser didn't allow copying. Save works without it.");
      }
      return note(`Copied ${count(split(text).length, "line")}.`);
    }
    function save() {
      if (!text) return note("There is nothing here to save.");
      const name = [doc.subject.file.replace(/\.\w+$/, ""), P.form, P.pass && "after-" + P.pass, P.pass && P.view === "diff" && "changes"].filter(Boolean).join(".") + ".txt";
      const url = URL.createObjectURL(new Blob([text], { type: "text/plain" })), a = h("a", { href: url, download: name });
      document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
      return note(`Saved ${name}.`);
    }

    /* Go somewhere: change part of the place, remember it for this target, and tell the page, which owns the address. */
    function go(part, choosing) {
      const reading = document.activeElement?.closest?.(".lw-lines"), again = reading && root.contains(reading);
      P = { ...P, ...part };
      open = new Set();
      keep();
      if ((part.form || part.pass) && !choosing) drawer(false);
      drawRail(); drawPanes();
      if (again) main?.box.focus({ preventScroll: true });
      onPlace?.({ ...P });
    }
    /* The choice is remembered for the target. A pass is remembered by name too, since another compiler numbers them differently. */
    const keep = () => store.set("lower." + doc.target.name, { ...P, name: P.pass ? of(P.form)[P.pass - 1].name : null });
    function kept() {
      const p = store.get("lower." + doc.target.name, null), all = of(p?.form);
      if (!p?.pass || all[p.pass - 1]?.name === p.name) return p;
      return { ...p, pass: all.findIndex((s) => s.name === p.name && s.changed) + 1 || null };
    }
    /* The nearest place that this document has: the first form that passes worked on, when it has none of what is asked. */
    function fit(p) {
      const own = order.filter((f) => !theirs(f)), first = own.find((f) => of(f.id).some((s) => s.changed)) || own.at(-1) || order[0];
      const form = forms.has(p?.form) || lost(p?.form) ? p.form : first.id;
      return { form, pass: form === p?.form && p.pass >= 1 && p.pass <= of(form).length ? p.pass : null, view: p?.view === "text" ? "text" : "diff", beside: forms.has(p?.beside) ? p.beside : null };
    }
    function blank(...kids) { doc = null; turn++; root.classList.add("blank"); heading.textContent = ""; rail.replaceChildren(); main = second = null; body.classList.remove("both"); body.replaceChildren(...kids); note(); }
    return {
      show(next, want) {
        doc = next; sums = new WeakMap(); open = new Set(); steps = new Map();
        forms = new Map(doc.forms.map((f) => [f.id, { ...f, size: split(f.text).length }]));
        for (const s of doc.steps) { if (!steps.has(s.form)) steps.set(s.form, []); steps.get(s.form).push(s); }
        order = arrange(); across = links(doc);
        heading.textContent = heading.title = `${doc.subject.file} for ${doc.target.name}` + (doc.target.detail ? `, ${doc.target.detail}` : "");
        root.classList.remove("blank");
        P = fit(want?.form ? want : kept());
        keep();
        drawRail(); drawPanes(); onPlace?.({ ...P });
        if (want?.form && want.form !== P.form) note(`There is no form called ${want.form} here. This is ${forms.get(P.form).title}.`);
        if (!host.contains(document.activeElement)) rail.querySelector("[tabindex='0']")?.focus({ preventScroll: true });
      },
      wait: (t) => blank(h("div", { class: "empty", role: "status" }, h("b", {}, t || "Working…"))),
      fail: (t) => blank(h("div", { class: "error", role: "alert" }, t)),
      commands: () => (!doc ? [] : [...order.map((f) => [`Show ${f.title}` + (theirs(f) ? " (the vendor's example)" : ""), () => go({ form: f.id, pass: null })]), ...doc.missing.map((m, i) => [`Why ${m.title} can't be shown`, () => go({ form: "missing-" + (i + 1), pass: null })]),
        ["Copy this text", copy], ["Save this text", save], ...(P.beside ? [["Show one form alone", () => go({ beside: null })]] : []), ...order.filter((f) => f.id !== P.form && f.id !== P.beside).map((f) => [`Put ${f.title} beside this`, () => go({ beside: f.id })]),
        ...of(P.form).flatMap((s, i) => (s.changed ? [[`Show what ${s.name} changed`, () => go({ pass: i + 1, view: "diff" }), "pass " + (i + 1)]] : []))]),
    };
  }
  return { mount, query, place, difference, rows };
})();
