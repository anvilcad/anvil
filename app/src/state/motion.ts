import { create } from 'zustand';
import { EngineClient } from '../rpc/client';
import { deleteWithReferences, referenceText, type Reference } from './references';
import { rpc, toast, useStore } from './store';
import { beginLive, liveFrame, liveSlow, useLive } from './live';
import { currentConditions, onSweepDone, onSweepProgress } from './conditions';

// The Assembly workspace's state (CR-motion-1, CONTRACT section 51). The assembly itself is project data owned by the
// engine (assembly.*); the motion service (ws 7881) recognises seats, previews placements, drags within seats and runs
// motion studies. State there is per connection: hello, then assembly.load, on every (re)connect.
export type Pose = { pos: [number, number, number]; quat: [number, number, number, number] }; // metres; quat w,x,y,z
export interface Instance { id: string; part: string; pose: Pose; grounded?: boolean; link?: string }
export interface Assembly { revision: number; instances: Instance[]; surfaces: { instance: string; face: string; condition: string; record?: string }[] }
export interface Freedom { kind: 'rot' | 'trans'; axis: [number, number, number]; origin: [number, number, number]; range?: [number, number] }
export interface Seat { id: string; a: string; b: string; /** c9e1b3e: named fields; prefer them over a/b */ moving?: string; other?: string; old_id?: string | null; kind: string; frame?: unknown; freedoms: Freedom[]; clearance?: number; faces: { instance: string; face: string }[] | string[]; fit?: 'clearance' | 'press' }
/** The moving part of a seat and the one it sits on (c9e1b3e names them; older services: b and a). */
export const movingOf = (s: Pick<Seat, 'b' | 'moving'>) => s.moving ?? s.b;
export const otherOf = (s: Pick<Seat, 'a' | 'other'>) => s.other ?? s.a;
export interface Surface { id: string; label: string; mu_static?: number | null; mu_kinetic?: number | null; viscous?: number | null; source: string; verified?: boolean }
export interface Series { name: string; unit: string; label?: string }
/** a check with an optional remedy: accepting re-runs with remedy.run_start merged into the run's own parameters (51.10) */
export interface MotionCheck { name: string; status: string; detail?: string; remedy?: { label: string; run_start: Record<string, unknown> } }

interface MotionState {
  status: 'closed' | 'connecting' | 'open';
  assembly: Assembly | null;
  seats: Seat[];
  surfaces: Surface[];
  warnings: string[];
  selected: string | null;
  /** poses from a drag or a run, drawn instead of the stored ones */
  live: Record<string, Pose>;
  /** a placement being previewed: where the moved instance would sit */
  ghost: { instance: string; pose: Pose; seatedOn: string[]; freedoms: Freedom[] } | null;
  run: { id: string; state: 'running' | 'paused' | 'done' | 'failed'; t: number; duration: number | null; frames: number; lastFrame: number; series: Series[]; values: Record<string, { t: number[]; v: number[] }>; checks: MotionCheck[]; progress?: number; eta_s?: number | null; params?: Record<string, unknown>;
    /** 51.10: too slow to play live, so the service computes ahead and the app replays it */
    computing?: { rate: number; eta_s?: number | null; detail?: string };
    playing?: boolean;
    /** motion.done's status: ok, failed_checks, stopped, error */
    status?: string;
    /** what this run does and does not simulate, in motion's words (run.start, motion.done) */
    notes?: string[];
    /** motion's settling window: extremes before it are start-up artefacts, kept apart from the run's peaks */
    settle_s?: number;
    /** a sweep point re-run for viewing: play it back when it is done */
    autoplay?: boolean } | null;
  /** the project's own wearer block (contract 57, engine f8/wearer): profile, suits, active_suit; null on older engines */
  projectWearer: { profile?: unknown; suits?: { id: string; label?: string; parts?: unknown[] }[]; active_suit?: string | null; revision?: number } | null;
  /** motion.hello's features: what this motiond ships (e.g. "wearer.grab_paused") */
  features: string[];
  /** playback speed for run.play: 1 = true time, 0.01 = 100x slow motion, 0 = auto (a short run stretched to about 4 s) */
  speed: number;
}
export const useMotion = create<MotionState>(() => ({ status: 'closed', assembly: null, seats: [], surfaces: [], warnings: [], selected: null, live: {}, ghost: null, run: null, speed: 0, features: [], projectWearer: null }));

