// Loaded into Node programs while perf/whole watches them: which JavaScript line ran when, and which line asked for what the event loop waited for.
// It writes one file into $PERF_WHOLE_DIR when the program ends, prints nothing, and lets the program go on if anything here fails.
'use strict';
try {
  const { isMainThread } = require('worker_threads');
  const folder = process.env.PERF_WHOLE_DIR;
  if (isMainThread && folder) watch(folder);
} catch { /* the program goes on without it */ }

function watch(folder) {
  const hooks = require('async_hooks'), fs = require('fs'), path = require('path'), { Session } = require('inspector');
  const { channel } = require('diagnostics_channel');
  const time = () => Number(process.hrtime.bigint());
  const wakes = [], known = new Map(), fetches = new WeakMap(), start = time();
  let last = start, left = 0, busy = false, ready = start;

  // where something was asked for: kept unread, because reading a stack is slow and few are needed
  const place = () => {
    const limit = Error.stackTraceLimit, e = {};
    Error.stackTraceLimit = 24;
    Error.captureStackTrace(e, place);
    Error.stackTraceLimit = limit;
    return e;
  };
  const read = e => {
    const was = Error.prepareStackTrace;
    Error.prepareStackTrace = (_, sites) => sites;
    try {
      for (const s of Array.isArray(e.stack) ? e.stack : []) {
        const file = s.getFileName() || '';
        if (s.getLineNumber() && !file.startsWith('node:') && file !== __filename && !file.includes('/node_modules/') && /^(\/|file:)/.test(file))
          return [file, s.getLineNumber(), s.getFunctionName() || ''];
      }
    } finally { Error.prepareStackTrace = was; }
    return null;
  };
  const make = type => {
    const up = known.get(hooks.executionAsyncId());
    return { type, own: place(), up: up ? [up.own, ...up.up.slice(0, 3)] : [], found: undefined };
  };
  const woke = (what, t) => {
    if (t - last > 100000) left = 8;                    // nothing ran for 0.1 ms: these are what the wait was for
    if (!what || left <= 0 || wakes.length >= 200000) return;
    left--;
    if (what.found === undefined) {
      busy = true;
      what.found = null;
      for (const e of [what.own, ...what.up]) if ((what.found = read(e))) break;
      busy = false;
    }
    wakes.push([t, what.type, ...(what.found || ['', 0, ''])]);        // without a line it still says that something ran
  };
  hooks.createHook({
    trackPromises: false,
    init(id, type) { if (!busy && type !== 'PROMISE') known.set(id, make(type)); },
    before(id) { const t = time(); woke(known.get(id), t); held(t); last = time(); },
    after() { last = time(); },
    destroy(id) { known.delete(id); },
  }).enable();
  channel('undici:request:create').subscribe(m => fetches.set(m.request, make('FETCH')));
  for (const c of ['undici:request:headers', 'undici:request:trailers']) channel(c).subscribe(m => woke(fetches.get(m.request), time()));

  // V8's own sampler of the objects that are held: a copy when the heap is at a new height, and one at the end. Its sizes are already corrected for the sampling
  const HEAP = 32768, heaps = [], memory = process.env.PERF_WHOLE_MEMORY !== '0';
  let highest = 0, looked = start, spent = 0;
  const pauses = [];
  function heap(t) {                                    // V8 collects all garbage first, so this is a pause of ours
    session.post('HeapProfiler.getSamplingProfile', (bad, got) => { if (!bad) heaps.push([t, got.profile.head]); });
    const end = time();
    pauses.push([t, end]);
    spent += end - t;
  }
  function held(t) {
    if (!memory || t - looked < 2e7 || spent > 5e7 + (t - start) / 20) return;           // at most every 20 ms and a twentieth of the time, between two turns of the event loop
    looked = t;
    const { used_heap_size: now } = require('v8').getHeapStatistics();
    if (now < highest * 1.1 + 1e6) return;
    highest = now;
    if (heaps.length > 1) heaps.shift();
    heap(t);
  }

  const session = new Session();
  session.connect();
  session.post('Profiler.enable');
  session.post('Profiler.setSamplingInterval', { interval: 2000 });
  session.post('Profiler.start');
  if (memory) session.post('HeapProfiler.startSampling', { samplingInterval: HEAP });
  ready = time();
  process.on('exit', () => {
    try {
      if (memory) heap(time());
      session.post('Profiler.stop', (bad, got) => {
        fs.writeFileSync(path.join(folder, `${process.pid}-${start}.js.json`), JSON.stringify({ pid: process.pid, start, ready, end: time(), wakes, heaps, pauses, sampled: HEAP, profile: bad ? null : got.profile }), { mode: 0o600 });
      });
    } catch { /* the lines are missing then */ }
  });
}
