"use strict";
// webui/savenotice.js, the warning that a hosted studio isn't saving: it is fed the activity poll's replies as
// agentactivity.js hands them over, on a hand-moved clock, and so are the lines about a restart without a final save and
// about what the saved copy leaves out.
const assert = require("node:assert/strict"), path = require("node:path");

process.env.TZ = "America/New_York";       // the person's local time, five hours behind UTC in January

const { create, AGAIN_MS, CHECK_MS } = require(path.join(__dirname, "../../../studio/kernelscope/webui/savenotice.js"));

const warning = (last) => "Your latest changes aren't saved, and they're lost if the studio stops. " + last +
  " Keep this page in view, and download your code from the menu beside Copy in the Source pane.";
const saved = (ago) => warning(`Last saved ${ago} ago.`);
const TIP = "The studio stops after a while when nobody has its page in view.";
const AGAIN = "Saving works again.";
const CHECK = "Saving works again, but the studio may have restarted without your latest changes. Check them before you " +
  "close this page.";
const OFF = "Saving is turned off now, so your latest changes are lost when the studio stops.";

// an element that holds text, or strings and other elements
class El {
  constructor() { this.parts = []; this.attributes = {}; }
  setAttribute(name, value) { this.attributes[name] = value; }
  append(...parts) { this.parts.push(...parts); }
  get textContent() { return this.parts.map((p) => (p instanceof El ? p.textContent : p)).join(""); }
  set textContent(text) { this.parts = [text]; }
}

// a browser's local storage, which outlives the page, and one that refuses every use
const browser = () => {
  const kept = new Map();
  return { getItem: (key) => (kept.has(key) ? kept.get(key) : null), setItem: (key, value) => { kept.set(key, value); } };
};
const refused = () => { throw new Error("storage refused"); };

function page(localStorage = browser()) {
  let t = 1_000_000, nextId = 1;
  const timers = new Map();          // id -> {at, fn}
  const strip = { children: [], appendChild(el) { this.children.push(el); } };
  const createElement = () => Object.assign(new El(), {
    remove() { strip.children = strip.children.filter((el) => el !== this); } });
  const notice = create({
    now: () => t,
    setTimeout(fn, ms) { timers.set(nextId, { at: t + ms, fn }); return nextId++; },
    clearTimeout(id) { timers.delete(id); },
    document: { getElementById: (id) => (id === "ksNotices" ? strip : null), createElement },
    get localStorage() { return localStorage === refused ? refused() : localStorage; },
  });
  // moves the clock on by ms, then runs each timer that fell due
  function advance(ms) {
    t += ms;
    for (const [id, timer] of [...timers]) if (timer.at <= t) { timers.delete(id); timer.fn(); }
  }
  function element() {
    const found = strip.children.filter((el) => el.id === "saveNotice");
    assert.ok(found.length <= 1);
    return found[0] || null;
  }
  const line = () => (element() ? element().textContent : null);
  // the lines about restarts: their words, and a press on the close button of one
  const restartLines = () => strip.children.filter((el) => el.className.split(" ").includes("ks-restartnote"));
  const restarts = () => restartLines().map((el) => el.parts[0].textContent);
  const close = (i) => restartLines()[i].parts[1].onclick();
  // the lines about what the saved copy leaves out
  const storageLines = () => strip.children.filter((el) => el.className.split(" ").includes("ks-storagenote"));
  return { notice, advance, element, line, timers, restarts, close, storageLines };
}

// an activity reply (serve/activity.py Feed.snapshot), with what the serve says of the save
const reply = (save_trouble) => ({ ok: true, seq: 0, now: 0, running: [], latest: {},
                                   ...(save_trouble ? { save_trouble } : { saves: true }) });
const trouble = (last_good_s, reason = null) => reply({ last_good_s, reason });

let n = 0;
const check = (label, fn) => { fn(); n++; };

check("it stands while the save has trouble, then says that saving works again for 10 s", () => {
  const p = page();
  p.notice.seen(trouble(170, "[Errno 1] <b>Operation not permitted</b>"));
  assert.equal(p.line(), saved("2 minutes"));
  assert.equal(p.element().id, "saveNotice");
  assert.equal(p.element().className, "diffbanner bad");
  assert.equal(p.element().attributes.role, "alert");
  // the raw words, in the tooltip alone
  assert.equal(p.element().title, TIP + " The studio's own words: [Errno 1] <b>Operation not permitted</b>");
  assert.equal(p.notice.standing(), true);
  for (let s = 171; s <= 300; s++) { p.advance(1000); p.notice.seen(trouble(s)); }
  assert.equal(p.line(), saved("5 minutes"));
  assert.equal(p.element().title, TIP);
  assert.equal(p.timers.size, 0);                    // nothing takes it away by itself
  p.advance(1000);
  p.notice.seen(reply());
  assert.equal(p.line(), AGAIN);
  assert.equal(p.element().className, "diffbanner ok");
  assert.equal(p.notice.standing(), false);
  p.advance(AGAIN_MS - 1);
  p.notice.seen(reply());
  assert.equal(p.line(), AGAIN);
  p.advance(1);
  assert.equal(p.line(), null);
});