let url = 'ws://127.0.0.1:7881';
let client: EngineClient | null = null;
export function setMotionUrl(u: string) { url = u; }
export const motionUrl = () => url;
export function mrpc<T = any>(method: string, params?: unknown): Promise<T> {
  if (!client || client.status !== 'open') return Promise.reject(new Error(`the motion service is not connected (${url})`));
  return client.call<T>(method, params);
}

const MAX_POINTS = 20000;
/** One pushed frame: newer than the last applied one, from the current run; poses and values merged. */
export function applyMotionFrame(s: MotionState, f: { run_id: string; frame: number; t_sim: number; poses?: Record<string, Pose>; values?: Record<string, number>; progress?: number; eta_s?: number | null }): Partial<MotionState> | null {
  if (!s.run || f.run_id !== s.run.id || f.frame <= s.run.lastFrame && s.run.state !== 'done') return null;
  // a seek in a finished run moves the parts and the cursor; the recorded curves stay whole
  if (s.run.state === 'done') return { live: { ...s.live, ...(f.poses ?? {}) }, run: { ...s.run, t: f.t_sim } };
  const values = { ...s.run.values };
  for (const [k, v] of Object.entries(f.values ?? {})) {
    const cur = values[k] ?? { t: [], v: [] };
    // a seek during or after the run replays an earlier time: keep the series monotonic by dropping the tail
    let i = cur.t.length; while (i > 0 && cur.t[i - 1] >= f.t_sim) i--;
    values[k] = { t: [...cur.t.slice(Math.max(0, i - MAX_POINTS), i), f.t_sim], v: [...cur.v.slice(Math.max(0, i - MAX_POINTS), i), v] };
  }
  return { live: { ...s.live, ...(f.poses ?? {}) }, run: { ...s.run, t: f.t_sim, lastFrame: Math.max(s.run.lastFrame, f.frame), values, ...(f.progress !== undefined ? { progress: f.progress, eta_s: f.eta_s ?? null } : {}) } };
}

