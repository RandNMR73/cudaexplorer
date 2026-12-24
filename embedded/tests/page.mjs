/* The page in a narrow window, where the panes are stacked and the page itself scrolls: run by test_page.py. */
import { js, until, picture, send, end } from "../../isa/tests/drive.mjs";

const base = process.argv[3], go = (at) => send("Page.navigate", { url: base + at });
const wide = (width) => send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
const settle = () => new Promise((r) => setTimeout(r, 700));  // so that a late scroll is seen too
await wide(691);

await go("/embedded/");
await until("the loop is marked in the listing", "document.querySelectorAll('#listing .in').length > 0", true);
await settle();
await until("the page opens at the top", "scrollY", 0);
await until("the listing shows the loop", "(() => { const l = $('#listing').getBoundingClientRect(), r = $('#listing .in').getBoundingClientRect(); return r.top >= l.top && r.bottom <= l.bottom; })()", true);
await until("nothing is wider than the window", "document.documentElement.scrollWidth", 691);
await picture("embedded-691");

/* The pair sections, narrow and wide. */
await js("(() => { const e = $('#board'); e.value = 'teensy41'; e.dispatchEvent(new Event('change', { bubbles: true })); })()");
await js("[...document.querySelectorAll('#tabs button')].find((b) => b.textContent === 'Inside the core').click()");
await until("every section is drawn", "[...document.querySelectorAll('.about h3')].slice(-4).map((x) => x.textContent).join()", "Can these two start together?,Every kind of work after every other,Results that come sooner or later than that,Compared with published timings");
await until("and none of it as a bare object", "$('#out').innerText.includes('[object')", false);
await until("the comparison says what it isn't", "$('#out').innerText", /53 the same[^]*No board of ours was timed/);
for (const width of [691, 1440]) {
  await wide(width);
  await settle();
  await js("(() => { const e = $('#pair-17-3'); e.scrollIntoView({ block: 'center' }); e.focus({ preventScroll: true }); e.click(); })()");
  await until(`at ${width} a cell low in the grid brings its answer into view`, "(() => { const a = $('.answer')?.getBoundingClientRect(), o = $('#out').getBoundingClientRect(); return !!a && a.top >= o.top && a.top < o.bottom; })()", true);
  await until("and keeps the keyboard's place", "document.activeElement.id", "pair-17-3");
  await js("(() => { const set = (k, v) => { const e = $('#pair-' + k); e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); }; set('first', 'ldr r0, [r1]'); set('second', 'str r0, [r2]'); $('.pairs form').requestSubmit(); })()");
  await until("two instructions can be asked", "$('.answer b').textContent", "They can start together.");
  await js("(() => { const e = $('#pair-0-0'); e.click(); })()");
  await until("and a cell again", "$('#pair-first').value", "int");
  await picture("pairs-" + width);
}
await wide(691);

await go("/cpu/");
await until("the CPU page has loops", "document.querySelectorAll('[aria-label=\"ARM loop\"] option').length > 1", true);
await settle();
await until("it opens at the top", "scrollY", 0);
await js("(() => { const e = $('[aria-label=\"ARM loop\"]'); e.selectedIndex = e.options.length - 1; e.dispatchEvent(new Event('change', { bubbles: true })); })()");
await settle();
await until("choosing a loop leaves the page where it is", "scrollY", 0);
await end();
