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

await go("/cpu/");
await until("the CPU page has loops", "document.querySelectorAll('[aria-label=\"ARM loop\"] option').length > 1", true);
await settle();
await until("it opens at the top", "scrollY", 0);
await js("(() => { const e = $('[aria-label=\"ARM loop\"]'); e.selectedIndex = e.options.length - 1; e.dispatchEvent(new Event('change', { bubbles: true })); })()");
await settle();
await until("choosing a loop leaves the page where it is", "scrollY", 0);
await end();