export function connectMotion() {
  if (client) return;
  client = new EngineClient(url);
  useMotion.setState({ status: 'connecting' });
  client.onStatus((st) => { useMotion.setState({ status: st === 'open' ? 'open' : st === 'connecting' ? 'connecting' : 'closed' }); if (st === 'open') void loadAssembly(); });
  client.on('motion.frame', (f: any) => {
    const p = applyMotionFrame(useMotion.getState(), f);
    if (p) useMotion.setState(p);
    if (f.run_id === useMotion.getState().run?.id) liveFrame(f);
  });
  client.on('motion.done', (d: { run_id: string; status: string; checks?: any[]; duration_s?: number; frames?: number; notes?: string[] }) => {
    const before = useMotion.getState().run;
    // ok, failed_checks and stopped all leave a whole recording behind (replayable); only an error does not
    const recorded = d.status === 'ok' || d.status === 'failed_checks' || d.status === 'stopped';
    useMotion.setState((s) => (s.run?.id === d.run_id ? { run: { ...s.run, state: recorded ? 'done' : 'failed', status: d.status, duration: d.duration_s ?? s.run.duration, frames: d.frames ?? s.run.frames, checks: d.checks ?? [], notes: d.notes ?? s.run.notes } } : {}));
    // a run computed ahead plays back as soon as it is ready (51.10)
    if (before?.id === d.run_id && (before.computing || before.autoplay) && d.status !== 'error') void playRun();
  });
  client.on('motion.mode', (m: { run_id: string; mode: string; rate: number; eta_s?: number | null; detail?: string }) => {
    // 55.2 (fbdb901): re-judged every 0.25 s; a run that catches up says mode 'live'
    if (m.run_id === useMotion.getState().run?.id && m.mode === 'slow') { liveSlow(m.rate, m.detail); return; }
    if (m.run_id === useMotion.getState().run?.id && m.mode === 'live') { liveSlow(null); return; }
    if (m.mode !== 'computing') return;
    useMotion.setState((s) => (s.run?.id === m.run_id ? { run: { ...s.run, computing: { rate: m.rate, eta_s: m.eta_s, detail: m.detail } } } : {}));
  });
  // concave parts collide as their hull until decomposition finishes (2e8e829): say when the real shapes are in use
  client.on('assembly.collision_ready', (c: { instances?: string[]; ok?: boolean; detail?: string }) => {
    const who = (c.instances ?? []).join(', ') || 'the parts';
    toast(c.ok === false ? `Exact collision shapes for ${who} failed: ${c.detail ?? 'no detail'}; they keep colliding as their hull` : `Exact collision shapes for ${who} are ready; the next Play uses them`, c.ok === false ? 'error' : 'info');
    useMotion.setState((s) => ({ warnings: s.warnings.filter((w) => !/convex hull/i.test(w)) }));
  });
  client.on('sweep.progress', (p: any) => onSweepProgress(p));
  client.on('motion.progress', (p: any) => onRenderProgress(p));
  client.on('sweep.done', (d: any) => void onSweepDone(d));
  client.on('motion.played', (p: { run_id: string }) => {
    useMotion.setState((s) => (s.run?.id === p.run_id ? { run: { ...s.run, playing: false } } : {}));
  });
  client.connect();
  // the engine says when the assembly changed (another client, undo): reload it and the seats
  useStore.getState().client?.on('assembly.changed', () => void loadAssembly());
  // contract 57: the project's wearer and suits changed (an edit, undo or redo)
  useStore.getState().client?.on('wearer.changed', () => void loadAssembly());
}

export async function loadAssembly() {
  try {
    // the engine (2facf67) answers {assembly: {...}}; the CR's examples show it bare: accept both
    const r0 = await rpc<any>('assembly.get', {});
    const a = (r0?.assembly ?? r0) as Assembly;
    useMotion.setState({ assembly: { revision: a.revision ?? 0, instances: a.instances ?? [], surfaces: a.surfaces ?? [] }, live: {}, projectWearer: (r0?.wearer ?? (a as any).wearer) ?? null });
  } catch (e) { useMotion.setState({ assembly: null }); toast(`The engine has no assembly yet: ${(e as Error).message}`, 'error'); await runAfterLoad(); return; }
  if (!client || client.status !== 'open') return;
  try {
    const hello = await mrpc<{ features?: string[] }>('motion.hello', { client: 'ui' }).catch(() => null);
    useMotion.setState({ features: hello?.features ?? [] });
    const r = await mrpc<{ revision: number; seats: Seat[]; warnings?: string[] }>('assembly.load', { engine: useStore.getState().client?.url });
    const surfaces = await mrpc<Surface[]>('surfaces.list', {}).catch(() => [] as Surface[]);
    useMotion.setState({ seats: r.seats ?? [], warnings: r.warnings ?? [], surfaces });
  } catch (e) { toast(`The motion service could not load the assembly: ${(e as Error).message}`, 'error'); }
  await runAfterLoad();
}
/** Hooks run after every (re)load of the motion session: motion's state is per connection, so whatever the app put
 *  into it (the wearer) is put back here. Registered by those modules to keep motion.ts free of their imports. */
