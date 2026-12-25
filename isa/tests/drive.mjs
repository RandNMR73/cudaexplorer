/* What the atlas's browser tests share: a headless Chrome of its own, and ways to look and press.
   import { ... } from drive.mjs, run as: node TEST.mjs CHROME URL FOLDER [PICTURES] */
import { spawn } from "node:child_process";
import { writeFileSync, readFileSync, existsSync } from "node:fs";

const [chrome, base, tmp, pictures] = process.argv.slice(2);
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const app = spawn(chrome, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${tmp}/profile`, "--no-first-run", "--no-default-browser-check", "--disable-background-networking", "--window-size=1440,900", "about:blank"], { stdio: "ignore" });
spawn(new URL("keep.sh", import.meta.url).pathname, [`${tmp}/profile`], { stdio: ["pipe", "ignore", "ignore"], detached: true });      // ends the browser even when this test is killed
let bad = 0, socket;
const stop = async (code) => { try { socket?.close(); } catch {} app.kill(); await Promise.race([new Promise((r) => app.once("exit", r)), wait(4000)]); process.exit(code); };
process.on("uncaughtException", (e) => { console.error(e); stop(1); });

const file = `${tmp}/profile/DevToolsActivePort`;
for (let i = 0; i < 300 && !existsSync(file); i++) await wait(100);
const port = readFileSync(file, "utf8").split("\n")[0];
const page = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === "page");
socket = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r) => socket.addEventListener("open", r, { once: true }));
let id = 0; const open = new Map(), errors = [];
socket.addEventListener("message", (m) => {
  const d = JSON.parse(m.data);
  if (d.id) { open.get(d.id)(d.error ? Promise.reject(new Error(JSON.stringify(d.error))) : d.result); open.delete(d.id); }
  if (d.method === "Runtime.exceptionThrown") errors.push(d.params.exceptionDetails.exception?.description || d.params.exceptionDetails.text);
});
export const send = (method, params = {}) => new Promise((r) => { open.set(++id, r); socket.send(JSON.stringify({ id, method, params })); });
export const js = async (code) => { const r = await send("Runtime.evaluate", { expression: `(async()=>{const $=(s)=>document.querySelector(s);return ${code}})()`, awaitPromise: true, returnByValue: true }); if (r.exceptionDetails) return undefined; return r.result.value; };
export const until = async (what, code, want) => { let got; for (let i = 0; i < 150; i++) { got = await js(code); if (want instanceof RegExp ? want.test(got ?? "") : got === want) { console.log("ok   " + what); return; } await wait(100); } bad++; console.log(`FAIL ${what}: ${JSON.stringify(got)} is not ${want}`); };
export const key = async (k, code, text) => { for (const type of ["keyDown", "keyUp"]) await send("Input.dispatchKeyEvent", { type, key: k, code: code || k, text: type === "keyDown" ? text : undefined, windowsVirtualKeyCode: { Enter: 13, ArrowDown: 40, ArrowRight: 39, ArrowLeft: 37, Escape: 27 }[k] || 0 }); };
export const type = (text) => send("Input.insertText", { text });
export const click = (sel) => js(`($(${JSON.stringify(sel)}).click(), 1)`);
export const picture = async (name) => { if (pictures) { await wait(250); writeFileSync(`${pictures}/${name}.png`, Buffer.from((await send("Page.captureScreenshot")).data, "base64")); } };
export const go = (at) => send("Page.navigate", { url: `${base}/atlas/${at}` });
export const search = async (q) => { await js("($('#q').focus(), $('#q').select(), 1)"); await type(q); };
/* Ends the test: errors on the page count as a failure. */
export const end = async () => { if (errors.length) { bad++; console.log("FAIL errors on the page:\n" + errors.join("\n")); } await stop(bad ? 1 : 0); };

await send("Runtime.enable"); await send("Page.enable");
