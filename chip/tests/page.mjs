/* The chip designer's page in a headless Chrome of its own. test_page.py starts the server and this:
   node page.mjs CHROME URL FOLDER [PICTURES] */
import { send, js, until, key, picture, end } from "../../isa/tests/drive.mjs";
const base = process.argv[3], pictures = process.argv[5];
const set = (id, v) => js(`(() => { const e = $('#${id}'); e.value = ${v}; e.dispatchEvent(new Event(e.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true })); return 1; })()`);
const press = (sel) => js(`($(${JSON.stringify(sel)}).click(), 1)`);
const size = (width, height) => send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
const theme = (t) => js(`(document.documentElement.dataset.theme !== '${t}' && window.KX.flip(), 1)`);
const settle = async () => { for (let i = 0; i < 120 && await js("!!$('#sum .busy')"); i++) await new Promise((r) => setTimeout(r, 1000)); };     // a first build takes a while
const run = async (want) => { await press("#run"); await settle(); await until("a run of " + want, "$('#sum .busy') ? '' : $('#sum .error')?.textContent || $('#sum .big')?.textContent", want); };

await size(1440, 900);
await send("Page.navigate", { url: base + "/chip/abacus.html" });
await until("the parameters come from the design", "$('#p-GRID')?.value", "8");
await until("nothing runs by itself", "$('#chip').textContent", /Nothing has run yet/);
await theme("dark"); await picture("chip-empty-dark");
await run(/^5,168 cycles$/);
await until("the reasons add up", "[...document.querySelectorAll('.why td:nth-child(3)')].map(e => +e.textContent.replaceAll(',', '')).reduce((a, b) => a + b) - 5168 | 0", 0);
await until("64 units are drawn", "document.querySelectorAll('#chip .cell').length", 64);
await until("it says it is simulated", "$('#sum .kind').textContent", "Simulated");
await js("($('#chip svg').focus(), 1)"); await key("ArrowRight"); await key("ArrowRight");
await until("arrow keys read a unit", "$('#cell').textContent", /^Unit 0, 1 .* 4,096 multiplies/);
await set("p-BANKS", 1);
await until("a changed design is said to be stale", "$('#sum .answer').textContent", /changed since this run/);
await run(/^[\d,]+ cycles$/);
await until("the advice sets what it says", "[...document.querySelectorAll('.try .btn')].map(b => b.textContent + b.nextSibling.textContent).join()", /Try BANKS=4.*with 4 banks/);
await press("#tab-compare");
await until("the run before is beside it", "$('#out').textContent", /Before: BANKS=4.*Now: BANKS=1/);
await picture("chip-compare-dark");
await set("p-GRID", 32); await set("p-PAD_KB", 1); await set("p-BANKS", 64);
await run(/can't be split into 64 banks/);
await until("the last run stays on screen", "document.querySelectorAll('#chip .cell').length", 64);
await picture("chip-error-dark");
await press("#reset"); await run(/^5,168 cycles$/);
await press("#tab-units"); await until("each part says what it waited for", "$('#out').textContent",  /the sums it is to store aren't finished/);
await press("#tab-compare"); await set("p-OVERLAP", 0); await run(/^5,955 cycles$/);
await until("the advice offers OVERLAP", "$('.try').textContent", /Try OVERLAP=1.*crossing|Try OVERLAP=1.*cross the grid/);
await press("#reset"); await run(/^5,168 cycles$/);
await until("overlap's cost is in the comparison", "$('#out').textContent", /Before: OVERLAP=0.*Multipliers6464same.*Register bits6,1606,260\+100/); await picture("chip-overlap-dark");
await theme("light"); await picture("chip-overlap-light"); await theme("dark");
await press("#tab-verilog"); await until("the Verilog is there", "$('#out').textContent", /module grid/);
await press("#tab-sweep"); await set("param", '"BANKS"');
await js("([...document.querySelectorAll('#tools button')].at(-1).click(), 1)");
for (let i = 0; i < 20; i++) { if (await js("$('#sum .busy') ? 0 : $('.sweep .said')?.textContent")) break; await new Promise((r) => setTimeout(r, 5000)); }
await until("a sweep says where it stops helping", "$('#sum .busy') ? '' : $('.sweep .said')?.textContent", /^BANKS helps up to \d+, [\d.]+x faster than 1/);
await picture("chip-sweep-dark");
await theme("light"); await picture("chip-sweep-light");
await size(1000, 800); await picture("chip-1000-light"); await theme("dark"); await picture("chip-1000-dark");
await until("nothing is wider than the page", "document.documentElement.scrollWidth <= innerWidth", true);
await size(1440, 900); await set("p-BANKS", 1); await run(/^[\d,]+ cycles$/); const to = await js("$('#sum a.btn').getAttribute('href')");
await send("Page.navigate", { url: base + to });
await until("the RTL view opens the run", "$('#listing').textContent", /load.*pad 0, mem 0.*mul.*A 0/);
await until("the menus name this run, not an example", "$('#example').value + ' ' + $('#target').value", "64x64x64.matmul abacus+BANKS=1");
await until("and goes to its longest wait", "$('#said').textContent", /cycles, from/); await picture("chip-rtl-dark");
await end();