const afterLoad: (() => Promise<void>)[] = [];
export function onMotionLoaded(f: () => Promise<void>) { afterLoad.push(f); }
async function runAfterLoad() {
  if (!client || client.status !== 'open') return;
  for (const f of afterLoad) await f().catch(() => {});
}

// ---- edits: the engine owns them (one history entry each) ----
export async function addInstance(part: string, pose?: Pose) {
  try { const r = await rpc<{ id: string }>('assembly.instance_add', { part, ...(pose ? { pose } : {}) }); useMotion.setState({ selected: r.id }); await loadAssembly(); return r.id; }
  catch (e) { toast(`Could not place ${part}: ${(e as Error).message}`, 'error'); return null; }
}
export async function setPose(id: string, pose: Pose) {
  try { await rpc('assembly.instance_set_pose', { id, pose }); await loadAssembly(); return true; }
  catch (e) { toast(`Could not move ${id}: ${(e as Error).message}`, 'error'); await loadAssembly(); return false; }
}
export async function deleteInstance(id: string) {
  try {
    // contract 57: refused while a suit part or a surface uses it; the user is asked, then it goes with remove_references
    const r = await deleteWithReferences((m, p) => rpc<{ removed?: Reference[] }>(m, p), 'assembly.instance_delete', { id }, id);
    if (r === null) return;
    // its surfaces and bonds always go with it (contract 57), listed in removed: say so rather than lose them quietly
    if (r?.removed?.length) toast(`Removed ${id}, and with it: ${r.removed.map(referenceText).join('; ')}. Undo restores all of it.`);
    useMotion.setState({ selected: null }); await loadAssembly();
  } catch (e) { toast(`Could not remove ${id}: ${(e as Error).message}`, 'error'); }
}
export async function setGrounded(id: string, grounded: boolean) { try { await rpc('assembly.set_grounded', { id, grounded }); await loadAssembly(); } catch (e) { toast((e as Error).message, 'error'); } }
/** "They grease it": the condition goes on the faces of a seat (or any faces), as a cited surface record. */
export async function setSurface(instance: string, faces: string[], condition: string) {
  try { await rpc('assembly.surface_set', { instance, faces, condition }); await loadAssembly(); } catch (e) { toast((e as Error).message, 'error'); }
}

// ---- preview and drag: one request in flight, the latest pose only ----
export function latestOnly<A, R>(f: (a: A) => Promise<R>, onResult: (r: R, a: A) => void) {
  let busy = false; let next: A | null = null;
  const go = async (a: A) => {
    busy = true;
    try { onResult(await f(a), a); } catch { /* a refused preview just draws nothing */ }
    busy = false;
    if (next) { const n = next; next = null; void go(n); }
  };
  return (a: A) => { if (busy) next = a; else void go(a); };
}
export const previewPlace = latestOnly(
  (a: { instance: string; pose: Pose }) => mrpc<{ snapped_pose: Pose | null; seated_on: { instance: string }[]; freedoms: Freedom[]; stale?: boolean }>('place.preview', { ...a, revision: useMotion.getState().assembly?.revision }),
  (r, a) => useMotion.setState({ ghost: r.snapped_pose && !r.stale ? { instance: a.instance, pose: r.snapped_pose, seatedOn: r.seated_on.map((x) => x.instance), freedoms: r.freedoms } : null, live: { ...useMotion.getState().live, [a.instance]: a.pose } }),
);
export const dragTo = latestOnly(
  // 51.5: target_pose.pos is where the GRAB point goes. The handles grab where the user pressed (in the instance
  // frame), not the origin, which often sits on the seat's own axis where a pull moves nothing (anvil-motion-dd)
  (a: { instance: string; target_pose: Pose; grab: [number, number, number] }) => mrpc<{ poses: Record<string, Pose>; at_limit: string[]; stale?: boolean }>('drag', { ...a, revision: useMotion.getState().assembly?.revision }),
  (r) => { if (!r.stale) useMotion.setState((s) => ({ live: { ...s.live, ...r.poses } })); },
);
/** End of a drag or placement: commit every pose that moved (one engine call each), then forget the live ones. */
export async function commitLive() {
  const { live, ghost, assembly } = useMotion.getState();
  const moved = Object.entries(ghost ? { ...live, [ghost.instance]: ghost.pose } : live)
    .filter(([id, p]) => { const cur = assembly?.instances.find((x) => x.id === id)?.pose; return cur && JSON.stringify(cur) !== JSON.stringify(p); });
  useMotion.setState({ ghost: null });
  for (const [id, p] of moved) await setPose(id, p);
  useMotion.setState({ live: {} });
}

