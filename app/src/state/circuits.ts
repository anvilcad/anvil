import { create } from 'zustand';
import { EngineClient } from '../rpc/client';
import { toast, useStore } from './store';
import { setCircuitsSelection } from '../ask/where';

// Client for the anvil-circuits service (its PLAN.md section 4; Run-stage shapes
// agreed with anvil-circuits-13 on 2026-11-24, not yet in its CONTRACT.md).
// Connected only when the Electronics workspace opens.
// attrs is absent on a part with none (the board, in a real wiring.get): every reader guards it
export interface DPart { id: string; type: string; x: number; y: number; rotate?: number; attrs?: Record<string, unknown> }
export interface DWire { id: string; from: string; to: string; color?: string }
export interface Wiring { name: string; revision: number; board?: string; parts: DPart[]; wires: DWire[] }
export interface SimFrame {
  run_id: string | null; frame: number; state: 'running' | 'paused' | 'halted' | 'crashed'; reason?: string;
  t_sim: number; realtime_factor: number;
  leds?: Record<string, number>; servos?: Record<string, number>; displays?: Record<string, unknown>; serial?: string; pins?: unknown;
  /** anvil-heater parts: MOSFET + heater with a first-order thermal model */
  heaters?: Record<string, { T_C: number; on: boolean }>;
}
export type DSel = { kind: 'diagram_part' | 'wire'; id: string } | null;

interface CircuitsState {
  status: 'closed' | 'connecting' | 'open';
  /** circuitsd keeps a session per connection (anvil-circuits-13, 2026-11-24): a fresh one has no project */
  project: { state: 'none' | 'opening' | 'open' | 'failed'; path?: string; name?: string; error?: string; firmware?: string[] };
  heaters: Record<string, { T_C: number; on: boolean }>;
  wiring: Wiring | null;
  runId: string | null;
  sim: { state: SimFrame['state'] | 'stopped'; reason?: string; t: number; rtf: number; lastFrame: number };
  leds: Record<string, number>;
  servos: Record<string, number>;
  serial: string;
  selection: DSel;
  /** first pin clicked while wiring ("part:pin"), waiting for the second */
  pending: string | null;
}
export const useCircuits = create<CircuitsState>(() => ({
  status: 'closed', project: { state: 'none' }, heaters: {}, wiring: null, runId: null, sim: { state: 'stopped', t: 0, rtf: 1, lastFrame: 0 },
  leds: {}, servos: {}, serial: '', selection: null, pending: null,
}));

let url = 'ws://127.0.0.1:7880';
let client: EngineClient | null = null;
export function setCircuitsUrl(u: string) { url = u; }
let defaultDir: string | null = null;
export function setCircuitsDir(d: string | null) { defaultDir = d; }
export const circuitsUrl = () => url;

const SERIAL_KEEP = 20000; // characters of serial history kept on screen

/** Apply one pushed frame. Frames from an older run, or older than the last applied one, are dropped (a reset can race them). */
export function applyFrame(s: CircuitsState, f: SimFrame): Partial<CircuitsState> | null {
  if (s.runId && f.run_id && f.run_id !== s.runId) return null;
  if (f.frame <= s.sim.lastFrame) return null;
  const serial = f.serial ? (s.serial + f.serial).slice(-SERIAL_KEEP) : s.serial;
  return {
    sim: { state: f.state, reason: f.reason, t: f.t_sim, rtf: f.realtime_factor, lastFrame: f.frame },
    leds: f.leds && Object.keys(f.leds).length ? { ...s.leds, ...f.leds } : s.leds,
    servos: f.servos && Object.keys(f.servos).length ? { ...s.servos, ...f.servos } : s.servos,
    heaters: f.heaters && Object.keys(f.heaters).length ? { ...s.heaters, ...f.heaters } : s.heaters,
    serial,
  };
}

export function connectCircuits() {
  if (client) return;
  client = new EngineClient(url);
  useCircuits.setState({ status: 'connecting' });
  client.onStatus((st) => {
    useCircuits.setState({ status: st === 'open' ? 'open' : st === 'connecting' ? 'connecting' : 'closed' });
    if (st === 'open') void openSession();
  });
  client.on('wiring.changed', () => void loadWiring());
  // a KiCad save changed a board already pushed to the model: circuitsd marks the engine's link stale too
  client.on('link.stale', (p: { link: string }) => { toast(`The board behind "${p.link}" changed in KiCad. The model's copy is now out of date: Update it from its layer.`); void import('./store').then((m) => m.refreshAll()); });
  client.on('sim.frame', (f: SimFrame) => { const patch = applyFrame(useCircuits.getState(), f); if (patch) useCircuits.setState(patch); });
  client.connect();
}

