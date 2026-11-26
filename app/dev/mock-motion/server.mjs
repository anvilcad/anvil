#!/usr/bin/env node
// MOCK anvil-motion service for UI development: the API of CR-motion-1 section 5 and CONTRACT section 51,
// with NO physics. A labelled fixture stands in for seat recognition and dynamics:
//   - a seat is any non-grounded instance whose x,y lies within 1 mm of another instance's x,y: it may turn
//     about z through that instance's origin (a "pin in a hole" stand-in);
//   - place.preview snaps x,y to another instance when within 8 mm;
//   - a run swings the first seated instance as a damped oscillation (angle, omega), no forces computed.
// State is per connection (section 51): each client calls motion.hello, then assembly.load.
//   node dev/mock-motion/server.mjs [--port 17883] [--engine ws://127.0.0.1:17878]
import { WebSocketServer } from 'ws';

const arg = (k, d) => { const i = process.argv.indexOf(k); return i > 0 ? process.argv[i + 1] : d; };
const port = Number(arg('--port', 17883));
const engineUrl = arg('--engine', 'ws://127.0.0.1:17878');

class RpcError extends Error { constructor(msg, kind = 'invalid') { super(msg); this.kind = kind; } }
function engineCall(method, params) {
  return new Promise((resolve, reject) => {
    const ws = new WebSocket(engineUrl);
    ws.onopen = () => ws.send(JSON.stringify({ jsonrpc: '2.0', id: 1, method, params }));
    ws.onmessage = (m) => { const r = JSON.parse(m.data); if (r.id !== 1) return; ws.close(); r.error ? reject(new Error(r.error.message)) : resolve(r.result); };
    ws.onerror = () => reject(new Error(`engine not reachable at ${engineUrl}`));
  });
}
const yawQuat = (a) => [Math.cos(a / 2), 0, 0, Math.sin(a / 2)];
const yawOf = (q) => 2 * Math.atan2(q[3], q[0]);
const SURFACES = [
  { id: 'dry', label: 'Dry', source: 'the material pair (mock: mu 0.3)', mu_static: 0.3, mu_kinetic: 0.25, verified: false },
  { id: 'greased', label: 'Greased', mu_static: 0.08, mu_kinetic: 0.06, source: 'MOCK value, not a cited record', verified: false },
  { id: 'oiled', label: 'Oiled', mu_static: 0.12, mu_kinetic: 0.1, viscous: 0.002, source: 'MOCK value, not a cited record', verified: false },
];

