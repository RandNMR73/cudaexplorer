/* pairs.js: which two instructions start in the same cycle, asked on the page; and which results come sooner or later than their kind's latency. app.js draws it under the core. */
const KXPairs = (() => {
  const WORD = { together: "Together", apart: "Apart", open: "Not known for sure" }, SIGN = { together: "●", apart: "–", open: "?" };
  /* tools: h, kind, web, amount, table, call, redraw. board: {id, build}. d: what /inside gave. S: this view's own state, by board. */
  function view(tools, board, d, S) {
    const { h, kind, web, amount, table, call, redraw } = tools;
    const order = (d.cores[0] || {}).order === "in", own = S[board.id] = S[board.id] || { first: "", second: "", got: null, error: "" };
    const from = (v) => [v.kind && kind(v.kind), v.by && h("span", { class: "muted" }, " by " + v.by), v.weak && h("span", { class: "weak" }, "weak source")];
    const out = [];
    if (order) {
      const ask = async (first, second) => {
        Object.assign(own, { first, second, error: "", busy: true });
        try { own.got = await call("pair", { board: board.id, first, second }); } catch (e) { own.got = null; own.error = e.message; }
        own.busy = false; redraw();
      };
      const field = (k, label) => h("input", { class: "field", id: "pair-" + k, "aria-label": label, placeholder: label, value: own[k], spellcheck: "false", oninput: (e) => { own[k] = e.target.value; }, onkeydown: (e) => { if (e.key === "Enter") go(); } });
      const go = () => { if (own.first.trim() && own.second.trim()) ask(own.first, own.second); else { own.error = "Write two instructions first."; own.got = null; redraw(); } };
      const got = own.got;
      out.push(h("div", { class: "about pairs" }, h("h3", {}, "Can these two start together?"),
        h("form", { onsubmit: (e) => { e.preventDefault(); go(); } }, field("first", "First instruction"), field("second", "The one after it"), h("button", { class: "btn", type: "submit" }, "Ask"),
          got && h("button", { class: "btn quiet", type: "button", onclick: () => ask(own.second, own.first) }, "Other way round")),
        own.error && h("p", { class: "bad" }, own.error),
        got && h("div", { class: "answer" }, h("b", { class: got.can }, got.says + "."), h("ul", {}, got.reasons.map((r) => h("li", { class: r.decides ? "" : "also" }, r.text, from(r), r.note && h("p", {}, r.note), r.source && h("p", { class: "from" }, web(r.source))))))));
      const m = d.pairs;
      if (m) out.push(h("div", { class: "about" }, h("h3", {}, "Every kind of work after every other"), h("p", {}, "The row starts first, the column beside it. Their registers are taken as unrelated. Choose a cell for the reason.")),
        h("div", { class: "wrap" }, h("table", { class: "grid", "aria-label": "Which kinds of work start together" }, h("thead", {}, h("tr", {}, h("th", {}), m.kinds.map((k) => h("th", { scope: "col", title: k.name }, h("span", {}, k.id))))),
          h("tbody", {}, m.kinds.map((a, i) => h("tr", {}, h("th", { scope: "row", title: a.example }, a.name), m.kinds.map((b, j) => { const c = m.cells[i][j], says = `${a.name}, then ${b.name}: ${WORD[c]}`;
            return h("td", {}, h("button", { class: c, title: says, "aria-label": says, onclick: () => ask(a.id, b.id) }, SIGN[c])); })))))),
        h("p", { class: "note" }, Object.keys(WORD).map((k) => h("span", { class: "key " + k }, SIGN[k] + " " + WORD[k]))));
    }
    if (d.feeds.length || d.late.length) out.push(h("div", { class: "about" }, h("h3", {}, "Results that come sooner or later than that"), h("p", {}, "Counted from the start of the instruction that makes the result.")),
      table(["From", "To", "Ready after", "Usually", ""], [...d.feeds.map((f) => row([f.from, f.to.join(", ") + (f.as ? `, as the ${f.as}` : ""), f.latency.value === 0 ? "The same cycle" : amount(f.latency), f.usual == null ? "Not known" : f.usual + (f.usual === 1 ? " cycle" : " cycles")], f.latency)),
        ...d.late.map((f) => row(["Anything", `The sum of ${f.to}`, `May come ${amount(f.late)} later`, ""], f.late))]));
    function row(cells, v) { return h("tr", { title: v.note || "" }, cells.map((x) => h("td", {}, x)), h("td", {}, kind(v.kind), " ", h("a", { href: v.source, target: "_blank", rel: "noreferrer" }, v.by || "source"), v.weak && h("span", { class: "weak" }, "weak source"))); }
    return out;
  }
  return { view };
})();
if (typeof module !== "undefined") module.exports = KXPairs;