// ---- runs ----
/** With a motion study, run it; without one, plain Play: gravity, contact and default friction for a few seconds. */
/** A study is an engine study id, or a document the app made itself (the wearer's walk: state/wearer.ts). */
export type StudyRef = string | Record<string, unknown>;
export async function startRun(study: StudyRef, duration = 5, extra: Record<string, unknown> = {}) {
  const { autoplay, ...sendExtra } = extra;
  const params: Record<string, unknown> = { ...(study ? { study } : { duration }), realtime: true, ...sendExtra };
  try {
    // motion on the engine path does not look studies up by id ("pass the document", e035515): send the engine's copy
    let doc: unknown = study;
    if (typeof study === 'string' && study) { const g = await rpc<any>('study.get', { id: study }).catch(() => null); doc = g?.study ?? g ?? study; }
    const r = await mrpc<{ run_id: string; series: Series[]; t_end?: number; board_inputs?: any[]; controls?: any[]; notes?: string[]; settle_s?: number }>('run.start', { ...params, ...(study ? { study: doc } : {}) });
    beginLive(r, !!params.interactive);
    useVideo.setState({ result: undefined, error: undefined, frame: undefined, of: undefined });
    useMotion.setState({ run: { id: r.run_id, state: 'running', t: 0, duration: r.t_end ?? null, frames: 0, lastFrame: 0, series: r.series ?? [], values: {}, checks: [], params, autoplay: !!autoplay, notes: r.notes, settle_s: r.settle_s } });
  } catch (e) { toast(`Could not play: ${(e as Error).message}`, 'error'); }
}
export async function pauseRun() { const r = useMotion.getState().run; if (!r) return; await mrpc('run.pause', { run_id: r.id }).catch(() => {}); useMotion.setState({ run: { ...r, state: 'paused' } }); }
export async function resumeRun() { const r = useMotion.getState().run; if (!r) return; await mrpc('run.resume', { run_id: r.id }).catch(() => {}); useMotion.setState({ run: { ...r, state: 'running' } }); }
export async function stopRun() { const r = useMotion.getState().run; if (!r) return; await mrpc('run.stop', { run_id: r.id }).catch(() => {}); }
export async function seekRun(t: number) { const r = useMotion.getState().run; if (!r) return; await mrpc('run.seek', { run_id: r.id, t }).catch((e) => toast((e as Error).message, 'error')); }
/** Back to the stored poses (after a run). */
export function clearLive() { useMotion.setState({ live: {}, ghost: null }); }

/** Accept a check's remedy: the same run again with the remedy's run.start fields merged in (one level deep). */
export function remedyParams(prev: Record<string, unknown>, runStart: Record<string, unknown>): Record<string, unknown> {
  const merged: Record<string, unknown> = { ...prev };
  for (const [k, v] of Object.entries(runStart)) {
    const cur = merged[k];
    merged[k] = v && typeof v === 'object' && !Array.isArray(v) && cur && typeof cur === 'object' ? { ...(cur as object), ...(v as object) } : v;
  }
  return merged;
}
export async function applyRemedy(remedy: { run_start: Record<string, unknown> }) {
  const merged = remedyParams(useMotion.getState().run?.params ?? { realtime: true, duration: 5 }, remedy.run_start);
  const { study, duration, ...extra } = merged as { study?: StudyRef; duration?: number } & Record<string, unknown>;
  await startRun(study ?? '', duration ?? 5, extra);
}

