/* moments.js: a program's own labels, why some of their calls were slow, and its locks. perf/moments.py works it out; this only draws it and starts nothing.
   KXMoments.make(id, options) gives one section. */
"use strict";
window.KXMoments = (() => {
  const { h, call, tip, kind } = KX;
  const base = (f) => String(f).split("/").pop();
  const time = (s) => (s == null ? "–" : KXFlame.amount(s, "s"));
  const count = (x) => (x == null ? "–" : x.toLocaleString("en-US"));
  const pct = (x) => (x == null ? "–" : x > 0 && x < 0.005 ? "<1%" : Math.round(100 * x) + "%");
  const up = (s) => s[0].toUpperCase() + s.slice(1);
  const named = (s) => (/^(the|a) /.test(s) ? up(s) : s);            // a lock's name from the code stays as it is written there

  function make(id, { source }) {
    let D = null, label = null, lock = null;
    const top = h("div"), one = h("div", { "aria-live": "polite" }), locks = h("div"), held = h("div", { "aria-live": "polite" }), warn = h("div");
    const box = h("section", { class: "marks", "aria-label": "Labels, slow moments and locks" }, h("h2", {}, "Your labels, slow moments and locks"), h("p", { class: "muted" }, "Opening…"));
    const place = (x) => (x && x.file && x.line ? h("button", { class: "link", onclick: (e) => { e.stopPropagation(); source(x.file, x.line); } }, `${base(x.file)}:${x.line}`) : null);
    /* A sentence with the lines it names made into links. */
    const linked = (said, ...at) => {
      let out = [said];
      for (const x of at) {
        const b = place(x), t = b && b.textContent, i = b ? out.findIndex((y) => typeof y === "string" && y.includes(t)) : -1;
        if (i >= 0) { const y = out[i], j = y.indexOf(t); out = [...out.slice(0, i), y.slice(0, j), b, y.slice(j + t.length), ...out.slice(i + 1)]; }
      }
      return out;
    };
    const table = (heads, rows, left = [0]) => h("div", { style: "overflow-x:auto" }, h("table", { class: "t" }, h("thead", {}, h("tr", {}, heads.map((x, i) => h("th", { class: left.includes(i) && "l" }, x)))),
      h("tbody", {}, rows.map((r) => h("tr", r.go ? { class: r.on ? "on" : "", tabindex: 0, "aria-selected": !!r.on, onclick: r.go, onkeydown: (e) => { if ((e.key === "Enter" || e.key === " ") && e.target === e.currentTarget) { e.preventDefault(); r.go(true); } } } : {},
        (r.cells || r).map((x, i) => h("td", { class: left.includes(i) && "l" }, x == null ? "–" : x)))))));
    const note = (...x) => h("p", { class: "muted", style: "margin-top:6px" }, ...x);

    async function load() {
      try { D = await call("moments", { id }); } catch (e) { return box.replaceChildren(h("h2", {}, "Your labels, slow moments and locks"), h("p", { class: "muted" }, e.message)); }
      label = (D.labels.find((l) => l.slow && !l.slow.few) || D.labels.find((l) => l.kind === "region") || D.labels[0] || {}).name;
      lock = D.locks && D.locks.locks.length ? 0 : null;
      box.replaceChildren(h("h2", {}, "Your labels and their slow moments"), top, one, h("h2", { style: "margin-top:22px" }, "Locks"), warn, locks, held);
      labels(); lockRows();
    }

    /* ---- labels */
    function labels() {
      if (!D.labels.length) { one.replaceChildren(); return top.replaceChildren(h("p", { class: "muted" }, "This program has no labels. " + D.how)); }
      top.replaceChildren(table(["Label", "Times", "In all", "Usual", "90th", "99th", "Worst", "Slow"], D.labels.map((l) => {
        const s = l.seconds || {}, region = l.kind === "region";
        return { on: l.name === label, go: (keys) => { label = l.name; labels(); if (keys === true) top.querySelector("tr.on")?.focus(); }, cells: [h("span", {}, l.name, " ", h("span", { class: "muted" }, region ? "" : l.kind === "event" ? "event, gaps between two " : "value "), place(l)), count(l.count),
          region ? time(s.total) : "–", time(s.median), time(s.p90), time(s.p99), time(s.longest), l.slow ? count(l.slow.count) : region ? "0" : "–"] };
      })), note("A dash under 90th or 99th means too few calls to tell. Choose a label to see its calls."));
      detail();
    }
    function detail() {
      const l = D.labels.find((x) => x.name === label), s = l.full, numbered = !!s && s.examples.some((e) => e.number != null), out = [h("h3", {}, l.name, " ", kind(l.source))];
      if (l.value) out.push(h("p", {}, `Values from ${+l.value.least.toPrecision(4)} to ${+l.value.most.toPrecision(4)}, ${+l.value.mean.toPrecision(4)} on average.`));
      if (l.kind === "region" && l.boxes) out.push(chart(l));
      if (s) {
        out.push(h("p", { style: "margin-top:10px" }, h("b", {}, `${count(s.count)} of ${count(l.count)} were slow`), `: they took over ${time(s.over)}, where the usual is ${time(l.seconds.median)}.`));
        if (s.few) out.push(note("Too few to say why. What is below are the facts of single calls, without a reason."));
        else out.push(table(["Why", "Calls", "More than usual", "Kind"], s.reasons.map((g) => [h("span", {}, ...linked(up(g.said), g, g.by), " ", g.numbers.length ? h("span", { class: "muted" }, ` Numbers ${[...g.numbers].sort((a, b) => a - b).join(", ")}.`) : "", g.fixable ? "" : h("span", { class: "muted" }, " No change to the program saves this.")), count(g.count), time(g.seconds), kind(g.source)]), [0, 3]),
          s.both ? note(`${count(s.both)} of them had more than one reason, so the rows add up to more than the slow calls.`) : null);
        out.push(h("h3", {}, "The slowest, one by one"), table(["Began", ...(numbered ? ["Number"] : []), "Took", "Made of"], s.examples.map((e) => [time(e.start), ...(numbered ? [e.number == null ? "–" : count(e.number)] : []), time(e.end - e.start), e.parts.slice(0, 4).map((p) => `${p.name} ${time(p.seconds)}`).join(", ") || "Not known"]), [numbered ? 3 : 2]),
          s.ordinary ? note(`An ordinary one takes ${time(s.ordinary.seconds)}: ${s.ordinary.parts.slice(0, 3).map((p) => `${p.name} ${time(p.seconds)}`).join(", ")}.`) : null);
      } else if (l.kind === "region") out.push(note("No call took much longer than the usual."));
      if (l.waits && l.waits.length) out.push(h("h3", {}, "What it waited for, all calls together"), table(["Wait", "Time", "Line"], l.waits.map((w) => [up(w.item), time(w.seconds), place(w)]), [0, 2]));
      one.replaceChildren(...out.filter(Boolean));
    }
    /* Calls by how long they took. A bar's height is the time that went into them, so that a few very slow ones can be seen beside many quick ones. */
    function chart(l) {
      const host = h("div", { class: "fover mhist" }), over = l.slow ? l.slow.over : Infinity, bars = new Map();
      for (const [a, b, n] of l.boxes) {
        const k = Math.floor(Math.log2(Math.max(a, 1e-9) * 1e9) * 4 + 1e-9), slow = a >= over * 0.9999, key = k + (slow ? "s" : ""), r = bars.get(key) || { k, slow, a, b, n: 0, t: 0 };
        r.a = Math.min(r.a, a); r.b = Math.max(r.b, b); r.n += n; r.t += n * (a + b) / 2; bars.set(key, r);
      }
      const rows = [...bars.values()].sort((x, y) => x.a - y.a), first = rows[0].k, last = rows[rows.length - 1].k, most = Math.max(...rows.map((r) => r.t));
      const draw = () => {
        const w = Math.max(280, host.clientWidth || 700), tall = 138, left = 58, right = 8, bottom = 20, n = last - first + 1, slot = Math.min(26, (w - left - right) / n), y = (v) => 14 + (1 - v / most) * (tall - bottom - 14), kids = [];
        const step = [1, 2, 5].flatMap((m) => Array.from({ length: 13 }, (_, i) => m * 10 ** (i - 9))).sort((a, b) => a - b).find((s) => most / s <= 3.5) || most;
        for (let v = 0; v <= most * 1.0001; v += step) kids.push(h("line", { x1: left, x2: w - right, y1: y(v), y2: y(v), class: "g" }), h("text", { x: left - 6, y: y(v) + 4, "text-anchor": "end" }, v ? time(v) : "0"));
        const every = Math.max(4, Math.ceil(62 / slot / 4) * 4);
        for (let k = Math.ceil(first / every) * every; k <= last; k += every) kids.push(h("text", { x: left + (k - first) * slot, y: tall - 4, "text-anchor": k === first ? "start" : "middle" }, time(2 ** (k / 4) / 1e9)));
        rows.forEach((r) => {
          const x = left + (r.k - first) * slot, high = Math.max(2, y(0) - y(r.t)), wide = Math.max(1.5, slot - 2), q = Math.min(4, high, wide / 2);
          const words = `${count(r.n)} call${r.n === 1 ? "" : "s"} of ${time(r.a)} to ${time(r.b)}, ${time(r.t)} in all${r.slow ? ", slow" : ""}`;
          kids.push(h("path", { d: `M${x} ${y(0)}V${y(0) - high + q}q0 ${-q} ${q} ${-q}h${wide - 2 * q}q${q} 0 ${q} ${q}V${y(0)}z`, fill: r.slow ? "var(--s2)" : "var(--s1)" }), h("rect", { x, y: 0, width: slot, height: y(0), fill: "transparent", onmousemove: (e) => tip(e, words), onmouseleave: () => tip() }));
        });
        host.replaceChildren(h("svg", { viewBox: `0 0 ${w} ${tall}`, height: tall, role: "img", "aria-label": `Time that went into calls of ${l.name}, by how long they took: ${rows.map((r) => `${count(r.n)} of ${time(r.a)} to ${time(r.b)}${r.slow ? ", slow" : ""}`).join("; ")}` }, kids));
      };
      requestAnimationFrame(draw);
      new ResizeObserver(() => { if (host.isConnected) draw(); }).observe(host);
      return h("div", {}, h("p", { class: "muted" }, "Calls by how long they took, on a scale that doubles. The height is the time that went into them."),
        h("div", { class: "legend" }, h("span", {}, h("i", { class: "fkey", style: "background:var(--s1)" }), "Ordinary"), l.slow ? h("span", {}, h("i", { class: "fkey", style: "background:var(--s2)" }), `Slow, over ${time(over)}`) : null), host);
    }

    /* ---- locks */
    function lockRows() {
      const L = D.locks;
      if (!L || !L.locks.length) { locks.replaceChildren(h("p", { class: "muted" }, "No lock of the program's own was seen.")); held.replaceChildren(); return warnings(L); }
      warnings(L);
      locks.replaceChildren(table(["Lock", "Kind", "Waits", "Waited", "Longest", "Held", "Longest held", "Busy"], L.locks.map((r, i) => ({ on: i === lock, go: (keys) => { lock = i; lockRows(); if (keys === true) locks.querySelector("tr.on")?.focus(); },
        cells: [named(r.name), up(r.kind), count(r.waited ? r.waited.count : 0), time(r.waited && r.waited.total), time(r.waited && r.waited.longest), time(r.held && r.held.total), time(r.held && r.held.longest), pct(r.busy)] })), [0, 1]),
        note(`Waited is added up over all threads. Busy is the part of the run in which someone had it.${L.locks.some((r) => r.waited && r.waited.count) ? "" : " No thread waited for any of them."}${L.never_waited_for ? ` ${count(L.never_waited_for)} more ${L.never_waited_for === 1 ? "lock" : "locks"} never made a thread wait.` : ""}`));
      const r = L.locks[lock], signal = r.kind === "condition" || r.kind === "semaphore", out = [h("h3", {}, named(r.name), " ", kind(r.source))];
      if (r.waited) out.push(over(L.times[lock], r.name));
      if (r.held_by.length) out.push(h("h3", {}, "Who had it while others waited"), table(["Taken at", "Threads", "Others waited", "What it did meanwhile"], r.held_by.map((x) => [place(x) || "Not known", count(x.threads), time(x.seconds), x.while.map((w) => `${w.name} ${time(w.seconds)}${w.line ? ` (${base(w.file)}:${w.line})` : ""}`).join(", ") || "Not known"]), [0, 3]));
      if (r.woken_by) out.push(note(`Woken by ${r.woken_by.map((x) => `${x.thread || "a thread that isn't known"} (${count(x.count)})`).join(", ")}.`));
      if (r.waiters.length) out.push(h("h3", {}, "Who waited"), table(["Thread", "At", "Times", "Waited"], r.waiters.map((x) => [x.thread || "Not known", place(x) || "Not known", count(x.count), time(x.seconds)]), [0, 1]));
      if (!signal && r.waited && r.handed_over > 0.02 * r.waited.total) out.push(note(`For ${time(r.handed_over)} of the waiting the lock had been let go, and the next thread wasn't running yet.`));
      if (!signal && r.waited && r.holder_unseen > 0.02 * r.waited.total) out.push(note(`For ${time(r.holder_unseen)} of the waiting it isn't known who had it.`));
      if (!r.waited && r.taken_at.length) out.push(table(["Taken at", "Times", "Held"], r.taken_at.map((x) => [place(x), count(x.count), time(x.seconds)]), [0]));
      held.replaceChildren(...out);
    }
    function warnings(L) {
      if (!L) return warn.replaceChildren();
      warn.replaceChildren(...L.orders.map((o) => h("div", { class: "deadlock" }, h("b", {}, "⚠ Possible deadlock: ", o.locks.join(", ")), " are taken in opposite orders.",
        o.steps.map((s) => h("div", {}, `${s.thread || "A thread"} held ${s.holds}, from `, place(s.held_since) || "a line that isn't known", `, and asked for ${s.asks} at `, place(s) || "a line that isn't known", ".")), h("div", { class: "muted" }, o.said))),
        ...L.chains.map((c) => h("div", { class: "tip-row" }, h("b", {}, "Chain of waiting"), `, ${count(c.count)} times, ${time(c.seconds)}`, c.steps.map((s, i) => h("div", { style: `padding-left:${i * 14}px` }, s.lock ? `${s.thread || "A thread"} waits for ${s.lock} at ` : `${s.thread || "A thread"}: ${s.does || "its own work"} `, place(s))))));
    }
    function over(bins, name) {
      const host = h("div", { class: "fover" });
      if (!bins || !bins.length) return host;
      const most = Math.max(...bins) || 1;
      const draw = () => {
        const w = Math.max(280, host.clientWidth || 700), tall = 74, left = 58, slot = (w - left - 8) / bins.length, base_ = tall - 18, kids = [h("line", { x1: left, x2: w - 8, y1: base_, y2: base_, class: "g" }), h("text", { x: left - 6, y: 14, "text-anchor": "end" }, time(most)), h("text", { x: left, y: tall - 4 }, "start"), h("text", { x: w - 8, y: tall - 4, "text-anchor": "end" }, "end of the run")];
        bins.forEach((v, i) => { const high = v ? Math.max(2, v / most * (base_ - 8)) : 0, x = left + i * slot; kids.push(h("rect", { x, y: base_ - high, width: Math.max(1, slot - 2), height: high, rx: Math.min(2, high / 2), fill: "var(--s1)" }), h("rect", { x, y: 0, width: slot, height: base_, fill: "transparent", onmousemove: (e) => tip(e, `${time(v)} of waiting between ${pct(i / bins.length)} and ${pct((i + 1) / bins.length)} of the run`), onmouseleave: () => tip() })); });
        host.replaceChildren(h("svg", { viewBox: `0 0 ${w} ${tall}`, height: tall, role: "img", "aria-label": `Waiting for ${name} over the run. The most in one part is ${time(most)}` }, kids));
      };
      requestAnimationFrame(draw);
      new ResizeObserver(() => { if (host.isConnected) draw(); }).observe(host);
      return h("div", {}, h("p", { class: "muted" }, "Time threads waited for it, over the run"), host);
    }
    load();
    return box;
  }
  return { make };
})();