let runs = 0;
const wss = new WebSocketServer({ port, host: '127.0.0.1' });
wss.on('connection', (ws) => {
  const sess = { asm: null, recorded: {}, timer: null };
  const note = (method, params) => ws.send(JSON.stringify({ jsonrpc: '2.0', method, params }));
  const seatsOf = (a) => {
    const out = [];
    for (const m of a.instances) {
      if (m.grounded) continue;
      const o = a.instances.find((x) => x.id !== m.id && Math.hypot(x.pose.pos[0] - m.pose.pos[0], x.pose.pos[1] - m.pose.pos[1]) < 0.001);
      if (o) out.push({ id: `${m.id}/${o.id}`, a: o.id, b: m.id, kind: 'hinge', frame: { pos: o.pose.pos, quat: [1, 0, 0, 0] },
        freedoms: [{ kind: 'rot', axis: [0, 0, 1], origin: o.pose.pos }], clearance: 0.00005, faces: [], fit: 'clearance' });
    }
    return out;
  };
  const methods = {
    'motion.hello': () => ({ version: 'mock-0', mujoco: 'none (mock)', anvil_lang: 'none (mock)' }),
    'assembly.load': async () => { const got = await engineCall('assembly.get', {}); sess.asm = got.assembly ?? got; return { revision: sess.asm.revision, seats: seatsOf(sess.asm), warnings: ['MOCK motion service: seats and motion are fixtures, not physics'] }; },
    'seats.list': () => seatsOf(need()),
    'surfaces.list': () => SURFACES,
    'place.preview': ({ instance, pose, revision }) => {
      const a = need();
      const others = a.instances.filter((x) => x.id !== instance);
      const near = others.map((o) => ({ o, d: Math.hypot(o.pose.pos[0] - pose.pos[0], o.pose.pos[1] - pose.pos[1]) })).filter((x) => x.d < 0.008).sort((p, q) => p.d - q.d)[0];
      if (!near) return { snapped_pose: null, seated_on: [], freedoms: [], revision: a.revision, stale: revision !== undefined && revision < a.revision };
      const snapped = { pos: [near.o.pose.pos[0], near.o.pose.pos[1], pose.pos[2]], quat: pose.quat };
      return { snapped_pose: snapped, seated_on: [{ instance: near.o.id, face: 'MOCK: no face' }], freedoms: [{ kind: 'rot', axis: [0, 0, 1], origin: near.o.pose.pos }], revision: a.revision, stale: revision !== undefined && revision < a.revision };
    },
    'drag': ({ instance, target_pose, revision }) => {
      const a = need();
      const seat = seatsOf(a).find((s) => s.b === instance);
      const cur = a.instances.find((x) => x.id === instance);
      if (!cur) throw new RpcError(`no instance ${instance}`);
      // within the seat: only the yaw changes, the position stays on the axis
      const pose = seat ? { pos: cur.pose.pos, quat: yawQuat(yawOf(target_pose.quat)) } : target_pose;
      return { poses: { [instance]: pose }, residual: 0, at_limit: [], revision: a.revision, stale: revision !== undefined && revision < a.revision };
    },
    // MOCK seat.clearance (44f5614's shape, no geometry): a fixed obstacle 30 deg into the travel
    'seat.clearance': ({ seat, to }) => {
      const sweep = seatsOf(need()).find((x) => x.id === seat);
      if (!sweep) throw new RpcError(`no seat ${seat}`);
      const lo = 0, hi = typeof to === 'string' ? (parseFloat(to) * Math.PI) / 180 : (to ?? Math.PI / 2);
      const hit = Math.PI / 6;
      const touch = hit <= hi;
      return { seat, from: lo, to: hi, steps: 31, pairs_checked: 1, samples: [],
        first_contact: touch ? { value: hit, pair: [sweep.b, sweep.a], at_mm: [15, 0, 20] } : null,
        min: { mm: touch ? 0 : 4.2, value: touch ? hit : hi, pair: [sweep.b, sweep.a], at_mm: [15, 0, 20] },
        summary: touch ? `MOCK: ${sweep.b} touches ${sweep.a} at 30.00 deg (swept 0.0 to ${((hi * 180) / Math.PI).toFixed(1)} deg)` : `MOCK: clear over 0.0 to ${((hi * 180) / Math.PI).toFixed(1)} deg: closest 4.20 mm` };
    },
    'motion.study_validate': () => ({ issues: [{ severity: 'warn', message: 'MOCK: nothing validated' }] }),
    'run.start': ({ study, realtime = true }) => {
      const a = need();
      const seat = seatsOf(a)[0];
      if (!seat) throw new RpcError('nothing can move: no seat (MOCK: put a part on another part\'s axis)', 'validation');
      const run_id = `mock-run-${++runs}`, dur = 3, dt = 1 / 30;
      const m = a.instances.find((x) => x.id === seat.b); const y0 = yawOf(m.pose.quat);
      const frames = [];
      for (let k = 0, t = 0; t <= dur + 1e-9; k++, t = k * dt) {
        const th = 1.2 * Math.exp(-t / 1.2) * Math.cos(2 * Math.PI * 0.9 * t), om = -1.2 * Math.exp(-t / 1.2) * (Math.cos(2 * Math.PI * 0.9 * t) / 1.2 + 2 * Math.PI * 0.9 * Math.sin(2 * Math.PI * 0.9 * t));
        frames.push({ run_id, frame: k + 1, t_sim: +t.toFixed(4), poses: { [m.id]: { pos: m.pose.pos, quat: yawQuat(y0 + th) } }, values: { angle: th, omega: om } });
      }
      sess.recorded[run_id] = { study, frames, state: 'running' };
      let k = 0;
      clearInterval(sess.timer);
      // MOCK_SLOW=1 stands in for a run too slow for live (51.10): announce computing, then the app plays it back
      const slow = process.env.MOCK_SLOW === '1';
      if (slow) setTimeout(() => note('motion.mode', { run_id, mode: 'computing', rate: 0.03, eta_s: frames.length * 0.1, detail: 'MOCK: pretending to be chemistry' }), 50);
      sess.timer = setInterval(() => {
        const r = sess.recorded[run_id];
        if (r.state === 'paused') return;
        if (r.state === 'stopped' || k >= frames.length) { clearInterval(sess.timer); r.state = 'done'; note('motion.done', { run_id, status: 'ok', checks: [{ name: 'realtime', status: 'pass', detail: 'MOCK: 1.00x (no physics ran)' }], duration_s: dur, frames: frames.length }); return; }
        const f = frames[k++]; note('motion.frame', { ...f, progress: k / frames.length, eta_s: slow ? (frames.length - k) * 0.1 : (frames.length - k) * dt });
      }, slow ? 100 : realtime ? dt * 1000 : 1);
      return { run_id, series: [{ name: 'angle', unit: 'rad', label: `${seat.b} angle` }, { name: 'omega', unit: 'rad/s', label: `${seat.b} speed` }] };
    },
    'run.play': ({ run_id, speed = 1, from_t = 0 }) => {
      const r = run(run_id), dt = 1 / 30;
      const list = r.frames.filter((f) => f.t_sim >= from_t);
      let k = 0;
      clearInterval(sess.timer);
      sess.timer = setInterval(() => {
        if (k >= list.length) { clearInterval(sess.timer); note('motion.played', { run_id, frames: list.length }); return; }
        note('motion.frame', { ...list[k++], playback: true });
      }, (dt * 1000) / speed);
      return { ok: true };
    },
    // MOCK run.render (3743b6c's shape): progress for a few frames, then a path; no file is written
    'run.render': async ({ run_id, speed = 1 }) => {
      run(run_id);
      const n = 12;
      note('motion.progress', { op: 'render', phase: 'start', run_id });
      for (let i = 1; i <= n; i++) { await new Promise((r) => setTimeout(r, 40)); note('motion.progress', { op: 'render', phase: 'progress', run_id, frame: i, of: n }); }
      note('motion.progress', { op: 'render', phase: 'done', run_id });
      return { frames: n, fps: 30, size: [1280, 720], seconds_of_video: n / 30, speed, gl: 'mock', wall_s: 0.5, ms_per_frame: 40, mp4: `/tmp/mock-${run_id}/video.mp4`, frames_dir: null };
    },
    'run.pause': ({ run_id }) => { run(run_id).state = 'paused'; return { ok: true }; },
    'run.resume': ({ run_id }) => { run(run_id).state = 'running'; return { ok: true }; },
    'run.stop': ({ run_id }) => { run(run_id).state = 'stopped'; return { ok: true }; },
    'run.seek': ({ run_id, t }) => { const f = run(run_id).frames.reduce((b, x) => (Math.abs(x.t_sim - t) < Math.abs(b.t_sim - t) ? x : b)); note('motion.frame', f); return { ok: true, t: f.t_sim }; },
    'run.result': ({ run_id }) => { const r = run(run_id); return { status: r.state === 'done' ? 'ok' : r.state, series: { angle: { unit: 'rad', t: r.frames.map((f) => f.t_sim), v: r.frames.map((f) => f.values.angle) } }, checks: [], requirements: [], duration_s: 3, frames: r.frames.length }; },
    'run.list': () => Object.entries(sess.recorded).map(([id, r]) => ({ run_id: id, study: r.study, state: r.state })),
    'run.delete': ({ run_id }) => { run(run_id); delete sess.recorded[run_id]; return { ok: true }; },
  };
  function need() { if (!sess.asm) throw new RpcError('call assembly.load first (state is per connection)', 'invalid'); return sess.asm; }
  function run(id) { const r = sess.recorded[id]; if (!r) throw new RpcError(`no run ${id}`); return r; }
  ws.on('close', () => clearInterval(sess.timer));
  ws.on('message', async (raw) => {
    const { id, method, params } = JSON.parse(String(raw));
    try {
      const fn = methods[method];
      if (!fn) throw Object.assign(new RpcError(`method not found: ${method}`, 'not_supported'), { code: -32601 });
      ws.send(JSON.stringify({ jsonrpc: '2.0', id, result: (await fn(params ?? {})) ?? null }));
    } catch (e) { ws.send(JSON.stringify({ jsonrpc: '2.0', id, error: { code: e.code ?? -32000, message: e.message, data: { kind: e.kind ?? 'internal' } } })); }
  });
});
console.log(`MOCK anvil-motion (no physics) on ws://127.0.0.1:${port}, engine ${engineUrl}`);