/** Replay a finished run paced to the wall clock at the chosen speed (51.10 run.play). */
export async function playRun(from_t?: number) {
  const { run, speed } = useMotion.getState();
  if (!run || run.state !== 'done') return;
  try {
    useMotion.setState((s) => ({ run: s.run && { ...s.run, playing: true } }));
    await mrpc('run.play', { run_id: run.id, speed: playSpeed(speed, run.duration), ...(from_t !== undefined ? { from_t } : {}) });
  } catch (e) {
    useMotion.setState((s) => ({ run: s.run && { ...s.run, playing: false } }));
    toast(`Could not play the run back: ${(e as Error).message}`, 'error');
  }
}

/** Auto: a 20 ms burn at true speed is over before it is seen, so runs under 4 s play back stretched to about 4 s. */
export function playSpeed(speed: number, duration: number | null): number {
  if (speed > 0) return speed;
  return duration && duration < 4 ? Math.max(duration / 4, 0.001) : 1;
}

// ---- live control (CONTRACT 55) ----
/** Play with the Live box ticked: the run takes inputs while it plays. */
// a live run lasts until Stop, up to a minute: a study's own few seconds are over before anyone has pressed anything
export const LIVE_END = '60 s';
export function startPlay(study: string) {
  const conditions = currentConditions();
  // plain Play stays the 5 s the menu promises; only a live run gets the minute
  return startRun(study, useLive.getState().wanted ? 60 : 5, { ...(useLive.getState().wanted ? { interactive: true, ...(study ? { time: { end: LIVE_END } } : {}) } : {}), ...(conditions.length ? { conditions } : {}) });
}
/** While paused: one exchange (5 ms when nothing is coupled), then paused again. */
export async function stepRun() {
  const r = useMotion.getState().run;
  if (!r || r.state !== 'paused') return;
  await mrpc('run.step', { run_id: r.id, exchanges: 1 }).catch((e) => toast(`Could not step: ${(e as Error).message}`, 'error'));
}
function rerun(extra: Record<string, unknown> = {}) {
  const p = useMotion.getState().run?.params ?? { realtime: true, duration: 5 };
  const { study, duration, ...rest } = { ...p, ...extra } as { study?: StudyRef; duration?: number } & Record<string, unknown>;
  delete rest.replay_inputs;
  return startRun(study ?? '', duration ?? 5, { ...rest, ...('replay_inputs' in extra ? { replay_inputs: extra.replay_inputs } : {}) });
}
/** Stop, then the same run again from the start (55.2: restart is client-side). */
export async function restartRun() {
  const r = useMotion.getState().run;
  if (r && (r.state === 'running' || r.state === 'paused')) await stopRun();
  await rerun();
}
/** The same presses at the same simulated times: "did my fix work for the same button presses?" */
export async function replayWithInputs() {
  const r = useMotion.getState().run;
  if (!r) return;
  await rerun({ replay_inputs: r.id });
}

// ---- clearance (anvil-motion 44f5614, exo-trial M18): sweep one seat through a range, find the first contact ----
export interface ClearanceResult {
  seat: string; from: number; to: number; steps: number; summary?: string;
  first_contact?: { value: number; pair: [string, string]; at_mm: [number, number, number] } | null;
  min?: { mm: number; value: number; pair: [string, string]; at_mm: [number, number, number] } | null;
}
export interface ClearanceState { running: boolean; result?: ClearanceResult; error?: string }
export const useClearance = create<{ bySeat: Record<string, ClearanceState>; mark: { seat: string; at_mm: [number, number, number]; touching: boolean } | null }>(() => ({ bySeat: {}, mark: null }));

