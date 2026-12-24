/* The drawing of the gates in a headless Chrome of its own. test_page.py makes the results, starts the server and this:
   node page.mjs CHROME URL FOLDER [PICTURES] */
const { send, js, until, picture, end } = await import("../../../../isa/tests/drive.mjs");
const base = process.argv[3];
const size = (width, height) => send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
const theme = (t) => js(`(document.documentElement.dataset.theme !== '${t}' && window.KX.flip(), 1)`);
const named = (sel, text) => js(`([...document.querySelectorAll(${JSON.stringify(sel)})].find(e => e.textContent.includes(${JSON.stringify(text)})).click(), 1)`);
// Before another design is opened, the editor gets time to finish with this one: Monaco reports what it has to give up as an error, "Canceled"
const design = async (title) => { await new Promise((r) => setTimeout(r, 2500)); return opened(title); };
const opened = (title) => js(`(() => { const p = $('#pick'); p.value = [...p.options].find(o => o.text === ${JSON.stringify(title)}).value; p.dispatchEvent(new Event('change')); return 1; })()`);
const drawn = "document.querySelectorAll('.gates svg .cell').length", foot = "$('.gates .foot').textContent", at = "$('#file').textContent + ':' + monaco.editor.getEditors()[0].getPosition().lineNumber";
const press = (sel) => js(`(document.querySelector(${JSON.stringify(sel)}).dispatchEvent(new MouseEvent('click', { bubbles: true })), 1)`);

await size(1440, 1000);
await send("Page.navigate", { url: base + "/chip/" });
await until("the page opens", "!!$('#file')?.textContent && !!window.monaco", true);
await theme("dark");
await until("its first design is there", "!!monaco.editor.getEditors()[0]?.getValue() && $('#pick').options.length > 2", true);
await design("two adders");
await until("a design is open", "$('#file').textContent", "a.sv"); await named("#row button", "Gates");
await until("a block of blocks shows them", "[...document.querySelectorAll('.gates .cell text:first-of-type')].map(e => e.textContent.replace(e.querySelector('title')?.textContent, '')).join()", /first.*second/);
await press(".gates .cell g[role=button]"); await until("a block says what it is", foot, /add_one.*Open the block/);
await named(".gates .foot button", "Open the block"); await until("and opens", "$('.gates .bar').textContent", /two ›.*add_one/);
await named(".gates .bar .btn", "All cells"); await until("a small block is drawn whole", drawn + " > 7", true); await picture("gates-block-dark");
await js("([...document.querySelectorAll('.gates .cell.state')][0].querySelector('g').dispatchEvent(new MouseEvent('click', { bubbles: true })), 1)");
await until("a register says its line", foot, /a\.sv:3.*It gives q\[\d\]/);
await named(".gates .foot button", "a.sv:3"); await until("one click goes to it", at, "a.sv:3");
await js("(() => { const f = $('.gates .bar input'); f.focus(); f.value = 'q[3]'; f.dispatchEvent(new Event('change')); return 1; })()");
await until("a signal shows what is behind it", "$('.gates .sheet p').textContent", /^Behind q\[3\]: \d+ cells, back to the registers/);
await named(".gates .bar .btn", "Slowest path"); await until("the slowest path is drawn", "document.querySelectorAll('.gates .cell.path').length > 1 && !!$('.gates .wire.path')", true);
await press(".gates .times button"); await until("each piece of time says its cell", foot, /adds [\d.]+ ps and is done at/); await picture("gates-path-dark");
await theme("light"); await picture("gates-path-light");
await design("fifo"); await named("#row button", "Gates"); await until("a larger block shows its parts first", "document.querySelectorAll('.gates .parts button').length > 5", true); await picture("gates-parts-light");
await named(".gates .parts button", "words"); await until("a part too large to read shows its signals", "$('.gates .sheet').textContent", /Too many to read at once.*words\[/);
await named(".gates .names button", "words"); await until("which lead to its bits", "document.querySelectorAll('.gates .names button').length > 7", true);
await press(".gates .names button"); await until("and to their cells", drawn + " > 1", true); await picture("gates-signal-light");
await size(700, 900); await until("the drawing fits a page of 700", "$('.gates').getBoundingClientRect().right <= innerWidth", true); await picture("gates-700-light");
await end();
