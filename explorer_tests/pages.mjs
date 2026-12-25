/* What every page shares, looked at in a browser: run by test_pages.py. It never presses the button that starts a paid studio. */
import { js, until, send, click, key, picture, end } from "../isa/tests/drive.mjs";

const base = process.argv[3], go = (at) => send("Page.navigate", { url: base + at });
const system = (scheme) => send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: scheme }] });
const size = (width) => send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
const theme = "document.documentElement.dataset.theme";

await system("dark");
await go("/atlas/");
await until("the pages are listed", "document.querySelectorAll('nav.kinds a').length > 12", true);
const pages = await js("fetch('/pages.json').then((r) => r.json())");
for (const p of pages.filter((x) => !["chip", "gpu"].includes(x.id))) {
  await go(p.path);
  await until(`${p.name}: the bar marks it`, "document.querySelector('nav.kinds [aria-current]')?.textContent + '|' + $('h1')?.textContent", `${p.name}|${p.name}`);
  await until(`${p.name}: it starts dark, as the system is`, theme, "dark");
  await system("light");
  await until(`${p.name}: it follows the system`, theme, "light");
  await system("dark");
  await until(`${p.name}: and back`, theme, "dark");
  await until(`${p.name}: a button switches it`, "!!document.querySelector('header.top #theme')", true);
  await until(`${p.name}: it is ready for keys`, "document.readyState", "complete");
  for (const width of [1440, 700]) {
    await size(width);
    await until(`${p.name}: nothing sticks out at ${width}`, "document.documentElement.scrollWidth <= innerWidth", true);
    await picture(`${p.id}-${width}`);
  }
  await size(1440);
}

await go("/chips/");
await until("the list says what the page is for", "$('.chips') && document.body.innerText", /what each chip is made of/i);
await key("?", "Slash", "?");
await until("? opens the help", "!!document.querySelector('dialog[open]')", true);

await go("/rtl/");
await until("Hardware opens on a recorded run", "$('#sum').innerText", /simulated[^]*A recorded example/i);
await until("with its program, its instructions and its units", "document.querySelectorAll('#unit option').length > 1 && $('#listing').innerText.length > 100 && $('#example').value", "horner.tva");

await size(700);
await js("(history.replaceState(null, '', '/rtl/'), location.reload(), 1)");
await until("Narrow, Hardware fills its panes", "$('#sum')?.innerText + document.querySelectorAll('#listing [aria-current], #listing .on, #listing .at').length", /A recorded example/i);
await until("and the page stays at its top, with the bar in sight", "new Promise((r) => setTimeout(() => r(scrollY + document.querySelector('#main, main').scrollTop + '|' + (document.querySelector('nav.kinds').getBoundingClientRect().top >= 0)), 1500))", "0|true");
await size(1440);

await go("/launch/");
await until("CUDA launch opens on a run that fills its views", "document.body.innerText", /blend/i);

await go("/atlas/");
await until("the search is there", "!!$('#q')", true);
await js("($('#q').value = 'vector square root', $('#q').dispatchEvent(new Event('input', { bubbles: true })), 1)");
await until("plain words that miss drop one and say so", "$('#found').innerText", /Without vector/);

await go("/ide/");
await until("the GPU page has the same bar", "[...document.querySelectorAll('.st-pages a')].map((a) => a.textContent).join()", pages.map((p) => p.name).join());
await until("and says it is a recording", "$('.st-recorded').innerText", /recorded[^]*Nothing is built or run here/i);
await click(".st-own");
await until("Build your own opens a box, not a login", "$('#stOwn[open]')?.innerText", /Build your own kernel[^]*(6 cents an hour|terminal|uv)/);
await until("it says what a studio costs before it offers one", "[...document.querySelectorAll('#stOwn button')].map((b) => b.textContent).join()", "×,Start my studio…,Copy");
await js("([...document.querySelectorAll('#stOwn button')].find((b) => /Start my studio/.test(b.textContent)).click(), 1)");
await until("who would pay is named, and the keys rest on Don't start", "$('.st-agree').innerText.includes('billed to the Modal account “made-up”') && document.activeElement.textContent", "Don't start");
await key("Enter", "Enter", "\r");
await until("Enter leaves it", "!$('.st-agree')", true);
await until("no login on the page", "!![...document.querySelectorAll('dialog[open]')].find((d) => /register/i.test(d.innerText))", false);
await end();
