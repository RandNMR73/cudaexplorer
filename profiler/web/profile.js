/* profile.js: one saved answer of `why`, from its largest bottleneck down to a line, and the form that runs a program. Everything is worked out by profile_view.py;
   this file only draws it. Nothing here starts a program but the click on Run in run(): no address, no saved answer and no key of the keyboard does. */
"use strict";
(async () => {
  const { $, h, call, store, tip, kind } = KX;
  const COLOUR = { compute: 0, system: 1, network: 2, storage: 3, sync: 4, timers: 5, launch: 6, overhead: 7, ours: 8, waiting: 9 };
  const TIMER = /^(a timer(?! that)|sleeping|waiting until a time)/;
  let S = null, A = null, back = null, picked = null, step = -1, view = [0, 1], shown = null, tab = "cause", wanted = 0, colours = {};
  const name = (f) => String(f).split("/").pop();
  const at = (x) => `${name(x.file)}:${x.line}`;
  const pct = (x) => (x == null ? "–" : x > 0 && x < 0.005 ? "<1%" : Math.round(100 * x) + "%");
  const count = (x) => (x == null ? "–" : x.toLocaleString("en-US"));
  const time = (s) => { if (s == null) return "–"; if (Math.abs(s) < 1e-12) return "0 ns"; for (const [u, by] of [["s", 1], ["ms", 1e3], ["µs", 1e6]]) if (s * by >= 1) return +(s * by).toPrecision(3) + " " + u; return +(s * 1e9).toPrecision(3) + " ns"; };
  const bytes = (v) => { for (const [u, by] of [["GiB", 2 ** 30], ["MiB", 2 ** 20], ["KiB", 1024]]) if (Math.abs(v) >= by) return +(v / by).toPrecision(3) + " " + u; return Math.round(v) + " B"; };
  const cost = (v, unit) => (unit === "s" || unit === "seconds" ? time(v) : unit === "B" ? bytes(v) : unit === "B/s" ? +(v / 1e9).toPrecision(3) + " GB/s" : unit === "%" ? +v.toPrecision(3) + "%" : `${v >= 1000 ? Math.round(v).toLocaleString("en-US") : +v.toPrecision(3)} ${unit}`);
  const money = cost;
  const held = () => A.metric.unit === "B";                      // a recording of memory: it says nothing about time
  const share = (x) => (A.metric.unit === "s" || A.metric.unit === "seconds" ? time(x * A.metric.value) : cost(x * A.metric.value, A.metric.unit));
  const when = (t) => new Date(t * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  const range = (p) => { const s = (v) => pct(Math.abs(1 - v)); return p.high > 1 ? `between ${s(p.low)} faster and ${s(p.high)} slower` : p.low === p.high ? s(p.low) + " less time" : `${s(p.high)} to ${s(p.low)} less time`; };
  const gain = (a) => (a.at_most ? `Saves at most ${pct(a.at_most.saves)}.` : a.predicted ? `Predicted: ${range(a.predicted)}. Not tried.` : "How much that saves isn't predicted.");
  const place = (x, label) => (x && x.file && x.line ? h("button", { class: "link", title: x.file, onclick: (e) => { e.stopPropagation(); source(x.file, x.line); } }, label || at(x)) : null);
  const section = (title, more, ...rest) => h("section", { "aria-label": title }, h("h2", {}, title, more && h("span", { class: "muted" }, "  " + more)), ...rest);
  const table = (heads, rows, left = [0], cls = "") => h("div", { style: "overflow-x:auto" }, h("table", { class: "t " + cls }, h("thead", {}, h("tr", {}, heads.map((x, i) => h("th", { class: left.includes(i) && "l" }, x)))),
    h("tbody", {}, rows.map((r) => h("tr", {}, r.map((x, i) => h("td", { class: left.includes(i) && "l" }, x == null ? "–" : x)))))));
  const rowkeys = (go) => ({ tabindex: 0, onclick: go, onkeydown: (e) => { if ((e.key === "Enter" || e.key === " ") && e.target === e.currentTarget) { e.preventDefault(); go(); } } });
  const unknown = (text) => h("p", { class: "muted" }, text);

  const group = (id) => A.groups.find((g) => g.id === id);
  const paint = (id) => (id === "unexplained" ? null : `var(--c${colours[id] ?? 8})`);
  const swatch = (id) => h("i", { class: "sw" + (id === "unexplained" ? " none" : ""), style: paint(id) && `background:${paint(id)}` });
  const groupOf = (s) => (s.cause == null ? "running" : s.cause === "waiting" && TIMER.test(s.name) ? "timers" : s.cause === "overhead" && s.name === "this profiler" ? "ours" : s.cause);

  /* ---------------- the answer, from the top down */
  function first() {
    const f = A.first, m = A.metric;
    const spread = m.low !== m.high ? `, ${cost(m.low, m.unit)} to ${cost(m.high, m.unit)}` : "";
    const facts = [];
    const whose = A.program ? "the program's own time" : "the time";
    if (f) {
      facts.push(["Biggest", h("span", {}, h("b", {}, f.name), `, ${pct(f.share)} of ${whose} `, kind(f.source))], ["Where", f.file ? h("span", {}, place(f), " ", slow(f)) : "Not known: no line stands out in this answer."], ["Why", f.why],
        ["Fixing it could save", h("span", {}, h("b", {}, `at most ${pct(f.most.saves)}`), `, which leaves ${cost(f.most.cost, f.most.unit)}. ${f.most.saves > f.share + .005 ? `It takes ${pct(f.share)} itself; more is possible only if the change makes the rest quicker too.` : "That is all the time it takes; a real fix saves less."}`)],
        ["What to try", f.tip ? h("span", {}, told(f.tip.try), " ", h("span", { class: "muted" }, gain(f.tip))) : "Not known: this answer has no advice for it."]);
    } else if (!held()) facts.push(["Biggest", "Not known: more is unexplained than any one cause explains."]);
    facts.push(["Total", h("span", {}, h("b", {}, cost(m.value, m.unit)), ` ${m.name}${spread}, ${m.samples} ${m.samples === 1 ? "run" : "samples"} `, kind(m.source), A.own.value < m.value ? h("span", {}, ` About ${cost(A.own.value, A.own.unit)} without this profiler `, kind(A.own.source)) : null)],
      ["Least possible", A.limits.length ? A.limits.slice(0, 1).map((l) => `${cost(l.value, l.unit)} for ${l.of}${l.gap ? `, so this takes ${l.gap < 1.1 ? "about that" : +l.gap.toPrecision(2) + " times as long"}` : ""}. Set by ${l.reason} (${l.source})${l.why ? `. ${l.why}` : ""}`) : "Not known for this work."]);
    if (A.memory) facts.push(["Memory", h("span", {}, h("b", {}, KXFlame.amount(A.memory.peak, "B")), ` at the peak, ${time(A.memory.at)} after the start `, kind(A.memory.source), A.memory.lines[0] && A.memory.lines[0].share >= .1 ? h("span", {}, " Most of it from ", place(A.memory.lines[0]), `, ${KXFlame.amount(A.memory.lines[0].amount, "B")}.`) : ".", " ", h("span", { class: "muted" }, A.memory.why))]);
    if (A.energy && !held()) facts.push(["Energy", energy()]);
    return h("section", { "aria-label": "The biggest bottleneck" }, back ? h("p", { style: "margin-bottom:8px" }, h("button", { class: "link", onclick: () => open(back.id) }, `Back to ${back.title}`)) : null, A.flags.map((x) => h("p", { class: "warnline" }, x)),
      h("p", { class: "what" }, `${A.title} on ${A.target.name}, ${when(A.when)}`),
      h("p", { class: "lead" }, rich(A.answer)),
      A.busy ? h("p", { class: "warnline", style: "margin:8px 0 0" }, A.busy) : null,
      h("dl", { class: "facts" }, facts.flatMap(([a, b]) => [h("dt", {}, a), h("dd", {}, b)])),
      A.caveats.length ? h("ul", { class: "notes", "aria-label": "Keep in mind" }, A.caveats.map((c) => h("li", {}, rich(c)))) : null);
  }
  const joules = (v) => { if (v == null) return "Not known"; if (!v) return "0 J"; for (const [u, by] of [["J", 1], ["mJ", 1e3], ["µJ", 1e6]]) if (v * by >= 1) return +(v * by).toPrecision(3) + " " + u; return +(v * 1e9).toPrecision(3) + " nJ"; };
  const sure = (k) => (k === "estimate" ? "maker's estimate" : k || "–");
  function energy() {
    const e = A.energy, w = e.watts && e.watts.average;
    return e.joules == null ? e.said[0] : h("span", {}, h("b", {}, joules(e.joules)), w == null ? "" : `, ${+w.toPrecision(3)} W on average`, e.watts && e.watts.peak != null ? `, ${+e.watts.peak.toPrecision(3)} W at most` : "", h("span", { class: "muted" }, ` (${sure(e.kind)})`));
  }
  function power() {
    const e = A.energy;
    if (!e) return section("Where the energy went", "", unknown("Not known: this answer has no energy in it."));
    return section("Where the energy went", e.joules == null ? "" : `adds up to ${joules(e.joules)}`,
      e.causes.length ? table(["Cause", "Of the energy", "Of the time", "Energy", "Kind"], e.causes.map((c) => [c.label, pct(c.share), c.time == null ? "–" : pct(c.time), joules(c.joules), sure(c.kind)]), [0, 4]) : null,
      e.lines.length ? [h("h3", { style: "margin-top:12px" }, "Lines"), table(["Line", "Of the energy", "Of the time", "Energy", "Kind"], e.lines.map((l) => [place(l), pct(l.share), pct(l.time), joules(l.joules), sure(l.kind)]), [0, 4])] : null,
      h("ul", { class: "notes" }, (e.joules == null ? e.said : e.said.slice(1)).map((t) => h("li", {}, t))));
  }

  function since() {
    const c = A.since;
    if (!c) return section("Since the run before", "", unknown("This is the first answer about it here. After a change, run it again and this says what moved."));
    return section(c.possible && !c.same ? "Since the version before" : "Since the run before", c.possible ? `${c.runs[0]} ${c.runs[0] === 1 ? "run" : "runs"} of it, ${c.runs[1]} of this one` : "", changed(c, true));
  }
  function changed(c, short) {
    if (!c.possible) return h("p", {}, "Can't be compared. " + c.why);
    const word = { faster: "Faster", slower: "Slower", unclear: "No clear difference", same: "The same code", unknown: "Not known yet" }[c.verdict];
    const moved = c.causes.filter((x) => x.before || x.after).slice(0, short ? 4 : 30);
    return h("div", {}, h("div", { class: "since" }, h("b", { class: c.verdict }, word), h("span", {}, `${cost(c.before.value, c.before.unit)} before, ${cost(c.after.value, c.after.unit)} now${c.ratio ? `, ${+c.ratio.toPrecision(3)} times the cost` : ""}`),
      short && h("button", { class: "link", onclick: () => open(c.a) }, "Open the one before")), h("p", { class: "muted", style: "margin:3px 0 8px" }, c.said),
      c.energy && c.energy.ratio ? h("p", { style: "margin:0 0 8px" }, `Energy: ${joules(c.energy.before.value)} before, ${joules(c.energy.after.value)} now, ${+c.energy.ratio.value.toPrecision(3)} times as much. `, h("span", { class: "muted" }, c.energy.why)) : null,
      c.energy && c.energy.warning ? h("p", { class: "warnline" }, c.energy.warning) : null,
      held() ? null : table(["What moved most", "Before", "After", "Change"], moved.map((x) => [x.label, cost(x.before, c.before.unit), cost(x.after, c.after.unit), (x.after >= x.before ? "+" : "−") + cost(Math.abs(x.after - x.before), c.after.unit)])),
      short ? null : h("ul", { class: "notes" }, c.notes.map((n) => h("li", {}, n))));
  }

  /* What a recording holds beside its causes: what the accelerator did, what its counters said and what was followed over time. */
  function recorded() {
    const did = [...(A.device_time || [])].sort((a, b) => b.share - a.share), counted = A.counters || [], followed = A.series || [], most = 40;
    const more = (rows) => (rows.length > most ? unknown(`And ${count(rows.length - most)} more, in the answer as data: add --json in a terminal.`) : null);
    return [did.length ? section("What the accelerator did", "adds up to 100% of the run", table(["Doing", "Share", "Kind"], did.map((r) => [r.name, pct(r.share), kind(r.source)]), [0, 2])) : "",
      counted.length ? section("Counters", "each with what it was worked out from", table(["Number", "Of", "Value", "From", "Kind"], counted.slice(0, most).map((r) => [r.name, r.of, cost(r.value, r.unit), r.said.replaceAll("`", ""), kind(r.source)]), [0, 1, 3, 4], "said"), more(counted)) : "",
      followed.length ? section("Over time", "the least, average and most of each", table(["Number", "Least", "Average", "Most", "Readings", "Kind"], followed.slice(0, most).map((r) => [r.name, cost(r.least, r.unit), cost(r.mean, r.unit), cost(r.most, r.unit), count(r.count), kind(r.source)]), [0, 5]), more(followed)) : ""];
  }

  function whole() {
    if (held()) return "";
    const go = (g) => () => { picked = g.id; tabs("cause"); draw(); };
    return section("Where all the time went", `adds up to 100% of ${cost(A.metric.value, A.metric.unit)}` + (A.program ? ". Of the watched run, this profiler included" : ""),
      h("div", { class: "whole" }, A.groups.filter((g) => g.share > 0).map((g) => h("button", { class: g.id === "unexplained" ? "none" : "", style: `flex:${g.share} 1 0;${paint(g.id) ? "background:" + paint(g.id) : ""}`, "aria-label": `${g.label}, ${pct(g.share)}`,
        onclick: go(g), onmousemove: (e) => tip(e, `${g.label}: ${pct(g.share)}, ${share(g.share)}`), onmouseleave: () => tip() }))),
      h("table", { class: "t" }, h("thead", {}, h("tr", {}, h("th", { class: "l" }, "Cause"), h("th", {}, "Share"), h("th", {}, "Time"), h("th", { class: "l why" }, "What was seen"), h("th", { class: "l" }, "Kind"))),
        h("tbody", {}, A.groups.map((g) => h("tr", { class: (g.id === picked ? "on" : "") + (g.share || g.id === "unexplained" ? "" : " zero"), ...rowkeys(go(g)) }, h("td", { class: "l" }, swatch(g.id), g.label), h("td", {}, g.known ? pct(g.share) : "Not known"),
          h("td", {}, g.known ? share(g.share) : "–"), h("td", { class: "l why" }, g.evidence), h("td", { class: "l" }, g.source ? kind(g.source) : "–"))))),
      A.absent.length ? h("p", { class: "muted", style: "margin-top:8px" }, `Not known here: ${A.absent.join(", ").toLowerCase()}. This answer isn't about a whole program, so it doesn't look at what one waits for.`) : null);
  }

  /* ---------------- the path over time */
  const LABEL = 215, ROW = 24;
  function path() {
    const p = A.path;
    if (!p.steps.length) return section("The path through the run", "", unknown(p.why));
    const host = h("div", { id: "lanes" }), said = h("div", { class: "step", "aria-live": "polite" });
    const zoom = (f) => { const s = p.steps[step], mid = s ? (s.start + s.end) / 2 / p.length : (view[0] + view[1]) / 2, w = Math.min(1, (view[1] - view[0]) * f), a = Math.max(0, Math.min(1 - w, mid - w / 2)); view = [a, a + w]; lanes(host); };
    const go = (i) => { step = Math.max(0, Math.min(p.steps.length - 1, i)); const s = p.steps[step], a = s.start / p.length, b = s.end / p.length; if (b < view[0] || a > view[1]) { const w = view[1] - view[0], c = Math.max(0, Math.min(1 - w, a - w / 3)); view = [c, c + w]; } lanes(host); tell(said); };
    path.go = go;
    lanes.host = host;
    const longest = p.steps.reduce((b, s, i) => (s.cause != null && (b < 0 || s.end - s.start > p.steps[b].end - p.steps[b].start) ? i : b), -1);
    if (step < 0 && p.known) step = longest;
    requestAnimationFrame(() => { lanes(host); });
    tell(said);
    return section(p.known ? "What the run waited for, moment by moment" : "What each part did", p.known ? `the pieces follow one another and cover ${pct(p.covered)} of the run` : "", p.why ? h("p", { class: "muted", style: "margin-bottom:6px" }, p.why) : null,
      h("div", { class: "tools" }, h("button", { class: "btn", onclick: () => { view = [0, 1]; lanes(host); } }, "Whole run"), h("button", { class: "btn", "aria-label": "Zoom out", onclick: () => zoom(2) }, "−"), h("button", { class: "btn", "aria-label": "Zoom in", onclick: () => zoom(0.5) }, "+"),
        h("button", { class: "btn", onclick: () => go(step - 1) }, "Piece before"), h("button", { class: "btn", onclick: () => go(step + 1) }, "Piece after"), longest >= 0 && h("button", { class: "btn", onclick: () => go(longest) }, "Longest wait")),
      host, said, p.known && p.others ? h("p", { class: "muted", style: "margin-top:8px" }, `${p.others} other ${p.others === 1 ? "part" : "threads and processes"} never held the run up. `, h("button", { class: "link", onclick: () => tabs("units") }, "See them all")) : null);
  }
  /* What tells two rows apart comes first: "main thread, Python 52014", and the end is cut, not the start. The whole name is its tooltip. */
  const short = (l, room) => { const s = l.parent && l.unit.startsWith(l.parent + " ") ? `${l.unit.slice(l.parent.length + 1)}, ${l.parent}` : l.unit; return s.length > room ? s.slice(0, Math.floor(room) - 1) + "…" : s; };
  function lanes(host) {
    const p = A.path, w = Math.max(320, host.clientWidth || 700), left = Math.min(LABEL, w * .3), wide = w - left - 6, most = p.lanes.slice(0, 40);
    const x = (t) => left + ((t / p.length - view[0]) / (view[1] - view[0])) * wide, y = new Map(most.map((l, i) => [l.unit, 20 + i * ROW]));
    const kids = [];
    for (let i = 0; i <= 4; i++) { const t = (view[0] + (view[1] - view[0]) * i / 4) * p.length, a = x(t); kids.push(h("line", { x1: a, x2: a, y1: 16, y2: 20 + most.length * ROW }), h("text", { class: "m", x: a, y: 11, "text-anchor": i === 4 ? "end" : i ? "middle" : "start" }, time(t))); }
    most.forEach((l) => { const t = h("text", { x: 0, y: y.get(l.unit) + 15 }, short(l, left / 6)); t.append(h("title", {}, `${l.unit}, ${l.kind}`)); kids.push(t); });
    let last = null;
    p.steps.forEach((s, i) => {
      if (s.end / p.length < view[0] || s.start / p.length > view[1] || !y.has(s.unit)) { last = null; return; }
      const a = Math.max(left, x(s.start)), b = Math.min(w - 6, x(s.end)), top = y.get(s.unit), g = groupOf(s);
      if (p.known && last && last !== s.unit && y.has(last)) kids.push(h("line", { class: "hand", x1: a, x2: a, y1: Math.min(y.get(last), top) + 10, y2: Math.max(y.get(last), top) + 10 }));
      last = s.unit;
      kids.push(h("rect", { class: "s" + (i === step ? " on" : ""), x: a, y: top + (g === "running" ? 5 : 2), width: Math.max(1.5, b - a - .5), height: g === "running" ? 10 : 16, rx: 2, fill: g === "running" ? "var(--c0)" : paint(g), opacity: g === "running" ? .55 : 1, onclick: () => path.go(i),
        onmousemove: (e) => tip(e, `${s.cause == null && s.name === "running" ? "Running" : s.name}, ${time(s.end - s.start)}`), onmouseleave: () => tip() }));
    });
    const tall = 24 + most.length * ROW;
    host.replaceChildren(h("svg", { viewBox: `0 0 ${w} ${tall}`, height: tall, role: "img", "aria-label": `${p.steps.length} pieces on ${p.lanes.length} rows. Use the buttons above to step through them.` }, kids));
    if (p.lanes.length > most.length) host.append(h("p", { class: "muted" }, `The first ${most.length} of ${p.lanes.length} rows are drawn.`));
  }
  function tell(box) {
    const p = A.path, s = p.steps[step];
    if (!s) return box.replaceChildren(unknown("Choose a piece to see who waited, for what, and who ended the wait."));
    const run = s.cause == null;
    box.replaceChildren(h("b", {}, `${s.unit}: ${s.name}`), h("div", { class: "muted" }, `${time(s.end - s.start)}, from ${time(s.start)} to ${time(s.end)} of the watched run `, kind(s.source)),
      !p.known ? null : h("div", {}, run ? "" : s.ended === "not known" ? "What ended the wait isn't known. " : `The wait was ended by ${s.ended}. `, s.by ? `${s.by} had held the run up until then and handed over to this one.` : ""));
  }

  let by = "time";
  function advice() {
    if (held()) return section("What to try", "", A.advice.length ? A.advice.map((a) => h("div", { class: "tip-row" }, h("div", {}, told(a.try)), h("div", { class: "muted" }, a.why))) : unknown("Not known: this answer has no advice."));
    const can = A.energy && A.energy.next.length, joule = can && by === "energy", from = joule ? A.energy : A;
    const cost = (v, unit) => (unit === "J" ? joules(v) : money(v, unit));
    return section("What to do next, in order", joule ? "parts of its energy" : A.program ? "parts of the program's own time, without this profiler's" : "",
      can ? h("div", { class: "row", role: "group", "aria-label": "Rank by", style: "margin-bottom:8px" }, ["time", "energy"].map((x) => h("button", { class: "btn", "aria-pressed": String(x === by), onclick: () => { by = x; draw(); } }, `By ${x}`))) : null,
      from.next.slice(0, 8).map((n) => h("div", { class: "tip-row" }, h("b", {}, n.name || S.labels[n.id] || "Unexplained"), ` can save at most ${pct(n.at_most.saves)}, down to ${cost(n.at_most.cost, n.at_most.unit)}${n.at_most.saves > n.alone + .005 ? `. It takes ${pct(n.alone)} itself; the rest would have to become quicker with it` : ""}`,
        n.where.length ? h("div", {}, n.where.slice(0, 3).flatMap((w) => [place(w), " ", slow(w), "  "])) : null, n.id === "unexplained" ? h("div", { class: "muted" }, n.evidence) : null,
        n.advice.map((a) => h("div", {}, told(a.try), h("div", { class: "muted" }, a.about ? `About ${a.about}. ` : "", gain(a), a.at_most || !a.why ? "" : " " + a.why))), n.tried.map((t) => h("div", { class: "muted" }, `Tried: ${t.note} (${t.verdict})`)))),
      A.memory && A.memory.advice.length && A.memory.problem ? h("div", { class: "tip-row" }, h("b", {}, "Memory"), h("div", {}, A.memory.why), A.memory.advice.map((a) => h("div", {}, a.try + ". ", h("span", { class: "muted" }, `Saves at most ${KXFlame.amount(a.at_most, "B")}.`)))) : null,
      from.aside.map((x) => h("p", { class: "muted", style: "margin-top:8px" }, x.said)));
  }

  function attempts() {
    if (!A.goals.length) return section("What was tried", "", unknown("Nothing is recorded for this one. Attempts, with whether the results were still right, will be listed here, the failed ones too."));
    return section("What was tried", "", A.goals.map((g) => h("div", {}, h("p", {}, `${g.note || g.id}. ${g.stop ? g.stop.said : ""}`), table(["Attempt", "Verdict", "Cost", "Instructions", "Results", "Why"], g.attempts.map((x) => [x.note || String(x.n), x.verdict,
      x.ratio ? `${+x.ratio.value.toPrecision(3)}×` : "–", x.instructions ? `${+x.instructions.ratio.toPrecision(3)}×${x.instructions.clear ? "" : ", the same"}` : "–", x.check.passed == null ? "Not checked" : x.check.passed ? "Right" : "Wrong", x.why]), [0, 1, 4, 5], "words"))));
  }

  /* The flame graph is made once for an answer, so that drawing the rest again keeps where it was zoomed. */
  function memory() {
    if (!A.program && !A.flame) return "";
    if (!A.flame) return section("Memory and time by path of calls", "", unknown("Not known in this answer: it is from before the profiler kept paths of calls, or from hardware that doesn't. Run it again to have them."));
    return A.graph ||= KXFlame.make(A.id, { held: A.held, others: A.flames, source, when });
  }

  /* ---------------- the right side */
  function cause() {
    if (held()) return [h("h3", {}, "Memory, not time"), unknown("This recording says who held memory and nothing about where time went. The graph on the left has every path of calls that held some.")];
    const g = group(picked);
    if (!g) return unknown("Choose a cause on the left.");
    const calls = (A.operations || []).filter((o) => o.cause === g.cause && (g.id === "timers") === (o.cause === "waiting" && TIMER.test(o.name)));
    const lines = g.id === "timers" || g.id === "ours" ? null : A.lines.map((l) => ({ ...l, part: l.share * l.causes.filter((c) => c.id === g.cause).reduce((a, c) => a + c.share, 0) })).filter((l) => l.part > 0).sort((a, b) => b.part - a.part);
    const why = A.program ? "" : "This answer doesn't split it further.";
    return [h("h3", {}, swatch(g.id), `${g.label}, ${g.known ? pct(g.share) : "not known"}`), h("p", {}, g.evidence),
      g.parts.length ? [h("h3", {}, "Made of"), table(["Part", "Share", "Time", "Largest at", "Kind"], [...g.parts.map((p) => [p.name, pct(p.share), share(p.share), place(p) || "–", kind(p.source)]), ...(g.rest ? [["Smaller parts, not named here", pct(g.rest), share(g.rest), "–", "–"]] : [])], [0, 3, 4])] : why && g.cause && unknown(why),
      calls.length ? [h("h3", {}, "Calls"), h("p", { class: "muted" }, "Held up is the part of the run nothing else moved forward in. It can be less than the calls took."), table(["Call", "Held up", "Count", "Usual", "Longest", "Line"], calls.map((o) => [`${o.name}${o.with ? " " + o.with : ""}${o.failed ? ` (${count(o.failed)} failed)` : ""}`,
        o.blocking == null ? "Not known" : pct(o.blocking), count(o.count), time(o.seconds.median), time(o.seconds.longest), place(o) || "Not known"]), [0, 5])] : A.program && g.cause ? unknown("No single calls were recorded for this cause.") : null,
      lines && lines.length ? [h("h3", {}, "Lines"), table(["Line", "Share", "Time", "Kind"], lines.map((l) => [h("span", {}, place(l), " ", slow(l)), pct(l.part), share(l.part), kind(l.source)]), [0, 3])] : g.cause && lines ? unknown("No line is known for this cause.") : null,
      g.id === "unexplained" && g.share ? unknown("The notes on the left say what this answer couldn't see.") : null, h("h3", {}, "Look closer"), elsewhere(g)];
  }
  const told = (t) => rich(A.deeper.length ? t.replace(/\. Why that line is slow: `?python3 .*$/, ".") : t);          // the button beside the line does it
  /* A command in a text stands between backticks: on a line of its own here, to copy whole. */
  const rich = (t) => t.split(/`((?:python3|cd) [^`]+)`/).map((x, i) => (i % 2 ? h("code", { class: "exact", style: "display:block;margin:6px 0" }, x) : x));
  /* The step from which line to why: one click opens the form, a second one there starts it. */
  const slow = (x) => (A.deeper.some((d) => d.file === x.file && d.line === x.line) ? h("button", { class: "btn small", onclick: () => reason(x) }, "Why is this line slow?") : null);
  function elsewhere(g) {
    const n = g && g.cause && A.next.find((x) => x.id === g.cause), views = n ? n.closer : [];
    return h("div", {}, views.map((v) => h("div", { class: "tip-row" }, v.shows, h("div", { class: "muted" }, `${v.source[0].toUpperCase()}${v.source.slice(1)}. ${v.ask}`),
        v.opens ? h("div", { class: "row" }, h("button", { class: "btn", onclick: () => leave(v.opens) }, "Open it")) : v.command ? h("pre", { class: "exact", style: "margin-top:6px" }, v.command) : null)),
      !views.length && !A.links.length ? unknown("No closer view here says more about this cause.") : null, A.links.map((l) => (l.page ? h("div", { class: "row" }, h("button", { class: "btn", onclick: () => leave(l) }, l.title)) : h("p", { class: "muted" }, `${l.title}: not from here. ${l.why}`))));
  }
  async function leave(l) {
    try {
      if (l.page === "timeline") return void (location.href = "/timeline/#record=" + encodeURIComponent(l.record));
      const got = l.text != null ? l : await call("source", { id: A.id, file: l.file });
      if (got.changed && !confirm("The file has changed since this answer. Open it as it is now?")) return;
      const d = await call("draft", { source: got.text, name: name(l.file) });
      location.href = `/${l.page}/#` + new URLSearchParams({ d: d.id, ...(l.function ? { fn: l.function } : {}), ...(l.tab ? { tab: l.tab } : {}) });
    } catch (e) { fail(e); }
  }

  async function source(file, line) {
    shown = { file, line, wait: true };
    tabs("source");
    const seq = ++wanted;
    try { const got = await call("source", { id: A.id, file }); if (seq === wanted) shown = { ...got, named: file, line }; } catch (e) { if (seq === wanted) shown = { file, line, error: e.message }; }
    if (seq === wanted) { side(); $("out").querySelector(".at")?.scrollIntoView({ block: "center" }); }
  }
  function code() {
    if (!shown && A.lines[0]?.file) { queueMicrotask(() => { if (!shown && A?.lines[0]) source(A.lines[0].file, A.lines[0].line); }); return h("div", { class: "in" }, unknown("Opening the costliest line…")); }
    if (!shown) return h("div", { class: "in" }, unknown("No line is known for this answer."));
    if (shown.wait) return h("div", { class: "in" }, unknown("Opening…"));
    if (shown.error) return h("div", { class: "in" }, h("b", {}, `${name(shown.file)}:${shown.line}`), h("p", {}, "Its text can't be shown. " + shown.error));
    const rows = shown.text.split("\n"), marks = new Map(shown.changed ? [] : A.lines.filter((l) => l.file === shown.named).map((l) => [l.line, l.share]));
    const from = shown.all ? 0 : Math.max(0, shown.line - 200), to = shown.all ? rows.length : Math.min(rows.length, shown.line + 200);
    const more = shown.opens && h("button", { class: "btn", title: "Opens this file there. It is built alone, so one that needs other files of your project may not build.", onclick: () => leave({ page: shown.opens, file: shown.file, text: shown.text, changed: shown.changed, function: A.program ? "" : A.function, tab: "cycles" }) },
      shown.opens === "cpu" ? "Instructions, Cycle by cycle, Cache levels" : "Instructions");
    return h("div", {}, h("div", { class: "strip" }, h("b", {}, `${shown.name}:${shown.line}`), h("span", { style: "overflow-wrap:anywhere" }, shown.file), more || h("span", {}, "No page here opens this kind of file."), slow({ file: shown.named, line: shown.line })),
      shown.changed ? h("p", { class: "warnline", style: "margin:10px 12px" }, "This file has changed since the run. The line may be another one now, so no shares are shown on it.") : null,
      h("div", { style: "overflow-x:auto" }, h("div", { class: "src" }, rows.slice(from, to).map((t, i) => { const n = from + i + 1; return h("div", { class: "r" + (n === shown.line ? " at" : "") }, h("span", {}, String(n)), h("span", {}, marks.has(n) ? pct(marks.get(n)) : ""), h("span", {}, t)); }))),
      to - from < rows.length ? h("div", { class: "in", style: "padding:10px 16px" }, h("button", { class: "btn", onclick: () => { shown.all = true; side(); } }, `Show all ${count(rows.length)} lines`)) : null);
  }

  function overheads() {
    if (!A.overheads) return unknown("Not known: this answer doesn't list what the system around the program costs. An answer about a whole program does.");
    const seen = A.overheads.filter((o) => o.seen !== "unseen").sort((a, b) => (b.blocking || 0) - (a.blocking || 0) || (b.seconds || 0) - (a.seconds || 0)), not = A.overheads.filter((o) => o.seen === "unseen");
    return [h("p", { class: "muted" }, "Held up is the part of the run that waited for it. In all is its time over every thread, also while others did the work. These overlap with the causes and aren't added up."),
      table(["Overhead", "Held up", "Times", "In all", "How known"], seen.map((o) => [h("span", { title: o.why }, o.name, o.file ? [" ", place(o)] : ""), o.blocking == null ? "Not known" : pct(o.blocking), o.count == null ? "–" : count(o.count), time(o.seconds), o.seen === "estimated" ? "Estimated" : kind(o.source)]), [0, 4]),
      h("h3", {}, `Can't be seen here (${not.length})`), h("dl", { class: "facts" }, not.flatMap((o) => [h("dt", {}, o.name), h("dd", {}, o.why)]))];
  }

  function units() {
    const deep = new Map(), us = A.units;
    us.forEach((u) => deep.set(u.id, (deep.get(u.parent) ?? -1) + 1));
    const states = us.some((u) => u.states), rows = us.slice(0, 400);
    return [h("p", {}, `${A.target.name}${A.target.detail ? ", " + A.target.detail : ""}.`), A.program ? null : h("p", { class: "muted" }, `Inputs: ${typeof A.inputs === "string" ? A.inputs : Object.entries(A.inputs || {}).map(([k, v]) => `${k} = ${v}`).join(", ") || "not known"}${A.generated ? " (made up by the profiler)" : ""}.`),
      h("h3", {}, "Parts that ran"), us.length ? table(["Part", "Busy", ...(states ? ["Ready", "Blocked"] : []), "Of the work", "Waited for", "Kind"], rows.map((u) => [h("span", { style: `padding-left:${deep.get(u.id) * 14}px` }, u.id), pct(u.busy), ...(states ? [u.states ? pct(u.states.ready) : "–", u.states ? pct(u.states.blocked) : "–"] : []),
        pct(u.share), u.causes.slice(0, 3).map((c) => `${(S.labels[c.id] || c.id).toLowerCase()} ${pct(c.share)}`).join(", ") || "–", kind(u.source)]), [0, states ? 5 : 3, states ? 6 : 4], "words") : unknown("Not known: this answer doesn't split the work over threads, cores or other units."),
      us.length > rows.length ? unknown(`The first ${rows.length} of ${us.length} are listed.`) : null,
      h("h3", {}, "Stages"), A.stages && A.stages.length ? table(["Stage", "Share", "Twice as fast saves", "Kind"], A.stages.slice(0, 200).map((s) => [s.name + (s.parent ? ` (in ${s.parent})` : ""), pct(s.share), s.saves ? `${pct(s.saves.low)} to ${pct(s.saves.high)}` : "Not known", kind(s.source)]), [0, 3]) : unknown("Not known: no part of this run has a name of its own."),
      h("h3", {}, "Data moved"), A.moves && A.moves.length ? table(["From", "To", "Data", "Link busy", "Link's most", "Kind"], A.moves.slice(0, 200).map((m) => [m.from, m.to, KX.size(m.bytes), m.busy == null ? "Not known" : pct(m.busy), m.limit == null ? "Not known" : KX.size(m.limit) + "/s", kind(m.source)]), [0, 1, 5]) : unknown("Not known: this answer doesn't count data between units.")];
  }

  let against = null;
  function earlier() {
    const rows = S.answers;
    return [against ? [h("h3", {}, "Compared"), against, h("h3", {}, "Earlier answers")] : null, h("p", { class: "muted" }, `${count(S.many)} saved on this Mac${S.many > rows.length ? `, the newest ${rows.length} of them here` : ""}. Opening one runs nothing.`),
      table(["Answer", "Total", "Largest cause", ""], rows.map((r) => [h("span", {}, h("button", { class: "link", "aria-current": r.id === A?.id ? "true" : null, onclick: () => open(r.id) }, r.title), h("div", { class: "muted" }, `${r.target}, ${when(r.when)}${r.unsure ? ", may be off" : ""}`)), h("span", { style: "white-space:nowrap" }, cost(r.metric.value, r.metric.unit)), r.main || "Not known",
        !A ? "" : r.id === A.id ? "Shown" : h("button", { class: "btn", onclick: () => compare(r.id) }, "Compare")]), [0, 2])];
  }
  async function compare(id) {
    try { against = changed(await call("compare", { a: id, b: A.id }), false); } catch (e) { against = h("p", {}, e.message); }
    tabs("earlier"); $("out").scrollTop = 0;
  }

  const TABS = [["cause", "Cause"], ["source", "Source"], ["overheads", "Overheads"], ["units", "Hardware"], ["earlier", "Earlier"], ["gain", "What if"]];
  function side() {
    if (!S || (!A && !["earlier", "gain"].includes(tab))) return $("out").replaceChildren(h("div", { class: "in" }, S ? [earlier()].flat(3).filter(Boolean) : []));
    const body = { cause, source: code, overheads, units, earlier, gain: () => Gain.view(A, () => tab === "gain" && side()) }[tab]();
    $("out").replaceChildren(tab === "source" ? body : h("div", { class: "in" }, [body].flat(3).filter(Boolean)));
  }

  function draw() {
    const top = $("answer").scrollTop;
    $("answer").replaceChildren(first(), since(), whole(), ...recorded(), ...(held() ? [] : [power(), path()]), memory(), advice(), attempts(), section("In a terminal", "", h("p", { class: "muted", style: "margin-bottom:6px" }, "This asks the same again. The page never starts a saved answer's program by itself."), h("pre", { class: "exact" }, A.again)));
    $("answer").scrollTop = top;
  }
  const fail = (e) => $("answer").prepend(h("div", { class: "error", role: "alert" }, rich(e.message)));

  async function open(id, keepPlace) {
    $("busy").hidden = false;
    const seq = ++open.seq;
    try {
      const got = await call("open", { id });
      if (seq !== open.seq) return;
      if (!A && tab === "earlier") tabs("cause");
      A = got; back = null; step = -1; view = [0, 1]; shown = null; against = null;
      const free = [0, 1, 2, 4, 5, 6, 7, 3]; colours = {};
      A.groups.forEach((g, i) => { if (g.id !== "unexplained") colours[g.id] = A.program ? COLOUR[g.id] ?? 8 : free[i] ?? 8; });
      if (!A.program) for (const s of A.path.steps) { const g = groupOf(s); if (!(g in colours)) colours[g] = 8; }
      picked = A.first?.group || A.groups.find((g) => g.share > 0)?.id;
      if (!keepPlace) history.replaceState(null, "", "#id=" + encodeURIComponent(id));
      $("pick").value = id; $("answer").scrollTop = 0;
      draw(); side();
    } catch (e) { if (seq === open.seq) { if (!A) $("answer").replaceChildren(); fail(e); } }
    if (seq === open.seq) $("busy").hidden = true;
  }
  open.seq = 0;

  function list() {
    $("pick").replaceChildren(A ? "" : h("option", { value: "", disabled: true, selected: true }, "Earlier answers"), ...S.answers.map((r) => h("option", { value: r.id }, `${r.title}, ${cost(r.metric.value, r.metric.unit)}, ${when(r.when)}`)));
    $("pick").hidden = !S.answers.length;
  }
  const refresh = async () => { S = await call("state"); list(); };

  /* ---------------- running a program */
  const D = $("run"), WHAT = "Find out where a program's time goes";
  let P = null, hardware = null, follow = 0;
  const typed = { command: "", folder: "", on: "", how: "once", from: "60", to: "90", stop: false };
  /* What the page opens on when no answer is asked for: the same form, on the page itself. */
  async function start() {
    const host = h("section", { id: "start" }, h("h2", {}, WHAT), unknown("Looking at what can run here…"));
    $("answer").replaceChildren(host);
    tabs("earlier");
    try { hardware = hardware || (await call("programs")).hardware; } catch (e) { return host.replaceChildren(h("h2", {}, WHAT), h("div", { class: "error" }, e.message)); }
    if (!A) form(host);
  }
  const working = () => S.job && ["running", "stopping"].includes(S.job.state);
  async function runner() {
    if (!A && $("command") && !working()) { D.close(); return $("command").focus(); }
    if (!D.open) D.showModal();
    if (working()) return watch(S.job);
    D.replaceChildren(h("form", {}, h("h2", {}, WHAT), unknown("Looking at what can run here…")));
    try { hardware = hardware || (await call("programs")).hardware; } catch (e) { return D.replaceChildren(h("form", {}, h("h2", {}, WHAT), h("div", { class: "error" }, e.message), h("button", { class: "btn", type: "button", onclick: () => D.close() }, "Close"))); }
    form(D);
  }
  function form(host) {
    typed.on = typed.on || hardware[0]?.name || "";
    const command = h("input", { class: "field", id: "command", autocomplete: "off", autocapitalize: "off", spellcheck: "false", placeholder: "python3 train.py --steps 100" }), flags = h("input", { class: "field", autocomplete: "off", autocapitalize: "off", spellcheck: "false", placeholder: "-O2 -std=c++17 -I/path/include" }), building = h("label", { hidden: true }, "Compiler flags, if it needs any beyond its project's own", flags), folder = h("input", { class: "field", id: "folder", autocomplete: "off", spellcheck: "false" });
    command.value = typed.command; folder.value = typed.folder || A?.folder || S.home;           // where the answer on screen ran, until a person types another
    const on = h("select", { class: "field", id: "on" }, hardware.map((r) => h("option", { value: r.name, selected: r.name === typed.on }, r.title + (r.cost ? ", costs money" : r.ready ? "" : ", not ready here"))));
    const how = h("fieldset", {}), exact = h("div", { "aria-live": "polite" }), go = h("button", { class: "btn main", type: "button", id: "go", disabled: true }, "Run");
    const second = (k, name) => h("input", { class: "field sec", type: "number", min: "0", step: "any", "aria-label": name, value: typed[k], oninput: (e) => { typed[k] = e.target.value; look(); } });
    const part = h("div", { class: "part" }, h("span", {}, "From second ", second("from", "First second"), " to ", second("to", "Last second"), " after the start, at most 300 long."),
      h("label", { class: "r" }, h("input", { type: "checkbox", checked: typed.stop, onchange: (e) => { typed.stop = e.target.checked; look(); } }), "Stop the program after that. Otherwise it runs to its own end."));
    const ways = () => {
      const r = hardware.find((x) => x.name === typed.on), all = [["once", r.runs === 1 ? "Once. This hardware never needs a second run." : "Once, watched. How long it takes without the profiler then isn't known."], ...(r.runs > 1 ? [["twice", "Twice: once alone for the true time, once watched. Everything it sends, writes, deletes or charges happens twice."]] : []),
        ...(r.recorded ? [["recorded", "Twice, with macOS's own recording of every switch and page fault. Slower, and a third run if the recording fails."]] : []),
        ...(r.window ? [["window", "Once, recording only a part: for a long run, such as a training job or a server."]] : [])];
      if (!all.some(([v]) => v === typed.how)) typed.how = "once";
      how.replaceChildren(h("legend", {}, "How often it runs"), ...all.map(([v, t]) => h("label", { class: "r" }, h("input", { type: "radio", name: "how", value: v, checked: v === typed.how, onchange: () => { typed.how = v; part.hidden = v !== "window"; look(); } }), t)), part);
      part.hidden = typed.how !== "window";
    };
    const asks = () => ({ ...typed, folder: folder.value, flags: flags.value });
    let timer, seq = 0;
    const look = () => { P = null; go.disabled = true; seq++; clearTimeout(timer); timer = setTimeout(check, 250); };
    const check = async () => {
      const mine = ++seq;
      if (!typed.command.trim()) return exact.replaceChildren(unknown("What would run is shown here before anything does."));
      try {
        const got = await call("plan", asks());
        if (mine !== seq) return;
        P = got; go.disabled = !got.free;
        building.hidden = !got.what; how.hidden = !!got.what;                  // a file of C is built and looked into; how often is then not a choice
        if (got.what) exact.replaceChildren(h("p", {}, got.free ? got.what : got.why), h("pre", { class: "exact" }, got.terminal), ...got.notes.map((n) => h("p", { class: "warnline", style: "margin:8px 0 0" }, n)));
        else exact.replaceChildren(h("p", {}, got.free ? h("span", {}, "Run starts this ", h("b", {}, got.times), ":") : got.why), h("pre", { class: "exact" }, got.free ? `${got.shown}\n\nprogram  ${got.program}\nfolder   ${got.folder}` : got.terminal), ...got.notes.map((n) => h("p", { class: "warnline", style: "margin:8px 0 0" }, n)));
      } catch (e) { if (mine === seq) exact.replaceChildren(h("p", { class: "muted" }, e.message)); }
    };
    command.oninput = () => { typed.command = command.value; look(); }; folder.oninput = () => { typed.folder = folder.value; look(); }; flags.oninput = look;
    on.onchange = () => { typed.on = on.value; ways(); look(); };
    starts(go, exact, asks);
    ways();
    host.replaceChildren(h("form", { onsubmit: (e) => e.preventDefault() }, h("h2", {}, WHAT), h("label", {}, "Command, or a C, C++ or Python file", command, h("span", { class: "muted hint" }, "For one function of a C or C++ file: sum.c:dot, and sizes after it if you know them: sum.c:dot n=1000000")), h("label", {}, "Folder it is in, and runs in", folder), h("label", {}, "Hardware", on), building, how, exact,
      h("p", { class: "muted" }, "A command runs as you, with everything it normally does. Its output, its arguments and the answer stay on this Mac."), h("div", { class: "row" }, go, host === D && h("button", { class: "btn", type: "button", onclick: () => D.close() }, "Close"))));
    command.focus(); look();
  }
  /* The one place that starts anything. */
  function starts(go, exact, asks) {
    go.onclick = async (e) => {
      if (!e.isTrusted || !P || !P.free) return;                   // a person's own click, on what is shown above it
      go.disabled = true;
      try { watch(await call("run", { ...asks(), program: P.program, times: P.times })); } catch (err) { exact.prepend(h("div", { class: "error" }, err.message)); }
    };
  }
  /* Why one line is slow: the profiler builds its function and calls it. The plan is shown first, as for a program. */
  function reason(x) {
    if (!D.open) D.showModal();
    if (S.job && ["running", "stopping"].includes(S.job.state)) return watch(S.job);
    const of = A.id, sizes = h("input", { class: "field", id: "sizes", autocomplete: "off", spellcheck: "false", placeholder: "n=1000000" });
    const flags = h("input", { class: "field", id: "flags", autocomplete: "off", autocapitalize: "off", spellcheck: "false", placeholder: "-O2 -std=c++17 -I/path/include" });
    const exact = h("div", { "aria-live": "polite" }), go = h("button", { class: "btn main", type: "button", id: "go", disabled: true }, "Run"), d = A.deeper.find((y) => y.file === x.file && y.line === x.line);
    const asks = () => ({ of, file: x.file, line: x.line, sizes: sizes.value, flags: flags.value });
    let timer, seq = 0;
    const check = async () => {
      const mine = ++seq;
      try {
        const got = await call("plan", asks());
        if (mine !== seq) return;
        P = got; go.disabled = !got.free;
        exact.replaceChildren(h("p", {}, got.free ? got.what : got.why), h("pre", { class: "exact", style: "margin-top:8px" }, got.terminal), ...got.notes.map((n) => h("p", { class: "warnline", style: "margin:8px 0 0" }, n)));
      } catch (e) { if (mine === seq) exact.replaceChildren(h("p", { class: "muted" }, e.message)); }
    };
    sizes.oninput = flags.oninput = () => { P = null; go.disabled = true; seq++; clearTimeout(timer); timer = setTimeout(check, 250); };
    starts(go, exact, asks);
    P = null; exact.replaceChildren(unknown("Looking at what can run here…"));
    D.replaceChildren(h("form", { onsubmit: (e) => e.preventDefault() }, h("h2", {}, `Why is ${at(x)} slow?`), exact, d.function === "main" ? null : h("label", {}, `Sizes for ${d.function}, if you know them`, sizes), h("label", {}, "Compiler flags, if it needs any beyond its project's own", flags),
      h("div", { class: "row" }, go, h("button", { class: "btn", type: "button", onclick: () => D.close() }, "Close"))));
    check();
  }
  function watch(job) {
    S.job = job;
    if (!D.open) D.showModal();
    const state = h("p", {}), out = h("pre", { class: "exact output", tabindex: 0, "aria-label": "The last lines it printed" }), row = h("div", { class: "row" });
    const stop = h("button", { class: "btn", type: "button", onclick: async () => { stop.disabled = true; stop.textContent = "Stopping…"; try { show(await call("stop", { id: job.id })); } catch (e) { stop.disabled = false; stop.textContent = "Stop"; state.textContent = e.message; } } }, "Stop");
    D.replaceChildren(h("div", { class: "job" }, h("h2", {}, job.what ? "Looking into one function" : "Running a program"), h("pre", { class: "exact" }, job.what ? job.shown : `${job.shown}\n\nfolder   ${job.folder}\nstarted  ${job.times}`), state, h("div", {}, h("div", { class: "muted", style: "margin-bottom:4px" }, "The last lines it printed"), out), row));
    row.append(stop, h("button", { class: "btn", type: "button", onclick: () => D.close() }, "Hide"));
    const mine = ++follow;
    const show = (j) => {
      if (mine !== follow) return false;
      S.job = j;
      const live = j.state === "running" || j.state === "stopping", low = out.scrollTop + out.clientHeight >= out.scrollHeight - 4;
      out.textContent = j.lines.join("\n") || "Nothing yet."; if (low) out.scrollTop = out.scrollHeight;
      state.textContent = { running: `Running for ${Math.round(j.seconds)} s, the profiler's own work included.`, stopping: "Stopping…", stopped: `Stopped after ${Math.round(j.seconds)} s. It gave no answer.`, failed: "It ended without an answer. The last lines say why.", done: "Done." }[j.state];
      $("new").textContent = live ? "Running…" : "Run a program…";
      if (!live) { row.replaceChildren(h("button", { class: "btn main", type: "button", onclick: runner }, "Run a program"), h("button", { class: "btn", type: "button", onclick: () => D.close() }, "Close")); if (j.record) { const from = j.what && A ? { id: A.id, title: A.title } : null; refresh().then(() => open(j.record)).then(() => { if (from) { back = from; draw(); } D.close(); }); } }
      return live;
    };
    const again = async () => { try { if (show(await call("job", { id: job.id }))) setTimeout(again, 700); } catch (e) { if (mine === follow) { state.textContent = e.message; row.replaceChildren(h("button", { class: "btn", type: "button", onclick: runner }, "Back")); } } };
    if (show(job)) setTimeout(again, 400);
  }

  /* ---------------- help, keys, start */
  function about() {
    $("about").replaceChildren(h("div", { class: "help" }, h("h2", {}, "Profiler"), h("p", {}, "Every answer of `why`: whole programs and single functions, on any hardware here. From the top: the biggest bottleneck, what changed since the run before, all the time by cause, the path through the run, and what to try. Each level adds up to the one above it."),
      h("h3", {}, "Words"), h("dl", {}, [["Held up", "The part of the run in which nothing else moved forward because of this."], ["At most", "Arithmetic: something can't save more time than it takes, unless the change makes the rest quicker too, and then that is said. It is no prediction, and a part of the program's own time, without this profiler's."], ["Predicted", "The profiler's own guess of a gain. Nobody has tried it."], ["Footprint", "What macOS counts as a program's memory: what it wrote to and hasn't given back. Files it only reads are not in it."], ["Still held at exit", "Memory nobody gave back before the end. It can be a leak, or something the program used until then."], ["Unexplained", "Time no evidence gives a name. It is never spread over the causes."], ["Measured, Sampled, …", "Where a number comes from. A modelled one is computed, not measured."]].flatMap(([a, b]) => [h("dt", {}, a), h("dd", {}, b)])),
      h("h3", {}, "Keys"), h("dl", {}, [["⌘K", "all commands"], ["[ and ]", "the piece of the path before and after"], ["1 to 6", "the tabs on the right"], ["Arrows, Enter, Escape", "in the graph of paths: move, zoom in, zoom out"], ["?", "this help"]].flatMap(([a, b]) => [h("dt", {}, a), h("dd", {}, b)])), h("div", { class: "row", style: "margin-top:16px" }, h("button", { class: "btn", onclick: () => $("about").close() }, "Close"))));
    $("about").showModal();
  }
  const palette = KX.palette(() => [["Run a program…", runner], ...TABS.map(([id, t], i) => ["Show " + t, () => tabs(id), String(i + 1)]), ["Switch light and dark", KX.flip], ["Help", about, "?"], ...(S ? S.answers.slice(0, 8).map((r) => [`Open ${r.title}, ${when(r.when)}`, () => open(r.id)]) : [])]);
  $("new").onclick = runner; $("help").onclick = about; $("commands").onclick = palette; $("pick").onchange = (e) => open(e.target.value);
  KX.keys({ "mod+k": palette, "?": about, "shift+?": about, "[": () => A?.path.steps.length && path.go(step - 1), "]": () => A?.path.steps.length && path.go(step + 1), ...Object.fromEntries(TABS.map(([id], i) => [String(i + 1), () => tabs(id)])) });
  KX.splitter($("divide"), { get: () => store.get("profile.w", 0.6), set: (f) => { store.set("profile.w", f); $("main").style.setProperty("--w", 100 * f + "%"); }, min: 0.35, max: 0.8 });
  KX.theme();
  const tabs = KX.tabs($("tabs"), TABS, (id) => { tab = id; side(); }, "profile.tab");
  new ResizeObserver(() => { if (A && lanes.host?.isConnected) lanes(lanes.host); }).observe($("answer"));
  const asked = () => new URLSearchParams(location.hash.slice(1)).get("id");
  addEventListener("hashchange", () => { if (asked() && asked() !== A?.id) open(asked(), true); });
  try {
    await refresh(); side();
    if (S.job && ["running", "stopping"].includes(S.job.state)) { $("new").textContent = "Running…"; }
    if (asked()) await open(asked(), true); else { await start(); if (working()) watch(S.job); }
  } catch (e) { $("answer").replaceChildren(); fail(e); }
})();
