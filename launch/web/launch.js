/* launch.js: one recorded launch in seven views. Choosing an instruction anywhere shows what every view says of it. */
"use strict";
(() => {
  const { $, h, call, store, tip } = KX;
  const NAMES = [["glance", "Overview"], ["warps", "Warps"], ["lanes", "Lanes"], ["memory", "Memory"], ["caches", "Caches"], ["registers", "Registers"], ["units", "Units"], ["slots", "Slots"]];
  const LOST = { count: "Compiler's stall counts", result: "Results not there yet", sync: "Waiting at a barrier", empty: "No warp left" };
  const MISSED = { first: "Never asked for before", taken: "Taken by another unit", pushed: "Pushed out from below", conflict: "Its set was full", capacity: "The cache was full" };
  let L = null, tab = "glance", row = null, turn = 0, asked = 0, got = {}, S = { examples: [], kept: [] }, warps = null, answered = "l1", sm = null, zoom = null, redraw = [];
  const many = (n, w) => `${n.toLocaleString("en-US")} ${w}${n === 1 ? "" : "s"}`, whole = (x) => (x == null ? "–" : Math.round(x).toLocaleString("en-US")), few = (x) => (x == null ? "–" : +(+x).toPrecision(3)).toLocaleString("en-US");
  const part = (x) => (x == null ? "–" : x > 0 && x < 0.001 ? "<0.1%" : (100 * x).toFixed(x < 0.0995 && x > 0 ? 1 : 0) + "%");
  const kind = (k, quiet) => h("span", { class: "kind " + k.replace(" ", ""), title: L.kinds[k], ...(quiet ? { role: "img", "aria-label": L.kinds[k] } : {}) }, quiet ? null : L.kinds[k]);
  const real = (k) => (L.made && k === "measured" ? "made up" : k);
  const head = (x) => (Array.isArray(x) ? h("th", { scope: "col" }, x[0], kind(real(x[1]), true)) : h("th", { scope: "col" }, x));
  const table = (heads, rows, extra = "") => h("div", { class: "wrap" }, h("table", { class: "t " + extra }, h("thead", {}, h("tr", {}, heads.map(head))), h("tbody", {}, rows)));
  const cells = (cs) => cs.map((c) => (c && c.wide !== undefined ? h("td", { class: "wide" }, c.wide) : h("td", {}, c)));
  /* a row of a table that stands for an instruction */
  const of = (r, ...cs) => h("tr", { tabindex: 0, "data-row": r, class: r === row ? "on" : "", onclick: () => choose(r), onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); choose(r); } } }, cells(cs));
  const plain = (...cs) => h("tr", {}, cells(cs));
  const text = (line) => { const all = L.source ? L.source.split("\n") : []; return line && all[line - 1] ? all[line - 1].trim() : ""; };
  const where = (line) => (line ? h("span", { title: text(line) }, "Line " + line) : "–");
  const code = (s) => ({ wide: h("code", {}, s) });
  const bar = (parts, big) => h("div", { class: "bar" + (big ? " big" : "") }, parts.filter((p) => p[0] > 0).map(([v, c, t]) => h("i", { style: `width:${100 * v}%;background:var(--${c})`, title: t })));
  const key = (rows) => h("div", { class: "key" }, rows.map(([c, t]) => h("span", {}, h("i", { class: "sw", style: `background:var(--${c})` }), t)));
  const most = (rows, n, make) => { const box = [], more = rows.length - n; box.push(...rows.slice(0, n).map(make)); if (more > 0) box.push(h("tr", {}, h("td", { colspan: 12 }, h("button", { class: "link", onclick: (e) => e.target.closest("tr").replaceWith(...rows.slice(n).map(make)) }, `Show ${more.toLocaleString("en-US")} more`)))); return box; };

  /* the picture of all SMs: a row for each, darker where more warps were alive */
  function allSms(v) {
    const canvas = h("canvas", { "aria-label": `Warps alive on each of ${v.sms.length} SMs over the launch`, role: "img" }), left = 52, each = Math.max(4, Math.min(12, Math.floor(420 / v.sms.length))), top = Math.max(1, ...v.sms.flatMap((s) => s.alive));
    const draw = () => {
      const g = fit(canvas, each * v.sms.length + 20), w = canvas.clientWidth, css = getComputedStyle(document.documentElement), n = v.sms[0].alive.length, one = (w - left) / n;
      g.font = "11px " + css.getPropertyValue("--sans");
      v.sms.forEach((s, i) => {
        g.fillStyle = css.getPropertyValue("--c0");
        s.alive.forEach((a, b) => { g.globalAlpha = a / top; g.fillRect(left + b * one, i * each, one + 0.4, each - 1); });
        g.globalAlpha = 1; g.fillStyle = css.getPropertyValue("--muted");
        if (i % Math.ceil(12 / each) === 0) g.fillText("SM " + s.sm, 0, i * each + Math.min(each, 10));
      });
      g.fillText("0", left, each * v.sms.length + 14); const end = whole(v.end) + " cycles"; g.fillText(end, w - g.measureText(end).width, each * v.sms.length + 14);
    };
    canvas.addEventListener("pointermove", (e) => {
      const b = canvas.getBoundingClientRect(), s = v.sms[Math.floor((e.clientY - b.top) / each)], i = Math.floor(((e.clientX - b.left - left) / (b.width - left)) * v.sms[0].alive.length);
      tip(e, s && s.alive[i] != null ? `SM ${s.sm}: ${few(s.alive[i])} warps alive around cycle ${whole((i + 0.5) * v.each)}. It ran ${whole(s.warps)} in all, the last out at ${whole(s.last)}` : "");
    });
    canvas.addEventListener("pointerleave", (e) => tip(e, ""));
    redraw.push(draw);
    return h("div", { class: "plot" }, canvas);
  }
  function fit(c, tall) { const k = devicePixelRatio, w = c.clientWidth; c.style.height = tall + "px"; c.width = Math.round(w * k); c.height = Math.round(tall * k); const g = c.getContext("2d"); g.setTransform(k, 0, 0, k, 0, 0); g.clearRect(0, 0, w, tall); return g; }

  /* one SM closely: a lane for each place a warp can take, so a lane's gaps are places left empty */
  function oneSm(v, colours) {
    const c = v.close.find((x) => x.sm === sm) || v.close[0], lanes = [];
    for (const w of [...c.warps].sort((a, b) => a.start - b.start)) { let l = lanes.find((x) => x.end <= w.start); if (!l) lanes.push((l = { end: 0, warps: [] })); l.warps.push(w); l.end = w.end; }
    const canvas = h("canvas", { role: "img", "aria-label": `SM ${c.sm}: ${c.warps.length} warps over time and what they waited for` }), each = 9, tall = lanes.length * each + 20, end = Math.max(...c.warps.map((w) => w.end), 1);
    if (!zoom || zoom.sm !== c.sm) zoom = { sm: c.sm, a: 0, b: end };
    let drag = null;
    const X = (t) => ((t - zoom.a) / (zoom.b - zoom.a)) * canvas.clientWidth, T = (x) => zoom.a + (x / canvas.clientWidth) * (zoom.b - zoom.a);
    const draw = () => {
      const g = fit(canvas, tall), w = canvas.clientWidth, css = getComputedStyle(document.documentElement), v_ = (n) => css.getPropertyValue(n);
      const alive = v_("--alive"), ink = {}; for (const [r, k] of colours) ink[r] = v_("--" + k);
      lanes.forEach((l, i) => l.warps.forEach((x) => {
        const a = X(x.start), b = X(x.end);
        if (b < 0 || a > w) return;
        g.fillStyle = alive; g.fillRect(a, i * each, Math.max(0.5, b - a - (b - a > 3 ? 1 : 0)), each - 1);
        for (const q of x.waits) { g.fillStyle = ink[q.for] || v_("--c5"); g.fillRect(X(q.from), i * each, Math.max(0.5, X(q.to) - X(q.from)), each - 1); }
      }));
      if (drag && drag.b != null) { g.fillStyle = v_("--accent"); g.globalAlpha = 0.2; g.fillRect(Math.min(drag.a, drag.b), 0, Math.abs(drag.b - drag.a), tall - 20); g.globalAlpha = 1; }
      g.font = "11px " + v_("--sans"); g.fillStyle = v_("--muted"); g.fillText(whole(zoom.a), 0, tall - 5); const t = whole(zoom.b) + " cycles"; g.fillText(t, w - g.measureText(t).width, tall - 5);
      reset.disabled = zoom.a === 0 && zoom.b === end;
    };
    const reset = h("button", { class: "btn", onclick: () => { zoom = { sm: c.sm, a: 0, b: end }; draw(); } }, "Whole launch");
    const by = (k) => { const m = (zoom.a + zoom.b) / 2, s = Math.min(end, Math.max(20, (zoom.b - zoom.a) * k)); zoom.a = Math.max(0, Math.min(end - s, m - s / 2)); zoom.b = zoom.a + s; draw(); }, move = (k) => { const s = zoom.b - zoom.a; zoom.a = Math.max(0, Math.min(end - s, zoom.a + s * k)); zoom.b = zoom.a + s; draw(); };
    const px = (e) => Math.max(0, Math.min(canvas.clientWidth, e.clientX - canvas.getBoundingClientRect().left));
    const under = (e) => { const l = lanes[Math.floor((e.clientY - canvas.getBoundingClientRect().top) / each)], t = T(px(e)), w = l && l.warps.find((x) => x.start <= t && t < x.end); return w && { w, q: w.waits.find((x) => x.from <= t && t < x.to) }; };
    canvas.addEventListener("pointerdown", (e) => { if (e.button) return; drag = { a: px(e), b: null }; canvas.setPointerCapture(e.pointerId); });
    canvas.addEventListener("pointermove", (e) => {
      if (drag) { if (drag.b != null || Math.abs(px(e) - drag.a) > 4) { drag.b = px(e); tip(e, ""); draw(); } return; }
      const u = under(e);
      tip(e, u ? `Warp ${u.w.warp} of block ${u.w.block}, alive ${whole(u.w.end - u.w.start)} cycles. ` + (u.q ? `Waiting ${whole(u.q.to - u.q.from)} for ${u.q.line ? "line " + u.q.line + ", " : ""}${u.q.text}` : "No timed wait here") : "");
    });
    canvas.addEventListener("pointerup", (e) => { const d = drag; drag = null; if (!d) return; if (d.b != null) { const a = T(Math.min(d.a, d.b)), b = T(Math.max(d.a, d.b)); if (b - a > 1) { zoom.a = a; zoom.b = b; } draw(); } else { const u = under(e); if (u && u.q) choose(u.q.for); } });
    canvas.addEventListener("pointercancel", () => { drag = null; draw(); });
    canvas.addEventListener("pointerleave", (e) => tip(e, ""));
    redraw.push(draw);
    return [h("h3", {}, "One SM closely"), h("div", { class: "controls" }, h("select", { class: "field", "aria-label": "SM shown closely", onchange: (e) => { sm = +e.target.value; zoom = null; show(); } }, v.close.map((x) => h("option", { value: x.sm, selected: x.sm === c.sm }, `SM ${x.sm}`))), reset,
      h("button", { class: "btn", "aria-label": "Zoom out", onclick: () => by(2) }, "−"), h("button", { class: "btn", "aria-label": "Zoom in", onclick: () => by(0.5) }, "+"), h("button", { class: "btn", "aria-label": "Earlier", onclick: () => move(-0.4) }, "←"), h("button", { class: "btn", "aria-label": "Later", onclick: () => move(0.4) }, "→"),
      h("span", { class: "muted" }, `${many(c.warps.length, "warp")}, at most ${c.most_alive} at once. Each row is a place for one warp. Drag across to zoom.`)),
      key([["alive", "Alive"], ...v.waited_for.slice(0, 5).map((x) => [colours.get(x.row), `Waiting for ${x.line ? "line " + x.line + ", " : ""}${x.sass.split(/[\s,]/)[0]}`]), ...(v.waited_for.length > 5 ? [["c5", "Waiting for others"]] : [])]), h("div", { class: "plot" }, canvas)];
  }

  const DRAW = {
    warps(v) {
      const colours = new Map(v.waited_for.map((x, i) => [x.row, "c" + Math.min(5, i)]));
      return [h("h3", {}, "What warps waited for"), v.waited_for.length ? table(["Result of", "", ["Share of their time", "measured"], ["Cycles each time", "measured"], ["Waits", "measured"]], most(v.waited_for, 8, (x) => of(x.row, where(x.line), code(`#${x.row} ${x.sass}`), part(x.share), whole(x.cycles), whole(x.times)))) : h("p", { class: "note" }, "No wait was timed."),
        ...oneSm(v, colours), h("h3", {}, "Every SM"), h("p", { class: "note" }, "The stronger the colour, the more warps were alive. A faint end means the SM ran out of work before the others."), allSms(v)];
    },
    lanes(v) {
      return [h("h3", {}, "By source line"), table(["Line", ["Lanes on", "measured"], "", ["Part of all lost", "measured"], ["Times run", "measured"]], most(v.lines, 14, (r) => plain(where(r.line), part(1 - r.off), { wide: bar([[1 - r.off, "c0", "on"]]) }, part(r.part_of_all_lost), whole(r.runs)))),
        h("h3", {}, "By instruction, the most lanes off first"), table(["", "Line", ["Lanes on", "measured"], ["Least to most", "measured"], ["Times run", "measured"]], most([...v.instructions].sort((a, b) => a.on - b.on || a.row - b.row), 20, (r) => of(r.row, code(`#${r.row} ${r.text}`), where(r.line), `${few(r.on)} of 32`, `${r.least} to ${r.most}`, whole(r.runs))))];
    },
    memory(v) {
      return [h("h3", {}, "Loads, stores and atomics"), table(["", "Line", ["Lanes ask for", "measured"], ["Sectors touched", "measured"], ["Needed", "measured"], ["Used", "measured"], ["Next time", "measured"], ["Times run", "measured"]],
        most([...v.instructions].sort((a, b) => (b.sectors - b.sectors_needed) * b.runs - (a.sectors - a.sectors_needed) * a.runs), 20, (r) => of(r.row, code(`#${r.row} ${r.text}`), where(r.line), `${r.how}, ${r.bytes} bytes, ${r.pattern}${r.space === "shared" ? ", shared memory" : ""}`, r.used == null ? "–" : `${few(r.sectors)} in ${few(r.lines)} line${r.lines === 1 ? "" : "s"}`, few(r.sectors_needed), part(r.used), r.next == null ? "–" : `${r.next > 0 ? "+" : ""}${r.next.toLocaleString("en-US")} bytes`, whole(r.runs)))),
        h("h3", {}, "Places in memory"), table(["", ["Lines touched", "measured"], ["Spread over", "measured"], ["Touched by several warps", "measured"], ["Of those, written", "measured"]], v.places.map((p) => plain(p.name.replace("region", "Region"), whole(p.lines), KX.size(p.span), whole(p.shared), whole(p.written_and_shared)))),
        h("p", { class: "note" }, `A line is ${v.line_bytes} bytes and moves in sectors of ${v.sector_bytes}. Used is the part of the sectors touched that held bytes a lane asked for.`)];
    },
    caches(v) {
      const names = { l1: "L1", l2: "L2", dram: "Device memory", tlb1: "First TLB", tlb2: "Second TLB" }, tints = { first: "c1", taken: "c4", pushed: "c4", conflict: "c3", capacity: "c2" };
      return [h("h3", {}, "Where requests are answered"), table(["", ["Requests", "modelled"], ["Answered", "modelled"], "", ["Bytes used of those fetched", "modelled"]], v.levels.map((x) => plain(names[x.id] || x.id, whole(x.accesses), part(x.hits / (x.accesses || 1)),
        { wide: bar([[x.hits / (x.accesses || 1), "c0", "answered"], ...Object.entries(x.reasons).map(([k, n]) => [n / (x.accesses || 1), tints[k], MISSED[k]])]) }, x.fetched && x.used != null ? part(x.used / x.fetched) : "–"))),
        key([["c0", "Answered"], ...Object.entries(MISSED).filter(([k]) => v.levels.some((x) => x.reasons[k])).map(([k, t]) => [tints[k], "Missed: " + t[0].toLowerCase() + t.slice(1)])]),
        ...v.levels.filter((x) => x.kind === "cache").flatMap((x) => [h("h3", {}, `${names[x.id]}, by instruction`), table(["", "Line", ["Missed", "modelled"], ["Requests", "modelled"], ["Mostly because", "modelled"]], most([...x.instructions].sort((a, b) => b.misses - a.misses), 10, (r) => { const w = Object.entries(r.reasons).sort((a, b) => b[1] - a[1])[0]; return of(r.row, code(`#${r.row} ${r.text}`), where(r.line), whole(r.misses), whole(r.accesses), w && w[1] ? MISSED[w[0]] : r.passed ? "Writes pass by" : "–"); }))])];
    },
    registers(v) {
      const fits = (t) => Math.floor(t.warps / L.warps_a_block) * L.warps_a_block, here = v.table.find((t) => v.used <= t.registers);
      return [h("dl", { class: "facts" }, h("dt", {}, "Registers used"), h("dd", {}, v.used, " ", kind("read")), h("dt", {}, "Needed at once at the busiest place"), h("dd", {}, v.live_peak == null ? "Not known" : v.live_peak, " ", v.live_peak == null ? null : kind("read")),
        h("dt", {}, "Warps that fit an SM"), h("dd", {}, `${v.warps_fit}, or ${v.warps_in_whole_blocks} in whole blocks of ${L.warps_a_block} `, kind("modelled")), h("dt", {}, "Most seen alive at once"), h("dd", {}, v.most_alive_seen == null ? kind("unknown") : [v.most_alive_seen, " ", kind(real("measured"))])),
        h("h3", {}, "Fewer registers, more warps"), table(["Registers, up to", ["Warps that fit", "modelled"], ["In whole blocks", "modelled"], ""], v.table.map((t) => h("tr", { class: t === here ? "on" : "" }, cells([t === here ? h("b", {}, `${t.registers}, this kernel`) : t.registers, t.warps, fits(t), { wide: bar([[fits(t) / 48, t === here ? "c1" : "c0", ""]]) }]))))];
    },
    units(v) {
      const n = v.rows.length || 1, names = Object.entries(v.units), clean = (u) => u.replace(/_/g, " ");
      return [h("h3", {}, "Instructions by unit"), table(["Unit", ["Instructions", "read"], ""], names.map(([u, k]) => plain(clean(u), whole(k), { wide: bar([[k / n, "c0", ""]]) }))),
        h("h3", {}, "Every instruction"), table(["", "Line", "Unit", "Takes it for", ...(v.scheduling ? [["Stall count", "read"], ["Waits for", "read"]] : [])], most(v.rows, 60, (r) => of(r.row, code(`#${r.row} ${r.sass}`), where(r.line), [clean(r.can.join(" or ")) || "none", " ", kind(real(r.can_from), true)], [r.busy == null ? "" : `${few(r.busy)} cycles `, kind(real(r.busy_kind), true)],
          ...(v.scheduling ? [r.control ? r.control.stall + (r.control.yields ? ", may switch warp" : "") : "–", r.waits.length ? r.waits.map((w) => w.on.map((o) => `#${o.row}` + (o.from_the_turn_before ? " of the turn before" : "")).join(", ") || "a barrier nothing here sets").join("; ") : "–"] : [])))),
        h("div", { class: "key" }, ["measured", "elsewhere", "unknown"].map((k) => kind(real(k))))];
    },
    slots(v) {
      const s = v.slots, all = s.all || 1, lost = Object.entries(s).filter(([k]) => k !== "all" && k !== "used"), says = (k) => LOST[k] || `The ${k.slice(5).replace(/_/g, " ")} unit was busy`, tint = (i) => "c" + Math.min(5, i + 1);
      const count = h("input", { class: "field", type: "number", min: 1, max: 48, value: v.warps, onchange: (e) => { const n = Math.round(+e.target.value); if (n >= 1 && n <= 48) { warps = n; show(); } else e.target.value = v.warps; } });
      return [h("div", { class: "controls" }, h("label", {}, "Warps on the SM", count), h("label", {}, "Loads answered by", h("select", { class: "field", onchange: (e) => { answered = e.target.value; show(); } }, [["l1", "L1"], ["l2", "L2"], ["memory", "Device memory"]].map(([k, t]) => h("option", { value: k, selected: k === v.answered }, t))))),
        bar([[s.used / all, "c0", "Used"], ...lost.map(([k, n], i) => [n / all, tint(i), says(k)])], true),
        table(["", ["Of all slots", "modelled"], ["Slots", "modelled"]], [plain([h("i", { class: "sw", style: "background:var(--c0)" }), " Used"], part(s.used / all), whole(s.used)), ...lost.map(([k, n], i) => plain([h("i", { class: "sw", style: `background:var(--${tint(i)})` }), " " + says(k)], part(n / all), whole(n)))]),
        h("h3", {}, "What the most slots were lost to"), table(["", "Line", ["Slots lost", "modelled"], "Because"], v.worst.map((w) => of(w.row, code(`#${w.row} ${w.sass}`), where(w.line), whole(w.slots), says(w.cause)))),
        h("h3", {}, "How busy each unit was"), table(["Unit", ["Busy", "modelled"], ""], Object.entries(v.units).filter(([, u]) => u.busy_cycles).map(([u, x]) => plain(u.replace(/_/g, " "), part(x.share), { wide: bar([[Math.min(1, x.share), "c0", ""]]) }))),
        h("h3", {}, "Not in the model"), h("ul", {}, v.left_out.map((x) => h("li", {}, x[0].toUpperCase() + x.slice(1))))];
    },
  };
  function glance() {
    const inputs = Object.entries(L.inputs || {}).map(([k, v]) => `${k} = ${Array.isArray(v) ? v.join(" × ") : v}`).join(", ");
    return [table(["View", "What it found", "From"], L.glance.map((g) => h("tr", { tabindex: 0, onclick: () => pickTab(g.view), onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pickTab(g.view); } } }, h("td", {}, h("b", {}, g.title)), h("td", {}, g.missing ? "Not known: " + g.missing[0].toLowerCase() + g.missing.slice(1) : g.headline), h("td", {}, kind(g.source)))), "left glance"),
      ...(L.answers.length ? [h("h3", {}, "Saved answers about this kernel"), h("ul", {}, L.answers.map((a) => h("li", {}, a.answer + (a.same_inputs ? "" : " (with other inputs)") + " ", a.timeline ? h("a", { href: a.timeline }, "Its timeline") : null)))] : []),
      h("h3", {}, "The launch"), h("dl", { class: "facts" }, [["Kernel", `${L.function} in ${L.file}`], ["Card", L.launched ? `NVIDIA ${L.gpu}` : `Compiled for an NVIDIA ${L.gpu}, not launched`], ...(L.blocks ? [["Size", `${many(L.blocks, "block")} of ${many(L.warps_a_block, "warp")}`]] : []), ...(inputs ? [["Inputs", inputs]] : []), ...(L.made_up.length ? [["Made up by the tool", L.made_up.join("; ")]] : [])].flatMap(([a, b]) => [h("dt", {}, a), h("dd", {}, b)])),
      ...(L.notes.length ? [h("ul", {}, L.notes.map((n) => h("li", {}, n)))] : [])];
  }

  function say(v) {
    const lead = v ? v.headline : L.launched ? `${L.function} in ${L.file}` : `${L.function} in ${L.file} was compiled, not launched`;
    $("say").replaceChildren(h("p", { class: "lead" }, lead), h("p", { class: "muted" }, L.made ? h("span", { class: "madeup" }, "Made up, for a test. ") : null, v ? `${v.asks} ` : "", v ? kind(v.source) : "One launch, looked at in seven ways. Choose an instruction to see what each says of it."));
  }
  async function show() {
    if (!L) return;
    const now = ++turn, out = $("out"), name = tab;
    address();
    if (name === "glance") { say(null); redraw = []; out.replaceChildren(...glance()); out.scrollTop = 0; return; }
    const body = { key: L.key, view: name, ...(name === "slots" ? { ...(warps && { warps }), answered } : {}) }, id = JSON.stringify(body);
    try {
      if (!got[id]) { $("busy").hidden = false; got[id] = await call("view", body); }
      if (now !== turn) return;
      const v = got[id], same = out.dataset.view === name, at = out.scrollTop;
      redraw = [];
      say(v);
      out.replaceChildren(...(v.checked ? [h("p", { class: v.checked.startsWith("Checked:") ? "note" : "warnline" }, v.checked)] : []), ...(v.missing ? [h("p", { class: "empty" }, h("b", {}, "Not known for this launch"), v.missing)] : DRAW[name](v)),
        ...(v.notes.length ? [h("h3", {}, "Keep in mind"), h("ul", {}, v.notes.map((n) => h("li", {}, n)))] : []),
        ...(v.numbers.length ? [h("h3", {}, "Where the numbers come from"), table(["From", "Number", "How"], v.numbers.map((n) => plain(kind(n.kind), h("code", {}, n.number), n.how[0].toUpperCase() + n.how.slice(1))), "from")] : []));
      out.dataset.view = name; out.scrollTop = same ? at : 0;
      redraw.forEach((f) => f());
    } catch (err) { if (now === turn) out.replaceChildren(h("p", { class: "error" }, err.message)); }
    if (now === turn) $("busy").hidden = true;
  }

  /* the listing, and the instruction chosen */
  function listing() {
    const words = $("find").value.trim().toLowerCase(), line = /^line (\d+)$/.exec(words);
    const rows = L.listing.filter(([r, l, s]) => !words || (line ? l === +line[1] : `#${r} ${s}`.toLowerCase().includes(words)));
    $("code").replaceChildren(...(rows.length ? rows.map(([r, l, s]) => h("div", { role: "option", id: "i" + r, "data-row": r, "data-line": l || "", "aria-selected": String(r === row), onclick: () => choose(r) }, h("span", {}, "#" + r), h("span", { title: text(l) }, l || ""), h("span", {}, s))) : [h("p", { class: "note" }, "No instruction matches.")]));
    mark(true);
  }
  function mark(scroll) {
    const line = row == null ? null : L.listing.find((x) => x[0] === row)[1];
    for (const e of $("code").querySelectorAll("[data-row]")) { e.setAttribute("aria-selected", String(+e.dataset.row === row)); e.classList.toggle("line", !!line && +e.dataset.line === line); }
    for (const e of $("out").querySelectorAll("tr[data-row]")) e.classList.toggle("on", +e.dataset.row === row);
    const e = row == null ? null : $("i" + row);
    $("code").setAttribute("aria-activedescendant", e ? e.id : "");
    if (e && scroll) e.scrollIntoView({ block: "nearest" });
  }
  async function choose(r) {
    row = r; mark(true); address();
    const box = $("picked"), now = ++asked;
    if (r == null) return box.replaceChildren(h("h2", {}, "No instruction chosen"), h("p", { class: "src" }, "Choose one here or in a view to see what every view says of it."));
    const [, line, sass] = L.listing.find((x) => x[0] === r), top = () => [h("h2", {}, `#${r} ${sass}`), line ? h("p", { class: "src" }, `Line ${line}`, text(line) ? [": ", h("code", {}, text(line))] : "") : null].filter(Boolean);
    box.replaceChildren(...top(), h("p", { class: "src" }, "Looking…"));
    try {
      const x = await call("row", { key: L.key, row: r });
      if (now !== asked) return;
      box.replaceChildren(...top(), h("dl", { class: "facts" }, x.facts.flatMap((f) => [h("dt", {}, h("button", { class: "link", title: "Open this view", onclick: () => pickTab(f.view) }, f.name)), h("dd", { title: f.how }, f.value, " ", kind(f.kind))]),
        x.waits_for.length ? [h("dt", {}, "Waits for"), h("dd", {}, x.waits_for.map((w) => h("div", {}, h("button", { class: "link", onclick: () => choose(w.row) }, `#${w.row} ${w.sass}`), w.from_the_turn_before ? " of the turn before" : "")), kind("read"))] : []));
      box.scrollTop = 0;
    } catch (err) { if (now === asked) box.replaceChildren(...top(), h("p", { class: "error" }, err.message)); }
  }
  function step(d) { const all = [...$("code").querySelectorAll("[data-row]")].map((e) => +e.dataset.row), i = all.indexOf(row); if (all.length) choose(all[i < 0 ? 0 : Math.max(0, Math.min(all.length - 1, i + d))]); }

  const address = () => { if (L) history.replaceState(null, "", `#${L.key}` + (tab === "glance" ? "" : "&view=" + tab) + (row == null ? "" : "&row=" + row)); };
  async function open(body, want = {}) {
    $("busy").hidden = false;
    try {
      const x = await call("open", body);
      L = x; got = {}; row = null; sm = zoom = null; warps = null; answered = "l1";
      document.title = `${L.title} · CUDA launch`;
      if (want.row != null && L.listing.some((r) => r[0] === want.row)) row = want.row;
      const r = row;
      $("find").value = ""; listing(); choose(r);
      pickTab(NAMES.some((n) => n[0] === want.view) ? want.view : "glance");
      call("state").then((s) => { S = s; choices(); }).catch(() => {});
    } catch (err) { const e = h("p", { class: "error" }, err.message); if (L) { $("say").prepend(e); setTimeout(() => e.remove(), 12000); choices(); } else $("say").replaceChildren(e); }
    $("busy").hidden = true;
  }
  function choices() {
    const now = L ? L.key : "", o = (v, t) => h("option", { value: v, selected: v === now }, t), known = [...S.examples, ...S.kept].some((x) => x.key === now);
    $("pick").replaceChildren(...(L && !known ? [o(now, L.title)] : []), h("optgroup", { label: "Examples" }, S.examples.map((e) => o(e.key, e.title))),
      ...(S.kept.length ? [h("optgroup", { label: "Kept here" }, S.kept.map((r) => o(r.key, `${r.title}${r.made ? " (made up)" : ""}, ${new Date(r.when * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}`)))] : []));
  }
  function follow() {
    const q = new URLSearchParams(location.hash.slice(1)), id = q.get("launch") ? "launch=" + q.get("launch") : q.get("example") ? "example=" + q.get("example") : null, want = { view: q.get("view"), row: /^\d+$/.test(q.get("row") || "") ? +q.get("row") : null };
    return open(q.get("answer") ? { answer: q.get("answer") } : { key: id || "example=blend" }, want);
  }
  function file(list) {
    const f = list[0];
    if (!f) return;
    const r = new FileReader();
    r.onload = () => open({ name: f.name, data: r.result.slice(r.result.indexOf(",") + 1) });
    r.onerror = () => $("say").prepend(h("p", { class: "error" }, "That file couldn't be read."));
    r.readAsDataURL(f);
  }

  const own = () => [h("p", {}, "This page only reads recordings. To record a launch of your own kernel, run this in a terminal. It runs the kernel on an NVIDIA L4 in your own Modal account, costs 2 to 4 cents, and asks before it starts. The recording then opens here."), KX.command(`${KX.me} launch take KERNEL.cu`)];
  function record() {
    $("about").className = "help";
    $("about").replaceChildren(h("h2", {}, "Record your own kernel"), ...own(), h("p", { style: "margin-top:12px" }, h("button", { class: "btn", onclick: () => $("about").close() }, "Close")));
    $("about").showModal();
  }
  function help() {
    $("about").className = "help";
    $("about").replaceChildren(h("h2", {}, "CUDA launch"), h("p", {}, "One launch of a CUDA kernel was recorded once. The seven views read that recording: they run nothing and cost nothing."),
      h("dl", {}, [["1 to 8", "Go to a view"], ["Up and down", "The instruction before and after, in the list"], ["Drag across an SM", "Zoom to that part"], ["Esc", "Choose no instruction"], ["⌘K", "All commands"]].flatMap(([a, b]) => [h("dt", {}, a), h("dd", {}, b)])),
      h("h3", {}, "Where a number comes from"), h("div", {}, Object.keys(L ? L.kinds : {}).map((k) => h("p", {}, kind(k)))),
      h("h3", {}, "Record your own"), ...own(),
      h("p", { style: "margin-top:12px" }, h("button", { class: "btn", onclick: () => $("about").close() }, "Close")));
    $("about").showModal();
  }
  const palette = KX.palette(() => [...NAMES.map(([id, t], i) => [t, () => pickTab(id), String(i + 1)]), ["Open a file", () => $("file").click()], ["Record your own kernel", record], ...S.examples.map((e) => ["Example: " + e.title, () => open({ key: e.key })]), ["Switch light and dark", KX.flip], ["Help", help, "?"]]);
  const pickTab = KX.tabs($("tabs"), NAMES, (id) => { tab = id; show(); }, "launch.tab");
  $("commands").addEventListener("click", palette); $("help").addEventListener("click", help);
  $("record").addEventListener("click", record); $("open").addEventListener("click", () => $("file").click());
  $("file").addEventListener("change", () => { file($("file").files); $("file").value = ""; });
  $("pick").addEventListener("change", () => open({ key: $("pick").value }, { view: tab }));
  $("find").addEventListener("input", listing);
  $("code").addEventListener("keydown", (e) => { const d = { ArrowDown: 1, ArrowUp: -1, PageDown: 20, PageUp: -20 }[e.key]; if (d && L) { e.preventDefault(); step(d); } });
  document.addEventListener("dragover", (e) => { e.preventDefault(); document.body.classList.add("drop"); });
  document.addEventListener("dragleave", (e) => { if (!e.relatedTarget) document.body.classList.remove("drop"); });
  document.addEventListener("drop", (e) => { e.preventDefault(); document.body.classList.remove("drop"); file(e.dataTransfer.files); });
  KX.keys({ "mod+k": palette, "?": help, "shift+?": help, escape: () => { if (L) choose(null); }, ...Object.fromEntries(NAMES.map(([id], i) => [String(i + 1), () => pickTab(id)])) });
  KX.splitter($("divide"), { get: () => store.get("launch.w", 0.68), set: (f) => { store.set("launch.w", f); $("main").style.setProperty("--w", 100 * f + "%"); }, min: 0.4, max: 0.85 });
  new ResizeObserver(() => redraw.forEach((f) => f())).observe($("out"));
  new MutationObserver(() => redraw.forEach((f) => f())).observe(document.documentElement, { attributes: true, attributeFilter: ["data-theme"] });
  KX.theme();
  addEventListener("hashchange", follow);
  follow();
})();