/** A seat turns (deg) or slides (mm): the unit its range is typed in. */
export const seatUnit = (s: Pick<Seat, 'kind' | 'freedoms'>) => (s.freedoms.some((f) => f.kind === 'rot') || /hinge|cylindrical|ball/.test(s.kind) ? 'deg' : 'mm');
/** The request: a typed number gets the seat's unit; empty means the seat's own limits (the service default). */
export function clearanceParams(seatId: string, unit: 'deg' | 'mm', from: string, to: string): Record<string, unknown> {
  const p: Record<string, unknown> = { seat: seatId };
  const val = (t: string) => { const x = t.trim(); if (!x) return undefined; return /[a-z°]/i.test(x) ? x.replace(/\s*°/, ' deg') : `${x} ${unit}`; };
  const f = val(from), t = val(to);
  if (f !== undefined) p.from = f;
  if (t !== undefined) p.to = t;
  return p;
}
/** Where to put the marker: the first contact if there is one, else the closest approach. */
export function clearanceMark(r: ClearanceResult): { at_mm: [number, number, number]; touching: boolean } | null {
  if (r.first_contact?.at_mm) return { at_mm: r.first_contact.at_mm, touching: true };
  if (r.min?.at_mm) return { at_mm: r.min.at_mm, touching: false };
  return null;
}
export async function checkClearance(seat: Seat, from = '', to = '') {
  const set = (st: ClearanceState) => useClearance.setState((s) => ({ bySeat: { ...s.bySeat, [seat.id]: st } }));
  set({ running: true });
  try {
    // a free hinge has no limits to sweep between (the service then asks for a range): one full turn by default
    const free = !from.trim() && !to.trim() && seatUnit(seat) === 'deg' && !seat.freedoms.some((f) => f.range);
    const r = await mrpc<ClearanceResult>('seat.clearance', { ...clearanceParams(seat.id, seatUnit(seat), free ? '-180' : from, free ? '180' : to), revision: useMotion.getState().assembly?.revision });
    set({ running: false, result: r });
    const m = clearanceMark(r);
    useClearance.setState({ mark: m ? { seat: seat.id, ...m } : null });
  } catch (e) { set({ running: false, error: (e as Error).message }); }
}

// ---- video (anvil-motion 3743b6c run.render): a recorded run as an mp4, rendered by the service in its own process ----
export interface RenderResult { frames: number; fps: number; seconds_of_video: number; speed: number; gl: string; wall_s: number; mp4: string | null }
export const CAMERAS = [['iso', 'at an angle'], ['front', 'from the front'], ['side', 'from the side'], ['top', 'from above']] as const;
export const useVideo = create<{ busy: boolean; frame?: number; of?: number; result?: RenderResult; error?: string; camera: string }>(() => ({ busy: false, camera: 'iso' }));

/** The render request: the same speed as Replay ("slow enough to see" stretches a short run to about 4 s). */
export function renderParams(runId: string, speed: number, duration: number | null, camera: string): Record<string, unknown> {
  return { run_id: runId, speed: playSpeed(speed, duration), camera };
}
export async function exportVideo() {
  const { run, speed } = useMotion.getState();
  if (!run || run.state !== 'done') return;
  useVideo.setState({ busy: true, frame: undefined, of: undefined, result: undefined, error: undefined });
  try {
    const r = await mrpc<RenderResult>('run.render', renderParams(run.id, speed, run.duration, useVideo.getState().camera));
    useVideo.setState({ busy: false, result: r });
  } catch (e) { useVideo.setState({ busy: false, error: (e as Error).message }); }
}
export function onRenderProgress(p: { op?: string; phase?: string; run_id?: string; frame?: number; of?: number }) {
  if (p.op !== 'render' || p.run_id !== useMotion.getState().run?.id) return;
  if (p.phase === 'progress') useVideo.setState({ frame: p.frame, of: p.of });
}
