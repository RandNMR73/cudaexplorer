// view.js: where the layout breaks a rule, in Layout's own drawing, and a list of the places that leads to each.
import { layout } from "../layout/view.js";

const MOST = 60;

export default async function draw(host, page) {
  const h = page.KX.h, marks = page.result.data?.marks || [], sheet = h("div"), list = h("div", { class: "msgs", style: "max-height:220px;overflow:auto;margin-top:8px" });
  host.replaceChildren(sheet);
  const drawn = await layout(sheet, { ...page, marks, title: marks.length ? "Where it is" : "The layout that was checked" });
  if (!drawn || !marks.length) return;
  const show = (from) => list.append(...marks.slice(from, from + MOST).map((m) => h("button", { type: "button", onclick: () => drawn.see(m) }, h("span", { class: "lv error" }, m.rule), h("span", {}, `${m.text} `), h("small", {}, `${m.box[0].toFixed(3)}, ${m.box[1].toFixed(3)} µm${m.nets.length ? `, at ${m.nets.slice(0, 3).join(", ")}` : ""}`))),
    ...(marks.length > from + MOST ? [h("button", { type: "button", onclick: (e) => { e.currentTarget.remove(); show(from + MOST); } }, h("span"), h("span", {}, `${marks.length - from - MOST} more`))] : []));
  show(0);
  host.append(h("p", { class: "muted" }, "Click a place to go there."), list);
}
