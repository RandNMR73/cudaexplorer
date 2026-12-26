/* Prove's own part of the page: the signals at the moment that matters, ready-made rules to pick, and two versions to compare. */
const ASKS = {
  handshake: ["A handshake holds its data", ["Valid", "Ready", "Data (may be several, with commas)"]], fifo: ["A FIFO never overflows", ["A word goes in when", "A word comes out when", "Words it holds", "Its count, if it has one"]],
  order: ["Words come out in order", ["A word goes in when", "The word that goes in", "A word comes out when", "The word that comes out", "Words it holds"]], onehot: ["Exactly one bit is set", ["Signal"]], onehot0: ["At most one bit is set", ["Signal"]],
  range: ["A counter stays in range", ["Signal", "Lowest", "Highest"]], written: ["No reading before writing", ["Memory", "A read counts when"]], always: ["Something always holds", ["Expression, such as a <= b"]] };
const split = (text) => { const out = []; let depth = 0, at = ""; for (const c of text) { if (c === "(") depth++; if (c === ")") depth--; if (c === ";" && !depth) { out.push(at.trim()); at = ""; } else at += c; } return [...out, at.trim()].filter(Boolean); };

export default function draw(host, { result, run, goTo, KX }) {
  const { h } = KX, data = result.data, mine = split(result.options.rules || ""), other = result.options.against, bad = h("div", { class: "error", role: "alert", hidden: true });
  const go = (rules) => run({ rules: rules.join("; "), against: "" }), title = (t) => h("h3", {}, t), out = [];
  const table = (head, rows) => h("table", { class: "t" }, h("thead", {}, h("tr", {}, head.map((x) => h("th", {}, x)))), h("tbody", {}, rows.map((r) => h("tr", {}, r.map((x) => h("td", {}, x))))));

  for (const p of (data.properties || data.outputs || []).filter((x) => x.values?.length).slice(0, 6))
    out.push(h("div", { class: "wrap" }, title(`${p.guess ? "A guess: " : ""}${p.title || p.name} ${data.outputs ? "differs" : "breaks"} in cycle ${p.cycle}`), table(["Signal", "The cycle before", `Cycle ${p.cycle}`], p.values.map((v) => [h("span", { class: "code" }, v.name), v.was ?? "", v.was !== v.value ? h("b", {}, v.value) : v.value]))));
  for (const p of (data.properties || []).filter((x) => x.answer === "held" && x.state && Object.keys(x.state).length).slice(0, 4))
    out.push(h("div", { class: "wrap" }, title(`Where the proof of ${p.title} got stuck`), table(["Register", "Value it began with"], Object.entries(p.state).map(([k, v]) => [h("span", { class: "code" }, k), v])), p.hint && h("p", {}, p.hint)));

  const plain = (r) => r.replace(/^(guess|assume)\s+/, ""), bare = (r) => plain(r).replaceAll(" ", ""), wrong = new Set((data.properties || []).filter((p) => p.guess && p.answer === "fails").map((p) => bare(p.text)));
  if (mine.length && !other) out.push(h("div", {}, title("Ready-made rules in use"), mine.map((r, i) => h("div", { class: "acts" }, h("span", { class: "code" }, r.startsWith("guess") ? plain(r) : r), r.startsWith("guess") && h("small", { class: "muted" }, wrong.has(bare(r)) ? "a guess, and wrong" : "suggested"),
    r.startsWith("guess") && wrong.has(bare(r)) && h("button", { class: "btn", type: "button", "aria-label": `I meant ${plain(r)}`, onclick: () => go(mine.map((x, k) => k === i ? plain(x) : x)) }, "I meant this"), h("button", { class: "btn", type: "button", "aria-label": `Drop ${r}`, onclick: () => go(mine.filter((_, k) => k !== i)) }, "Drop")))));
  if (data.fitting) {
    const had = new Set(mine.map(bare)), left = data.fitting.filter((f) => !had.has(bare(f.rule))), broken = (data.broken || []).filter((f) => !had.has(bare(f.rule))), checks = left.filter((f) => !f.rule.startsWith("assume"));
    if (left.length) out.push(h("div", {}, title("Rules that fit this design"), h("table", { class: "t" }, h("tbody", {}, left.map((f) => h("tr", {}, h("td", {}, h("button", { class: "btn", type: "button", "aria-label": `Use ${plain(f.rule)}`, onclick: () => go([...mine, f.rule]) }, f.rule.startsWith("assume") ? "Assume" : "Check")), h("td", {}, h("div", { class: "code" }, plain(f.rule)), h("div", { class: "muted" }, f.why)))))),
      checks.length > 1 && h("div", { class: "acts" }, h("button", { class: "btn main", type: "button", onclick: () => go([...mine, ...checks.map((f) => f.rule)]) }, `Check all ${checks.length}`))));
    if (broken.length) out.push(h("details", { open: true }, h("summary", {}, `Looked likely, but a run breaks ${broken.length === 1 ? "it" : "them"} (${broken.length})`), h("p", { class: "muted" }, "These are guesses from names and comparisons. One only matters if you meant it."),
      h("table", { class: "t" }, h("tbody", {}, broken.map((f) => h("tr", {}, h("td", {}, h("button", { class: "btn", type: "button", "aria-label": `Show the run that breaks ${plain(f.rule)}`, onclick: () => go([...mine, f.rule]) }, "Show the run")), h("td", {}, h("div", { class: "code" }, plain(f.rule)), h("div", { class: "muted" }, f.how))))))));
    const names = h("datalist", { id: "prove-signals" }, (data.signals || []).map((s) => h("option", { value: s.name }, `${s.bits} bit${s.bits === 1 ? "" : "s"}`))), fields = h("div", { class: "opt" }), assume = h("input", { type: "checkbox", id: "prove-assume" });
    const kind = h("select", { class: "field", "aria-label": "Rule", onchange: () => show() }, Object.entries(ASKS).map(([k, [text]]) => h("option", { value: k }, text)));
    const show = () => fields.replaceChildren(...ASKS[kind.value][1].flatMap((label, i) => [h("label", { for: `prove-${i}` }, label), h("input", { class: "field", id: `prove-${i}`, list: "prove-signals", spellcheck: "false", autocomplete: "off" }), h("small", {})]));
    show();
    out.push(h("form", { onsubmit: (e) => {
      e.preventDefault();
      const args = [...fields.querySelectorAll("input")].map((x) => x.value.trim()), need = ASKS[kind.value][1].length - (kind.value === "fifo" || kind.value === "handshake" ? 1 : 0);
      bad.hidden = args.slice(0, need).every(Boolean);
      if (!bad.hidden) { bad.textContent = "Fill in the fields first."; return; }
      go([...mine, `${assume.checked ? "assume " : ""}${kind.value}(${args.filter(Boolean).join(", ")})`]);
    } }, title("Pick a rule and its signals"), names, h("div", { class: "acts" }, kind), fields, h("p", {}, h("label", {}, assume, " The world outside promises this: assume it instead of checking it")), bad, h("div", { class: "acts" }, h("button", { class: "btn" }, "Check this rule"))));
  }
  const path = h("input", { class: "field", value: other || "", placeholder: "faster.sv, or a folder", "aria-label": "The other version", spellcheck: "false" }), block = h("input", { class: "field", value: result.options.block || "", placeholder: "the top module", "aria-label": "Block", spellcheck: "false" });
  out.push(h("form", { onsubmit: (e) => { e.preventDefault(); if (path.value.trim()) run({ against: path.value.trim(), block: block.value.trim(), rules: mine.filter((r) => r.startsWith("assume")).join("; ") }); } },
    title("Compare with another version"), h("p", { class: "muted" }, "Are its outputs the same for every input? If not, you get the shortest run in which they differ."), h("div", { class: "acts" }, path, block, h("button", { class: "btn" }, "Compare"), other && h("button", { class: "btn", type: "button", onclick: () => run({ against: "" }) }, "Back to the properties"))));
  Object.assign(host.style, { display: "grid", gap: "14px", gridTemplateColumns: "minmax(0, 1fr)", minWidth: 0 });
  host.replaceChildren(...out.filter(Boolean));
}
