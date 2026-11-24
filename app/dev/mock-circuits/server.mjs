#!/usr/bin/env node
// MOCK anvil-circuits service for UI development: the Run stage of
// /home/bodas/data/anvil-circuits/docs/PLAN.md section 4.5, with field shapes
// proposed by the app builder and adopted by anvil-circuits-13 with four additions (run_id/state/reason,
// sim.serial_write, a frame counter, wiring.board); not yet in the service's CONTRACT.md.
// There is no MCU emulator here. A fixed MOCK "firmware" drives the outputs
// from the wiring, so the app's live view, inputs and frame handling can be
// exercised:
//   - an LED on Uno pin 13 blinks at 1 Hz
//   - an LED on pin 9 is PWM-dimmed by the pot on A0
//   - an LED on pin 12 is on while the button on pin 2 is pressed
//   - a servo on pin 6 follows the pot (0..180 deg)
//   - serial prints the pot reading once a second
// LED brightness is the on-time fraction over each frame (the service's rule),
// so the 1 Hz blink reads as full/zero and PWM reads as a steady level.
//   node dev/mock-circuits/server.mjs [--port 17881]
import { WebSocketServer } from 'ws';

const arg = (k, d) => { const i = process.argv.indexOf(k); return i > 0 ? process.argv[i + 1] : d; };
const port = Number(arg('--port', 17881));

let wiring = {
  name: 'main', revision: 1, board: 'uno',
  parts: [
    { id: 'uno', type: 'wokwi-arduino-uno', x: 40, y: 140, attrs: {} },
    { id: 'led1', type: 'wokwi-led', x: 330, y: 40, attrs: { color: 'red', label: '13' } },
    { id: 'led2', type: 'wokwi-led', x: 400, y: 40, attrs: { color: 'green', label: '9' } },
    { id: 'btn1', type: 'wokwi-pushbutton', x: 470, y: 160, attrs: { color: 'blue' } },
    { id: 'led3', type: 'wokwi-led', x: 470, y: 40, attrs: { color: 'yellow', label: '12' } },
    { id: 'pot1', type: 'wokwi-potentiometer', x: 380, y: 300, attrs: {} },
  ],
  wires: [
    { id: 'w1', from: 'uno:13', to: 'led1:A', color: 'green' },
    { id: 'w2', from: 'led1:C', to: 'uno:GND.1', color: 'black' },
    { id: 'w3', from: 'uno:9', to: 'led2:A', color: 'orange' },
    { id: 'w4', from: 'led2:C', to: 'uno:GND.1', color: 'black' },
    { id: 'w5', from: 'uno:2', to: 'btn1:1.l', color: 'blue' },
    { id: 'w6', from: 'btn1:2.l', to: 'uno:GND.1', color: 'black' },
    { id: 'w7', from: 'uno:12', to: 'led3:A', color: 'yellow' },
    { id: 'w8', from: 'led3:C', to: 'uno:GND.1', color: 'black' },
    { id: 'w9', from: 'pot1:SIG', to: 'uno:A0', color: 'purple' },
  ],
};
const undo = [], redo = [];
let nextId = 100;

class RpcError extends Error { constructor(msg, kind = 'invalid') { super(msg); this.kind = kind; } }
const clients = new Set();
const notify = (method, params) => { const m = JSON.stringify({ jsonrpc: '2.0', method, params }); for (const c of clients) c.send(m); };
const partOf = (end) => String(end).split(':')[0];
const needPart = (id) => { if (!wiring.parts.some((p) => p.id === id)) throw new RpcError(`no part ${id}`); };

function change(mutate) {
  const before = structuredClone(wiring);
  const out = mutate();
  undo.push(before); redo.length = 0;
  wiring.revision++;
  notify('wiring.changed', { name: wiring.name, revision: wiring.revision });
  return { revision: wiring.revision, ...out };
}

