import { create } from 'zustand';
import { rpc, toast, useStore } from './store';
import { fromEngineSweep, qty, type SweepModel } from '../lib/sweepModel';

// "Sweep" on an engine study (CONTRACT 56, study.sweep): one parameter over a range or a list, as one engine request.
// The engine runs the points (in parallel when memory allows), reports each finished point, and ends with every
// point's outputs, checks and convergence. The table and plot are the ones motion sweeps use (lib/sweepModel).
export interface SweepParam { name: string; value: string; unit: string; num: number; from: 'project' | 'study' }
interface EngineSweepState {
  open: boolean;
  running: { id: string; done: number; total: number; runningNow: number; last?: string; started: number } | null;
  model: SweepModel | null;
  error?: string;
  finishedIn?: number;
}
export const useEngineSweep = create<EngineSweepState>(() => ({ open: false, running: null, model: null }));

/** What a sweep can vary: the project's parameters and the study's own parameters and constants, with their units. */
export function sweepParams(project: any, study: any): SweepParam[] {
  const out: SweepParam[] = [];
  const add = (name: string, v: unknown, from: SweepParam['from']) => {
    const raw = typeof v === 'object' && v !== null ? (v as any).value ?? (v as any).expr : v;
    if (raw === undefined || raw === null) return;
    const q = qty(raw);
    if (!Number.isFinite(q.value)) return; // an expression of other parameters: not a plain value to sweep
    if (!out.some((p) => p.name === name)) out.push({ name, value: String(raw), unit: q.unit, num: q.value, from });
  };
  for (const [k, v] of Object.entries(project?.parameters ?? {})) add(k, v, 'project');
  for (const [k, v] of Object.entries(study?.parameters ?? {})) add(k, v, 'study');
  for (const c of study?.constants ?? []) add(c.name, c.value, 'study');
  return out;
}

/** The values to try: "from to steps" evenly, or a typed list ("10, 12.5, 15"); each gets the parameter's unit. */
export function sweepValues(spec: { mode: 'range'; from: number; to: number; steps: number } | { mode: 'list'; text: string }, unit: string): string[] {
  const n = spec.mode === 'range' ? Math.max(2, Math.round(spec.steps)) : 0;
  const nums = spec.mode === 'range'
    ? Array.from({ length: n }, (_, i) => spec.from + ((spec.to - spec.from) * i) / (n - 1))
    : spec.text.split(/[,;\s]+/).map((x) => x.trim()).filter(Boolean).map(Number);
  return nums.filter(Number.isFinite).map((n) => `${Number(n.toPrecision(6))}${unit && unit !== '1' ? ` ${unit}` : ''}`);
}

/** The request: the baseline first (no overrides: the convergence rule checks it), then one point per value. */
export function sweepPoints(name: string, values: string[]): { overrides: Record<string, string> }[] {
  return [{ overrides: {} }, ...values.map((v) => ({ overrides: { [name]: v } }))];
}

/** Before starting: about how long, from the last solve's own time; null when there is no solve to go by. */
export function sweepEstimate(points: number, lastSolveSeconds: number | undefined | null): number | null {
  return lastSolveSeconds && lastSolveSeconds > 0 ? points * lastSolveSeconds : null;
}

export async function startEngineSweep(studyId: string, name: string, values: string[]) {
  if (!values.length) { toast('Give at least one value to try.', 'error'); return; }
  try {
    const r = await rpc<{ sweep_id: string; points: number }>('study.sweep', { id: studyId, points: sweepPoints(name, values) });
    useEngineSweep.setState({ running: { id: r.sweep_id, done: 0, total: r.points, runningNow: 0, started: Date.now() }, model: null, error: undefined, finishedIn: undefined });
  } catch (e) { useEngineSweep.setState({ error: (e as Error).message }); }
}
export async function cancelEngineSweep() {
  const r = useEngineSweep.getState().running;
  if (r) await rpc('study.sweep_cancel', { sweep_id: r.id }).catch((e) => toast((e as Error).message, 'error'));
}
export function onEngineSweepProgress(p: { sweep_id: string; done: number; total: number; running?: number; point?: { overrides?: Record<string, string> } }) {
  useEngineSweep.setState((s) => (s.running?.id === p.sweep_id ? {
    running: { ...s.running, done: p.done, total: p.total, runningNow: p.running ?? 0, last: p.point?.overrides ? Object.entries(p.point.overrides).map(([k, v]) => `${k} = ${v}`).join(', ') || 'the study as it is' : s.running.last },
  } : {}));
}
export function onEngineSweepDone(d: any) {
  const run = useEngineSweep.getState().running;
  if (!run || run.id !== d.sweep_id) return;
  if (d.status === 'error' && !(d.points ?? []).length) { useEngineSweep.setState({ running: null, error: d.error ?? 'the sweep failed' }); return; }
  useEngineSweep.setState({ running: null, model: fromEngineSweep(d), finishedIn: (Date.now() - run.started) / 1000 });
}
/** The engine's notifications, wired once per engine client. */
export function wireEngineSweep(c: { on: (m: string, f: (p: any) => void) => void }) {
  c.on('study.sweep_progress', onEngineSweepProgress);
  c.on('study.sweep_done', onEngineSweepDone);
}
export const lastSolveSeconds = () => (useStore.getState().result as any)?.solve_seconds as number | undefined;
