// studio.js: the few moves studio.css can't make (docs/STUDIO_SHELL.md). Each control keeps its node, so its own
// script's handlers and state still work; only its place in the page changes.
(function () {
  "use strict";
  const root = document.documentElement;
  const byId = (id) => document.getElementById(id);

  // The rail starts under the header, whose height follows the interface size and its one or two rows.
  let watching = null;
  function railTop() {
    const header = document.querySelector("body > header");
    if (!header) return;
    const set = () => root.style.setProperty("--studio-top", Math.round(header.getBoundingClientRect().bottom) + "px");
    watching = watching || new ResizeObserver(set);
    for (const x of [header, document.querySelector(".st-pages")]) if (x) watching.observe(x);
    set();
  }

  // The interface-size stepper becomes a row of the ? menu.
  function sizeRow() {
    const size = byId("hdrSize"), menu = byId("ksHelpMenu");
    if (!size || !menu || document.body.classList.contains("ks-mobile")) return;
    const row = document.createElement("div");
    row.className = "st-sizerow";
    const word = document.createElement("span");
    word.textContent = "Interface size";
    row.append(word, size);
    menu.appendChild(row);
  }

  function el(tag, props, ...kids) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) if (k.startsWith("on")) e.addEventListener(k.slice(2), v); else if (v != null && v !== false) e.setAttribute(k, v === true ? "" : v);
    e.append(...kids.flat().filter((x) => x != null && x !== false));
    return e;
  }

  // studio/recorded/serve.py marks its page: say what it is, and how to get the real thing. Beside the other explorers
  // (cpu/server.py) it also has their bar, follows their light or dark, and can start the person's own studio.
  function recorded() {
    if (!("recorded" in root.dataset)) return;
    const key = root.dataset.explorerKey, beside = "explorers" in root.dataset;
    const bar = el("div", { class: "st-recorded", role: "note" }, el("b", {}, "Recorded example"),
      el("span", {}, "Real results from an RTX 5070. Nothing is built or run here."), el("button", { type: "button", class: "st-own", onclick: ask }, "Build your own kernel…"));
    document.querySelector("body > header").after(bar);
    if (beside) { pages(); theme(); }

    async function pages() {
      let all = [];
      try { all = await (await fetch("/pages.json")).json(); } catch { return; }        // the page works without its bar
      const nav = el("nav", { class: "st-pages", "aria-label": "Pages" }, all.map((p) => el("a", { href: p.path, title: p.about, "aria-current": p.id === "gpu" ? "page" : null }, p.name)));
      document.querySelector("body > header").before(nav);
      document.title = (all.find((p) => p.id === "gpu") || { name: document.title }).name;
      railTop();
    }

    /* The other pages keep a chosen theme in kx.theme, and follow the system without one. */
    function theme() {
      const K = window.KSettings, system = matchMedia("(prefers-color-scheme: light)"), itsOwn = () => (system.matches ? "light" : "dark");
      if (!K) return;
      let mine = false;
      const theirs = () => { try { return JSON.parse(localStorage.getItem("kx.theme")); } catch { return null; } };
      const follow = () => { mine = true; const want = theirs() || itsOwn(); if (K.get("ui.theme") !== want) K.set("ui.theme", want); mine = false; };
      follow();
      system.addEventListener("change", follow);
      addEventListener("storage", (e) => { if (e.key === "kx.theme" || e.key === null) follow(); });
      K.on("ui.theme", () => {
        const now = K.get("ui.theme");
        if (!mine && /^(light|dark|system)$/.test(now)) try { localStorage.setItem("kx.theme", JSON.stringify(now === "system" || now === itsOwn() ? null : now)); } catch { /* private window */ }
      });
    }

    /* ---- Build on the recording: what does work here, and what it costs */
    let box = null, timer = 0;
    async function call(name, body) {
      const r = await fetch("/gpu/api/" + name, { method: "POST", headers: { "Content-Type": "application/json", "X-Explorer-Key": key }, body: JSON.stringify(body || {}) });
      const got = await r.json();
      if (!r.ok) throw new Error(got.error || "The request failed.");
      return got;
    }
    const command = (text) => { const b = el("button", { type: "button", class: "st-copy", onclick: async () => { try { await navigator.clipboard.writeText(text); b.textContent = "Copied"; } catch { b.textContent = "Select it"; } } }, "Copy"); return el("p", { class: "st-cmd" }, el("code", {}, text), b); };
    function ask() {
      if (!box) {
        box = el("dialog", { class: "st-box", id: "stOwn", "aria-labelledby": "stOwnTitle" });
        box.addEventListener("click", (e) => { if (e.target === box) box.close(); });
        box.addEventListener("close", () => { clearTimeout(timer); });
        document.body.append(box);
      }
      show(null);
      if (!box.open) box.showModal();
      look();
    }
    async function look() {
      clearTimeout(timer);
      if (!key) return show({ plain: true });
      try { const s = await call("state"); show(s); if (s.starting && box.open) timer = setTimeout(look, 2000); } catch (e) { show({ plain: true, error: e.message }); }
    }
    async function act(name, body, button) {
      button.disabled = true;
      try { show(await call(name, body)); timer = setTimeout(look, 1500); } catch (e) { show({ ...box.last, error: e.message, agree: false }); }
    }
    function studio(s) {
      if (s.plain) return [el("p", {}, "It compiles CUDA as you edit. On a Mac, NVIDIA's compiler runs in your own Modal account, which bills about 6 cents an hour while it works. In this repository's folder:"), command("uv run local.py --cpu")];
      if (s.running) return [el("p", {}, "Your studio is running."), el("p", {}, el("a", { class: "st-go", href: s.url, target: "_blank", rel: "noopener" }, "Open it"), el("button", { type: "button", onclick: (e) => act("stop", {}, e.target) }, "Stop it")), el("p", { class: "st-muted" }, s.cost)];
      if (s.starting) return [el("p", { role: "status" }, "Starting. ", s.first || "This takes a few seconds."), log(s), el("p", {}, el("button", { type: "button", onclick: (e) => act("stop", {}, e.target) }, "Stop it"))];
      const intro = el("p", {}, "It compiles CUDA as you edit and shows the machine code, like this page. NVIDIA's compiler doesn't run on a Mac, so it runs in your own Modal account.");
      if (!s.can) return [s.ended && el("p", { class: "st-error" }, s.ended), s.ended && log(s), el("p", {}, s.why_not), command(s.command)];
      if (!s.agree) return [s.ended && el("p", { class: "st-error" }, s.ended), s.ended && log(s), intro, el("p", { class: "st-muted" }, s.cost), el("p", {}, el("button", { type: "button", onclick: () => show({ ...s, agree: true, error: null }) }, "Start my studio…"))];
      return [el("div", { class: "st-agree", role: "group", "aria-label": "Agree to the cost" }, el("p", {}, el("b", {}, `This costs money, billed to the Modal account “${s.payer}”.`)), el("p", {}, s.cost, " ", s.first),
        el("p", {}, el("button", { type: "button", class: "st-go", onclick: (e) => act("start", { agreed: true, payer: s.payer }, e.target) }, `Start it, billed to ${s.payer}`), el("button", { type: "button", onclick: () => show({ ...s, agree: false }) }, "Don't start")))];
    }
    const log = (s) => s.log && s.log.length > 0 && el("pre", { class: "st-log" }, s.log.join("\n"));
    function show(s) {
      if (box.last && s) s.why = s.why || box.last.why;
      box.last = s || box.last;
      const was = document.activeElement && box.contains(document.activeElement);
      box.replaceChildren(...[el("div", { class: "st-head" }, el("h2", { id: "stOwnTitle" }, "Build your own kernel"), el("button", { type: "button", "aria-label": "Close", onclick: () => box.close() }, "×")),
        el("p", {}, "This page is a recording, so Build can't build here. These can. Both ask before they cost anything."),
        s && s.error && el("p", { class: "st-error", role: "alert" }, s.error),
        el("h3", {}, "Edit and compile: your own studio"), s ? studio(s) : el("p", { class: "st-muted" }, "Checking what this computer has…"),
        el("h3", {}, "Find out why a kernel is slow"), el("p", {}, "It runs one kernel on an NVIDIA L4 and says which line costs the most, and why. ", s && s.why ? s.why.say : "It costs 1 to 2 cents a kernel."),
        command(s && s.why ? s.why.command : "python3 explorer.py why KERNEL.cu"),
        beside && el("p", {}, "Its answer opens on the ", el("a", { href: "/profile/" }, "Profiler"), " page. ", el("a", { href: "/launch/" }, "CUDA launch"), " shows one launch from the inside.")].flat().filter((x) => x != null && x !== false));
      // agreeing to pay is never what a second Enter does: the focus goes to Don't start
      if (was || (s && s.agree)) (box.querySelector(".st-agree button:not(.st-go)") || box.querySelector(".st-go") || box.querySelector("button")).focus();
    }
    window.StudioRecorded = { ask };
    // the same keys as on the other pages
    if (beside) addEventListener("keydown", (e) => {
      if (e.key !== "?" || e.metaKey || e.ctrlKey || e.altKey || e.target.closest("input, select, textarea, .monaco-editor, [contenteditable], dialog")) return;
      const help = byId("ksHelpBtn");
      if (help) { e.preventDefault(); e.stopImmediatePropagation(); help.click(); }
    }, true);
  }

  railTop();
  sizeRow();
  recorded();
})();
