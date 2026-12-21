"use strict";
// shedbanner.js — window.KShed: the studio's load-shedding banner (docs/ops/LOAD_SHEDDING.md). While the owner sheds
// load (`cudaexplorer shed 1|2|3`), the serve's activity poll (agentactivity.js) and the door's visitor state
// (preview.js) carry the level's words, shed: {level, title, text} (rsi_core.shed.words), and every request a level
// refuses is answered 503 with code "shed" and the same words. The banner shows the title, with the text on hover.
// Each source's last word is kept apart, so a source that knows nothing of the level never takes away what the other
// said, and an answer with no level from the same source takes the banner away. A signed-in tab whose own poll the door refuses at
// level 2 or more (guest mode only) gets a button that reloads the page, which the door then serves as a guest's.
// The words are the serve's; the page adds only the button's.
(function (root) {
  const GUEST = "Continue as guest";

  function create(win) {
    // source ("poll" or "door") -> {words, guest}; shownKey: what the banner shows now, or null
    const said = {};
    let shownKey = null;

    function wordsOf(x) {
      return x && typeof x === "object" && typeof x.level === "number" && x.level > 0
        && typeof x.title === "string" && x.title && typeof x.text === "string" ? x : null;
    }
    // the highest level any source says
    function current() {
      let best = null;
      for (const k of Object.keys(said)) {
        const s = said[k];
        if (s.words && (!best || s.words.level > best.words.level)) best = s;
      }
      return best;
    }
    function render() {
      const doc = win.document;
      if (!doc || !doc.body || !doc.getElementById) return;
      const now = current();
      let el = doc.getElementById("shedBanner");
      if (!now) { if (el && el.remove) el.remove(); shownKey = null; return; }
      const key = `${now.words.level}|${now.words.title}|${now.words.text}|${now.guest ? 1 : 0}`;
      if (el && key === shownKey) return;
      if (!el) {
        el = doc.createElement("div");
        el.id = "shedBanner";
        // it stays as long as the level, so it sits in the notice strip under the header, as the mega-artifact
        // banner does, where it covers nothing (notices.css)
        el.className = "diffbanner warn";
        el.setAttribute("role", "status");
        (doc.getElementById("ksNotices") || doc.body).appendChild(el);
      }
      el.textContent = now.words.title;
      el.title = now.words.text;
      if (now.guest) {
        const b = doc.createElement("button");
        b.type = "button";
        b.textContent = GUEST;
        b.title = now.words.text;
        b.addEventListener("click", () => win.location.reload());
        el.appendChild(doc.createTextNode(" "));
        el.appendChild(b);
      }
      shownKey = key;
    }
    // what ``source`` says now: the level's words, or null for level 0. ``guest``: the door refused this tab's own
    // poll, so a reload shows the page as a guest's
    function show(source, words, guest) {
      const w = wordsOf(words);
      said[source] = { words: w, guest: !!guest && !!w && w.level >= 2 };
      render();
    }
    return { show, shown: () => shownKey };
  }

  if (typeof module !== "undefined" && module.exports) module.exports = { create, GUEST };
  if (root && root.document) root.KShed = create(root);
})(typeof window !== "undefined" ? window : null);