// ---- the mock firmware ----
const sim = { running: false, t: 0, speed: 1, inputs: { pot1: 0.35, btn1: false }, last: {}, serialAcc: 0, timer: null, runId: null, frame: 0, rx: '' };
let runs = 0;
/** which diagram part sits on Uno pin `pin` (a direct wire, either direction) */
function on(pin, side) {
  const ends = wiring.wires.flatMap((w) => [[w.from, w.to], [w.to, w.from]]);
  const hit = ends.find(([a, b]) => a === `uno:${pin}` && (!side || b.endsWith(`:${side}`)));
  return hit ? partOf(hit[1]) : null;
}
function potOnA0() { const p = on('A0'); return p && wiring.parts.find((x) => x.id === p)?.type === 'wokwi-potentiometer' ? p : null; }
function frame(dt) {
  const t0 = sim.t; sim.t += dt;
  const pot = potOnA0(); const potV = pot ? sim.inputs[pot] ?? 0 : 0;
  const btn = on('2'); const pressed = btn ? !!sim.inputs[btn] : false;
  const leds = {};
  // on-time fraction of a 1 Hz square wave over [t0, t]
  const blinkOn = (a, b) => { let on = 0; for (let k = 0; k < 20; k++) { const x = a + ((b - a) * (k + 0.5)) / 20; if (x % 1 < 0.5) on++; } return on / 20; };
  const l13 = on('13', 'A'); if (l13) leds[l13] = blinkOn(t0, sim.t);
  const l9 = on('9', 'A'); if (l9) leds[l9] = Math.round(potV * 255) / 255;
  const l12 = on('12', 'A'); if (l12) leds[l12] = pressed ? 1 : 0;
  const servos = {};
  const sv = on('6'); if (sv) servos[sv] = Math.round(potV * 180);
  let serial = '';
  sim.serialAcc += dt;
  if (sim.serialAcc >= 1) { sim.serialAcc -= 1; serial = `t=${sim.t.toFixed(1)}s A0=${Math.round(potV * 1023)} btn=${pressed ? 'down' : 'up'}\n`; }
  if (sim.rx) { serial += `echo: ${sim.rx}`; sim.rx = ''; }
  // diffs only
  const diff = (k, o) => { const d = {}; for (const [id, v] of Object.entries(o)) if (sim.last[k]?.[id] !== v) d[id] = v; sim.last[k] = { ...sim.last[k], ...o }; return d; };
  const f = { run_id: sim.runId, frame: ++sim.frame, state: sim.running ? 'running' : 'paused', t_sim: +sim.t.toFixed(4), realtime_factor: sim.speed, leds: diff('leds', leds), servos: diff('servos', servos), displays: {}, serial };
  notify('sim.frame', f);
}
function startClock() {
  if (sim.timer) return;
  let last = Date.now();
  sim.timer = setInterval(() => { const now = Date.now(); frame(((now - last) / 1000) * sim.speed); last = now; }, 1000 / 30);
}
function stopClock() { clearInterval(sim.timer); sim.timer = null; }

