"use strict";
// The SASS pane's CFG blocks view: ordered block cards in address order, each body built by SassFlow.rowHtml so every
// list-view affordance works inside. Implicit fall-throughs to the next card are a ↓ chip; forward edges ride the right
// rail, back edges (loops) the left; past MAX_LANES edges degrade to counted chips (fail visible, never wrong). Collapse
// state persists per kernel+function. Registers as SassFlow.renderBlocks.

(function () {
  // lsKey namespaces the key the way panes.js does.
  const esc = Panes.esc, LS = Panes.lsKey, lsGet = Panes.lsGet, lsSet = Panes.lsSet;

  const MAX_LANES = 8;
  // An edge leaves a card and enters one GAP px clear of its border, at a height clear of its rounded corner: the
  // owner, 2026-10-19, saw the arrows overlap the cards' edges.
  const LANE_W = 7, RAIL_PAD = 6, GAP = 3, END_Y = 12;
  // Theme tokens, not hexes: the dark hexes were 1.5-2.5:1 on the light card.
  const KIND_COLOR = { br: "var(--accent)", brft: "var(--accent)", bsync: "var(--purple)",
                       call: "var(--ok)", sync: "var(--muted)", ft: "var(--muted)",
                       back: "var(--warn)" };
  const KIND_TITLE = {
    ft: "fall-through", brft: "guarded-branch fall-through (not-taken path)",
    br: "branch taken", bsync: "BSYNC reconvergence to its BSSY point",
    sync: "WARPSYNC fall-through", call: "call", back: "back edge (loop)",
  };

  let CTX = null;      // {el, insns, flow, opts, M, collKey, coll:{blockId:bool}}
  let endHlCards = [];
  function clearEndHl(keep) {
    if (!endHlCards.length) return;
    endHlCards = endHlCards.filter((c) => {
      if (keep && keep(c)) return true;
      c.classList.remove("sb-endhl");
      return false;
    });
  }
  function addEndHl(c) {
    if (!c) return;
    c.classList.add("sb-endhl");
    if (!endHlCards.includes(c)) endHlCards.push(c);
  }

  // A card's rows sit in bodies of at most this many instructions, each filled in one go. Settable
  // (SassFlow.setBodyRows) so a test can cut a small kernel's cards into many.
  let BODY_ROWS = 50;

  // A body fills when it comes within NEAR_PX of the scrollport and empties again past FAR_PX, so the pane holds a few
  // screens of rows however long the function, or one block of it, is: 5,000 painted rows were 142,000 DOM nodes, and
  // every hover, click and scroll paid a layout of all of them.
  const NEAR_PX = 800, FAR_PX = 3200;
  // Rows a part highlight from another pane fills beyond its first body.
  const PART_ROWS = 400;
  // Rows a pane with no scrollport (hidden at render) gets anyway, so its first cards are never empty husks.
  const BOOT_ROWS = 400;

  // A stale observer would fill detached nodes.
  function releaseFills() {
    if (!CTX) return;
    if (CTX.io) CTX.io.disconnect();
    if (CTX.far) CTX.far.disconnect();
    if (CTX.scrollerRO) CTX.scrollerRO.disconnect();
    if (CTX.unlistenScroll) CTX.unlistenScroll();
    if (CTX.sweepTimer) clearTimeout(CTX.sweepTimer);
    if (CTX.fillTimer) clearTimeout(CTX.fillTimer);
    if (CTX.el && window.Panes && Panes.registerReveal)
      Panes.registerReveal(CTX.el, null);
    CTX.io = CTX.far = CTX.unlistenScroll = CTX.fillTimer = CTX.sweepTimer = null;
  }

  // A probe row in the pane's own CSS; re-measured on resize so a text-size change re-reserves. ROW_H keeps the last
  // answer, so a re-render reserves at once instead of forcing a layout of the whole page for the probe.
  let ROW_H = 0;
  function setRowH(cardsEl, rowH) {
    if (!(rowH > 0) || cardsEl.style.getPropertyValue("--sbrh") === rowH + "px") return;
    cardsEl.style.setProperty("--sbrh", rowH + "px");
    // an emptied body's pinned height was measured at the old row height: back to the reservation
    cardsEl.querySelectorAll(".sbbody:not([data-sb-filled])[style*='min-height']").forEach((b) => {
      b.style.minHeight = "";
    });
  }
  function measureRowHeight(el) {
    const body = el.querySelector(".sbcard:not(.collapsed) .sbbody");
    const cardsEl = el.querySelector(".sbcards");
    if (!body || !cardsEl) return;
    const probe = document.createElement("div");
    probe.className = "row";
    probe.style.visibility = "hidden";
    probe.textContent = "0";
    body.appendChild(probe);
    const rowH = probe.getBoundingClientRect().height;
    probe.remove();
    if (rowH > 0) ROW_H = rowH;
    setRowH(cardsEl, rowH);
  }

  // A re-render of the same rows and cards (pipes, marks, patches or a layer arriving for the listing on screen) keeps
  // the cards, their rails and the reader's place, and rebuilds only the filled rows: a full render forced a layout of
  // the whole page to rail the cards, three or four times per function open.
  function sameCards(el, insns, flow, opts, cap, L) {
    return !!(CTX && CTX.el === el && CTX.insns === insns && CTX.flow === flow && CTX.cap === cap &&
      CTX.kernelKey === ((opts && opts.kernelKey) || "") && CTX.diff === !!L.diff && CTX.refill &&
      CTX.wrap && CTX.wrap.parentNode === el && el.classList.contains("sf-blocks"));
  }
  // Whether a drawn column hangs inert rows next to the instructions (the comments column's comment-only lines).
  const inertOf = (flow, L, opts) => !!(SassFlow.hasInert && SassFlow.hasInert(flow, L, opts));
  // Some of those rows next to row a (SassFlow.inertAround's before or after), as HTML.
  const inertHtml = (a, pairs) =>
    (pairs ? pairs.map((p) => SassFlow.rowHtml(CTX.insns[a], a, CTX.flow, CTX.L, CTX.opts, p)).join("") : "");

  function renderBlocks(el, insns, flow, opts) {
    const L = SassFlow.layers();
    // The list view's cap rule; a giant block truncates within its card and the chip still names its true size.
    const cap = (opts && opts.cap != null) ? opts.cap : Panes.INSN_CAP;
    if (sameCards(el, insns, flow, opts, cap, L)) {
      SassFlow._setCurrent(flow, insns, opts);       // hover layers target these rows
      // a column's inert rows came or went (the comments column): the cards reserve other heights, so they are drawn anew
      if (inertOf(flow, L, opts) === CTX.inert) {
        CTX.opts = opts; CTX.L = L;
        if (window.SassDiff) SassDiff.paintSummary();
        const filled = [];
        CTX.fillOf.forEach((_f, body) => { if (body.dataset.sbFilled) filled.push(body); });
        CTX.refill(filled);
        return;
      }
    }
    releaseFills();                  // the previous render's cards are gone
    // hover layers target these rows; its index maps are the cards'
    const M = SassFlow._setCurrent(flow, insns, opts).M;
    const inert = inertOf(flow, L, opts);
    const collKey = LS("sbcollapse:" + ((opts && opts.kernelKey) || ""));
    const coll = lsGet(collKey, {});
    CTX = { el, insns, flow, opts, M, collKey, coll, cap, L, diff: !!L.diff,
            kernelKey: (opts && opts.kernelKey) || "", inert };

    // One card per display group: blocks joined by a lone fall-through are one region. Edges to a merged block land on
    // its card through head().
    const groups = M.groups;
    const head = (id) => (M.headOf[id] != null ? M.headOf[id] : id);

    // Remapped to cards and deduped; an edge inside a group is not a decision.
    const succ = new Map(), pred = new Map();
    groups.forEach(g => { succ.set(g.head, []); pred.set(g.head, []); });
    const seen = new Set();
    flow.edges.forEach(([a, b, k]) => {
      const ha = head(a), hb = head(b);
      // A genuine self-loop is real.
      if (ha === hb && a !== b) return;
      const ks = ha + ">" + hb + ">" + k;
      if (seen.has(ks)) return;
      seen.add(ks);
      if (succ.has(ha)) succ.get(ha).push([hb, k]);
      if (pred.has(hb)) pred.get(hb).push([ha, k]);
    });

    // leading label rows belong visually to their group's card
    const labelRunStart = new Map();   // group head -> first array pos incl labels
    M.blockStartArr.forEach((g, a) => labelRunStart.set(g.head, a));

    const regionWords = (ids) => `Blocks ${ids.map(i => "B" + i).join(", ")} shown as one: ` +
      `each falls through to the next, and nothing else jumps in`;
    // The listing is one Tab stop (docs/SASS_VIEWER.md): a chip is a click's shortcut to a block the arrows reach too,
    // so it is no Tab stop. Every card's chips were one each, 314 on tma_ring, between the listing and the SM Latency Model.
    const chips = (list, dir) => list.map(([o, k]) =>
      `<button type="button" class="sb-chip sb-${dir}" data-goto="${esc(o)}" tabindex="-1" ` +
      `style="--ec:${KIND_COLOR[k] || "var(--muted)"}" ` +
      `title="${dir === "succ" ? "successor" : "predecessor"} B${esc(o)} — ${esc(KIND_TITLE[k] || k)}">` +
      `${dir === "succ" ? (k === "ft" || k === "brft" || k === "sync" ? "↓" : k === "back" ? "↺" : "→") : "⟵"}B${esc(o)}</button>`).join("");

    // A card's label: its author's inline SASS name when the block has one (sasslabels.js), then nvdisasm's own, which
    // the SASS text uses. No title here: the header's one popup is the block's pipe card (sassstats.js). A head with
    // both names is marked sb-named for its CSS (sassflow.css), not matched by :has(> .sb-nvlabel): every rule of the
    // form `X:has(...) Y` puts Y in the one style invalidation set the browser keeps for :has(), so each :has() anchor
    // that changed above the listing (the pane's head and foot, several times per SASS edit) restyled every card
    // head's label and chips, about 1,000 elements each time for the megakernel in a page trace.
    const labelOf = (label) => {
      if (!label) return { html: "", named: false };
      const named = window.SassLabels ? SassLabels.of(insns, flow, label) : null;
      return named
        ? { html: `<span class="sb-label">${esc(named.name)}</span><span class="sb-nvlabel">${esc(label)}</span>`, named: true }
        : { html: `<span class="sb-label">${esc(label)}</span>`, named: false };
    };

    let emitted = 0, hiddenRows = 0;
    let html = "";
    const fills = [];             // one fill job per body, in listing order
    groups.forEach(g => {
      const b = { id: g.head, label: g.label, loop_header: g.loop_header,
                  first: g.first, last: g.last };
      const many = g.tail > g.head;
      const name = many ? `B${g.head}\u2013B${g.tail}` : `B${g.head}`;
      const n = b.last - b.first + 1;
      if (emitted >= cap) { hiddenRows += n; return; }
      const take = Math.min(n, cap - emitted);
      emitted += take;
      hiddenRows += n - take;
      const collapsed = !!coll[b.id];
      const a0 = labelRunStart.get(b.id) != null ? labelRunStart.get(b.id) : M.arrOf[b.first];
      const a1 = M.arrOf[b.last];
      const isLast = g === groups[groups.length - 1];
      const lab = labelOf(b.label);
      // The card's rows as bodies of at most BODY_ROWS instructions, each built when about to be seen: a whole-function
      // view was 44,000 DOM nodes, and the layout was the stall. The cap (take) stops at the first instruction past it,
      // so a label before that one is drawn and a label after it is not. A label after a full body starts the next one
      // when an instruction is still to be drawn, so it sits in the body of the instruction it names: Find walks back
      // from that instruction's row to reach it (sasssearch.js rowElOf). One with none after it stays in the full body,
      // so the last body always holds an instruction for End to land on.
      // <card-bodies>
      const bodies = [];
      for (let a = a0, left = take, body = null; a0 != null && a1 != null && a <= a1; a++) {
        const isLabel = !!insns[a] && insns[a].label != null;
        if (!isLabel && left-- <= 0) break;
        if (!body || (body.insns >= BODY_ROWS && (!isLabel || left > 0)))
          bodies.push(body = { a0: a, a1: a, insns: 0, labels: 0, rows: 0 });
        body.a1 = a;
        body.rows++;
        if (isLabel) body.labels++; else body.insns++;
      }
      // </card-bodies>
      // a column's inert rows next to the drawn rows (the comments column's comment-only lines) are rows too
      if (inert)
        for (const body of bodies)
          for (let a = body.a0; a <= body.a1; a++) {
            const x = SassFlow.inertAround(insns, a, flow, L, opts);
            if (x) body.rows += x.before.length + x.after.length;
          }
      if (bodies.length) {
        const last = Object.assign(bodies[bodies.length - 1], { more: n - take, name, isLast });
        if (last.more) last.rows++;               // the line that says how many rows the cap left out
      }
      fills.push(...bodies);
      html +=
        // The range this card owns, readable from outside: proof no row went missing.
        `<div class="sbcard${collapsed ? " collapsed" : ""}${b.loop_header ? " loophead" : ""}" data-b="${b.id}"` +
        (a0 != null && a1 != null ? ` data-a0="${a0}" data-a1="${a1}"` : "") + `>` +
          // A merged run: the ids it covers (data). sassstats.js shows the words once: in the block's pipe card when
          // one will open, else as the header's own tip (it sets the title as the pointer comes over the header).
          `<div class="sbhead${lab.named ? " sb-named" : ""}"${many ? ` data-region="${esc(regionWords(g.ids))}"` : ""}>` +
            `<span class="sb-id">${name}</span>` +
            lab.html +
            (b.loop_header ? `<span class="sb-loop" title="Loop header: a back edge targets this block" data-tip="help">↺ loop</span>` : "") +
            // a lone card's count is the pane title's (SASS 227 inst): said once
            (groups.length > 1 ? `<span class="sb-n">${n} inst</span>` : "") +
            `<span class="sb-chips">${chips(pred.get(b.id), "pred")}${chips(succ.get(b.id), "succ")}</span>` +
            `<span class="sb-caret">${collapsed ? "▸" : "▾"}</span>` +
          `</div>` +
          // each body reserves rows x row height from the first paint so filling moves nothing (docs/LOADING.md; CLS ~0.9 before)
          bodies.map((body) => `<div class="sbbody" style="--sbr:${body.rows};--sbl:${body.labels}"></div>`).join("") +
        `</div>`;
    });
    if (hiddenRows)
      html += `<div class="sbcard sb-capcard">` +
        Panes.capRowHtml(emitted, emitted + hiddenRows) + `</div>`;
    el.classList.add("lp-rows");        // rows keep the shared row contract
    el.classList.add("sf-blocks");
    el.classList.toggle("sd-on", !!L.diff);
    if (window.SassDiff) SassDiff.paintSummary();
    // The list view's window must let go, or its next scroll paints list rows over these cards.
    if (window.RowWin) RowWin.release(el);
    endHlCards = [];
    el.innerHTML =
      `<div class="sbwrap">` +
        `<svg class="sbrail sbrailL" aria-hidden="true"></svg>` +
        `<div class="sbcards">${html}</div>` +
        `<svg class="sbrail sbrailR" aria-hidden="true"></svg>` +
      `</div>`;
    CTX.wrap = el.firstElementChild;
    // The rails follow the cards' column: it grows and shrinks with them (a filled card whose rows were not what it
    // reserved, a diff refill, a collapse), where the host keeps the rails' own height when cards shrink.
    if (window.ResizeObserver) {
      if (cardsRO) cardsRO.disconnect();
      // height only: the rails' own lane count changes the column's width, and that needs no new rails
      let cardsH = -1;
      cardsRO = new ResizeObserver((entries) => {
        const h = Math.round(entries[entries.length - 1].contentRect.height);
        if (h === cardsH) return;
        cardsH = h;
        if (CTX && CTX.el === el) scheduleEdges();
      });
      cardsRO.observe(CTX.wrap.querySelector(".sbcards"));
    }
    // the row height the reservation multiplies: measured from a probe row in
    // the first open card, in the pane's own CSS (code size, line height and
    // the per-pane text deltas all change it), before anything paints; a re-render
    // takes the last measure, and the resize observer and size watch below re-measure
    if (ROW_H) setRowH(el.querySelector(".sbcards"), ROW_H);
    else measureRowHeight(el);
    // An undrawn SVG is 300px wide in this flex row and squeezed the cards (CLS): draw once now from the reserved geometry.
    drawEdges();
    const rowsOf = (f) => {
      const L = CTX.L;              // the layers now: a same-listing re-render refills with its own
      let rows = "";
      for (let a = f.a0; a <= f.a1; a++) {
        const x = CTX.inert ? SassFlow.inertAround(insns, a, flow, L, CTX.opts) : null;
        rows += SassFlow.diffRowsBefore(a, L) +      // diff-vs-ref: removed ref rows
                inertHtml(a, x && x.before) + SassFlow.rowHtml(insns[a], a, flow, L, CTX.opts) + inertHtml(a, x && x.after);
      }
      if (f.more)
        rows += `<div class="row lp-untracked"><span class="code">${/* not a wait: an abbreviated value or static text. */ "&hellip;"} ` +
          `${f.more.toLocaleString()} more rows in ${f.name} — use the ` +
          `cap card below</span></div>`;
      // After the last block, removals anchored past its last row still show (budgeted; skipped when truncated).
      else if (f.isLast)
        for (let k = f.a1 + 1; k <= insns.length; k++)
          rows += SassFlow.diffRowsBefore(k, L, cap);
      return rows;
    };
    // body element -> its fill job, both in listing order
    const fillOf = new Map([...el.querySelectorAll(".sbbody")].map((body, k) => [body, fills[k]]));
    // block id -> card element
    CTX.cardsByB = new Map([...el.querySelectorAll(".sbcard[data-b]")].map((c) => [+c.dataset.b, c]));
    // The list view reuses #sass and only drops sf-blocks: without this the fallback timer fills replaced cards.
    const mine = () => CTX && CTX.el === el && el.classList.contains("sf-blocks");
    // Paint subscribers (RowWin.painted) run once per task however many bodies filled.
    let paintQueued = false;
    const notifyPaint = () => {
      if (paintQueued || !window.RowWin || !RowWin.painted) return;
      paintQueued = true;
      queueMicrotask(() => { paintQueued = false; if (mine()) RowWin.painted(el); });
    };
    // A filled body stays as it is, and one empties only far from the scrollport, keeping its height.
    const fill = (body) => {
      const f = fillOf.get(body);
      if (!f || body.dataset.sbFilled || !mine()) return;
      body.dataset.sbFilled = "1";
      // a body filled while out of the far band (a reveal that did not scroll there) is emptied again later
      if (f.far === false) scheduleSweep();
      body.insertAdjacentHTML("beforeend", rowsOf(f));
      // the rows hold the height now, not the pin an emptied body kept; a card whose height that changes moves
      // the cards' column, whose observer rails it again (most fill their reserve exactly and move nothing)
      body.style.minHeight = "";
      // rows landed: the caller's own per-body pass, if any, then the paint subscribers the windowed list runs
      // (RowWin.onPaint)
      if (CTX.opts && CTX.opts.painted) CTX.opts.painted(body);
      notifyPaint();
    };
    const empty = (body, h) => {
      if (h > 0) body.style.minHeight = h + "px";
      body.textContent = "";
      delete body.dataset.sbFilled;
    };
    const scroller = el.closest(".pane-body") || el.parentElement;
    // A hidden pane keeps what it holds (its boot rows, rows a caller revealed): nothing there is far from anything.
    const hiddenNow = () => !scroller || scroller.clientHeight === 0;
    // The observers' callbacks ask through hidden(), which reads the height a resize observer kept: reading
    // clientHeight in the far observer's callback forced a layout of every card there, 21 s of a 93 s scroll through
    // 2,752 cards after "show all". The browser delivers resize observations before intersection ones, so the kept
    // height is current there. A caller's reveal reads it now: the pane may have shown in its own task.
    let scrollerH = scroller ? scroller.clientHeight : 0, ro = null;
    if (scroller && window.ResizeObserver) {
      ro = CTX.scrollerRO = new ResizeObserver((entries) => {
        const e = entries[entries.length - 1], box = e.borderBoxSize && e.borderBoxSize[0];
        const h = box ? box.blockSize : e.contentRect.height;    // the entry's size: no layout
        const grew = h > scrollerH;
        scrollerH = h;
        // a taller scrollport shows bodies past the near band, which the observer would report after this paint
        if (grew && mine()) fillInView();
      });
      ro.observe(scroller);
    }
    const hidden = () => (ro ? scrollerH === 0 : hiddenNow());
    // The pinned row, the focused opcode and the two ends of selected text are held: their elements are what the pin,
    // the keys and the selection point at. Only the ends: holding every body a selection covers kept, after a select-all,
    // each body that ever filled, and swept them every 2 s while it lasted.
    const held = (body) => {
      const pe = Panes.pinnedElement ? Panes.pinnedElement() : null;
      const ae = document.activeElement, sel = window.getSelection();
      return !!((pe && body.contains(pe)) || (ae && ae !== document.body && body.contains(ae)) ||
        (sel && !sel.isCollapsed && (body.contains(sel.anchorNode) || body.contains(sel.focusNode))));
    };
    // Back to empty, reserved bodies. Each keeps the height its rows had (the observer's rectangle, so emptying
    // forces no layout), so nothing above or below the scrollport moves; a fill lets go of it.
    // isHidden: the far observer's callback asks the kept height (no layout); the sweep timer asks both.
    const emptyFar = (list, isHidden = hidden) => {
      if (isHidden()) { if (CTX && CTX.el === el) CTX.skippedHidden = true; return; }
      let kept = false;
      for (const [body, h] of list) {
        if (!body.dataset.sbFilled) continue;
        if (held(body)) kept = true;
        else empty(body, h);
      }
      // a held body far away empties once the pin, the focus or the selection lets go of it
      if (kept) scheduleSweep();
    };
    const sweep = () => {
      if (CTX) CTX.sweepTimer = null;
      if (!mine()) return;
      const out = [];
      fillOf.forEach((f, body) => { if (f.far === false && body.dataset.sbFilled) out.push(body); });
      // A timer task may follow a hide or a show with no frame between. Hidden by either reading, it skips: a hide
      // keeps the rows, and after a show the near observer's skippedHidden check sweeps again with every body's far
      // state current. (The rectangles force the layout anyway.)
      emptyFar(out.map((body) => [body, body.getBoundingClientRect().height]), () => hidden() || hiddenNow());
    };
    // Late enough that a reveal's smooth scroll has carried its body into the far band first.
    const scheduleSweep = () => {
      if (CTX && CTX.el === el && !CTX.sweepTimer) CTX.sweepTimer = setTimeout(sweep, 2000);
    };
    // The bodies in view, now: the observer reports after the next paint, which would draw them empty. All rectangles
    // are read first, so the fills force one layout.
    const fillInView = () => {
      if (hiddenNow()) return;
      const sr = scroller.getBoundingClientRect();
      [...fillOf.keys()].filter((body) => {
        const r = body.getBoundingClientRect();
        return r.height > 0 && r.bottom >= sr.top && r.top <= sr.bottom;
      }).forEach(fill);
    };
    CTX.fillOf = fillOf;
    CTX.fill = fill;
    CTX.fillInView = fillInView;
    // The rows of these bodies again, from the current layers, while each keeps its height (below).
    CTX.refill = (bodies) => {
      // Diff mode's removed rows are outside the reservation, so there a body keeps its height until they are back and
      // nothing below it moves; the rest need no read, so no layout.
      const hs = bodies.map((body) => (CTX.L.diff ? body.getBoundingClientRect().height : 0));
      bodies.forEach((body, k) => {
        empty(body, hs[k]);
        fill(body);
      });
    };
    // part -> the bodies holding its rows, in order; built on the first part reveal
    let partBodies = null;
    const bodiesOfPart = (p) => {
      if (!partBodies) {
        partBodies = new Map();
        for (const [body, f] of fillOf)
          for (let a = f.a0; a <= f.a1; a++) {
            const part = insns[a] ? insns[a].part : null;
            if (part == null) continue;
            const l = partBodies.get(part);
            if (!l) partBodies.set(part, [body]);
            else if (l[l.length - 1] !== body) l.push(body);
          }
      }
      return partBodies.get(p) || [];
    };
    // A part hovered elsewhere lights and follows its rows here: the bodies holding them fill, in order, up to
    // PART_ROWS rows past the first (which holds the first row the follow-scroll aims at), so a hover costs a
    // screen or two of rows however far the part spreads. A hidden pane has nothing to follow.
    const revealPart = (p) => {
      if (!mine() || p == null || hiddenNow()) return;
      let rows = 0;
      for (const body of bodiesOfPart(+p)) {
        if (rows >= PART_ROWS) break;
        rows += fillOf.get(body).insns;
        fill(body);
      }
    };
    const folded = (body) => body.parentElement.classList.contains("collapsed");
    // Home and End: the first or last body of the open cards, so the keys reach the ends of the listing.
    CTX.fillEnd = (which) => {
      const open = [...fillOf.keys()].filter((body) => !folded(body));
      if (open.length) fill(which === "end" ? open[open.length - 1] : open[0]);
    };
    // An arrow step off the end of a body: the next shown one that way fills now, so the step lands on its first
    // row instead of skipping an unfilled body for the next filled one.
    CTX.fillNext = (row, dir) => {
      const bodies = [...fillOf.keys()];
      let k = bodies.indexOf(row.closest(".sbbody"));
      if (k < 0) return;
      for (k += dir; k >= 0 && k < bodies.length; k += dir) {
        const body = bodies[k];
        if (folded(body) || !body.getClientRects().length) continue;
        fill(body);
        if (body.querySelector(".row[data-i] .op-isa")) return;
      }
    };
    if (window.IntersectionObserver && scroller) {
      const io = new IntersectionObserver((ents) => {
        ents.forEach(e => { if (e.isIntersecting) fill(e.target); });
        // shown again after rows filled while hidden: the far ones report no change, so sweep them
        if (CTX && CTX.el === el && CTX.skippedHidden && !hidden()) { CTX.skippedHidden = false; scheduleSweep(); }
      }, { root: scroller, rootMargin: NEAR_PX + "px 0px" });
      const far = new IntersectionObserver((ents) => {
        const out = [];
        ents.forEach(e => {
          fillOf.get(e.target).far = e.isIntersecting;
          if (!e.isIntersecting) out.push([e.target, e.boundingClientRect.height]);
        });
        if (out.length && mine()) emptyFar(out);
      }, { root: scroller, rootMargin: FAR_PX + "px 0px" });
      fillOf.forEach((_f, body) => { io.observe(body); far.observe(body); });
      fillInView();
      CTX.io = io;
      CTX.far = far;
      // A jump of the scroll bar (a drag, a click in its track, a script) lands past the near band in one frame, and the
      // observer would report after that frame's paint, which would draw the bodies there empty. A scroll event comes
      // before the paint, so once the scrollport has moved a band's length the bodies in view fill now.
      // A listing drawn after this one (the list view, another function) has no use for it: it goes at the first scroll.
      let checkedTop = scroller.scrollTop;
      const onScroll = () => {
        if (!mine()) { scroller.removeEventListener("scroll", onScroll); return; }
        if (Math.abs(scroller.scrollTop - checkedTop) < NEAR_PX) return;
        checkedTop = scroller.scrollTop;
        fillInView();
      };
      scroller.addEventListener("scroll", onScroll, { passive: true });
      CTX.unlistenScroll = () => scroller.removeEventListener("scroll", onScroll);
      // A pane hidden at render has no scrollport, so nothing intersects until it shows: its first rows come anyway.
      CTX.fillTimer = setTimeout(() => {
        if (!mine() || el.querySelector(".sbbody[data-sb-filled]")) return;
        let rows = 0;
        for (const [body, f] of fillOf) {
          if (rows >= BOOT_ROWS) break;
          fill(body);
          rows += f.insns;
        }
      }, 1500);
    } else {
      fillOf.forEach((_f, body) => fill(body));
    }
    // A caller looking for a row gets it now, not when it scrolls near.
    Panes.registerReveal(el, (i) => {
      if (!mine()) return;
      for (const [body, f] of fillOf)
        if (i >= f.a0 && i <= f.a1) {
          fill(body);
          return;
        }
    }, revealPart);
    Panes.wireHover(el);
    wireCards(el);
    mountFold();
    Panes.wireCapRow(el, m => {
      const c = m === "all" ? Infinity : emitted + Panes.INSN_CAP;
      if (opts && opts.recap) opts.recap(c);
      else renderBlocks(el, insns, flow, Object.assign({}, opts, { cap: c }));
    });
    scheduleEdges();
    if (!el.dataset.sbResize) {
      el.dataset.sbResize = "1";
      // a smaller text size leaves the host its reserved height, so no resize comes: measure after every size step
      // (and fill what the new reservation brings into view, before the observer would)
      if (window.KSettings && KSettings.sizeWatch) KSettings.sizeWatch(() => () => {
        if (CTX && CTX.el === el && el.querySelector(".sbwrap")) {
          measureRowHeight(el);
          if (CTX.fillInView) CTX.fillInView();
          scheduleEdges();
        }
      });
      if (window.ResizeObserver) {
        const ro = new ResizeObserver(() => {
          if (CTX && CTX.el === el && el.querySelector(".sbwrap")) {
            measureRowHeight(el);
            scheduleEdges();
          }
        });
        ro.observe(el);
      }
    }
  }

  function wireCards(el) {
    el.querySelectorAll(".sbhead").forEach(h => {
      h.addEventListener("click", e => {
        const chip = e.target.closest(".sb-chip[data-goto]");
        if (chip) {
          e.stopPropagation();
          gotoBlock(+chip.dataset.goto);
          return;
        }
        const card = h.closest(".sbcard");
        const id = +card.dataset.b;
        card.classList.toggle("collapsed");
        // an opened card shows its rows, and a folded one brings the cards below it up, maybe from past the near band
        CTX.fillInView();
        const caret = h.querySelector(".sb-caret");
        if (caret) caret.textContent = card.classList.contains("collapsed") ? "▸" : "▾";
        CTX.coll[id] = card.classList.contains("collapsed");
        lsSet(CTX.collKey, CTX.coll);
        scheduleEdges();
      });
    });
  }

  // Every card at once (the header line's fold menu): the state a header click writes, per kernel+function.
  function foldAll(collapse) {
    if (!CTX || !CTX.el.isConnected || !CTX.el.classList.contains("sf-blocks")) return false;
    const coll = collapse ? CTX.coll : {};
    CTX.el.querySelectorAll(".sbcard[data-b]").forEach((card) => {
      card.classList.toggle("collapsed", collapse);
      const caret = card.querySelector(".sbhead .sb-caret");
      if (caret) caret.textContent = collapse ? "▸" : "▾";
      if (collapse) coll[+card.dataset.b] = true;
    });
    CTX.fillInView();       // opened cards show their rows, folded ones bring the cards below them up
    CTX.coll = coll;
    lsSet(CTX.collKey, coll);
    scheduleEdges();
    return true;
  }
  // One button in the pane's header row (#sassFoldAll, index.html), the same as the Source header's, shown in the
  // blocks view only. The two icons it replaces sat on the column strip's right end until 2026-12-03.
  // The fold button shows only over block cards: not over the list view, which reuses #sass and only drops sf-blocks
  // (sassflow.js), and not under the SASS editor, which covers the listing (the pane's sass-editing class,
  // sasseditor.js). toolbar.js counts a hidden slot as no item.
  // The menu lives on the body, so hiding its button alone would leave it open over the new view.
  let foldPopup;
  function syncFold() {
    const slot = document.getElementById("sassFoldAll");
    if (!slot) return;
    const pane = slot.closest(".pane"), listing = document.getElementById("sass");
    slot.hidden = !(listing && listing.classList.contains("sf-blocks")) ||
      !!(pane && pane.classList.contains("sass-editing"));
    if (slot.hidden && foldPopup) foldPopup.close();
  }
  function mountFold() {
    const slot = document.getElementById("sassFoldAll");
    if (!slot) return;
    syncFold();
    if (foldPopup) return;
    foldPopup = KChrome.foldMenu(slot, "sassFoldMenu", "Collapse or expand every block",
      [{ key: "collapse", text: "Collapse every block" }],
      [{ key: "expand", text: "Expand every block" }],
      key => foldAll(key === "collapse"));
    new MutationObserver(syncFold).observe(document.getElementById("sass"), { attributes: true, attributeFilter: ["class"] });
    document.addEventListener("kscope:sass-edit-mode", syncFold);
  }

  function gotoBlock(id) {
    const card = document.querySelector(`#sass .sbcard[data-b="${id}"]`);
    if (!card) return;
    if (CTX && CTX.fill) CTX.fill(card.querySelector(".sbbody"));  // rows, not a husk
    card.scrollIntoView({ block: "start", behavior: "smooth" });
    card.classList.add("sb-flash");
    setTimeout(() => card.classList.remove("sb-flash"), 900);
  }

  // Drawing the rails measures every card and forces a layout: paint the cards first and rail them next frame.
  let edgeFrame = 0, cardsRO = null;
  function scheduleEdges() {
    if (edgeFrame) cancelAnimationFrame(edgeFrame);
    edgeFrame = requestAnimationFrame(() => { edgeFrame = 0; drawEdges(); });
  }

  function drawEdges() {
    if (!CTX) return;
    const wrap = CTX.el.querySelector(".sbwrap");
    if (!wrap) return;
    const cards = {};
    wrap.querySelectorAll(".sbcard").forEach(c => { cards[+c.dataset.b] = c; });
    const wr = wrap.getBoundingClientRect();
    const pos = {};
    Object.keys(cards).forEach(id => {
      const r = cards[id].getBoundingClientRect();
      pos[id] = { top: r.top - wr.top, bottom: r.bottom - wr.top };
    });
    const H = wrap.scrollHeight;

    // classify: implicit next-card ft/brft/sync -> ↓ chip only (not drawn);
    // back edges -> left rail; everything else drawn -> right rail
    const right = [], left = [];
    // An edge inside a group is never drawn.
    const hd = (id) => (CTX.M.headOf[id] != null ? CTX.M.headOf[id] : id);
    // With merged runs the next card is not the next block id.
    const order = CTX.M.groups.map(g => g.head);
    const at = new Map(order.map((h, i) => [h, i]));
    const cardAfter = (a) => order[(at.get(a) != null ? at.get(a) : -1) + 1];
    const drawn = new Set();
    CTX.flow.edges.forEach(([a0, b0, k]) => {
      const a = hd(a0), b = hd(b0);
      if (a === b && a0 !== b0) return;    // the fall-through that merged them
      if (pos[a] == null || pos[b] == null) return;
      const ks = a + ">" + b + ">" + k;
      if (drawn.has(ks)) return;
      drawn.add(ks);
      // implicit "the next card down" edges ride the ↓ chip, not the rail
      if ((k === "ft" || k === "brft" || k === "sync") && cardAfter(a) === b) return;
      const e = { a, b, k, y0: pos[a].bottom - END_Y, y1: pos[b].top + END_Y };
      if (k === "back") left.push(e); else right.push(e);
    });

    const railL = wrap.querySelector(".sbrailL"), railR = wrap.querySelector(".sbrailR");
    const overflow = new Map();   // src block -> [{b,k}] undrawn
    const draw = (rail, edges, side) => {
      // Greedy interval lanes: shortest spans take inner lanes.
      edges.sort((x, y) => Math.abs(x.y1 - x.y0) - Math.abs(y.y1 - y.y0));
      const lanes = [];           // lane -> [[lo,hi]...]
      const placed = [];
      for (const e of edges) {
        const lo = Math.min(e.y0, e.y1), hi = Math.max(e.y0, e.y1);
        let lane = -1;
        for (let l = 0; l < MAX_LANES; l++) {
          const occ = lanes[l] || [];
          if (occ.every(([s, t]) => hi < s || lo > t)) { lane = l; break; }
        }
        if (lane < 0) {
          overflow.set(e.a, (overflow.get(e.a) || []).concat([{ b: e.b, k: e.k }]));
          continue;
        }
        (lanes[lane] = lanes[lane] || []).push([lo, hi]);
        placed.push(Object.assign({ lane }, e));
      }
      const W = RAIL_PAD * 2 + Math.max(1, lanes.length) * LANE_W;
      rail.setAttribute("width", W);
      rail.setAttribute("height", H);
      rail.style.width = W + "px";
      rail.style.height = H + "px";
      let svg = "";
      for (const e of placed) {
        const x = side === "R" ? RAIL_PAD + e.lane * LANE_W + 3
                               : W - RAIL_PAD - e.lane * LANE_W - 3;
        const edge = side === "R" ? GAP : W - GAP;            // card-side x, clear of the border
        const c = KIND_COLOR[e.k] || "var(--muted)";
        const ah = side === "R" ? `M ${edge} ${e.y1} l 5 -4 l 0 8 z`
                                : `M ${edge} ${e.y1} l -5 -4 l 0 8 z`;
        // A title attribute, not an SVG <title>: the tooltip layer reads attributes.
        svg += `<g class="sbedge sbe-${esc(e.k)}" data-a="${e.a}" data-bb="${e.b}" ` +
          `title="B${e.a} → B${e.b} — ${esc(KIND_TITLE[e.k] || e.k)}">` +
          `<path d="M ${edge} ${e.y0} H ${x} V ${e.y1} H ${side === "R" ? edge + 4 : edge - 4}" ` +
            `fill="none" stroke="${c}" stroke-width="1.6" ${e.k === "back" ? 'stroke-dasharray="5 3"' : ""}/>` +
          `<path d="${ah}" fill="${c}"/>` +
          `<path class="sbhit" d="M ${edge} ${e.y0} H ${x} V ${e.y1}" ` +
            `fill="none" stroke="transparent" stroke-width="9"/>` +
        `</g>`;
      }
      rail.innerHTML = svg;
    };
    draw(railR, right, "R");
    draw(railL, left, "L");

    // rail overflow -> counted chips on the source card (fail visible)
    wrap.querySelectorAll(".sb-ovf").forEach(x => x.remove());
    overflow.forEach((list, a) => {
      const head = cards[a] && cards[a].querySelector(".sbhead .sb-chips");
      if (!head) return;
      const s = document.createElement("span");
      s.className = "sb-ovf";
      s.title = "rail lanes exhausted — these edges are not drawn: " +
        list.map(x => `B${a}→B${x.b} (${KIND_TITLE[x.k] || x.k})`).join(", ");
      s.textContent = `+${list.length} edge${list.length === 1 ? "" : "s"} ⚠`;
      head.appendChild(s);
    });

    // hover an edge -> highlight both endpoint cards; click -> jump to target
    wrap.querySelectorAll(".sbedge").forEach(g => {
      // on the shared delay-then-skip clock (hoverintent.js), after the replay
      g.addEventListener("mouseenter", () => {
        const HI = window.KHoverIntent, go = () => setEnds(g, true);
        if (!HI || HI.pass(HI.keyOf(g) || g, go, "sbedge")) go();
      });
      g.addEventListener("mouseleave", () => {
        if (window.KHoverIntent) KHoverIntent.drop("sbedge");
        setEnds(g, false);
      });
      g.addEventListener("click", () => gotoBlock(+g.dataset.bb));
    });
    function setEnds(g, on) {
      [g.dataset.a, g.dataset.bb].forEach(id => {
        const c = cards[+id];
        if (!c) return;
        if (on) addEndHl(c);
        else { c.classList.remove("sb-endhl"); endHlCards = endHlCards.filter(x => x !== c); }
      });
    }
  }

  // chip hover highlights its target card too
  document.addEventListener("mouseover", e => {
    // an edge lights its own ends (its mouseenter): keep those, clear the rest
    const edge = e.target.closest(".sbedge");
    const keep = edge ? [+edge.dataset.a, +edge.dataset.bb] : null;
    const chip = edge ? null : e.target.closest(".sb-chip[data-goto]");
    if (!endHlCards.length && !chip) return;
    const gotoId = chip ? +chip.dataset.goto : null;
    clearEndHl(c => keep ? keep.includes(+c.dataset.b) : (gotoId != null && +c.dataset.b === gotoId));
    if (chip) {
      const c = (CTX && CTX.cardsByB && CTX.cardsByB.get(gotoId))
        || document.querySelector(`#sass .sbcard[data-b="${chip.dataset.goto}"]`);
      addEndHl(c);
    }
  });

  window.SassFlow.renderBlocks = renderBlocks;
  window.SassFlow.foldBlocks = foldAll;
  // Home/End in the blocks view (panes_sass.js): its far cards hold no rows until they come near
  window.SassFlow.fillBlocksEnd = (host, which) => {
    if (CTX && CTX.el === host && CTX.fillEnd && host.classList.contains("sf-blocks")) CTX.fillEnd(which);
  };
  // ...and the arrows (panes_sass.js opcodeStep), past the last row of a card
  window.SassFlow.fillBlocksNext = (host, row, dir) => {
    if (CTX && CTX.el === host && CTX.fillNext && host.classList.contains("sf-blocks")) CTX.fillNext(row, dir);
  };
  // test seam: rows one body of a card holds (see BODY_ROWS)
  window.SassFlow.setBodyRows = (n) => {
    BODY_ROWS = Math.max(1, n | 0);
  };
})();
