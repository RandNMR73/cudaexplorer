/* The drawing of the layout in a headless Chrome of its own. test_page.py makes the results, starts the server and this:
   node page.mjs CHROME URL FOLDER [PICTURES] */
const { send, js, until, picture, end } = await import("../../../../isa/tests/drive.mjs");
const base = process.argv[3], wait = (ms) => new Promise((r) => setTimeout(r, ms));
const size = (width, height) => send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
const theme = (t) => js(`(document.documentElement.dataset.theme !== '${t}' && window.KX.flip(), 1)`);
const named = (sel, text) => js(`([...document.querySelectorAll(${JSON.stringify(sel)})].find(e => e.textContent.includes(${JSON.stringify(text)})).click(), 1)`);
const design = async (title) => { await wait(2500); return js(`(() => { const p = $('#pick'); p.value = [...p.options].find(o => o.text === ${JSON.stringify(title)}).value; p.dispatchEvent(new Event('change')); return 1; })()`); };
const foot = "$('.lay .foot').textContent", at = "$('#file').textContent + ':' + monaco.editor.getEditors()[0].getPosition().lineNumber", drawn = "+$('.lay').dataset.drawn", L = "$('.lay').layout";
const find = (text) => js(`(() => { const f = $('.lay .find'); f.value = ${JSON.stringify(text)}; f.dispatchEvent(new Event('change')); return 1; })()`);
const step = (id) => js(`(() => { const f = $('.lay .bar select'); f.value = ${JSON.stringify(id)}; f.dispatchEvent(new Event('change')); return 1; })()`);
const mouse = (type, x, y, more = {}) => send("Input.dispatchMouseEvent", { type, x, y, button: "left", buttons: type === "mouseReleased" ? 0 : 1, clickCount: 1, ...more });
const press = async (x, y) => { await mouse("mousePressed", x, y); await mouse("mouseReleased", x, y); };
const show = () => js("($('.lay').scrollIntoView({ block: 'center' }), 1)");
const spot = (what) => js(`(() => { const r = $('.lay canvas').getBoundingClientRect(), q = ${L}.at(${what}); return [r.left + q[0], r.top + q[1]]; })()`);

await send("Emulation.setFocusEmulationEnabled", { enabled: true }); await size(1500, 1100);
await send("Page.navigate", { url: base + "/chip/" });
await until("the page opens", "!!$('#file')?.textContent && !!window.monaco", true);
await theme("dark");
await until("its first design is there", "!!monaco.editor.getEditors()[0]?.getValue() && $('#pick').options.length > 1", true);
await design("Two multipliers"); await until("a design is open", "$('#file').textContent", "core.sv"); await named("#row button", "Layout");
await until("the cells are drawn", drawn + " > 700", true); await show(); await picture("layout-blocks-dark");
await until("the largest blocks have a colour each and a name", "$('.lay .key').textContent", /u_left.*u_right.*u_add.*the top/);
await js("(window.dispatchEvent(new Event('focus')), 1)"); await wait(4000);      // the page reads the design again when it gets the focus, and draws the stage anew: not in the middle of a click
const cell = `${L}.view.names.findIndex((n, i) => n.startsWith('u_left/') && ${L}.view.line[i] >= 0)`;
await press(...await spot(cell)); await until("a click on a cell says its block and line", foot, /in u_left, from .*parts\.sv:\d+.*Reads .*Drives /); await wait(400); await picture("layout-cell-dark");
await named(".lay .foot button", "parts.sv:"); await until("one click goes to the line", at, /^parts\.sv:\d+$/);
await find("turns[3]"); await until("a register is found by its name in the source", foot, /in the top, from core\.sv:\d+ \(turns\[3\]\)/);
await named(".lay .foot button", "Let go"); await named(".lay .bar .btn", "All of it");
await named(".lay .bar .btn", "Wires"); await until("the wires are drawn", drawn + " > 3000", true); await picture("layout-wires-dark");
const before = await js(drawn); await named(".lay .key button", "met1"); await until("a layer can be hidden", `${drawn} < ${before} - 500`, true); await named(".lay .key button", "met1");
await find("clk"); await until("a wire says its length and ends", foot, /^clk is [\d.]+ µm of wire with \d+ vias, from the port clk to \d+: /); await wait(300); await picture("layout-wire-dark");
await named(".lay .foot button", "Let go");
for (let i = 0; i < 5; i++) await named(".lay .bar .btn", "+");
await until("near, only what is in sight is drawn", `${drawn} > 5 && ${drawn} < ${before} / 3`, true); await picture("layout-near-dark");
await named(".lay .bar .btn", "All of it");
await step("place"); await until("before routing there are no wires", "$('.lay .key').textContent", /no wires yet at this step/);
await named(".lay .bar .btn", "Kinds"); await until("a step before the clock tree has fewer cells", `${drawn} > 700 && ${drawn} < 890`, true); await picture("layout-placed-dark");
await step("route"); await theme("light"); await picture("layout-kinds-light");
await named(".lay .bar .btn", "Density"); await wait(200); await picture("layout-density-light");
await named(".lay .bar .btn", "Crowding"); await wait(200); await show();
const middle = await js("(() => { const r = $('.lay canvas').getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; })()");
await mouse("mouseMoved", ...middle, { button: "none", buttons: 0 }); await until("a tile says how full it is", "$('.lay .tip').textContent", /^\d+% of the tracks in use$/); await picture("layout-crowding-light");
await theme("dark"); await picture("layout-crowding-dark"); await theme("light");
await named(".lay .bar .btn", "Blocks"); await mouse("mousePressed", ...middle); await mouse("mouseMoved", middle[0] + 60, middle[1] + 30); await mouse("mouseReleased", middle[0] + 60, middle[1] + 30);
await until("a drag moves it and chooses nothing", foot, /^Click a cell or a wire/);
await js("($('.lay canvas').focus(), 1)"); await send("Input.dispatchKeyEvent", { type: "keyDown", key: "0" }); await wait(200); await picture("layout-blocks-light");
await size(700, 1000); await wait(300); await show(); await until("the drawing fits a page of 700", "$('.lay').getBoundingClientRect().right <= innerWidth && document.documentElement.scrollWidth <= innerWidth", true); await picture("layout-700-light");
await size(390, 800); await wait(300); await show(); await until("and one of 390", "$('.lay').getBoundingClientRect().right <= innerWidth", true); await picture("layout-390-light");
// Layout checks, on the same layout without the router's patches
await size(1500, 1100); await named("#row button", "Layout checks"); await until("the checks show the drawing with each fault in it", "$('.lay') && document.querySelectorAll('#out .msgs button').length === 3 && $('.lay').dataset.drawn > 700", true);
await theme("dark"); await until("a fault is said in plain words", "$('#out .msgs').textContent", /A piece of met3 is too small: its area is less than 0\.24 µm²/);
await js("([...document.querySelectorAll('#out .msgs button')].find(e => /m3\\.6/.test(e.textContent)).click(), 1)"); await until("a click goes to its place", foot, /▲ m3\.6 .*met3.* At [\d.]+, [\d.]+ µm/);
await show(); await wait(500); await picture("checks-fault-dark");
await named(".lay .bar .btn", "All of it"); await theme("light"); await wait(300); await picture("checks-all-light");
await size(390, 800); await wait(300); await show(); await until("and it fits a page of 390", "$('.lay').getBoundingClientRect().right <= innerWidth", true); await picture("checks-390-light");
await end();
