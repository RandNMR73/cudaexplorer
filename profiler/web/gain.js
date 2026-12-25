/* gain.js: the tab "What if": saved experiments on whole programs. Which line, made faster, shortens the run; what more threads, larger input or another setting change.
   It only shows what perf/gains.py kept. Starting one is a command to copy, because it runs the program many times. */
"use strict";
window.Gain = (({ $, h, call, tip, kind }) => {
  const pct = (x) => (x == null ? "–" : Math.abs(x) > 0 && Math.abs(x) < 0.005 ? "<1%" : Math.round(100 * x) + "%");
  const name = (f) => String(f).split("/").pop();
  const time = (s) => { if (s == null) return "–"; for (const [u, by] of [["s", 1], ["ms", 1e3], ["µs", 1e6]]) if (Math.abs(s) * by >= 1) return +(s * by).toPrecision(3) + " " + u; return +(s * 1e9).toPrecision(3) + " ns"; };
  const whole = (n) => (n >= 1e9 ? +(n / 1e9).toPrecision(3) + "G" : n >= 1e6 ? +(n / 1e6).toPrecision(3) + "M" : n.toLocaleString("en-US"));
  const table = (heads, rows, left = [0]) => h("div", { style: "overflow-x:auto" }, h("table", { class: "t" }, h("thead", {}, h("tr", {}, heads.map((x, i) => h("th", { class: left.includes(i) && "l" }, x)))),
    h("tbody", {}, rows.map((r) => h("tr", {}, r.map((x, i) => h("td", { class: left.includes(i) && "l" }, x == null ? "–" : x)))))));
  const between = (g, show) => (g.low == null ? "" : `, ${show(g.low)} to ${show(g.high)}`);

  /* One measured line with its range, and at most one dashed line to hold it against. points: {x, value, low, high, also}. Logarithmic axes when `log`. */
  function chart({ points, w = 300, tall = 150, log, x, y, against, label, ticks, floor = 0, top }) {
    const L = log ? 58 : 42, R = 18, T = 10, B = 24, f = log ? Math.log : (v) => v;
    const values = points.flatMap((p) => [p.value, p.low, p.high, p.also]).filter((v) => v != null && (!log || v > 0));
    let lo = log ? Math.min(...values) / 1.3 : Math.min(floor, ...values), hi = log ? Math.max(...values) * 1.3 : Math.max(top ?? 0, ...values) * 1.05;
    if (hi <= lo) hi = lo + 1;
    const xs = points.map((p) => f(p.x)), X = (v) => L + (f(v) - xs[0]) / (xs[xs.length - 1] - xs[0] || 1) * (w - L - R), Y = (v) => T + (1 - (f(Math.max(v, log ? lo : -1e99)) - f(lo)) / (f(hi) - f(lo))) * (tall - T - B);
    const steps = log ? [lo * 1.3, Math.sqrt(lo * hi), hi / 1.3] : nice(lo, hi), kids = [];
    for (const v of steps) kids.push(h("line", { class: v === 0 ? "zero" : "grid", x1: L, x2: w - R, y1: Y(v), y2: Y(v) }), h("text", { class: "m", x: L - 6, y: Y(v) + 4, "text-anchor": "end" }, y(v)));
    const shown = ticks || (points.length > 6 ? points.filter((_, i) => i % Math.ceil(points.length / 5) === 0) : points).map((p) => p.x);
    for (const v of shown) kids.push(h("text", { class: "m", x: X(v), y: tall - 6, "text-anchor": "middle" }, x(v)));
    const path = (key) => points.filter((p) => p[key] != null).map((p, i) => `${i ? "L" : "M"}${X(p.x)},${Y(p[key])}`).join("");
    const band = points.filter((p) => p.low != null);
    if (band.length > 1) kids.push(h("path", { class: "band", d: band.map((p, i) => `${i ? "L" : "M"}${X(p.x)},${Y(p.high)}`).join("") + [...band].reverse().map((p) => `L${X(p.x)},${Y(p.low)}`).join("") + "Z" }));
    if (against) kids.push(h("path", { class: "against", d: path("also") }));
    kids.push(h("path", { class: "curve", d: path("value") }));
    for (const p of points) if (p.value != null) kids.push(h("circle", { class: "dot", cx: X(p.x), cy: Y(p.value), r: 4 }));
    for (const p of points) if (p.value != null) kids.push(h("circle", { class: "hit", cx: X(p.x), cy: Y(p.value), r: 14, onmousemove: (e) => tip(e, p.said), onmouseleave: () => tip() }));
    return h("svg", { class: "gain", viewBox: `0 0 ${w} ${tall}`, width: w, height: tall, role: "img", "aria-label": label }, kids);
  }
  function nice(lo, hi) {
    const raw = (hi - lo) / 4, p = 10 ** Math.floor(Math.log10(raw)), step = [1, 2, 5, 10].map((k) => k * p).find((s) => s >= raw), out = [];
    for (let v = Math.ceil(lo / step - 1e-9) * step; v <= hi + 1e-9; v += step) out.push(Math.abs(v) < step / 1e6 ? 0 : v);
    return out;
  }
  const legend = (a, b) => h("div", { class: "keys" }, h("span", {}, h("i", { class: "k" }), a), b && h("span", {}, h("i", { class: "k d" }), b));

  function causal(x) {
    const speeds = x.rows[0]?.curve.map((c) => c.faster) || [];
    const all = x.rows.flatMap((r) => r.curve.flatMap((c) => [c.promised, c.gain?.high, c.gain?.value])).filter((v) => v != null), low = Math.min(0, ...x.rows.flatMap((r) => r.curve.map((c) => c.gain?.low ?? c.gain?.value ?? 0)));
    const what = { total: "the whole run", rate: `the time for each ${x.goal.name}`, latency: `${x.goal.name}, from begin to end` }[x.goal.kind];
    return [h("p", { class: "muted" }, `How much shorter ${what} gets when a line is made faster. All charts have the same scale.`), legend("By experiment, with its range", "What its share of the time would suggest"),
      h("div", { class: "many" }, x.rows.map((r) => h("figure", {}, h("figcaption", { title: r.file }, h("b", {}, `${name(r.file)}:${r.line}`), ` ${r.function.split("(")[0]}`, h("div", { class: "muted" }, r.verdict === "unknown" ? "Too few experiments to say." : r.verdict === "nothing" ? `Gains nothing that can be seen. ${pct(r.time)} of the time.` : r.agrees === false ? `Time spent misleads here. ${pct(r.time)} of the time.` : `${pct(r.time)} of the time.`)),
        chart({ points: r.curve.filter((c) => c.gain).map((c) => ({ x: c.faster, ...c.gain, also: c.promised, said: `${c.faster}% faster: ${pct(c.gain.value)} shorter${between(c.gain, pct)}` })), w: 250, tall: 140, against: true, top: Math.max(...all, 0.05), floor: low, x: (v) => v + "%", y: pct, label: `Gain when ${name(r.file)}:${r.line} is made faster` })))),
      h("h3", {}, "Rank by gain and by time"),
      table(["Line", "By gain", "By time", "Of the time", ...speeds.map((s) => `${s}% faster`)], x.rows.map((r) => [h("span", { title: r.file }, `${name(r.file)}:${r.line} `, h("span", { class: "muted" }, r.function.split("(")[0])), r.rank, r.time_rank, pct(r.time), ...r.curve.map((c) => (c.gain ? h("span", {}, pct(c.gain.value), c.gain.low == null ? "" : h("div", { class: "muted" }, `${pct(c.gain.low)} to ${pct(c.gain.high)}`)) : null))])),
      h("p", { class: "muted", style: "margin-top:8px" }, `Now ${time(x.baseline.value)}${between(x.baseline, time)}, from ${x.runs} runs, up to ${x.threads} threads at once.`)];
  }

  const LOST = { useful: "Useful work", serial: "Only one thread had work", lock: "In line for a lock", waiting: "No work while others had some", outside: "No thread ran", launch: "Starting the program", extra_work: "More instructions", slow_cores: "Efficient cores", slower_work: "Slower instructions", no_core: "No free core", unexplained: "Unexplained" };
  function threads(x) {
    const last = x.points[x.points.length - 1], f = x.fit;
    return [legend("Times as fast, measured", "If every thread helped fully"),
      chart({ points: x.points.map((p) => ({ x: p.n, ...p.speedup, also: p.n / x.points[0].n, said: `${p.n} threads: ${p.speedup.value.toFixed(2)} times as fast${between(p.speedup, (v) => v.toFixed(2))}` })), w: 420, tall: 220, against: true, x: String, y: (v) => +v.toFixed(1) + "×", label: "Speed-up against the number of threads" }),
      h("h3", {}, `Where the time of ${last.n} threads went`),
      table(["", "Share", "Why", "Kind"], last.lost.map((l) => [LOST[l.id] || l.id, h("span", { class: "meter" }, h("i", { style: `width:${Math.max(0, Math.min(1, l.share)) * 80}px` }), pct(l.share)), [l.evidence, l.where ? `. Most at ${name(l.where.file)}:${l.where.line} in ${l.where.function}` : ""].join(""), l.source ? kind(l.source) : null]), [0, 1, 2, 3]),
      h("h3", {}, "Each number of threads"),
      table(["Threads", "Time", "Times as fast", "Of what they could", "Lost most to"], x.points.map((p) => { const t = p.lost.find((l) => l.id !== "useful" && l.share >= .03); return [p.n, time(p.seconds.value), p.speedup.value.toFixed(2), pct(p.efficiency), t ? `${LOST[t.id]}, ${pct(t.share)}` : "–"]; }), [0, 4]),
      f && h("p", { class: "muted", style: "margin-top:8px" }, `By the Universal Scalability Law, ${pct(f.serial)} of the work is serial and each pair of threads costs ${(100 * f.crosstalk).toFixed(1)}% more. `, kind(f.source))];
  }

  function size(x) {
    return [legend("Time, both axes logarithmic: a steeper line grows faster"),
      chart({ points: x.points.map((p) => ({ x: p.n, value: p.seconds.value, low: p.seconds.low > 0 ? p.seconds.low : null, high: p.seconds.low > 0 ? p.seconds.high : null, said: `${whole(p.n)}: ${time(p.seconds.value)}${between(p.seconds, time)}` })), w: 420, tall: 220, log: true, x: whole, y: time, label: "Time against size" }),
      h("h3", {}, "How it grows"), table(["", "Grows", "Power", "Range"], [["instructions", "Instructions"], ["seconds", "Time"], ["bytes", "Most memory held"]].map(([k, t]) => { const f = x.fit[k]; return [t, x.words[k], f && f.power.toFixed(2), f && `${f.low.toFixed(2)} to ${f.high.toFixed(2)}`]; }), [0, 1]),
      h("h3", {}, "Functions, the fastest growing first"),
      x.grows.length ? table(["Function", "Of the time", "Grows", "Power", "At ten times the largest"], x.grows.slice(0, 12).map((g) => [h("span", { title: g.file }, g.steep ? h("b", {}, g.function.split("(")[0]) : g.function.split("(")[0], h("span", { class: "muted" }, ` ${name(g.file)}:${g.line}`)), pct(g.share), g.words, g.fit && `${g.fit.low.toFixed(1)} to ${g.fit.high.toFixed(1)}`, g.ten_times == null ? null : h("span", {}, time(g.ten_times), " ", kind("modelled"))]), [0, 2]) : h("p", { class: "muted" }, "No function of the program's own was seen often enough."),
      h("h3", {}, "Each size"), table(["Size", "Time", "Instructions", "Most memory held"], x.points.map((p) => [whole(p.n), time(p.seconds.value), whole(p.counts.instructions), (p.counts.bytes / 1e6).toFixed(1) + " MB"]))];
  }

  function setting(x) {
    const wide = x.points[x.points.length - 1].n / Math.max(1, x.points[0].n) >= 16;
    return [chart({ points: x.points.map((p) => ({ x: wide ? Math.max(1, p.n) : p.n, ...p.seconds, said: `${x.name} = ${whole(p.n)}: ${time(p.seconds.value)}${between(p.seconds, time)}` })), w: 420, tall: 220, log: wide, x: whole, y: time, label: `Time against ${x.name}` }),
      h("p", { class: "muted" }, `Time against ${x.name}${wide ? ", both axes logarithmic" : ""}.`),
      table([x.name, "Time", "Range", ""], x.points.map((p) => [whole(p.n), time(p.seconds.value), p.seconds.low == null ? null : `${time(p.seconds.low)} to ${time(p.seconds.high)}`, p.n === x.best.n ? "Best" : ""]), [0, 3])];
  }

  const quote = (s) => (/^[\w./{}=:,-]+$/.test(s) ? s : `'${s.replace(/'/g, "'\\''")}'`);
  function ask(A) {
    const run = A && A.program && A.command ? A.command.map(quote).join(" ") : "./program";
    return [h("h3", {}, "Make one"), h("p", { class: "muted" }, "These run the program many times, so the page doesn't start them. --repeat says that this does no harm."),
      h("pre", { class: "exact" }, `python3 explorer.py causal --repeat --run ${run}\npython3 explorer.py scaling --threads 1..8 --repeat --run ${run} {n}\npython3 explorer.py scaling --size 1000..64000 --repeat --run ${run} {n}\npython3 explorer.py sweep block=16..4096 --repeat --run ${run} --block {block}`)];
  }

  let list = null, open = null, about = undefined, problem = "", seq = 0;
  /* `again` draws the tab once more, when something has come. */
  function view(A, again) {
    if (about !== (A?.id ?? null)) {
      about = A?.id ?? null; list = open = null; problem = "";
      const mine = ++seq;
      call("experiments", { id: about }).then(async (got) => {
        if (mine !== seq) return;
        list = got;
        const first = got.mine.find((m) => !m.changed) || got.mine[0];
        if (first) await show(first.id);
      }).catch((e) => { if (mine === seq) problem = e.message; }).finally(() => mine === seq && again());
    }
    async function show(id) { const mine = seq, got = await call("experiment", { id }); if (mine === seq) open = got; }
    if (problem) return h("div", { class: "error", role: "alert" }, problem);
    if (!list) return h("p", { class: "muted" }, "Opening…");
    const mine = new Map(list.mine.map((m) => [m.id, m]));
    const pick = (r) => h("button", { class: "link wraps", "aria-current": open?.id === r.id ? "true" : null, onclick: () => show(r.id).catch((e) => { problem = e.message; }).finally(() => { again(); $("out").scrollTop = 0; }) }, r.answer);
    const kinds = { causal: "Faster line", scaling: "Scaling", sweep: "Setting" };
    const rows = [...list.rows].sort((a, b) => mine.has(b.id) - mine.has(a.id));
    const body = [];
    if (open) {
      const x = open.result;
      body.push(h("p", { class: "lead" }, x.answer), h("p", { class: "what" }, open.command, mine.get(open.id)?.changed ? ". The program has changed since." : ""), x.reliable ? null : h("p", { class: "warnline" }, "The Mac was busy then, so times are unsure. Ask again when it is calm."),
        ...(open.kind === "causal" ? causal(x) : { threads, size, setting }[x.over](x)).filter(Boolean),
        x.bend && h("p", {}, `The curve bends between ${whole(x.bend.after)} and ${whole(x.bend.before)}: ${x.bend.why.evidence}. `, kind("measured")),
        h("h3", {}, "Keep in mind"), h("ul", { class: "notes" }, x.caveats.map((c) => h("li", {}, c.split("`").map((t, i) => (i % 2 ? h("code", {}, t) : t))))));
    } else body.push(h("p", { class: "lead" }, "What would you gain?"), h("p", {}, "With several threads, the time a line takes isn't the time it would save. An experiment tells: it makes a line faster in effect and measures the whole run. Others run the program with more threads, larger input or another setting."),
      A && rows.length ? h("p", { class: "muted" }, "None was made for this program yet.") : null);
    if (rows.length) body.push(h("h3", {}, "Experiments"), table(["What came out", "Kind", "Program"], rows.map((r) => [h("span", {}, pick(r), r.reliable ? "" : h("span", { class: "muted" }, " Unsure")), kinds[r.kind], h("span", { class: "muted", title: r.command }, r.command.length > 34 ? r.command.slice(0, 33) + "…" : r.command)]), [0, 1, 2]));
    return [body, ask(A)];
  }
  return { view, forget: () => { about = undefined; } };
})(KX);