check("without trouble, a reply, a missed poll or a studio with saving off draws nothing", () => {
  const p = page();
  for (const r of [reply(), null, reply({ off: true }), reply()]) {
    p.notice.seen(r);
    assert.equal(p.line(), null);
  }
});

check("saving turned off while the warning stood is said, and never that saving works again", () => {
  const p = page();
  p.notice.seen(trouble(30));
  p.advance(1000);
  p.notice.seen(reply({ off: true }));
  assert.equal(p.line(), OFF);
  assert.equal(p.element().className, "diffbanner warn");
  assert.equal(p.notice.standing(), false);
  p.advance(CHECK_MS - 1);
  p.notice.seen(reply({ off: true }));
  assert.equal(p.line(), OFF);
  p.advance(1);
  assert.equal(p.line(), null);
});

check("the age of the last good save, in words", () => {
  for (const [seconds, ago] of [[0, "less than a minute"], [59, "less than a minute"], [60, "1 minute"],
                                [120, "2 minutes"], [7199, "119 minutes"], [7200, "2 hours"], [43200, "12 hours"]]) {
    const p = page();
    p.notice.seen(trouble(seconds));
    assert.equal(p.line(), saved(ago));
  }
  const p = page();
  p.notice.seen(trouble(null));
  assert.equal(p.line(), warning("Nothing has been saved since the studio started."));
});

check("a poll with no answer keeps the warning, its age moves on, and a restart may have lost the changes", () => {
  const p = page();
  p.notice.seen(trouble(30));
  p.advance(2000);
  p.notice.seen(null);
  assert.equal(p.line(), saved("less than a minute"));
  p.advance(30000);
  p.notice.seen(null);
  assert.equal(p.line(), saved("1 minute"));
  assert.equal(p.notice.standing(), true);
  p.notice.seen(reply());
  assert.equal(p.line(), CHECK);
  assert.equal(p.element().className, "diffbanner warn");
  p.advance(CHECK_MS - 1);
  assert.equal(p.line(), CHECK);
  p.advance(1);
  assert.equal(p.line(), null);
});

check("a tab hidden while the warning stood polled nothing, so it can't say that the changes were kept", () => {
  const p = page();
  p.notice.seen(trouble(30));
  p.advance(300000);
  p.notice.seen(reply());
  assert.equal(p.line(), CHECK);
});

check("the answer to a reader who is nobody says nothing of saving, so the warning stays", () => {
  const p = page();
  p.notice.seen(trouble(30));
  p.notice.seen({ ...reply(), for_you: false });
  assert.equal(p.line(), saved("less than a minute"));
  assert.equal(p.notice.standing(), true);
});

check("a reply that says nothing of saving, as when the serve can't read its notes, leaves the warning standing", () => {
  const p = page();
  p.notice.seen(trouble(30));
  const { saves, ...silent } = reply();
  assert.equal(saves, true);
  p.notice.seen(silent);
  assert.equal(p.line(), saved("less than a minute"));
  p.notice.seen(reply());
  assert.equal(p.line(), AGAIN);
});

check("trouble that comes back while the page says saving works again stands past those 10 s", () => {
  const p = page();
  p.notice.seen(trouble(30));
  p.notice.seen(reply());
  assert.equal(p.line(), AGAIN);
  p.advance(5000);
  p.notice.seen(trouble(5));
  p.advance(AGAIN_MS);
  assert.equal(p.line(), saved("less than a minute"));
});

// a reply after a restart without a final save, as serve/deployment_notes.py unsaved_restart words it
const restarted = (at, saved_at = null, more = reply()) => ({ ...more, unsaved_restart: { at, saved_at } });
const UNTIMED = "The studio restarted and may not have saved everything first. Some changes may be missing, so check your " +
  "latest work.";

