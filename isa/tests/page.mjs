/* The atlas's page on the made-up set, which has all a CPU lacks: run by test_isa.py. */
import { js, until, picture, go, search, key, end } from "./drive.mjs";

const cells = (n) => `[...document.querySelectorAll('#detail section')].find((s) => s.querySelector('h3')?.textContent.startsWith(${JSON.stringify(n)}))?.innerText.replace(/\\s+/g, ' ')`;
await go("");
await until("the start page counts what there is", "$('.start table')?.innerText", /Forms with documented times\s+2/);
await go("toy/VMAD");
await until("a link opens an instruction", "$('.title h2')?.textContent", "VMAD");
await until("units and threads are said", "$('.title').innerText", /Carried out by Vector, issued by T1/);
await until("each chip has its own time", cells("Time"), /Documented Cycles Toy One Toy Two Latency 2 3 One every 1 1/);
await until("the order to keep is shown for each chip", cells("Order"), /on Toy One Reads the old value one VNOP VMAD VMAD on Toy Two The hardware waits Nothing/);
await until("hidden state is named", cells("Reads"), /CC \(not written in the line\) when lanes are masked .*Dst .* on Toy Two/);
await until("and so is what a simulator does", cells("Worth"), /Missing on Toy Two/);
await picture("toy");
await js("(() => { const i = $('#set-vd'); i.value = '5'; i.dispatchEvent(new Event('change')); return 1; })()");
await until("a field is edited from its description alone", "$('.under .code').textContent", "0x84010250");
await js("(() => { const i = $('#set-mode'); i.value = '1'; i.dispatchEvent(new Event('change')); return 1; })()");
await until("a named value is picked", "$('.under .code').textContent", "0x84010251");
await until("the address keeps it", "location.pathname + location.hash", /^\/atlas\/toy\/VMAD#f=VMAD\.manual&x=51020184/);
await go("toy/SETR#f=SETR.special");
await until("a second form has its own fields", "[...document.querySelectorAll('.fields .code')].map((x) => x.textContent).join()", /split/);
await until("words stay words", cells("Time"), /at least 3/);
await until("where it is absent is said", "$('.title').innerText", /not on Toy Two/);
await go("toy/PACK");
await until("each form says its chip", "[...document.querySelectorAll('.forms tbody tr')].map((x) => x.cells[1].textContent).join()", "Toy One,Toy Two");
await until("its source is the form's, then the instruction's", cells("Source"), /TT_PACK\(row\) pack_0\(\).* 2 more/);
await search("SETR(value=9)");
await until("a line in the set's own way is read", "$('#hits li b')?.textContent", /value=9/);
await end();
