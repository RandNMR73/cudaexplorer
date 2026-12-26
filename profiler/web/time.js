/* time.js: programs recorded over time, version by version, and what changed between two of them. profile_time.py works everything out; this draws it. Nothing here starts a program. */
"use strict";
(async () => {
  const { $, h, call, tip, kind, store } = KX, { amount } = KXFlame;
  let S = null, P = null, by = store.get("time.by", "seconds"), a = "", b = "", seq = 0;
  const pct = (x) => (x > 0 && x < 0.001 ? "<0.1%" : (100 * x).toFixed(1) + "%");
  const base = (f) => String(f).split("/").pop();
  const day = (t) => new Date(t * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  const short = (v) => (!v ? "no version" : /^[0-9a-f]{40}/.test(v) ? v.slice(0, 7) + v.slice(40) : v);
  const count = (v) => { for (const [n, u] of [[1e12, "T"], [1e9, "G"], [1e6, "M"], [1e3, "k"]]) if (Math.abs(v) >= n) return +(v / n).toPrecision(4) + u; return String(Math.round(v)); };
  const value = (v, unit) => (v == null ? "–" : unit === "s" || unit === "seconds" ? (v ? amount(v, "s") : "0 s") : unit === "of the time" ? pct(v) : count(v) + (unit === "instructions" ? " instructions" : ""));
  const section = (title, ...rest) => h("section", { "aria-label": title }, h("h2", {}, title), ...rest);
  const table = (heads, rows, left) => h("div", { style: "overflow-x:auto" }, h("table", { class: "t" }, h("thead", {}, h("tr", {}, heads.map((x, i) => h("th", { class: left.includes(i) && "l" }, x)))), h("tbody", {}, rows.map((r) => h("tr", {}, r.map((x, i) => h("td", { class: left.includes(i) && "l" }, x == null ? "–" : x)))))));
  const failed = (e) => h("div", { class: "error" }, e.message);
  const live = h("div"), chart = h("div"), change = h("div", { "aria-live": "polite" }), top = h("div");

  /* ---- what is being recorded now */
  function going() {
    if (!S.recordings.length) return live.replaceChildren();
    live.replaceChildren(section("Being recorded now", ...S.recordings.map((r) => h("div", { class: "going" }, h("b", {}, r.program), h("span", { class: "muted" }, `${short(r.version)}, since ${day(r.since)}`),
      h("button", { class: "btn small", title: "The program itself goes on", onclick: async (e) => { e.target.disabled = true; try { await call("time_stop", { id: r.id }); S = await call("time_state"); going(); } catch (err) { live.append(failed(err)); } } }, "Stop recording"))),
      h("p", { class: "muted" }, "Stopping ends the recording. The program goes on.")));
  }

  /* ---- every run of every version */
  function draw() {
    const all = P.versions.filter((v) => v.points.some((p) => p[by]));
    const other = by === "seconds" ? "instructions" : "seconds";
    const pick = h("div", { class: "tools" }, [["seconds", "Time"], ["instructions", "Instructions"]].map(([k, t]) => h("button", { class: "btn", "aria-pressed": String(k === by), onclick: () => { by = k; store.set("time.by", k); draw(); chart.querySelector(`[aria-pressed="true"]`).focus(); } }, t)));
    const rows = table(["Version", "Runs", "Usual time", "Usual instructions", "Last run"], [...P.versions].reverse().map((v) => [h("span", { title: v.version }, short(v.version)), v.runs, value(v.seconds, "s"), v.instructions ? count(v.instructions) : "–", day(v.last)]), [0]);
    if (!all.length) {
      const why = P.versions.some((v) => v.points.some((p) => p[other])) ? `No run has its ${by === "seconds" ? "time" : "instructions"} counted.` : "These recordings are still going on, were stopped, or came from another profiler's files. None is a whole run, so there is no time per run to draw. The comparison below still shows where the time went.";
      return chart.replaceChildren(section(`Runs of ${P.program}`, pick, h("p", { class: "muted" }, why), rows));
    }
    const wide = Math.max(280, chart.clientWidth - 36 || 700), tall = 220, left = 64, right = 8, bottom = 22, vs = all.flatMap((v) => v.points.map((p) => p[by]).filter(Boolean));
    let low = Math.min(...vs), high = Math.max(...vs);
    const pad = (high - low || high * 0.02) * 0.08; low = Math.max(0, low - pad); high += pad;
    const raw = (high - low) / 4, ten = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 5, 10].map((k) => k * ten).find((k) => k >= raw);
    const y = (v) => 8 + (1 - (v - low) / (high - low)) * (tall - bottom - 8), room = (wide - left - right) / all.length, kids = [], digits = Math.max(2, Math.ceil(Math.log10(high / step)) + 1);
    const tick = (v) => { const [n, u] = by === "seconds" ? (high >= 1 ? [1, "s"] : high >= 1e-3 ? [1e-3, "ms"] : [1e-6, "µs"]) : high >= 1e9 ? [1e9, "G"] : high >= 1e6 ? [1e6, "M"] : high >= 1e3 ? [1e3, "k"] : [1, ""]; return `${+(v / n).toPrecision(Math.min(digits, 12))} ${u}`; };
    for (let v = Math.ceil(low / step) * step; v <= high; v += step) kids.push(h("line", { x1: left, x2: wide - right, y1: y(v), y2: y(v), class: "g" }), h("text", { x: left - 8, y: y(v) + 4, "text-anchor": "end" }, tick(v)));
    const letters = Math.floor(room / 6.6), every = Math.ceil(46 / room);
    all.forEach((v, i) => {
      const x0 = left + i * room, mid = x0 + room / 2, got = v.points.filter((p) => p[by]), span = Math.min(room - 14, 90), on = v.version === a || v.version === b;
      const said = `${short(v.version)}: usually ${value(v[by], by)} over ${got.length} ${got.length === 1 ? "run" : "runs"}, from ${value(Math.min(...got.map((p) => p[by])), by)} to ${value(Math.max(...got.map((p) => p[by])), by)}. Last ${day(v.last)}`;
      const choose = () => { if (!v.version) return; b = v.version; a = P.versions.filter((q) => q.version && q.last <= v.last && q.version !== b).pop()?.version || a; ask(); chart.querySelector(`[data-i="${i}"]`)?.focus(); };
      kids.push(h("g", { class: "col" + (on ? " on" : ""), "data-i": i, role: "button", tabindex: 0, "aria-label": said + ". Compare it with the version before", onclick: choose, onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); choose(); } }, onmousemove: (e) => tip(e, said), onmouseleave: () => tip() },
        h("rect", { x: x0 + 1, y: 2, width: Math.max(1, room - 2), height: tall - 4, rx: 4 }), got.map((p, k) => h("circle", { cx: got.length > 1 ? mid - span / 2 + span * k / (got.length - 1) : mid, cy: y(p[by]), r: 4 })),
        h("line", { class: "mid", x1: mid - Math.max(5, span / 2), x2: mid + Math.max(5, span / 2), y1: y(v[by]), y2: y(v[by]) }),
        i % every && !on ? null : h("text", { x: mid, y: tall - 7, "text-anchor": "middle", class: on ? "on" : "" }, letters < short(v.version).length && every === 1 ? short(v.version).slice(0, Math.max(3, letters)) : short(v.version).slice(0, 12))));
    });
    chart.replaceChildren(section(`Runs of ${P.program}`, pick, h("p", { class: "muted" }, kind("measured"), ` Each dot is one run, each line the middle of a version's runs, the oldest version left. ${low > 0 ? "The scale doesn't start at zero. " : ""}Choose a version to compare it with the one before.${P.more ? ` ${P.more} older versions aren't drawn.` : ""}`),
      h("div", { class: "runs" }, h("svg", { viewBox: `0 0 ${wide} ${tall}`, height: tall, role: "group", "aria-label": `Runs of ${P.program} by version` }, kids)), h("details", {}, h("summary", {}, "The same as a table"), rows)));
  }

  /* ---- what changed between two */
  const TIMES = [["..1d", "Before the last 24 hours"], ["1d..", "The last 24 hours"], ["..7d", "Before the last 7 days"], ["7d..", "The last 7 days"]];
  function choice(label, now, set) {
    const named = P.versions.filter((v) => v.version).reverse();
    return h("label", {}, label, h("select", { class: "field", onchange: (e) => { set(e.target.value); ask(); } }, h("optgroup", { label: "Versions" }, named.map((v) => h("option", { value: v.version, selected: v.version === now }, short(v.version)))), h("optgroup", { label: "Times" }, TIMES.map(([v, t]) => h("option", { value: v, selected: v === now }, t)))));
  }
  async function ask() {
    const mine = ++seq, tools = h("div", { class: "tools" }, choice("Before", a, (v) => { a = v; }), choice("After", b, (v) => { b = v; }));
    location.replace("#" + new URLSearchParams({ program: P.program, a, b }));
    draw(); most(mine);
    change.replaceChildren(section("What changed", tools, h("p", { class: "muted" }, "Comparing…")));
    $("busy").hidden = false;
    let d;
    try { d = await call("time_change", { program: P.program, a, b }); } catch (e) { if (mine === seq) { $("busy").hidden = true; change.replaceChildren(section("What changed", tools, h("p", { class: "muted" }, e.message))); } return; }
    if (mine !== seq) return;
    $("busy").hidden = true;
    const both = [["Time", d.time], ["Instructions", d.work]].filter(([, x]) => x).map(([n, x]) => [n, value(x.before, x.unit), value(x.after, x.unit), x.ratio?.value ? x.ratio.value.toPrecision(4) : "–", x.ratio?.low ? `${x.ratio.low.toPrecision(4)} to ${x.ratio.high.toPrecision(4)}` : "too few runs", kind(x.source)]);
    const sure = d.functions.filter((f) => f.sure), shown = sure.length ? sure : Math.min(...d.runs) < 3 ? d.functions : [];
    const files = d.functions.map((f) => [f.name, f.lines[0] && f.file ? `${base(f.file)}:${f.lines[0].line}` : base(f.file || ""), value(f.before, f.unit), value(f.after, f.unit), `${f.of_all > 0 ? "+" : "−"}${pct(Math.abs(f.of_all))}`]);
    change.replaceChildren(section("What changed", tools, h("p", { class: "verdict" }, d.said), h("p", { class: "muted" }, `${d.runs[0]} runs or hours before, ${d.runs[1]} after, ${d.turns ? "taken in turns" : "from different moments"}.`),
      both.length ? table(["", "Before", "After", "Ratio", "Between", "Source"], both, [0, 5]) : null,
      shown.length ? [h("h3", {}, sure.length ? d.verdict === "can't tell" ? "Functions that changed" : "Functions that explain it" : "Largest differences, not certain"), table(["Function", "Where", "Before", "After", "Of everything"], files.filter((_, i) => shown.includes(d.functions[i])), [0, 1])] : d.functions.length ? h("p", { class: "muted" }, "No single function's change stands out from the noise.") : null,
      d.commits?.likely.length ? [h("h3", {}, "Commits that touched it"), h("ul", { class: "notes" }, d.commits.likely.map((c) => h("li", {}, h("code", {}, c.commit.slice(0, 10)), ` ${c.subject} (${c.source})`)))] : null,
      d.notes.length || d.conditions.length ? h("ul", { class: "notes" }, [...d.notes, ...d.conditions.map((c) => `Spoils the times: ${c}.`)].map((n) => h("li", {}, n))) : null));
    if (d.paths) change.append(KXFlame.make("over time", { given: { title: "What changed, by path of calls", difference: d.paths, note: "The grey boxes changed less than chance in the samples allows. How much two runs of the same version differ isn't in that, so trust the verdict above first." + (/\.\./.test(a + b) ? " Older paths are kept by the hour or day, so a path near the edge of a time can count on both sides." : "") } }));
  }

  /* ---- where the time goes in the later version */
  async function most(mine) {
    if (/\.\./.test(b) || !b) return top.replaceChildren();
    try {
      const got = await call("time_top", { program: P.program, version: b });
      if (mine === seq) top.replaceChildren(section(`Where the time goes in ${short(b)}`, h("p", { class: "muted" }, kind("sampled"), " Share of the processor time of all its runs."), table(["Function", "Itself", "With what it calls", "File"], got.functions.map((f) => [f.name, pct(f.own), pct(f.all), f.file ? base(f.file) : "–"]), [0, 3])));
    } catch (e) { if (mine === seq) top.replaceChildren(failed(e)); }
  }

  async function open(name, want = {}) {
    P = await call("time_program", { program: name });
    const named = P.versions.filter((v) => v.version).map((v) => v.version);
    b = want.b || named[named.length - 1] || "1d.."; a = want.a || named[named.indexOf(b) - 1] || (named.length > 1 ? named[named.length - 2] : "..1d");
    $("program").value = name;
    if (named.length < 2 && !want.a) {
      seq++; draw(); b = named[0] || ""; most(seq);
      return change.replaceChildren(section("What changed", h("p", { class: "muted" }, "There is one version so far. Record a later one and the two are compared here. To compare times instead: "), h("div", { class: "tools" }, h("button", { class: "btn", onclick: () => { a = "..1d"; b = "1d.."; ask(); } }, "The last 24 hours with before"))));
    }
    await ask();
  }

  KX.theme();
  $("program").onchange = (e) => open(e.target.value).catch((x) => change.replaceChildren(failed(x)));
  let was = 0;
  new ResizeObserver(() => { if (P && Math.abs(chart.clientWidth - was) > 1) { was = chart.clientWidth; draw(); } }).observe($("answer"));
  try {
    S = await call("time_state");
    if (!S.programs.length) {
      $("answer").replaceChildren(live, h("div", { class: "empty" }, h("b", {}, "Nothing recorded yet"), "Record a program in the terminal. It runs as usual, with a light recorder in it, and this page then shows each version's runs and what changed between them.", h("pre", { class: "exact", style: "margin:10px 0" }, S.start), "Everything stays on this computer."));
      return going();
    }
    $("program").hidden = false;
    $("program").replaceChildren(...S.programs.map((p) => h("option", { value: p.program }, `${p.program}, ${p.runs} ${p.runs === 1 ? "run" : "runs"}`)));
    $("answer").replaceChildren(live, chart, change, top, h("section", {}, h("p", { class: "muted" }, `The history takes ${(S.size / 2 ** 20).toFixed(1)} MB of at most ${(S.limit / 2 ** 20).toFixed(0)} MB, all on this computer. The oldest detail is thinned first.`)));
    going();
    const asked = Object.fromEntries(new URLSearchParams(location.hash.slice(1)));
    await open(S.programs.some((p) => p.program === asked.program) ? asked.program : S.programs[0].program, asked);
  } catch (e) { $("answer").replaceChildren(failed(e)); }
})();