check("a restart without its final save has one line, with the save's local time, until the person closes it", () => {
  const p = page();
  const savedAt = Date.UTC(2026, 0, 5, 18, 7) / 1000;                       // 1:07 PM in New York
  p.notice.seen(restarted(savedAt + 60, savedAt));
  p.notice.seen(restarted(savedAt + 60, savedAt));
  p.advance(3_600_000);
  p.notice.seen(reply());                            // three days on, the serve no longer says it
  assert.equal(p.restarts().length, 1);
  assert.match(p.restarts()[0], new RegExp("^The studio restarted and may not have saved everything first\\. Changes made " +
    "after .*\\b(13|0?1)[:.]07\\b.* may be missing, so check your latest work\\.$"));
  p.close(0);
  p.notice.seen(restarted(savedAt + 60, savedAt));
  assert.deepEqual(p.restarts(), []);
});

check("a closed line stays closed after a reload, and a later restart has its own", () => {
  const kept = browser(), p = page(kept);
  p.notice.seen(restarted(1000));
  p.notice.seen(restarted(2000));
  assert.deepEqual(p.restarts(), [UNTIMED, UNTIMED]);
  p.close(1);
  p.close(0);                                        // the older one last, which must not bring the newer one back
  for (const [at, lines] of [[1000, []], [2000, []], [3000, [UNTIMED]]]) {
    const reloaded = page(kept);
    reloaded.notice.seen(restarted(at));
    assert.deepEqual(reloaded.restarts(), lines, String(at));
  }
});

check("with storage refused, a line closes for this page and shows again after a reload", () => {
  const p = page(refused);
  p.notice.seen(restarted(1000));
  p.close(0);
  p.notice.seen(restarted(1000));
  assert.deepEqual(p.restarts(), []);
  const reloaded = page(refused);
  reloaded.notice.seen(restarted(1000));
  assert.deepEqual(reloaded.restarts(), [UNTIMED]);
});

check("the warning about unsaved work and a restart's line stand side by side, and neither takes the other away", () => {
  const p = page();
  p.notice.seen(restarted(1000, null, trouble(30)));
  assert.equal(p.line(), saved("less than a minute"));
  assert.deepEqual(p.restarts(), [UNTIMED]);
  p.notice.seen(restarted(1000));
  p.advance(AGAIN_MS);
  assert.equal(p.line(), null);
  assert.deepEqual(p.restarts(), [UNTIMED]);
  p.notice.seen(restarted(1000, null, trouble(5)));
  p.close(0);
  assert.equal(p.line(), saved("less than a minute"));
  assert.equal(p.notice.standing(), true);
});

check("a reader who is nobody is told of no restart", () => {
  const p = page();
  p.notice.seen({ ...restarted(1000), for_you: false });
  assert.deepEqual(p.restarts(), []);
});

const leaves = (storage_warning, more = reply()) => ({ ...more, storage_warning });
const LEFT = "The saved copy leaves out 2 of 9 stored sweeps (3.0 MiB).";

check("what the saved copy leaves out has one line, whose words change in place and which goes when it ends", () => {
  const p = page();
  p.notice.seen(leaves(LEFT));
  const [line] = p.storageLines();
  assert.equal(line.parts[0].textContent, LEFT);
  assert.equal(line.attributes.role, "status");
  p.notice.seen(leaves(LEFT.replace("2 of 9", "3 of 10")));
  assert.deepEqual(p.storageLines(), [line]);
  assert.equal(line.parts[0].textContent, LEFT.replace("2 of 9", "3 of 10"));
  for (const r of [null, { ...reply(), for_you: false }]) {          // neither says anything of the saved copy
    p.notice.seen(r);
    assert.equal(p.storageLines().length, 1);
  }
  p.notice.seen(reply());
  assert.deepEqual(p.storageLines(), []);
  p.notice.seen(leaves(LEFT));
  assert.equal(p.storageLines()[0].parts[0].textContent, LEFT);
  assert.equal(p.line(), null);
  assert.equal(p.notice.standing(), false);
});

check("a closed line about the saved copy stays away until the page loads again", () => {
  const kept = browser(), p = page(kept);
  p.notice.seen(leaves(LEFT));
  p.storageLines()[0].parts[1].onclick();
  for (const r of [leaves(LEFT), reply(), leaves("Other words.")]) {
    p.notice.seen(r);
    assert.deepEqual(p.storageLines(), []);
  }
  const reloaded = page(kept);
  reloaded.notice.seen(leaves(LEFT));
  assert.equal(reloaded.storageLines().length, 1);
});

console.log(`js_savenotice: ${n} checks passed`);
