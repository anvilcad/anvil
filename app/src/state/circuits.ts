import { create } from 'zustand';
import { EngineClient } from '../rpc/client';
import { toast } from './store';
import { setCircuitsSelection } from '../ask/where';

// Client for the anvil-circuits service (its PLAN.md section 4; Run-stage shapes
// agreed with anvil-circuits-13 on 2026-11-24, not yet in its CONTRACT.md).
// Connected only when the Electronics workspace opens.
export interface DPart { id: string; type: string; x: number; y: number; rotate?: number; attrs: Record<string, unknown> }
export interface DWire { id: string; from: string; to: string; color?: string }
export interface Wiring { name: string; revision: number; board?: string; parts: DPart[]; wires: DWire[] }
export interface SimFrame {
  run_id: string | null; frame: number; state: 'running' | 'paused' | 'halted' | 'crashed'; reason?: string;
  t_sim: number; realtime_factor: number;
  leds?: Record<string, number>; servos?: Record<string, number>; displays?: Record<string, unknown>; serial?: string; pins?: unknown;
}
export type DSel = { kind: 'diagram_part' | 'wire'; id: string } | null;

interface CircuitsState {
  status: 'closed' | 'connecting' | 'open';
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
  status: 'closed', wiring: null, runId: null, sim: { state: 'stopped', t: 0, rtf: 1, lastFrame: 0 },
  leds: {}, servos: {}, serial: '', selection: null, pending: null,
}));

let url = 'ws://127.0.0.1:7880';
let client: EngineClient | null = null;
export function setCircuitsUrl(u: string) { url = u; }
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
    serial,
  };
}

export function connectCircuits() {
  if (client) return;
  client = new EngineClient(url);
  useCircuits.setState({ status: 'connecting' });
  client.onStatus((st) => {
    useCircuits.setState({ status: st === 'open' ? 'open' : st === 'connecting' ? 'connecting' : 'closed' });
    if (st === 'open') void loadWiring();
  });
  client.on('wiring.changed', () => void loadWiring());
  client.on('sim.frame', (f: SimFrame) => { const patch = applyFrame(useCircuits.getState(), f); if (patch) useCircuits.setState(patch); });
  client.connect();
}

export function crpc<T = any>(method: string, params?: unknown): Promise<T> {
  if (!client || client.status !== 'open') return Promise.reject(new Error(`the circuits service is not connected (${url})`));
  return client.call<T>(method, params);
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
  const w = useCircuits.getState().wiring;
  try {
    const r = await crpc<{ run_id: string }>('sim.start', { wiring: w?.name ?? 'main', firmware: w?.board ?? '' });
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
