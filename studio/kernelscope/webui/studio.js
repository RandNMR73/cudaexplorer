// studio.js: the few moves studio.css can't make (docs/STUDIO_SHELL.md). Each control keeps its node, so its own
// script's handlers and state still work; only its place in the page changes.
(function () {
  "use strict";
  const root = document.documentElement;
  const byId = (id) => document.getElementById(id);

  // The rail starts under the header, whose height follows the interface size and its one or two rows.
  function railTop() {
    const header = document.querySelector("body > header");
    if (!header) return;
    const set = () => root.style.setProperty("--studio-top", Math.round(header.getBoundingClientRect().bottom) + "px");
    new ResizeObserver(set).observe(header);
    set();
  }

  // The interface-size stepper becomes a row of the ? menu.
  function sizeRow() {
    const size = byId("hdrSize"), menu = byId("ksHelpMenu");
    if (!size || !menu || document.body.classList.contains("ks-mobile")) return;
    const row = document.createElement("div");
    row.className = "st-sizerow";
    const word = document.createElement("span");
    word.textContent = "Interface size";
    row.append(word, size);
    menu.appendChild(row);
  }

  // studio/recorded/serve.py marks its page: say what it is, and how to get the real thing.
  function recorded() {
    if (!("recorded" in root.dataset)) return;
    const bar = document.createElement("div");
    bar.className = "st-recorded";
    bar.setAttribute("role", "note");
    bar.innerHTML = "<b>Recorded example</b><span>Real results from an RTX 5070. Building and running need a CUDA toolkit.</span>" +
      ("explorers" in root.dataset ? "<nav><a href=\"/profile/\">Program profiler</a><a href=\"/cpu/\">CPU explorer</a><a href=\"/amd/\">AMD explorer</a><a href=\"/tt/\">Tenstorrent explorer</a><a href=\"/rtl/\">RTL explorer</a><a href=\"/chip/\">Chip designer</a><a href=\"/embedded/\">Embedded explorer</a><a href=\"/timeline/\">Timeline</a></nav>" : "");
    document.querySelector("body > header").after(bar);
  }

  railTop();
  sizeRow();
  recorded();
})();
