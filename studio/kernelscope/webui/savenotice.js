"use strict";
// savenotice.js — window.KSaveNotice: the warning that a hosted studio isn't saving its people's changes. Such a studio
// keeps their work on its container's own disk and saves it in the background. While that fails, each reply of the
// activity poll (agentactivity.js, about once a second) carries save_trouble: {last_good_s, reason}, which
// serve/deployment_notes.py decides, and this line stands in the notice strip under the header until a reply comes
// without it, or says {off: true}, because the owner turned saving off. It has no close button. The words are the
// page's own; the studio's raw reason is only in the tooltip.
// For three days after a studio restarted without its final save, the replies also carry unsaved_restart: {at, saved_at}.
// Each such restart gets a line of its own beside the warning, which stays until the person closes it.
// While saving works, a reply may also carry storage_warning: what the saved copy leaves out, or how full it is, in the
// studio's own sentences. They get one line, which the person can close until the page loads again.
(function (root) {
  const AGAIN_MS = 10000, CHECK_MS = 60000, QUIET_MS = 10000;
  const CLOSED_KEY = "ks:restart-notice-closed@1";    // in localStorage: when the newest restart closed here started
  const UNSAVED = "Your latest changes aren't saved, and they're lost if the studio stops. ";
  // only a page in view polls, and those polls are what keeps the studio running; the menu is srctransfer.js's, and its
  // dialog has the download button
  const TODO = " Keep this page in view, and download your code from the menu beside Copy in the Source pane.";
  const TIP = "The studio stops after a while when nobody has its page in view.";
  const AGAIN = "Saving works again.";
  const CHECK = "Saving works again, but the studio may have restarted without your latest changes. " +
    "Check them before you close this page.";
  const OFF = "Saving is turned off now, so your latest changes are lost when the studio stops.";

  function lastSave(seconds) {
    if (seconds === null) return "Nothing has been saved since the studio started.";
    const min = Math.floor(seconds / 60);
    const ago = min < 1 ? "less than a minute" : min === 1 ? "1 minute" : min < 120 ? `${min} minutes`
      : `${Math.floor(min / 60)} hours`;
    return `Last saved ${ago} ago.`;
  }
  // savedAt: when the save that the studio restored was made, or null
  function restartWords(savedAt) {
    // a killed studio may have had nothing left to save, so "may"
    const missing = savedAt === null ? "Some changes may be missing" : "Changes made after " +
      new Date(savedAt * 1000).toLocaleString(undefined,
        { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) + " may be missing";
    return `The studio restarted and may not have saved everything first. ${missing}, so check your latest work.`;
  }

  function create(win) {
    const now = () => (win.now ? win.now() : Date.now());
    // standing: the warning shows; savedAt: the last good save on this page's clock, or null; heard: when the last
    // reply came; lost: the page lost touch while it stood, so the studio may have restarted without the changes
    const S = { standing: false, savedAt: null, reason: null, heard: 0, lost: false, hide: null };
    let el = null;
    // its words change each minute, so they stay out of what the alert reads aloud
    const age = win.document.createElement("span");
    age.setAttribute("aria-live", "off");

    function make(tag, className, attributes, ...parts) {
      const made = win.document.createElement(tag);
      made.className = className;
      for (const [name, value] of Object.entries(attributes)) made.setAttribute(name, value);
      made.append(...parts);
      return made;
    }
    const place = (line) => (win.document.getElementById("ksNotices") || win.document.body).appendChild(line);

    function show(kind, ...words) {
      if (el) el.remove();
      el = null;
      if (!kind) return;
      el = make("div", "diffbanner " + kind, { role: "alert" }, ...words);
      el.id = "saveNotice";
      place(el);
    }
    // the warning's last line, which goes by itself after ms
    function end(kind, words, ms) {
      S.standing = false;
      show(kind, words);
      S.hide = win.setTimeout(() => show(null), ms);
    }

    // a line with a close button, in the look of the page's other notices (notices.css); closed() runs when it is pressed
    function closable(className, text, closed) {
      const close = make("button", "ksn-x", { type: "button", title: "hide this notice", "data-tip": "help",
                                              "aria-label": "hide this notice" }, "✕");
      const line = make("div", "ks-note ksn-wrap " + className, { role: "status" }, text, close);
      close.onclick = () => {
        const held = win.document.activeElement === close, strip = line.parentElement;
        line.remove();
        closed();
        if (held) win.KFocus.rest(strip);        // the keyboard rests where the line was
      };
      place(line);
      return line;
    }

    let told = 0;        // the newest restart this page has shown, or found closed before
    function closedAt() {
      try { return Number(win.localStorage.getItem(CLOSED_KEY)) || 0; } catch (e) { return 0; /* storage refused */ }
    }
    // the line of the restart ``at``
    function showRestart({ at, saved_at: savedAt }) {
      if (at <= told) return;
      told = at;
      if (at <= closedAt()) return;
      closable("ks-restartnote", make("span", "ksn-txt", {}, restartWords(savedAt)), () => {
        try { win.localStorage.setItem(CLOSED_KEY, String(Math.max(at, closedAt()))); }
        catch (e) { /* storage refused: the line comes back when the page loads again */ }
      });
    }

    // what the saved copy leaves out: its words change in place, and the line goes when a reply comes without them
    const storage = make("span", "ksn-txt", {});
    let storageLine = null, storageClosed = false;
    function showStorage(words) {
      if (storageClosed) return;
      if (storage.textContent !== words) storage.textContent = words;
      if (words && !storageLine) {
        storageLine = closable("ks-storagenote", storage, () => { storageClosed = true; });
      } else if (!words && storageLine) {
        storageLine.remove();
        storageLine = null;
      }
    }

    // one reply of the activity poll: its parsed body, or null when it had none (no answer, or not a 2xx)
    function seen(reply) {
      const heard = !!reply && reply.ok === true && reply.for_you !== false;      // nobody's says nothing of saving
      const trouble = heard ? reply.save_trouble : null;
      if (S.standing && (!heard || now() - S.heard > QUIET_MS)) S.lost = true;
      if (heard) S.heard = now();
      if (trouble && !trouble.off) {
        if (!S.standing) {
          win.clearTimeout(S.hide);
          Object.assign(S, { standing: true, lost: false, reason: null });
          show("bad", UNSAVED, age, TODO);
        }
        S.savedAt = typeof trouble.last_good_s === "number" ? now() - trouble.last_good_s * 1000 : null;
        const reason = String(trouble.reason || "");
        if (reason !== S.reason) {
          S.reason = reason;
          el.title = TIP + (reason ? ` The studio's own words: ${reason}` : "");
        }
      } else if (heard && S.standing && (trouble || reply.saves)) {        // a reply without either knows nothing
        if (trouble) end("warn", OFF, CHECK_MS);
        else if (S.lost) end("warn", CHECK, CHECK_MS);
        else end("ok", AGAIN, AGAIN_MS);
      }
      if (S.standing) {
        const words = lastSave(S.savedAt === null ? null : (now() - S.savedAt) / 1000);
        if (age.textContent !== words) age.textContent = words;
      }
      if (heard && reply.unsaved_restart) showRestart(reply.unsaved_restart);
      if (heard) showStorage(reply.storage_warning || "");
    }
    // whether the warning shows, so the poll goes on asking until a reply takes it down
    return { seen, standing: () => S.standing };
  }

  if (typeof module !== "undefined" && module.exports) module.exports = { create, AGAIN_MS, CHECK_MS };
  if (root && root.document) root.KSaveNotice = create(root);
})(typeof window !== "undefined" ? window : null);
