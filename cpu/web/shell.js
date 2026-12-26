/* shell.js: what the CPU and Tenstorrent pages share: DOM helpers, calls, the editor, listings, splitters and the palette. */
"use strict";
window.KX = (() => {
  const $ = (id) => document.getElementById(id);
  const me = document.documentElement.dataset.me || "explorer.py";      // how a command to this explorer starts: with its whole path
  /* A text that comes with a command in the short form, from the server or a saved answer, gets the whole path too. */
  const pasteable = (x) => (document.documentElement.dataset.me && typeof x === "string" ? x.replace(/\bpython3 explorer\.py\b/g, () => me) : x);
  /* An element with text children: nothing from a source, a compiler or a simulator is ever read as HTML. */
  function h(tag, props, ...kids) {
    const svg = /^(svg|path|line|text|circle|rect|g)$/.test(tag);
    const e = svg ? document.createElementNS("http://www.w3.org/2000/svg", tag) : document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v == null || v === false) continue;
      if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
      else if (k === "class") e.setAttribute("class", v);
      else e.setAttribute(k, v === true ? "" : v);
    }
    e.append(...kids.flat().filter((x) => x != null && x !== false).map(pasteable));
    return e;
  }
  const key = document.documentElement.dataset.key;
  const base = document.documentElement.dataset.api;
  async function call(name, body) {
    let r;
    try {
      r = await fetch(base + name, { method: "POST", headers: { "Content-Type": "application/json", "X-Explorer-Key": key }, body: JSON.stringify(body || {}) });
    } catch { throw new Error("The explorer's server stopped. Start it again with " + me + ", then reload."); }
    const got = await r.json();
    if (!r.ok) throw new Error(pasteable(got.error) || "The request failed.");
    return got;
  }
  const store = {
    get(k, d) { try { const v = localStorage.getItem("kx." + k); return v == null ? d : JSON.parse(v); } catch { return d; } },
    set(k, v) { try { localStorage.setItem("kx." + k, JSON.stringify(v)); } catch { /* private window: settings last one visit */ } },
  };

  /* Light or dark: the system's, unless a person chose the other one here. Every open page follows both at once. Choosing the system's own again goes back to following it. */
  const themed = [], system = matchMedia("(prefers-color-scheme: light)"), itsOwn = () => (system.matches ? "light" : "dark");
  function theme(name) {
    if (name) store.set("theme", name === itsOwn() ? null : name);
    const want = name || store.get("theme", null) || itsOwn();
    if (document.documentElement.dataset.theme === want && document.documentElement.dataset.themed) return;
    document.documentElement.dataset.theme = want;
    document.documentElement.dataset.themed = "1";
    themed.forEach((f) => f(want));
    document.querySelectorAll("canvas").forEach((c) => c.paint?.());
  }
  const flip = () => theme(document.documentElement.dataset.theme === "light" ? "dark" : "light");
  /* f(theme) is called on each change: for what is drawn with colours worked out in advance. */
  const onTheme = (f) => themed.push(f);
  system.addEventListener("change", () => theme());
  addEventListener("storage", (e) => { if (e.key === "kx.theme" || e.key === null) theme(); });
  const bar = document.querySelector("header.top");
  if (bar && !$("theme")) {
    const button = h("button", { class: "btn quiet", id: "theme", title: "Light or dark", "aria-label": "Switch light and dark", onclick: flip }, "◐");
    if ($("commands")) $("commands").before(button); else bar.append(button);
  }

  function editor(host, { onChange, onLine }) {
    return new Promise((done, fail) => {
      require.config({ paths: { vs: "/ide/vendor/monaco/vs" } });
      require(["vs/editor/editor.main"], () => {
        for (const [name, dark] of [["kx-dark", true], ["kx-light", false]])
          monaco.editor.defineTheme(name, { base: dark ? "vs-dark" : "vs", inherit: true, rules: [], colors: { "editor.background": dark ? "#101112" : "#ffffff", "editorGutter.background": dark ? "#101112" : "#ffffff" } });
        const ready = (cpp) => {
          if (cpp) for (const id of ["kx-c", "kx-cpp"]) { monaco.languages.register({ id }); monaco.languages.setMonarchTokensProvider(id, cpp.language); monaco.languages.setLanguageConfiguration(id, cpp.conf); }
          monaco.languages.register({ id: "kx-py" });
          monaco.languages.setLanguageConfiguration("kx-py", { comments: { lineComment: "#" }, brackets: [["(", ")"], ["[", "]"], ["{", "}"]], autoClosingPairs: ["()", "[]", "{}", "\"\"", "''"].map(([open, close]) => ({ open, close })),
            onEnterRules: [{ beforeText: /:\s*(#.*)?$/, action: { indentAction: monaco.languages.IndentAction.Indent } }] });
          monaco.languages.setMonarchTokensProvider("kx-py", { words: "False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield match case".split(" "),
            tokenizer: { root: [[/#.*/, "comment"], [/[rbfu]*("""|''')/i, { token: "string", next: "@long.$1" }], [/[rbfu]*"([^"\\]|\\.)*"/i, "string"], [/[rbfu]*'([^'\\]|\\.)*'/i, "string"], [/@\w+/, "annotation"],
              [/\d[\w.]*/, "number"], [/[a-zA-Z_]\w*/, { cases: { "@words": "keyword", "@default": "identifier" } }], [/[()[\]{}]/, "@brackets"]],
              long: [[/"""|'''/, { cases: { "$0==$S2": { token: "string", next: "@pop" }, "@default": "string" } }], [/[^"']+/, "string"], [/./, "string"]] } });
          host.replaceChildren();
          const ed = monaco.editor.create(host, { value: "", language: "kx-c", fontSize: 12.5, lineHeight: 19, minimap: { enabled: false }, scrollBeyondLastLine: false, automaticLayout: true,
            renderLineHighlight: "gutter", glyphMargin: false, folding: false, lineNumbersMinChars: 4, tabSize: 2, padding: { top: 6 }, ariaLabel: "Source" });
          const dress = (t) => monaco.editor.setTheme(t === "light" ? "kx-light" : "kx-dark");
          themed.push(dress);
          dress(document.documentElement.dataset.theme);
          ed.onDidChangeModelContent(onChange);
          ed.onDidChangeCursorPosition((e) => onLine(e.position.lineNumber));
          done(ed);
        };
        import("/ide/vendor/monaco/esm/vs/basic-languages/cpp/cpp.js").then(ready, () => ready(null));
      }, fail);
    });
  }

  /* A divider between two tracks, moved with the pointer or the arrow keys. set(fraction) stores it. */
  function splitter(el, { row, get, set, min = 0.12, max = 0.88 }) {
    const put = (f) => { set(Math.min(max, Math.max(min, f))); el.setAttribute("aria-valuenow", Math.round(get() * 100)); };
    el.tabIndex = 0;
    el.setAttribute("role", "separator");
    el.setAttribute("aria-orientation", row ? "horizontal" : "vertical");
    el.addEventListener("pointerdown", (e) => {
      const box = el.parentElement.getBoundingClientRect(), at = row ? e.clientY : e.clientX, from = get();
      el.setPointerCapture(e.pointerId); el.classList.add("drag"); e.preventDefault();
      const move = (m) => put(from + ((row ? m.clientY : m.clientX) - at) / (row ? box.height : box.width));
      const end = () => { el.classList.remove("drag"); el.removeEventListener("pointermove", move); };
      el.addEventListener("pointermove", move);
      el.addEventListener("pointerup", end, { once: true });
      el.addEventListener("pointercancel", end, { once: true });
    });
    el.addEventListener("keydown", (e) => {
      const by = { ArrowLeft: -0.02, ArrowUp: -0.02, ArrowRight: 0.02, ArrowDown: 0.02 }[e.key];
      if (by && (row ? /Up|Down/ : /Left|Right/).test(e.key)) { e.preventDefault(); put(get() + by); }
    });
    put(get());
  }

  /* Tabs: arrow keys move, and the one shown is remembered. */
  function tabs(host, names, show, saved) {
    const all = names.map(([id, label]) => h("button", { role: "tab", id: "tab-" + id, "aria-controls": "out", onclick: () => pick(id) }, label));
    host.setAttribute("role", "tablist");
    host.append(...all);
    function pick(id, focus) {
      all.forEach((b, i) => { const on = names[i][0] === id; b.setAttribute("aria-selected", on); b.tabIndex = on ? 0 : -1; if (on && focus) b.focus(); });
      store.set(saved, id);
      show(id);
    }
    host.addEventListener("keydown", (e) => {
      const by = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (!by) return;
      const i = all.indexOf(document.activeElement);
      e.preventDefault();
      pick(names[(i + by + names.length) % names.length][0], true);
    });
    const first = store.get(saved, names[0][0]);
    pick(names.some((n) => n[0] === first) ? first : names[0][0]);
    return pick;
  }

  /* A listing. rows: {label} or {text, op, line, vec, flag}. Hovering a row marks its source line, and back. link(row) is where its name leads. */
  /* Brings a row into sight inside its own list. scrollIntoView moves the whole page as well, which on a narrow window took the bar away as a page opened. */
  function show(row, block = "nearest") {
    let box = row?.parentElement;
    while (box && !(box.scrollHeight > box.clientHeight && /auto|scroll/.test(getComputedStyle(box).overflowY))) box = box.parentElement;
    if (!box || box === document.body || box === document.documentElement || box.tagName === "MAIN") return;
    const r = row.getBoundingClientRect(), b = box.getBoundingClientRect(), above = r.top - b.top - box.clientTop, below = above + r.height - box.clientHeight;
    if (block === "center") box.scrollTop += above - (box.clientHeight - r.height) / 2;
    else if (above < 0) box.scrollTop += above; else if (below > 0) box.scrollTop += below;
  }

  function listing(host, { rows, functions, inside, onLine, onRow, wide, under, link }) {
    const cells = [];
    const box = h("div", { class: "asm" + (wide ? " wide" : "") });
    const from = new Map(functions.map((f) => [f.start, f.name]));
    rows.forEach((r, i) => {
      if (from.has(i)) box.append(h("div", { class: "fn" }, from.get(i)));
      let row;
      if ("label" in r) row = h("div", { class: "r lab" }, h("span"), h("span", { class: "loop" }), r.label + ":");
      else {
        const [op, args] = r.text.split("\t");
        row = h("div", { class: "r" + (r.vec ? " vec" : "") }, h("span", { title: r.line ? "Source line " + r.line : "No source line" }, r.line || ""), h("span", { class: "loop" }),
          h("span", {}, link ? h("a", { class: "op", href: link(r), target: "isa", tabindex: -1, title: "Look up " + op, onclick: (e) => e.stopPropagation() }, op) : h("span", { class: "op" }, op), h("span", { class: "args" }, args || ""), r.flag && h("span", { class: "flag " + (r.flag.level || ""), title: r.flag.title || r.flag.text }, r.flag.text)));
        if (r.line) row.addEventListener("mouseenter", () => onLine(r.line));
      }
      if (onRow) row.addEventListener("click", () => onRow(i));
      if (inside && inside(i)) row.classList.add("in");
      cells.push(row);
      box.append(row);
      const more = under && "text" in r && under(r);
      if (more) {                                   // {text, title, open, onOpen, body}: what is under this row, made when it is first opened
        let body = null;
        const button = h("button", { class: "more", title: more.title, "aria-expanded": "false", onclick: (e) => { e.stopPropagation(); more.onOpen(show(!row.classList.contains("open"))); } }, more.text);
        const show = (on) => { if (on && !body) row.after(body = more.body()); if (body) body.hidden = !on; row.classList.toggle("open", on); button.setAttribute("aria-expanded", on); return on; };
        row.lastChild.append(button);
        if (more.open) show(true);
      } else if (under && r.note) row.lastChild.append(h("span", { class: "flag" }, r.note));
    });
    const at = host.scrollTop;
    host.replaceChildren(box);
    if (under) host.scrollTop = at;
    return {
      mark(line, scroll) {
        let first = null;
        rows.forEach((r, i) => { const on = !!line && r.line === line; cells[i].classList.toggle("hit", on); if (on && !first) first = cells[i]; });
        if (first && scroll) {
          const a = first.getBoundingClientRect(), b = host.getBoundingClientRect();
          if (a.top < b.top || a.bottom > b.bottom) host.scrollTop += a.top - b.top - b.height / 3;
        }
      },
      inside(test) { cells.forEach((c, i) => c.classList.toggle("in", test(i))); },
      row: (i) => cells[i],
    };
  }

  function palette(commands) {
    const list = h("ul", { role: "listbox", id: "pal-list" });
    const input = h("input", { type: "text", placeholder: "Type a command", "aria-label": "Command", role: "combobox", "aria-controls": "pal-list", "aria-expanded": "true" });
    const box = h("dialog", { id: "palette", "aria-label": "Commands" }, input, list);
    document.body.append(box);
    let shown = [], at = 0;
    const pages = [...document.querySelectorAll("nav.kinds a:not([aria-current])")].map((a) => [`Go to ${a.textContent}`, () => { location.href = a.href; }]);
    const draw = () => {
      const words = input.value.toLowerCase().split(/\s+/).filter(Boolean);
      shown = [...commands(), ...pages].filter((c) => words.every((w) => c[0].toLowerCase().includes(w)));
      at = Math.min(at, Math.max(0, shown.length - 1));
      list.replaceChildren(...(shown.length ? shown.map((c, i) => h("li", { role: "option", id: "pal-" + i, "aria-selected": String(i === at), onclick: () => run(c) }, h("span", {}, c[0]), h("span", {}, c[2] || "")))
        : [h("li", { class: "muted" }, "No command matches.")]));
      input.setAttribute("aria-activedescendant", "pal-" + at);
      if (list.children[at]) list.children[at].scrollIntoView({ block: "nearest" });
    };
    const run = (c) => { box.close(); if (c) c[1](); };
    input.addEventListener("input", () => { at = 0; draw(); });
    input.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); at = (at + (e.key === "ArrowDown" ? 1 : -1) + shown.length) % (shown.length || 1); draw(); }
      if (e.key === "Enter") { e.preventDefault(); run(shown[at]); }
    });
    box.addEventListener("click", (e) => { if (e.target === box) box.close(); });
    return () => { if (box.open) return box.close(); input.value = ""; at = 0; draw(); box.showModal(); };
  }

  /* Keys that work everywhere, also inside the editor (capture), so they never depend on focus. */
  function keys(map) {
    window.addEventListener("keydown", (e) => {
      const name = (e.metaKey || e.ctrlKey ? "mod+" : "") + (e.shiftKey ? "shift+" : "") + e.key.toLowerCase();
      const typing = e.target.closest("input, select, textarea, .monaco-editor");
      if (map[name] && (name.startsWith("mod+") || !typing) && !(document.querySelector("dialog[open]") && name !== "mod+k")) { e.preventDefault(); e.stopPropagation(); map[name](); }
    }, true);
  }

  const tipBox = h("div", { class: "tip", hidden: true });
  document.body.append(tipBox);
  function tip(e, text) {
    if (!text) { tipBox.hidden = true; return; }
    tipBox.textContent = text;
    tipBox.hidden = false;
    const w = tipBox.offsetWidth, t = tipBox.offsetHeight;
    tipBox.style.left = Math.min(innerWidth - w - 8, e.clientX + 14) + "px";
    tipBox.style.top = Math.max(8, Math.min(innerHeight - t - 8, e.clientY - t - 10)) + "px";
  }
  const kind = (k) => h("span", { class: "kind " + k }, { measured: "Measured", sampled: "Sampled", documented: "Documented", translated: "Translated by Rosetta 2", modelled: "Modelled", simulated: "Simulated", recorded: "Recorded" }[k]);
  /* The chip a number is about when it isn't the one called `name`, else "". Short: up to the first comma. chips/book.py has the same rule. */
  // "Apple M4 Pro" isn't the Apple M4; "Apple M4, on battery" and "Apple M4 in this Mac" are
  const isChip = (on, name) => { const at = on.toLowerCase().indexOf(name.toLowerCase()); return at >= 0 && !/\w$/.test(on.slice(0, at)) && /^($|\s*[,(;]|\s+[a-z])/.test(on.slice(at + name.length)); };
  const elsewhere = (f, name, short) => (!f || !f.on || isChip(f.on, name) ? "" : short ? f.on.split(",")[0] : f.on);
  const num = (x, d = 2) => (x == null || !isFinite(x) ? "–" : x >= 1000 ? Math.round(x).toLocaleString("en-US") : x >= 100 ? x.toFixed(Math.min(d, 1)) : x.toFixed(d));
  const size = (b) => (b >= 1048576 ? +(b / 1048576).toFixed(1) + " MB" : b >= 1024 ? +(b / 1024).toFixed(1) + " KB" : b + " B");
  /* A command to copy. */
  function command(text) {
    const b = h("button", { class: "btn", onclick: async () => { try { await navigator.clipboard.writeText(text); b.textContent = "Copied"; } catch { getSelection().selectAllChildren(b.previousSibling); b.textContent = "Selected"; } setTimeout(() => (b.textContent = "Copy"), 2000); } }, "Copy");
    return h("div", { class: "command" }, h("code", {}, text), b);
  }
  return { $, h, me, command, call, store, theme, flip, onTheme, editor, splitter, tabs, listing, show, palette, keys, tip, kind, elsewhere, num, size };
})();