const methods = {
  'engine.hello': () => ({ service: 'anvil-circuits', mock: true, version: 'mock-0' }),
  // circuitsd keeps a session per connection: hello, then project.open (the mock accepts any path)
  'circuits.hello': () => ({ service: 'anvil-circuits', mock: true }),
  'project.open': ({ path }) => ({ root: path, name: 'mock', schematic: null, sheets: [], board: null }),
  'fw.list': () => ({ firmware: [{ name: 'blink', files: ['blink.ino'] }] }),
  // MOCK numbers in the real shape (anvil-circuits power.table): fixed values per LED, labelled as estimates
  'power.table': ({ source }) => ({ components: Object.fromEntries(wiring.parts.filter((x) => x.type === 'wokwi-led').map((x) => [x.id, { P_W: source === 'run' ? 0.02 * (sim.last.leds?.[x.id] ?? 0) : 0, basis: source === 'run' ? 'run' : 'estimate', notes: 'mock: 20 mW at full brightness' }]).concat([['uno', { P_W: 0.25, basis: 'estimate', notes: 'mock: board estimate' }]])), duty: {}, states: {} }),
  'wiring.get': () => wiring,
  'wiring.op': (p) => {
    switch (p.op) {
      case 'part.add': {
        if (!p.part?.type) throw new RpcError('part.type is required');
        const id = p.part.id ?? `${p.part.type.replace(/^wokwi-/, '').replace(/-.*/, '')}${nextId++}`;
        if (wiring.parts.some((x) => x.id === id)) throw new RpcError(`part id ${id} exists`);
        return change(() => { wiring.parts.push({ id, type: p.part.type, x: p.part.x ?? 0, y: p.part.y ?? 0, attrs: p.part.attrs ?? {} }); return { id }; });
      }
      case 'part.move': needPart(p.id); return change(() => { Object.assign(wiring.parts.find((x) => x.id === p.id), { x: p.x, y: p.y }); });
      case 'part.delete': needPart(p.id); return change(() => { wiring.parts = wiring.parts.filter((x) => x.id !== p.id); wiring.wires = wiring.wires.filter((w) => partOf(w.from) !== p.id && partOf(w.to) !== p.id); });
      case 'wire.add': {
        needPart(partOf(p.from)); needPart(partOf(p.to));
        if (p.from === p.to) throw new RpcError('a wire needs two different pins');
        const id = `w${nextId++}`;
        return change(() => { wiring.wires.push({ id, from: p.from, to: p.to, ...(p.color ? { color: p.color } : {}) }); return { id }; });
      }
      case 'wire.delete': if (!wiring.wires.some((w) => w.id === p.id)) throw new RpcError(`no wire ${p.id}`); return change(() => { wiring.wires = wiring.wires.filter((w) => w.id !== p.id); });
      case 'attr.set': needPart(p.id); return change(() => { wiring.parts.find((x) => x.id === p.id).attrs[p.key] = p.value; });
      default: throw new RpcError(`unknown op ${p.op}`);
    }
  },
  'wiring.undo': () => { if (!undo.length) throw new RpcError('nothing to undo'); redo.push(structuredClone(wiring)); const rev = wiring.revision + 1; wiring = undo.pop(); wiring.revision = rev; notify('wiring.changed', { name: wiring.name, revision: rev }); return { revision: rev }; },
  'wiring.redo': () => { if (!redo.length) throw new RpcError('nothing to redo'); undo.push(structuredClone(wiring)); const rev = wiring.revision + 1; wiring = redo.pop(); wiring.revision = rev; notify('wiring.changed', { name: wiring.name, revision: rev }); return { revision: rev }; },
  'sim.start': () => { sim.running = true; sim.last = {}; sim.runId = `run-${++runs}`; sim.frame = 0; sim.t = 0; startClock(); return { run_id: sim.runId, firmware: 'MOCK blink/pwm/button (no emulator)' }; },
  'sim.serial_write': ({ text }) => { if (typeof text !== 'string') throw new RpcError('text must be a string'); sim.rx += text.endsWith('\n') ? text : `${text}\n`; return { ok: true }; },
  'sim.pause': () => { sim.running = false; stopClock(); frame(0); return { ok: true }; },
  'sim.reset': () => { stopClock(); sim.t = 0; sim.serialAcc = 0; sim.last = {}; if (sim.running) startClock(); else frame(0); return { ok: true }; },
  'sim.speed': ({ x }) => { if (!(x > 0 && x <= 10)) throw new RpcError('speed must be in (0, 10]'); sim.speed = x; return { ok: true }; },
  'sim.input': ({ part, control, value }) => {
    needPart(part);
    if (control === 'pressed') sim.inputs[part] = !!value;
    else if (control === 'value') { if (!(value >= 0 && value <= 1)) throw new RpcError('value must be 0..1'); sim.inputs[part] = value; }
    else throw new RpcError(`unknown control ${control}`);
    return { ok: true };
  },
};

const wss = new WebSocketServer({ port, host: '127.0.0.1' });
wss.on('connection', (ws) => {
  clients.add(ws);
  ws.on('close', () => clients.delete(ws));
  ws.on('message', async (raw) => {
    const { id, method, params } = JSON.parse(String(raw));
    try {
      const fn = methods[method];
      if (!fn) throw Object.assign(new RpcError(`method not found: ${method}`, 'not_supported'), { code: -32601 });
      ws.send(JSON.stringify({ jsonrpc: '2.0', id, result: (await fn(params ?? {})) ?? null }));
    } catch (e) {
      ws.send(JSON.stringify({ jsonrpc: '2.0', id, error: { code: e.code ?? -32000, message: e.message, data: { kind: e.kind ?? 'internal' } } }));
    }
  });
});
console.log(`MOCK anvil-circuits (no emulator) on ws://127.0.0.1:${port}`);
