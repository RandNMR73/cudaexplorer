/* The suite's page in a headless Chrome of its own. test_suite_page.py makes the designs, starts the server and this:
   node suite.mjs CHROME URL FOLDER DESIGNS [PICTURES] */
import { writeFileSync, readFileSync } from "node:fs";
const designs = process.argv[5];
process.argv.splice(5, 1);                                                                       // drive.mjs takes the pictures' folder here
const { send, js, until, type, picture, end } = await import("../../isa/tests/drive.mjs");
const base = process.argv[3];
const size = (width, height) => send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: false });
const theme = (t) => js(`(document.documentElement.dataset.theme !== '${t}' && window.KX.flip(), 1)`);
const press = (sel) => js(`($(${JSON.stringify(sel)}).click(), 1)`);
const named = (sel, text) => js(`([...document.querySelectorAll(${JSON.stringify(sel)})].find(e => e.textContent.includes(${JSON.stringify(text)})).click(), 1)`);
const design = async (title, file) => {
  await js(`(() => { const p = $('#pick'); p.value = [...p.options].find(o => o.text === ${JSON.stringify(title)}).value; p.dispatchEvent(new Event('change')); return 1; })()`);
  await until(title + " is open", "$('#file').textContent", file);
};
const stage = (n) => `document.querySelectorAll('#row button')[${n}]`, state = (n) => stage(n) + ".querySelector('span').textContent";
const said = "$('#out .busy') ? '' : $('#out .said')?.textContent || $('#out .error')?.textContent";
const typed = async (text) => { await js("(monaco.editor.getEditors()[0].setPosition({ lineNumber: 1, column: 1 }), monaco.editor.getEditors()[0].focus(), 1)"); await type(text); };
const disk = (f) => readFileSync(`${designs}/${f}`, "utf8");
const same = (what, got, want) => until(what, JSON.stringify(got), want);

await size(1440, 900);
await send("Page.navigate", { url: base + "/chip/" });
await until("it opens on a design of one's own", "$('#file')?.textContent", /^(arbiter|thermostat)\.sv$/);
await design("FIFO", "fifo.sv");
await until("the stages stand in their order", "[...document.querySelectorAll('#row b')].map(e => e.textContent).join()", "1 Write,2 Check,3 Simulate,4 Prove,5 Gates,6 Layout,7 Layout checks,8 Timing,9 Power");
await until("nothing runs by itself", state(1) + " + ', ' + " + state(2), "Not run yet, Not run yet");
await until("an example can't be edited", "$('#fileinfo').textContent + $('#note').textContent", /read only.*can't be edited here/);
for (const n of [3, 4, 5, 6, 7, 8]) {
  await js(`(${stage(n)}.click(), 1)`);
  if (await js("$('#run').hidden")) await until(`stage ${n + 1} says what it will show`, "$('#out').textContent", /It will show: /);
}

await theme("dark"); await design("thermostat", "thermostat.sv");
await named("#row button", "Check"); await press("#run");
await until("the planted error is found", said, "1 error.");
await press(".msgs button");
await until("one click goes to its line", "monaco.editor.getEditors()[0].getPosition().lineNumber", 13);
await until("and it is marked in the source", "monaco.editor.getModelMarkers({ owner: 'suite' }).map(m => m.startLineNumber + ' ' + m.message.split('\\n')[0]).join()", "13 Can't find definition of variable: 'heta'");
await picture("suite-check-dark"); await theme("light"); await picture("suite-check-light");
await size(700, 900); await until("nothing is wider than the page at 700", "document.documentElement.scrollWidth <= innerWidth", true); await picture("suite-700-light");
await theme("dark"); await picture("suite-700-dark"); await size(1440, 900);

const was = disk("thermostat/thermostat.sv");
await typed("// mine ");
await until("a change is said to be unsaved", "$('#fileinfo').textContent + $('#run').textContent", /Not saved.*Save and check/);
await same("and isn't on disk", disk("thermostat/thermostat.sv") === was, true);
await press("#save"); await until("saving says so", "$('#fileinfo').textContent", "");
await same("and is on disk", disk("thermostat/thermostat.sv") === "// mine " + was, true);
await until("the result is out of date", state(1), "Files changed");
await typed("// again "); writeFileSync(`${designs}/thermostat/thermostat.sv`, "// an agent wrote this\n");
await press("#save"); await until("a file changed underneath isn't overwritten", "$('#note').textContent", /has changed on disk.*Nothing was saved/);
await same("the other text is still there", disk("thermostat/thermostat.sv"), "// an agent wrote this\n");
await picture("suite-conflict-dark");
await named("#note button", "Save mine over it"); await until("saving over it takes a click", "$('#note').hidden + $('#fileinfo').textContent", "true");
await same("and then mine is on disk", disk("thermostat/thermostat.sv").startsWith("// again // mine "), true);

await design("arbiter", "arbiter.sv");
await js(`(${stage(2)}.click(), 1)`);
await until("Simulate says first that it runs the design's code", "$('#out').textContent", /runs the design's own code/);
await press("#run");
for (let i = 0; i < 90 && await js("!!$('#out .busy') || !$('#out .said:not(.none)')"); i++) await new Promise((r) => setTimeout(r, 1000));
await until("the failing test fails, with where and when", said, /^Failed in cycle 5, at test_arbiter\.sv:19: 10 was served again while both asked \(4 failures in all\)$/);
await press(".msgs button");
await until("one click goes to the check that failed", "$('#file').textContent + ':' + monaco.editor.getEditors()[0].getPosition().lineNumber", "test_arbiter.sv:19");
await picture("suite-simulate-dark");
await js("($('#out').firstChild.id = 'kept', window.dispatchEvent(new Event('focus')), 1)"); await new Promise((r) => setTimeout(r, 1500));
await until("coming back to the page leaves an unchanged result alone", "!!$('#kept')", true);
writeFileSync(`${designs}/arbiter/arbiter.sv`, disk("arbiter/arbiter.sv") + "\n"); await js("(window.dispatchEvent(new Event('focus')), 1)");
await until("and says when the files have changed", "$('#out').textContent", /files have changed since this ran/);
for (const w of [700, 1440]) { await size(w, 900); await until(`nor is a result with numbers, at ${w}`, "document.documentElement.scrollWidth <= innerWidth && [...document.querySelectorAll('#out *')].every(e => e.closest('pre, .wrap .wrap') || e.getBoundingClientRect().right <= $('#out').getBoundingClientRect().right)", true); }
const to = await js("$('#out .acts a').getAttribute('href')");
await send("Page.navigate", { url: base + to });
await until("the RTL view opens the run at the failure", "$('#listing')?.textContent", /19.*was served again/); await picture("suite-rtl-dark");
await send("Page.navigate", { url: base + "/chip/#w=16x16x16&GRID=4" });
await until("an old link still opens the accelerator", "location.pathname + ' ' + $('#p-GRID')?.value", "/chip/abacus.html 4");
await end();
