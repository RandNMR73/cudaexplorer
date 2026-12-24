/* The page of chips on a made-up one: run by test_chips.py. */
import { js, until, picture, send, click, end } from "../../isa/tests/drive.mjs";

const base = process.argv[3], go = (at) => send("Page.navigate", { url: `${base}/chips/${at}` });
const change = (sel, v, ev = "change") => js(`(() => { const e = $(${JSON.stringify(sel)}); e.value = ${JSON.stringify(v)}; e.dispatchEvent(new Event(${JSON.stringify(ev)}, {bubbles: true})); return 1; })()`);
await go("");
await until("the list has the chip", "$('.chips tbody').innerText", /Toy One\s+Toys\s+3\s+1 measured, 2 documented, 1 modelled, 1 not known/);
await click(".chips a");
await until("a link opens it", "$('.about h2')?.textContent", "Toy One");
await go("toy_one");
await until("a chip opens by its address", "$('.about h2')?.textContent", "Toy One");
await until("units stand inside their parents", "[...document.querySelectorAll('#tree button')].map((b) => b.style.getPropertyValue('--deep') + b.firstChild.textContent).join()", "0Whole chip,0Core,1L1 cache,0Memory");
await until("the whole chip comes first", "$('.unit').innerText", /^Whole chip\s+Fact[^]*Transistors\s+1,000,000/);
await until("a size reads as one", "$('#unit-l1').innerText", /Size\s+64 KB\s+Documented\s+example\.com/);
await until("a spread is shown", "$('#unit-l1').innerText", /4\.02 cycles\s+4 to 4\.1\s+Measured/);
await until("what isn't known says why", "$('#unit-dram').innerText", /Not known\s+The maker doesn't say\./);
await until("an instruction leads to the atlas", "$('#unit-core .links a.code').getAttribute('href')", "/atlas/arm64/add");
await until("two lines are one chart", "document.querySelectorAll('.curve svg').length + ' ' + document.querySelectorAll('.curve svg path').length", "1 2");
await picture("chip");
await change("#kind", "unknown");
await until("a kind leaves the rest out", "document.querySelectorAll('.unit').length + location.hash", "1#k=unknown");
await change("#kind", "");
await change("#q", "latency", "input");
await until("words search", "[...document.querySelectorAll('.unit h3')].map((x) => x.firstChild.textContent).join()", "Core,L1 cache");
await change("#q", "zebra", "input");
await until("nothing found says what to do", "$('#facts .empty')?.innerText", /Nothing matches/);
await go("nothing");
await until("a wrong address says what there is", "$('#facts .error')?.innerText", /There is no chip nothing.*toy_one/);
await end();