export function crpc<T = any>(method: string, params?: unknown): Promise<T> {
  if (!client || client.status !== 'open') return Promise.reject(new Error(`the circuits service is not connected (${url})`));
  return client.call<T>(method, params);
}

// ---- the session: hello, then the project, on every (re)connect ----
const DIRS = 'anvil.circuits.dirs.v1';
/** The electronics folder for the open anvil project: one the user picked (remembered per project), else <project dir>/electronics. */
export function circuitsProjectPath(): string | null {
  const p = useStore.getState().projectPath;
  try { const picked = JSON.parse(globalThis.localStorage?.getItem(DIRS) ?? '{}')[p ?? '']; if (picked) return picked; } catch { /* no storage */ }
  return p ? `${p.replace(/\/[^/]*$/, '')}/electronics` : defaultDir;
}
export function rememberCircuitsDir(dir: string) {
  const p = useStore.getState().projectPath ?? '';
  try { const all = JSON.parse(globalThis.localStorage?.getItem(DIRS) ?? '{}'); all[p] = dir; globalThis.localStorage?.setItem(DIRS, JSON.stringify(all)); } catch { /* this session only */ }
}
/** fw.list in any of its shapes: a list, {firmware: [...]}, or {names: [...]}, entries as names or {name}. */
export function firmwareNames(r: any): string[] {
  const list = Array.isArray(r) ? r : r?.firmware ?? r?.names ?? [];
  return list.map((x: any) => (typeof x === 'string' ? x : x?.name)).filter((x: unknown): x is string => typeof x === 'string');
}

export async function openSession(path = circuitsProjectPath()) {
  try { await crpc('circuits.hello', { client: 'ui' }); } catch { /* an older service without hello still works */ }
  if (!path) { useCircuits.setState({ project: { state: 'none' }, wiring: null }); return; }
  useCircuits.setState({ project: { state: 'opening', path } });
  try {
    const info = await crpc<{ name?: string; firmware?: string[] }>('project.open', { path });
    let firmware = info.firmware;
    // the real project.open names no firmware, so the list comes from fw.list ({firmware: [{name, files}]})
    if (!firmware) { try { firmware = firmwareNames(await crpc<any>('fw.list', {})); } catch { firmware = []; } }
    useCircuits.setState({ project: { state: 'open', path, name: info.name, firmware } });
    await loadWiring();
  } catch (e) {
    useCircuits.setState({ project: { state: 'failed', path, error: (e as Error).message }, wiring: null });
  }
}

export async function loadWiring() {
  try {
    const w = await crpc<Wiring>('wiring.get', {});
    const sel = useCircuits.getState().selection;
    const still = sel && (sel.kind === 'wire' ? w.wires.some((x) => x.id === sel.id) : w.parts.some((x) => x.id === sel.id));
    useCircuits.setState({ wiring: w, ...(still ? {} : { selection: null }) });
    if (!still) setCircuitsSelection([]);
  } catch (e) { toast(`Could not read the wiring: ${(e as Error).message}`, 'error'); }
}

/** One edit to the diagram. The service validates it and owns undo. */
export async function wiringOp(op: Record<string, unknown>): Promise<any> {
  try { return await crpc('wiring.op', op); }
  catch (e) { toast(`The circuits service refused that: ${(e as Error).message}`, 'error'); return null; }
}
export const wiringUndo = () => crpc('wiring.undo', {}).catch((e) => toast((e as Error).message));
export const wiringRedo = () => crpc('wiring.redo', {}).catch((e) => toast((e as Error).message));

export function select(sel: DSel) {
  useCircuits.setState({ selection: sel, pending: null });
  setCircuitsSelection(sel ? [{ service: 'anvil-circuits', kind: sel.kind, id: sel.id }] : []);
}

/** Click a pin: the first starts a wire, the second finishes it (same pin again cancels). */
export async function clickPin(end: string) {
  const p = useCircuits.getState().pending;
  if (!p) { useCircuits.setState({ pending: end }); return; }
  useCircuits.setState({ pending: null });
  if (p === end) return;
  await wiringOp({ op: 'wire.add', from: p, to: end });
}

