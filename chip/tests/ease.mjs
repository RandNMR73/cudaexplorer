/* What a newcomer meets on the suite's page, with five toy stages that need no tool: test_suite_page.py makes them, starts the server and this:
   node ease.mjs CHROME URL FOLDER DESIGNS [PICTURES] */
process.argv.splice(5, 1);
const { send, js, until, type, key, picture, end } = await import("../../isa/tests/drive.mjs");
const base = process.argv[3];
const size = (width, height) => send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
const named = (sel, text) => js(`(() => { const e = [...document.querySelectorAll(${JSON.stringify(sel)})].find(e => e.textContent.includes(${JSON.stringify(text)})); e?.click(); return !!e; })()`);
const said = "$('#out .busy') ? '' : $('#out .said')?.textContent", stage = "document.querySelector('#row [aria-current]').textContent.slice(2)", shown = (t) => new RegExp("^" + t);
const inSight = (sel) => `(() => { const r = document.querySelector(${JSON.stringify(sel)})?.getBoundingClientRect(); return !!r && r.top >= 0 && r.top < innerHeight - 60; })()`;
const tab = (t) => named("#row button", t), pick = (t) => js(`(() => { const p = $('#pick'); p.value = [...p.options].find(o => o.text === ${JSON.stringify(t)}).value; p.dispatchEvent(new Event('change')); return 1; })()`);

await size(1440, 900);
await send("Page.navigate", { url: base + "/chip/" });
await until("the page opens", "$('#file')?.textContent", /\.sv$/); await pick("FIFO"); await until("on an example", "$('#file').textContent", "fifo.sv");

// 1 and 4: what stops a stage says it plainly, and leads on
await tab("Two"); await js("($('#run').click(), 1)");
await until("a stage that needs another says so", "$('#out .error')?.textContent", /^Run One first/);
await named("#out .ways button", "Run One, then Two");
await until("and runs both from one button, to the next question", "$('#out .error')?.textContent", "Which clock period is it to aim for?");
await until("Options is open", "$('#out details .opt') && $('#out details .opt').closest('details').open", true);
await until("at the field that is asked for", "document.activeElement.id", "o-period_ns");
await until("which has a plain name", "document.querySelector('label[for=o-period_ns]').textContent", "Clock period, ns");
await until("no word for the command line is shown", "/period_ns=|=NAME/.test($('#out').textContent)", false);
await until("a value is offered, and called a suggestion", "$('#out .ways').textContent", /Use 3\.6.*A suggestion for Clock period, ns: twice the slowest path/);
await picture("ease-asks-dark");
await type("4"); await key("Enter", "Enter", "\r"); await until("Enter in the field runs it", said, "Two aimed at 4.0 ns.");
await tab("Four"); await js("($('#run').click(), 1)"); await until("a longer way", "$('#out .error')?.textContent", /^Run Three first/);
await tab("Three"); await js("($('#run').click(), 1)"); await until("Three is running already", "!!$('#out .busy')", true); await tab("Four"); await named("#out .ways button", "Run Three, then Four");
await until("stops where a choice is needed", "$('#out .error')?.textContent", "There is no layout of a memory here.");
await named("#out .ways button", "Run One on grid"); await until("what One was asked is used", "document.querySelectorAll('#row button')[1].textContent", /Passed/);
await until("and Four goes on, or asks for the next", "($('#out .error') || $('#out .said'))?.textContent", /Run Three first|Four is done/);
if (await js("!!$('#out .error')")) await named("#out .ways button", "Run Three");
await until("to its end", said, "Four is done.");
await named("#out .ways button", "Use 5"); await until("a message leads on as well", "$('#out .ways').textContent", /Use 5/);

// what takes long is asked first: a smaller one, and the large one as a choice
await tab("Five"); await js("($('#run').click(), 1)"); await until("a large block is asked about", "$('#out .error')?.textContent", "This block has 9,000 cells.");
await until("with a smaller one first, and it as a choice", "[...document.querySelectorAll('#out .ways button')].map((b) => b.textContent).join(' | ')", "Run One on grid (N=2), then Five | Choose another in One | Take all 9,000 cells");
await until("which stands back", "document.querySelectorAll('#out .ways .main').length", 1);
await picture("ease-large"); await named("#out .ways button", "Take all"); await until("which goes on", said, "Five took all of it."); await tab("Four");

// 3: the address is the stage
await tab("One"); await until("One is shown", stage, shown("One"));
await js("(history.back(), 1)"); await until("Back goes to the stage before", stage, shown("Four"));
await js("(history.forward(), 1)"); await until("Forward goes to it again", stage, shown("One"));
await js("(location.hash = location.hash.replace(/&s=\\w+/, '&s=three'), 1)"); await until("a changed address changes the stage", stage, shown("Three"));
await js("(location.hash = location.hash.replace(/&s=\\w+/, '&s=nothing'), 1)"); await until("one that doesn't exist is the first", stage, shown("Write"));
await until("and the address says so", "location.hash", /&s=write/);
await pick("Abacus"); await until("another design", "$('#file').textContent", "top.sv"); await js("(history.back(), 1)"); await until("is a step for Back too", "$('#pick').selectedOptions[0].text + ' ' + $('#file').textContent", /^FIFO /);

// 2: a narrow window
await size(690, 800); await js("(scrollTo(0, 0), 1)");
await tab("Three"); await until("in a narrow window the stage's panel is in sight", inSight("#stage"), true);
await until("with its button", inSight("#run"), true); await picture("ease-690-dark");
await js("(scrollTo(0, 99999), 1)"); await tab("Two"); await until("from the bottom of the page too", inSight("#stage"), true);
await tab("Write"); await until("Write begins with the files", inSight("#list button"), true);
await until("nothing is wider than the page", "document.documentElement.scrollWidth <= innerWidth", true);
await end();
