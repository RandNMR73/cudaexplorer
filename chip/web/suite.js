/* suite.js: the chip design suite. The files are on disk and stay the truth: the page shows them, saves only when asked, and every stage reads what is saved.
   What a stage found is drawn from its result alone, so a new stage needs nothing here (docs/CHIP_STAGES.md). */
"use strict";
(async () => {
  if (/[#&]w=/.test(location.hash)) return location.replace("abacus.html" + location.hash);       // links to a run of the accelerator, from before it had a page of its own
  const { $, h, call, store } = KX;
  KX.theme();
  const S = { designs: [], d: null, stages: [], stage: store.get("suite.stage", "write"), ed: null, marks: null, models: new Map(), file: null, jobs: {}, options: {}, opened: {}, errors: {}, drawn: 0 };
  const WRITE = { id: "write", title: "Write", ready: true, write: true };
  const all = () => [WRITE, ...S.stages], now = () => all().find((s) => s.id === S.stage) || WRITE;
  const plural = (n, w) => `${n.toLocaleString("en-US")} ${w}${n === 1 ? "" : "s"}`, sentence = (s) => s[0].toUpperCase() + s.slice(1);
  const model = (f = S.file) => S.models.get(f), dirty = (m) => !!m && m.text.getAlternativeVersionId() !== m.saved, unsaved = () => [...S.models].filter(([, m]) => dirty(m)).map(([f]) => f);

  /* ---------------- the editor */
  function language() {
    monaco.languages.register({ id: "kx-sv" });
    monaco.languages.setLanguageConfiguration("kx-sv", { comments: { lineComment: "//", blockComment: ["/*", "*/"] }, brackets: [["(", ")"], ["[", "]"], ["{", "}"], ["begin", "end"]], autoClosingPairs: ["()", "[]", "{}", "\"\""].map(([open, close]) => ({ open, close })) });
    monaco.languages.setMonarchTokensProvider("kx-sv", {
      words: "module endmodule package endpackage interface endinterface modport import export input output inout logic wire reg bit byte int integer shortint longint real time signed unsigned parameter localparam assign always always_ff always_comb always_latch initial final begin end if else for foreach while do repeat forever case casez casex inside endcase default posedge negedge edge or and not typedef struct union packed enum function endfunction task endtask automatic static return break continue void string generate endgenerate genvar assert assume cover property endproperty sequence endsequence disable iff unique priority fork join join_any join_none wait class endclass new ref const var type null".split(" "),
      tokenizer: { root: [[/\/\/.*/, "comment"], [/\/\*/, "comment", "@block"], [/"([^"\\]|\\.)*"/, "string"], [/`\w+/, "annotation"], [/\$\w+/, "type"], [/(\d+)?'[sS]?[bodhBODH]\s*[\da-fA-FxzXZ_?]+/, "number"], [/\d[\d_.]*(ns|ps|us|ms|s)?\b/, "number"],
        [/[a-zA-Z_]\w*/, { cases: { "@words": "keyword", "@default": "identifier" } }], [/[()[\]{}]/, "@brackets"]], block: [[/\*\//, "comment", "@pop"], [/[^*]+/, "comment"], [/\*/, "comment"]] } });
  }
  const languageOf = (f) => (/\.(sv|v|svh|vh|vlt)$/.test(f) ? "kx-sv" : f.endsWith(".json") ? "json" : "plaintext");
  function put(f, text, hash) {
    const m = { text: monaco.editor.createModel(text, languageOf(f)), hash, view: null };
    m.saved = hash === null ? -1 : m.text.getAlternativeVersionId();
    S.models.get(f)?.text.dispose();
    S.models.set(f, m);
    return m;
  }
  async function show(f, focus) {
    const key = S.d.key;
    if (!model(f)) {
      let got;
      try { got = await call("read", { design: key, file: f }); } catch (e) { return note(e.message, true); }
      if (S.d.key !== key) return;
      if (!model(f)) put(f, got.text, got.hash);
    }
    if (model()) model().view = S.ed.saveViewState();
    S.file = f; S.ed.setModel(model(f).text); S.marks.clear();
    S.ed.updateOptions({ readOnly: S.d.shipped, readOnlyMessage: { value: "This example comes with the explorer. Copy it to change it." } });
    if (model(f).view) S.ed.restoreViewState(model(f).view);
    if (focus) S.ed.focus();
    address(); files(); marks();
  }
  async function goTo(f, line, column) {
    await show(f);
    if (S.file !== f || !line) return;
    line = Math.min(line, S.ed.getModel().getLineCount());
    S.ed.setPosition({ lineNumber: line, column: column || S.ed.getModel().getLineFirstNonWhitespaceColumn(line) || 1 }); S.ed.revealLineInCenter(line); S.ed.focus();
    S.marks.set([{ range: new monaco.Range(line, 1, line, 1), options: { isWholeLine: true, className: "mark" } }]);
    if (innerWidth <= 800) $("code").scrollIntoView({ block: "start" });
  }
  /* Every message about the files as they are now. One from before a change may be about another line, so it is only in its stage's list. */
  const messages = () => [...S.d.wrong, ...S.stages.flatMap((s) => (s.result && !s.result.stale ? s.result.messages.filter((m) => m.inside) : []))];
  function marks() {
    const levels = { error: monaco.MarkerSeverity.Error, warning: monaco.MarkerSeverity.Warning, info: monaco.MarkerSeverity.Info };
    for (const [f, m] of S.models) monaco.editor.setModelMarkers(m.text, "suite", dirty(m) ? [] : messages().filter((x) => x.file === f && x.line && x.line <= m.text.getLineCount()).map((x) => {
      const word = m.text.getWordAtPosition({ lineNumber: x.line, column: x.column || 1 }), from = x.column || m.text.getLineFirstNonWhitespaceColumn(x.line) || 1;
      return { severity: levels[x.level], message: x.text + (x.more ? "\n" + x.more : ""), startLineNumber: x.line, endLineNumber: x.line, startColumn: from, endColumn: x.column ? word?.endColumn || from + 1 : m.text.getLineMaxColumn(x.line) };
    }));
  }

  /* ---------------- files, and saving */
  function files() {
    const about = messages(), kinds = [["design", "Design"], ["testbench", "Testbench"], ["other", "Other"]], known = new Set(S.d.files.map((f) => f.name)), fresh = [...S.models.keys()].filter((f) => !known.has(f)).map((name) => ({ name, kind: "other" }));
    $("list").replaceChildren(...kinds.flatMap(([kind, title]) => {
      const some = [...S.d.files, ...fresh].filter((f) => f.kind === kind);
      return some.length ? [h("h3", {}, title), ...some.map((f) => {
        const e = about.filter((m) => m.file === f.name && m.level === "error").length, w = about.filter((m) => m.file === f.name && m.level === "warning").length;
        return h("button", { type: "button", "aria-current": f.name === S.file && "true", onclick: () => show(f.name, true) }, f.name, dirty(model(f.name)) ? h("i", { class: "d" }, "unsaved") : e ? h("i", { class: "e", title: plural(e, "error") }, plural(e, "error")) : w ? h("i", { class: "w", title: plural(w, "warning") }, w) : null);
      })] : [];
    }));
    $("file").textContent = S.file || "Source"; $("fileinfo").textContent = S.d.shipped ? "read only" : dirty(model()) ? "Not saved" : "";
    $("save").disabled = !unsaved().length;
    button();
  }
  async function save(f = S.file) {
    const m = model(f), key = S.d.key;
    if (!m || !dirty(m)) return true;
    const version = m.text.getAlternativeVersionId();
    let got;
    try { got = await call("save", { design: key, file: f, text: m.text.getValue(), was: m.hash }); } catch (e) { note(e.message, true); return false; }
    if (S.d.key !== key) return false;
    if (!got.saved) {
      const there = got.now;
      note([`${f} ${there ? m.hash === null ? "is already there on disk" : "has changed on disk since you opened it" : "is gone from the disk"}. Nothing was saved.`,
        there && h("button", { class: "btn", onclick: () => { put(f, there.text, there.hash); note(); show(f, true); } }, "Show the one on disk, drop my changes"),
        h("button", { class: "btn", onclick: () => { m.hash = there ? there.hash : null; note(); save(f); } }, there ? "Save mine over it" : "Save it again")], true);
      return false;
    }
    m.hash = got.hash; m.saved = version;
    note(); take(got.open);
    return true;
  }
  async function saveAll() { for (const f of unsaved()) if (!await save(f)) return false; return true; }
  function note(what, bad) { $("note").hidden = !what; $("note").className = bad ? "bad" : ""; $("note").replaceChildren(...[what].flat().filter(Boolean).map((x) => (typeof x === "string" ? h("span", {}, x) : x))); if (!what) hint(); }
  function hint() {
    if (!S.d?.shipped) return;
    $("note").hidden = false; $("note").className = "";
    $("note").replaceChildren(h("span", {}, `${S.d.title} comes with the explorer, so it can't be edited here.`), S.d.program ? h("a", { class: "btn", href: "abacus.html" }, "Change its parameters") : h("button", { class: "btn", onclick: () => dialog(true) }, "Copy it to a folder of mine"));
  }

  /* ---------------- a design */
  /* Another stage or another design is a step that Back undoes; another file isn't. */
  function address(step) { history[step ? "pushState" : "replaceState"](null, "", `#d=${S.d.key}&s=${now().id}` + (S.file ? `&f=${encodeURIComponent(S.file)}` : "")); }
  async function arrive() {
    const want = new URLSearchParams(location.hash.slice(1)), d = want.get("d"), f = want.get("f");
    if (want.has("w")) return location.replace("abacus.html" + location.hash);
    if (d && d !== S.d.key) {
      if (!S.designs.some((x) => x.key === d)) { address(); return note("That design isn't on this computer's list. Open its folder.", true); }
      if (!leave()) return address();
      S.stage = want.get("s") || S.stage;
      return choose(d, f);
    }
    if ((want.get("s") || "write") !== now().id) stage(want.get("s") || "write", true);
    if (f && f !== S.file && S.d.files.some((x) => x.name === f)) await show(f);
    address();
  }
  function take(got, same) { S.d = got.design; S.stages = got.stages; for (const [id, job] of Object.entries(got.running)) if (!S.jobs[id]) follow(id, job); row(); files(); marks(); if (!same || seen() !== same) panel(); }
  /* What the panel shows. Coming back to the page redraws it only when this changed, so that a selection, an open part or a click on a drawing isn't lost. */
  const seen = () => { const s = now(); return JSON.stringify([S.d.key, S.d.digest, s.id, s.ready, s.result?.when, s.result?.stale, S.jobs[s.id]?.job, S.errors[s.id]?.text]); };
  async function open(got, file) {
    S.models.forEach((m) => m.text.dispose()); S.models.clear(); S.file = null; S.jobs = {}; S.errors = {}; S.options = {}; S.opened = {};
    S.ed.setModel(null); S.d = got.design; note(); take(got);
    if (![...$("pick").options].some((o) => o.value === S.d.key)) await list();
    $("pick").value = S.d.key; store.set("suite.design", S.d.key);
    const names = S.d.files.map((f) => f.name), first = names.includes(file) ? file : S.d.files.find((f) => f.modules.some((m) => m.name === S.d.top))?.name || names[0];
    if (first) await show(first);
  }
  const another = (key) => { history.pushState(null, "", location.hash); return choose(key); };
  const leave = () => !unsaved().length || confirm(`${unsaved().join(", ")} ${unsaved().length > 1 ? "have" : "has"} changes that aren't saved. Drop them?`);
  async function list() { S.designs = (await call("designs")).designs; $("pick").replaceChildren(...S.designs.map((d) => h("option", { value: d.key, title: d.path }, d.title))); }
  async function choose(key, file) { try { await open(await call("open", { design: key }), file); } catch (e) { note(e.message, true); } }
  /* Files change under the page: an agent edits them, or another editor. Coming back to the page brings it up to date; what isn't saved here is left alone. */
  let looking = false;
  async function refresh() {
    if (!S.d || looking) return;
    looking = true;
    const key = S.d.key;
    try {
      const got = await call("open", { design: key });
      if (S.d.key === key && got.design.digest !== S.d.digest) {
        for (const [f, m] of [...S.models]) if (!dirty(m)) {
          const there = await call("read", { design: key, file: f }).catch(() => null);
          if (there && there.hash !== m.hash) { const at = f === S.file && S.ed.saveViewState(); put(f, there.text, there.hash); if (f === S.file) { S.ed.setModel(model(f).text); S.ed.restoreViewState(at); } }
          else if (!there && f !== S.file) { m.text.dispose(); S.models.delete(f); }
        }
      }
      if (S.d.key === key) take(got, seen());
    } catch (e) { note(e.message, true); }
    looking = false;
  }

  /* ---------------- the stages */
  function row() {
    $("row").replaceChildren(...all().map((s, i) => {
      const r = s.result, e = r?.messages.filter((m) => m.level === "error").length, w = r?.messages.filter((m) => m.level === "warning").length;
      const [state, text] = s.write ? S.d.wrong.length ? ["fail", plural(S.d.wrong.length, "problem")] : ["", plural(S.d.files.length, "file")] : S.jobs[s.id] ? ["", "Running…"] : !s.ready ? ["", s.tools.some((t) => !t.path) ? "Not installed" : "Not built yet"]
        : !r ? ["", "Not run yet"] : r.stale ? ["", "Files changed"] : r.status === "fail" ? ["fail", e ? plural(e, s.id === "simulate" ? "failure" : "error") : "Failed"] : r.status === "unknown" ? ["unknown", "Settles nothing"] : ["pass", w ? `Passed, ${plural(w, "warning")}` : "Passed"];
      return h("button", { type: "button", class: !s.ready && "away", "aria-current": s.id === now().id && "step", onclick: () => stage(s.id) }, h("b", {}, `${i + 1} ${s.title}`), h("span", { class: state, title: text }, text));
    }));
  }
  function stage(id, arrived) {
    const step = !arrived && id !== now().id;
    S.stage = id; S.stage = now().id; store.set("suite.stage", S.stage); if (!arrived) address(step); row(); panel(); inView();
  }
  /* In a narrow window everything is in one column, and what was chosen has to be seen. */
  function inView() { const at = $(now().write ? "files" : "panel"), top = at.getBoundingClientRect().top; if (innerWidth <= 800 && (top < 0 || top > innerHeight * 0.6)) at.scrollIntoView({ block: "start" }); }
  function button() {
    const s = now(), b = $("run");
    b.hidden = !!s.write || !s.ready; b.disabled = !!S.jobs[s.id];
    b.replaceChildren(unsaved().length ? `Save and ${s.title[0].toLowerCase() + s.title.slice(1)}` : s.id === "simulate" ? "Run the testbench" : `Run ${s.title}`, h("kbd", {}, "⌘↵"));
    $("stop").hidden = !S.jobs[s.id];
  }
  async function run(id = now().id, options) {
    const s = all().find((x) => x.id === id);
    if (!s || s.write || !s.ready || S.jobs[id] || !await saveAll()) return;
    if (options) S.options[id] = { ...S.options[id], ...options };
    delete S.errors[id];
    let over = null;
    try {
      const got = await call("start", { design: S.d.key, stage: id, options: S.options[id] || {} });
      if (got.job) { over = follow(id, got.job); S.jobs[id].over = over; } else fail(id, got.refused, got.ask);
    } catch (e) { fail(id, e.message); }
    row(); panel();
    return over;
  }
  /* What stopped a stage, and what would help: an option to fill in, whose place is then opened, or a stage to run first. */
  function fail(id, text, ask) { S.errors[id] = { text, ask }; if (ask?.option && !ask.stage) { S.opened[id] = true; S.goTo = id + " " + ask.option; } }
  /* Another stage first, and then the one that asked for it. If that one doesn't pass the page stays with it, since it says why. */
  async function first(id, then, options) {
    const key = S.d.key;
    stage(id);
    let r = S.jobs[id] && !options ? await S.jobs[id].over : await run(id, options);          // it may be running already
    const ask = !r && S.d.key === key && S.errors[id]?.ask;                   // that one may need another first, too. A design's own code runs only from a button that says so
    if (ask?.stage && !ask.option && !ask.look && !S.stages.find((s) => s.id === ask.stage)?.runs_code) r = await first(ask.stage, id);
    if (!r || S.d.key !== key || r.status === "fail") return null;
    if (now().id === id) stage(then);
    return run(then);
  }
  async function follow(id, job) {
    const key = S.d.key, mine = S.jobs[id] = { job, said: "Starting…" };
    for (let wait = 200; ; wait = Math.min(1000, wait * 1.3)) {
      await new Promise((r) => setTimeout(r, wait));
      let got;
      try { got = await call("job", { job }); } catch (e) { got = { state: "refused", error: e.message }; }
      if (S.d.key !== key || S.jobs[id] !== mine) return;
      if (got.state === "running") { mine.said = got.said; mine.seconds = got.seconds; if (now().id === id && $("saying")) $("saying").textContent = saying(mine); continue; }
      delete S.jobs[id];
      if (got.state === "done") S.stages.find((s) => s.id === id).result = got.result;
      else if (got.state === "stopped") fail(id, "Stopped. Nothing was kept of that run."); else fail(id, got.error, got.ask);
      row(); files(); marks(); if (now().id === id) panel();
      return got.result;
    }
  }
  const saying = (j) => `${j.said}${j.seconds > 3 ? ` ${Math.round(j.seconds)} s` : ""}`;

  /* ---------------- what a stage found */
  const link = (m) => m.inside ?? true;
  const place = (m) => [m.file, m.line].filter(Boolean).join(":");
  const label = (s, k) => s.options?.[k]?.label || k;
  /* The ways on from a refusal or a message, as buttons. What a stage suggests is only that, and says where it is from. */
  function ways(s, ask, second) {
    if (!ask) return null;
    const other = ask.stage && S.stages.find((x) => x.id === ask.stage), it = other || s, name = ask.option && label(it, ask.option), out = [], some = "value" in ask, main = second ? "btn" : "btn main";
    const runs = [it, s].some((x) => x.runs_code) ? h("p", { class: "muted" }, "This runs the design's own code on this computer. Run only code you trust.") : null;
    if (other && ask.look) out.push(h("button", { class: main, onclick: () => stage(other.id) }, `Show ${other.title}`));
    else if (other && !ask.option) out.push(h("button", { class: main, onclick: () => first(other.id, s.id) }, `Run ${other.title}, then ${s.title}`));
    else if (some) out.push(h("button", { class: main, onclick: () => (other ? first(other.id, s.id, { [ask.option]: ask.value }) : run(s.id, { [ask.option]: ask.value })) }, ask.do ? (other ? `${ask.do}, then ${s.title}` : ask.do) : other ? `Run ${other.title} ${ask.option === "top" ? "on" : "with"} ${ask.value}, then ${s.title}` : `Use ${ask.value}`));
    if (ask.option && !ask.do && !second) out.push(h("button", { class: "btn", onclick: () => { S.opened[it.id] = true; S.goTo = it.id + " " + ask.option; if (other) stage(it.id); else panel(); } }, other ? `Choose another in ${other.title}` : some ? "Choose another" : `Set ${name}`));
    return h("div", { class: "ways" }, h("div", { class: "acts" }, out), some && !ask.do ? h("p", { class: "muted" }, `A suggestion for ${name}${ask.why ? `: ${ask.why}` : ""}.`) : null, runs, ask.other ? ways(s, ask.other, true) : null);
  }
  function message(m) {
    const inner = [h("span", { class: "lv " + m.level }, sentence(m.level)), h("span", {}, m.text), h("small", {}, h("span", { class: "code" }, place(m)), "cycle" in m ? `, cycle ${m.cycle.toLocaleString("en-US")}` : "", m.code ? `  ${m.code}` : "", m.more ? h("div", {}, m.more) : null)];
    return link(m) && m.file ? h("button", { type: "button", title: "Go to the line", onclick: () => goTo(m.file, m.line, m.column) }, inner) : h("div", {}, inner);
  }
  const SOURCE = { counted: "Counted", simulated: "Simulated", proven: "Proven", estimated: "Estimated" };
  const cell = (c) => (c && typeof c === "object" ? c.file ? h("button", { type: "button", onclick: () => goTo(c.file, c.line) }, c.text) : c.text : typeof c === "number" ? c.toLocaleString("en-US", { maximumFractionDigits: 6 }) : c);
  function found(s, r) {
    const out = [h("div", { class: `said ${r.status}`, role: "status" }, r.answer)];
    if (r.stale) out.push(h("p", { class: "muted" }, "The files have changed since this ran. Run it again to be sure."));
    if (r.views.length) out.push(h("div", { class: "acts" }, r.views.map((v) => h("a", { class: "btn", href: v.href, target: v.href.split("/")[1] }, v.title))));
    if (r.messages.length) out.push(h("div", { class: "msgs" }, r.messages.slice(0, 300).map(message)), ...r.messages.filter((m) => m.help?.option || m.help?.stage).slice(0, 1).map((m) => ways(s, m.help)));
    if (r.messages.length > 300) out.push(h("p", { class: "muted" }, `And ${r.messages.length - 300} more, in python3 explorer.py chip result ${s.id}.`));
    if (s.view) { const host = h("div", {}); out.push(host); drawing(s, r, host); }
    if (r.numbers.length) out.push(h("div", { class: "wrap" }, h("table", { class: "t" }, h("tbody", {}, r.numbers.map((n) => h("tr", {}, h("td", {}, n.name), h("td", { class: "n" }, h("b", {}, cell(n.value)), n.unit ? " " + n.unit : ""), h("td", { class: "muted" }, SOURCE[n.source] + (n.basis ? `: ${n.basis}` : ""))))))));
    for (const t of r.tables) out.push(h("div", { class: "wrap" }, h("h3", {}, t.title), h("table", { class: "t" }, h("thead", {}, h("tr", {}, t.columns.map((c) => h("th", {}, c)))), h("tbody", {}, t.rows.slice(0, 200).map((x) => h("tr", {}, x.map((c) => h("td", {}, cell(c))))))),
      h("p", { class: "muted" }, SOURCE[t.source] + (t.basis ? `: ${t.basis}.` : ".") + (t.rows.length > 200 ? ` The first 200 of ${t.rows.length} rows.` : ""))));
    if (r.printed) out.push(h("div", {}, h("h3", {}, "Printed"), h("pre", { class: "printed" }, r.printed.slice(0, 40000))));
    if (r.caveats.length) out.push(h("div", {}, r.caveats.map((c) => h("p", {}, c))));
    out.push(h("div", { class: "muted" }, r.status === "pass" && h("p", {}, "What this shows: " + r.proves), h("p", {}, (r.status === "pass" ? "What it doesn't: " : "What a pass wouldn't show: ") + r.proves_not)));
    out.push(h("details", {}, h("summary", {}, [...r.made_with.map((t) => t.version || t.tool), `${r.seconds} s`, new Date(r.when * 1000).toLocaleString()].join(", ")), r.commands.map((c) => h("pre", { class: "printed" }, c.map((x) => (/[^\w@%+=:,./-]/.test(x) ? `'${x}'` : x)).join(" "))),
      r.outputs.map((o) => h("p", {}, `${o.about}: ${o.file}`))));
    return out;
  }
  async function drawing(s, r, host) {
    const design = S.d;
    try { (await import(`./stages/${s.id}/view.js?v=${r.when}`)).default(host, { result: r, design, KX, goTo, run: (options) => run(s.id, options), output: async (file) => (await call("output", { design: design.key, stage: s.id, file })).text }); }
    catch (e) { console.error(e); host.replaceChildren(h("p", { class: "muted" }, `The drawing of this stage failed: ${e.message}`)); }
  }
  function options(s) {
    const known = Object.entries(s.options || {});
    if (!known.length) return null;
    const set = S.options[s.id] ||= {};
    return h("details", { open: !!S.opened[s.id], ontoggle: (e) => { S.opened[s.id] = e.target.open; } }, h("summary", {}, "Options"), h("div", { class: "opt", onkeydown: (e) => { if (e.key === "Enter" && e.target.matches("input:not([type=checkbox])")) run(s.id); } }, known.flatMap(([k, o]) => {
      const v = set[k] ?? o.default, put = (x) => { if (x === "") delete set[k]; else set[k] = x; };
      return [h("label", { for: "o-" + k }, o.label || k), typeof o.default === "boolean" ? h("input", { id: "o-" + k, type: "checkbox", checked: v, onchange: (e) => put(e.target.checked) })
        : o.values ? h("select", { class: "field", id: "o-" + k, onchange: (e) => put(e.target.value) }, o.values.map((x) => h("option", { value: x, selected: x === v }, x || "as chip.json says"))) : h("input", { class: "field", id: "o-" + k, value: v, oninput: (e) => put(e.target.value) }), h("small", {}, o.about)];
    })));
  }
  function writing() {
    const d = S.d, guess = (k) => (d.guessed.includes(k) ? h("span", { class: "muted" }, " (guessed)") : null), fact = (k, v, g) => [h("dt", {}, k), h("dd", {}, v || h("span", { class: "muted" }, "not known"), g)];
    return [d.wrong.length ? h("div", { class: "msgs" }, d.wrong.map(message)) : null, d.about ? h("p", {}, d.about) : null,
      h("dl", {}, fact("Folder", h("span", { class: "code" }, d.path)), fact("Top module", d.top, guess("top")), fact("Clock", d.clock, guess("clock")), fact("Reset", d.reset && d.reset + (d.reset_low ? ", active low" : ""), guess("reset")),
        d.program ? fact("Runs", d.program) : fact("Testbench", d.testbench.join(", ") || "none yet", guess("testbench")), Object.keys(d.parameters).length ? fact("Parameters", Object.entries(d.parameters).map(([k, v]) => `${k} = ${v}`).join(", ")) : []),
      d.ports.length ? h("div", {}, h("h3", {}, `Ports of ${d.top}`), h("table", { class: "t" }, h("tbody", {}, d.ports.map((p) => h("tr", {}, h("td", { class: "code" }, p.name), h("td", { class: "muted" }, p.way)))))) : null,
      d.shipped ? null : h("p", { class: "muted" }, "Saving writes to this folder and nowhere else. You can edit the same files with anything else: the page reads them again when you come back to it."),
      d.guessed.length && !d.shipped ? h("p", { class: "muted" }, "chip.json says what a guess gets wrong. docs/CHIP_SUITE.md has its fields.") : null];
  }
  function panel() {
    const s = now(), r = s.result, job = S.jobs[s.id], out = [], at = s.id === S.shown ? $("out").scrollTop : 0;
    S.shown = s.id;
    $("stage").textContent = s.write ? S.d.title : s.title; $("with").textContent = s.write ? "" : s.tool;
    $("cols").classList.toggle("writing", !!s.write);
    const e = S.errors[s.id];
    if (e) out.push(h("div", { class: "error", role: "alert" }, e.text), ways(s, e.ask));
    if (e?.ask?.option && !e.ask.stage) out.push(options(s));                 // beside what asks for it, and not below an older result
    if (job) out.push(h("div", { class: "said none", id: "saying", role: "status" }, saying(job)), h("div", { class: "busy" }));
    if (s.write) out.push(...writing());
    else if (!s.ready) {
      out.push(h("div", { class: "said none" }, s.why)); if (s.shows) out.push(h("p", {}, "It will show: " + s.shows[0].toLowerCase() + s.shows.slice(1)));
      const gone = s.tools.filter((t) => !t.path);
      if (gone.length) out.push(h("dl", {}, gone.flatMap((t) => [h("dt", {}, t.name), h("dd", { class: "code" }, t.get)])), h("p", { class: "muted" }, "Nothing is installed from here."));
    } else if (r && !job) out.push(...found(s, r));
    else if (!job) out.push(e ? null : h("div", { class: "said none" }, "It hasn't run on this design yet."), h("p", {}, s.shows), h("p", { class: "muted" }, `What a pass shows: ${s.proves} ${s.proves_not}`),
      s.runs_code ? h("p", { class: "muted" }, "This runs the design's own code on this computer. Run only code you trust.") : null);
    if (s.ready && !s.write && !(e?.ask?.option && !e.ask.stage)) out.push(options(s));
    $("out").replaceChildren(...out.flat().filter(Boolean)); $("out").scrollTop = at;
    const [of, k] = (S.goTo || "").split(" "), field = of === s.id && $("o-" + k);
    if (field && !(unsaved().length && $("editor").contains(document.activeElement))) { S.goTo = null; field.focus(); field.select?.(); field.scrollIntoView({ block: "nearest" }); }
    button();
  }

  /* ---------------- dialogs */
  function dialog(copy) {
    const field = h("input", { class: "field", id: "path", placeholder: "/Users/you/designs/adder", spellcheck: "false", autocomplete: "off" }), bad = h("div", { class: "error", role: "alert", hidden: true });
    const like = copy === true && S.d, go = (name, more) => async () => {
      if (!leave()) return;
      try { const got = await call(name, { path: field.value.trim(), ...more }); $("open").close(); await list(); await open(got); } catch (e) { bad.textContent = e.message; bad.hidden = false; }
    };
    const make = go("create", like ? { like: S.d.key } : {});
    $("open").replaceChildren(h("form", { class: "form", onsubmit: (e) => { e.preventDefault(); (like ? make : go("add"))(); } }, h("h2", {}, like ? `Copy ${S.d.title}` : "New or open"),
      h("p", { class: "muted" }, like ? "Give a folder that doesn't exist yet. The files are copied there and are yours to change." : "A design is a folder with your .sv or .v files. Open one, or name a folder that doesn't exist yet to begin with a small working counter and its testbench."),
      h("label", {}, "Folder", field), bad, h("div", { class: "acts" }, h("button", { class: "btn", type: "button", onclick: () => $("open").close() }, "Cancel"),
        !like && h("button", { class: "btn", type: "button", onclick: make }, "Make a new design there"), h("button", { class: "btn main" }, like ? "Copy it there" : "Open the folder"))));
    $("open").showModal(); field.focus();
  }
  function newFile() {
    if (S.d.shipped) return hint();
    const field = h("input", { class: "field", placeholder: "adder.sv", spellcheck: "false", autocomplete: "off" }), bad = h("div", { class: "error", role: "alert", hidden: true });
    $("open").replaceChildren(h("form", { class: "form", onsubmit: (e) => {
      e.preventDefault(); const f = field.value.trim();
      if (!/^[\w./-]+\.(svh?|vh?|vlt|json|sdc|mem|hex|md|txt)$/.test(f) || S.d.files.some((x) => x.name === f) || model(f)) { bad.textContent = S.d.files.some((x) => x.name === f) || model(f) ? `${f} is already there.` : "Give a name that ends in .sv, .v, .svh, .vh, .sdc, .mem, .hex, .json, .md or .txt."; bad.hidden = false; return; }
      $("open").close(); put(f, "", null); show(f, true);
    } }, h("h2", {}, "New file"), h("p", { class: "muted" }, "It is written to the design's folder when you save it."), h("label", {}, "Name", field), bad, h("div", { class: "acts" }, h("button", { class: "btn", type: "button", onclick: () => $("open").close() }, "Cancel"), h("button", { class: "btn main" }, "Add"))));
    $("open").showModal(); field.focus();
  }
  function help() {
    $("about").replaceChildren(h("div", { class: "help" }, h("h2", {}, "From Verilog to a layout"), h("p", {}, "A design is a folder of your own files. Each stage in the row takes it one step further, and says what it shows and what it doesn't."),
      h("p", { class: "muted" }, "Cycles are simulated. Area, speed and power from later stages are estimates for a named process. Nothing here is a measurement of a chip."),
      h("h3", {}, "Keys"), h("dl", {}, [["⌘S", "save this file"], ["⌘↵", "run the stage that is shown, after saving"], ["⌘K", "every command"], ["?", "this help"]].flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])),
      h("h3", {}, "From the terminal"), h("p", {}, h("code", {}, "python3 explorer.py chip")), h("p", { class: "muted" }, "It does the same on the same folders, with --json for data. docs/CHIP_SUITE.md has the rest.")));
    $("about").showModal();
  }
  for (const id of ["about", "open"]) $(id).addEventListener("click", (e) => { if (e.target === $(id)) $(id).close(); });
  const drop = async () => { if (!S.d.shipped && leave()) { try { await call("forget", { design: S.d.key }); await list(); await choose(S.designs[0].key); } catch (e) { note(e.message, true); } } };
  const commands = () => [["Save this file", () => save(), "⌘S"], ...S.stages.filter((s) => s.ready).map((s) => [`Run ${s.title}`, () => { stage(s.id); run(s.id); }, s.id === now().id ? "⌘↵" : ""]), ...all().map((s) => [`Show ${s.title}`, () => stage(s.id)]), ["New or open a design", dialog], ["New file", newFile],
    ...(S.d?.shipped ? [] : [["Take this design off the list (its files stay)", drop]]), ...S.designs.map((d) => [`Design: ${d.title}`, () => leave() && another(d.key)]), ...(S.d?.files || []).map((f) => [`File: ${f.name}`, () => show(f.name, true)]),
    ["Abacus: change a small accelerator's parameters", () => { location.href = "abacus.html"; }], ["Switch between light and dark", KX.flip], ["Help", help, "?"]];
  const palette = KX.palette(commands);
  $("run").onclick = () => run(); $("stop").onclick = () => S.jobs[now().id] && call("stop", { job: S.jobs[now().id].job }); $("save").onclick = saveAll; $("more").onclick = dialog; $("newfile").onclick = newFile; $("help").onclick = help; $("commands").onclick = palette;
  $("pick").onchange = () => { if (leave()) another($("pick").value); else $("pick").value = S.d.key; };
  KX.keys({ "mod+s": () => save(), "mod+enter": () => run(), "mod+k": palette, "?": help, "shift+?": help });
  let part = store.get("suite.cols", 0.54);
  KX.splitter($("s1"), { get: () => part, set: (v) => { part = v; store.set("suite.cols", v); $("cols").style.setProperty("--a", v + "fr"); $("cols").style.setProperty("--b", 1 - v + "fr"); } });
  addEventListener("beforeunload", (e) => { if (unsaved().length) e.preventDefault(); });
  addEventListener("focus", refresh);
  addEventListener("hashchange", () => S.d && arrive());

  try {
    const [ed] = await Promise.all([KX.editor($("editor"), { onChange: () => S.d && S.file && (files(), marks()), onLine: () => {} }), list()]);
    S.ed = ed; S.marks = ed.createDecorationsCollection(); language();
  } catch (e) { return note(e.message || "The editor couldn't be loaded.", true); }
  const want = new URLSearchParams(location.hash.slice(1)), has = (k) => S.designs.some((d) => d.key === k);
  if (want.get("s")) S.stage = want.get("s");
  await choose(has(want.get("d")) ? want.get("d") : has(store.get("suite.design", "")) ? store.get("suite.design", "") : S.designs[0].key, want.get("f"));
  if (want.get("d") && !has(want.get("d"))) note("That design isn't on this computer's list. Open its folder.", true);
})();