export async function simStart() {
  const { wiring: w, project } = useCircuits.getState();
  const fw = project.firmware?.[0];
  if (!fw) { toast('This electronics project has no firmware folder to run (firmware/<name>/).', 'error'); return; }
  try {
    const r = await crpc<{ run_id: string }>('sim.start', { wiring: w?.name ?? 'main', firmware_name: fw });
    useCircuits.setState({ runId: r.run_id, sim: { state: 'running', t: 0, rtf: 1, lastFrame: 0 }, leds: {}, servos: {}, serial: '' });
  } catch (e) { toast(`Could not start the simulation: ${(e as Error).message}`, 'error'); }
}
export const simPause = () => crpc('sim.pause', {}).catch((e) => toast((e as Error).message, 'error'));
export async function simReset() {
  try { await crpc('sim.reset', {}); useCircuits.setState((s) => ({ leds: {}, servos: {}, serial: '', sim: { ...s.sim, t: 0 } })); }
  catch (e) { toast((e as Error).message, 'error'); }
}
export const simSpeed = (x: number) => crpc('sim.speed', { x }).catch((e) => toast((e as Error).message, 'error'));
export const simInput = (part: string, control: string, value: unknown) => crpc('sim.input', { part, control, value }).catch((e) => toast((e as Error).message, 'error'));
export const serialWrite = (text: string) => crpc('sim.serial_write', { text }).catch((e) => toast((e as Error).message, 'error'));

// ---- links to the model (circuitsd link.*, anvil contract section 40) ----
const SUPPLIES_KEY = 'anvil.circuits.supplies.v1';
/** The supplies typed in the Run stage's Power section for this electronics project: {text, board}. */
export function savedSupplies(path = useCircuits.getState().project.path ?? ''): { text: string; board: string } {
  try { return JSON.parse(globalThis.localStorage?.getItem(SUPPLIES_KEY) ?? '{}')[path] ?? { text: '', board: '' }; } catch { return { text: '', board: '' }; }
}
export function saveSupplies(text: string, board: string, path = useCircuits.getState().project.path ?? '') {
  try { const all = JSON.parse(globalThis.localStorage?.getItem(SUPPLIES_KEY) ?? '{}'); all[path] = { text, board }; globalThis.localStorage?.setItem(SUPPLIES_KEY, JSON.stringify(all)); } catch { /* this session only */ }
}
export interface LinkPlan { parts: { id: string; material?: string }[] | string[]; parameters: Record<string, { value: string; source?: string }>; basis: Record<string, string>; skipped: Record<string, string> }
/** Arguments every link.* call needs: power source, supplies, and the engine the APP talks to (not circuitsd's default). */
export type PowerSource = 'run' | 'worst' | 'estimate';
export function linkArgs(link_id: string, supplies: Record<string, number>, board: string, source: PowerSource, min_power_W?: number, include?: string[]) {
  const engine = useStore.getState().client?.url;
  return { link_id, source, supplies, ...(board ? { board_supply_net: board } : {}), ...(engine ? { engine } : {}), ...(min_power_W !== undefined ? { min_power_W } : {}), ...(include?.length ? { include } : {}) };
}
export const linkPlan = (args: ReturnType<typeof linkArgs>) => crpc<LinkPlan>('link.plan', args);
/** Create or update the link in the engine's open project (one history entry). Only on the user's Update. */
export async function linkPush(args: ReturnType<typeof linkArgs>, label?: string) {
  const p = useStore.getState().projectPath;
  const r = await crpc<LinkPlan & { link: string; update?: any }>('link.push', { ...args, ...(p ? { anvil_project_dir: p.replace(/\/[^/]*$/, '') } : {}), ...(label ? { label } : {}) });
  void import('./store').then((m) => m.refreshAll());
  return r;
}
export interface LinkTemps { study: string; status?: string; stale_links?: string[]; field_range_C?: [number, number]; checks?: { name: string; status: string; detail?: string }[]; components: Record<string, { T_mean_C?: number; T_max_C?: number }> }
export const linkTemperatures = (link_id: string, study: string, couple?: { sensor: string; heater: string; power: ReturnType<typeof linkArgs> }) =>
  crpc<LinkTemps & { run_stage?: { part_attr: string; value: number } | null }>('link.temperatures', {
    link_id, study, ...(useStore.getState().client?.url ? { engine: useStore.getState().client!.url } : {}),
    ...(couple ? { sensor: couple.sensor, heater: couple.heater, source: couple.power.source, supplies: couple.power.supplies, ...(couple.power.board_supply_net ? { board_supply_net: couple.power.board_supply_net } : {}) } : {}),
  });
/** A steady heat study for the linked parts (circuitsd link.study_template), written to the ENGINE: regions, then the study. */
export async function makeLinkStudy(args: ReturnType<typeof linkArgs>): Promise<string> {
  const t = await crpc<{ study: { id: string } & Record<string, unknown>; regions: { name: string; part: string; select: string }[] }>('link.study_template', args);
  const { rpc, refreshAll, refreshStudies, selectStudy } = await import('./store');
  for (const r of t.regions) await rpc('region.set', r);
  await rpc('study.put', { study: t.study });
  await refreshAll(); await refreshStudies(); await selectStudy(t.study.id);
  return t.study.id;
}
