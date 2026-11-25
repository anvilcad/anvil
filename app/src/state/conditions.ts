import { create } from 'zustand';
import { mrpc, useMotion, startRun, stopRun } from './motion';
import { rpc, toast } from './store';
import { fromMotionSweep, qty, type SweepModel } from '../lib/sweepModel';

// Conditions and sweeps (CONTRACT 54). A condition is a named change to one run: it never edits the project or the
// study. The panel offers load, gravity tilt and per-run surfaces always, plus every study parameter marked
// "condition": true. A change while a run plays restarts it under the new conditions (bar: 1 s, 54.2).
export interface StudyParam { name: string; value: string; unit: string; num: number; range?: [number, number]; label?: string; source?: string }

interface CondState {
  load: { on: boolean; instance: string; at_mm: [number, number, number]; mass_g: number };
  tilt: { on: boolean; axis: 'x' | 'y'; deg: number };
  /** per seat id: a surface condition for this run only ('' = as the project says) */
  surfaces: Record<string, string>;
  /** the study's condition parameters, as numbers in the parameter's own unit */
  params: Record<string, number>;
  paramDefs: StudyParam[];
  sweep: { id: string; running: boolean; done: number; of: number; eta_s: number | null; model: SweepModel | null; error?: string; started: number; finished?: number } | null;
}
export const useConditions = create<CondState>(() => ({
  load: { on: false, instance: '', at_mm: [100, 0, 0], mass_g: 100 },
  tilt: { on: false, axis: 'x', deg: 0 },
  surfaces: {}, params: {}, paramDefs: [], sweep: null,
}));

/** The study's parameters marked "condition": true (54.5), with a range for the slider when it declares one. */
export function conditionParams(study: any): StudyParam[] {
  const out: StudyParam[] = [];
  for (const [name, p] of Object.entries<any>(study?.parameters ?? {})) {
    if (!p || p.condition !== true) continue;
    const q = qty(p.value);
    const range = Array.isArray(p.range) && p.range.length === 2 ? [qty(p.range[0]).value, qty(p.range[1]).value] as [number, number] : undefined;
    out.push({ name, value: String(p.value), unit: q.unit, num: q.value, range, label: p.label, source: p.source });
  }
  return out;
}

/** The conditions as run.start / sweep.start take them, from what is switched on. */
export function conditionsOf(s: Pick<CondState, 'load' | 'tilt' | 'surfaces' | 'params' | 'paramDefs'>, seats: { id: string; b: string; moving?: string; faces: any[] }[]): Record<string, unknown>[] {
  const out: Record<string, unknown>[] = [];
  if (s.load.on && s.load.instance) out.push({ kind: 'load', instance: s.load.instance, at: s.load.at_mm.map((v) => v / 1000), mass: `${s.load.mass_g} g` });
  if (s.tilt.on && s.tilt.deg) out.push({ kind: 'gravity', tilt: { axis: s.tilt.axis === 'x' ? [1, 0, 0] : [0, 1, 0], angle: `${s.tilt.deg} deg` } });
  for (const [seatId, cond] of Object.entries(s.surfaces)) {
    if (!cond) continue;
    const seat = seats.find((x) => x.id === seatId);
    if (!seat) continue;
    const faces = (seat.faces as any[]).map((f) => (typeof f === 'string' ? f : f.face)).filter(Boolean);
    out.push({ kind: 'surface', instance: seat.moving ?? seat.b, faces: faces.length ? faces : ['*'], condition: cond });
  }
  for (const p of s.paramDefs) {
    const v = s.params[p.name];
    if (v === undefined || v === p.num) continue;
    out.push({ kind: 'parameter', name: p.name, value: `${v} ${p.unit}`.trim() });
  }
  return out;
}
export const currentConditions = () => conditionsOf(useConditions.getState(), useMotion.getState().seats as any);

/** Short words for a chip on the result: what this run ran under. */
export function chipText(c: Record<string, any>): string {
  switch (c.kind) {
    case 'load': return `${qty(c.mass).text} on ${c.instance}`;
    case 'gravity': return c.tilt ? `tilted ${c.tilt.angle} about ${c.tilt.axis?.[0] ? 'x' : c.tilt.axis?.[1] ? 'y' : 'z'}` : `gravity ${JSON.stringify(c.vector)}`;
    case 'surface': return `${c.instance} ${c.condition}`;
    case 'parameter': case 'constant': return `${c.name} = ${c.value}`;
    case 'exchange': return `exchange ${c.value}`;
    case 'time': return [c.end && `to ${c.end}`, c.dt && `dt ${c.dt}`].filter(Boolean).join(', ');
    default: return c.kind;
  }
}

// ---- a change while a run plays: stop it and start again under the new conditions (54.2) ----
let restart: ReturnType<typeof setTimeout> | null = null;
let firstChange = 0;
export function setCondition(patch: Partial<Pick<CondState, 'load' | 'tilt' | 'surfaces' | 'params'>>) {
  useConditions.setState(patch as any);
  const run = useMotion.getState().run;
  if (!run || (run.state !== 'running' && run.state !== 'paused')) return;
  if (restart) clearTimeout(restart); else firstChange = performance.now();
  // a slider sends many changes per second: restart once it settles (200 ms, inside the 1 s bar)
  restart = setTimeout(async () => {
    restart = null;
    const r = useMotion.getState().run; if (!r) return;
    const p = { ...(r.params ?? {}) } as Record<string, unknown>;
    await stopRun();
    const { study, duration, ...rest } = p as { study?: string; duration?: number } & Record<string, unknown>;
    await startRun(study ?? '', duration ?? 5, { ...rest, conditions: currentConditions() });
    // 54.2's bar is "slider change to new run starting at most 1 s": measured from the first change of this burst
    console.info(`[timing] condition restart ${Math.round(performance.now() - firstChange)} ms (bar 1000)`);
  }, 200);
}

// ---- sweeps (54.3) ----
export interface SweepAxisChoice { kind: 'load' | 'tilt' | 'param'; name?: string; from: number; to: number; steps: number }
export function axisOf(a: SweepAxisChoice): Record<string, unknown> {
  const s = useConditions.getState();
  if (a.kind === 'load') return { kind: 'load', instance: s.load.instance, at: s.load.at_mm.map((v) => v / 1000), range: { from: `${a.from} g`, to: `${a.to} g`, steps: a.steps } };
  if (a.kind === 'tilt') return { kind: 'gravity', tilt: { axis: s.tilt.axis === 'x' ? [1, 0, 0] : [0, 1, 0] }, range: { from: `${a.from} deg`, to: `${a.to} deg`, steps: a.steps } };
  const p = s.paramDefs.find((x) => x.name === a.name);
  return { kind: 'parameter', name: a.name, range: { from: `${a.from} ${p?.unit ?? ''}`.trim(), to: `${a.to} ${p?.unit ?? ''}`.trim(), steps: a.steps } };
}
/** The left side of each requirement ("abs(final(tau)) < 0.95*tau_s" -> "abs(final(tau))"): what the sweep tabulates. */
export function metricsOf(study: any): string[] {
  const out: string[] = [];
  for (const r of study?.requirements ?? []) {
    const m = String(r.expr ?? '').split(/\s*(?:<=|>=|<|>|==)\s*/)[0]?.trim();
    if (m && !out.includes(m)) out.push(m);
  }
  return out;
}

let studyDoc: any = null;
export async function studyDocument(id: string) {
  const g = await rpc<any>('study.get', { id }).catch(() => null);
  studyDoc = g?.study ?? g;
  return studyDoc;
}

export async function startSweep(studyId: string, axis: SweepAxisChoice, mode: 'boundary' | 'grid') {
  const doc = await studyDocument(studyId);
  if (!doc) { toast(`No study ${studyId} in the engine`, 'error'); return; }
  try {
    const r = await mrpc<{ sweep_id: string; points: number; estimate_s?: number }>('sweep.start', {
      study: doc, conditions: currentConditions(), axes: [axisOf(axis)], metrics: metricsOf(doc), mode,
    });
    useConditions.setState({ sweep: { id: r.sweep_id, running: true, done: 0, of: r.points, eta_s: r.estimate_s ?? null, model: null, started: Date.now() } });
  } catch (e) { toast(`Could not start the sweep: ${(e as Error).message}`, 'error'); }
}
export async function stopSweep() {
  const s = useConditions.getState().sweep; if (!s?.running) return;
  await mrpc('sweep.stop', { sweep_id: s.id }).catch((e) => toast((e as Error).message, 'error'));
}
export function onSweepProgress(p: { sweep_id: string; done: number; of: number; eta_s?: number | null }) {
  useConditions.setState((s) => (s.sweep?.id === p.sweep_id ? { sweep: { ...s.sweep, done: p.done, of: Math.max(p.of, p.done), eta_s: p.eta_s ?? null } } : {}));
}
export async function onSweepDone(d: { sweep_id: string; status: string }) {
  if (useConditions.getState().sweep?.id !== d.sweep_id) return;
  try {
    const r = await mrpc<any>('sweep.result', { sweep_id: d.sweep_id });
    const model = fromMotionSweep(r);
    (model as any).raw = r;
    useConditions.setState((s) => ({ sweep: s.sweep && { ...s.sweep, running: false, model, finished: Date.now() } }));
  } catch (e) { useConditions.setState((s) => ({ sweep: s.sweep && { ...s.sweep, running: false, error: (e as Error).message } })); }
}

/** Click a point: the same run again, recorded, then played back (54.3; sweep.rerun_point is not on the service yet,
 *  so this is run.start with that point's conditions on top of the sweep's fixed ones). */
export async function replayPoint(index: number, studyId: string) {
  const s = useConditions.getState().sweep;
  const raw = (s?.model as any)?.raw;
  const pt = raw?.points?.[index];
  if (!pt || !s) return;
  // 54.3 as built (e57b86a): the service re-runs the point recorded and answers like run.start
  try {
    const r = await mrpc<{ run_id: string; series: any[]; t_end?: number }>('sweep.rerun_point', { sweep_id: s.id, index, realtime: false });
    useMotion.setState({ run: { id: r.run_id, state: 'running', t: 0, duration: r.t_end ?? null, frames: 0, lastFrame: 0, series: r.series ?? [], values: {}, checks: [], params: { study: studyId, conditions: pt.conditions ?? [] }, autoplay: true } });
    return;
  } catch (e) { if (!/unknown method|not_supported/i.test((e as Error).message)) { toast(`Could not re-run the point: ${(e as Error).message}`, 'error'); return; } }
  const fixed = currentConditions();
  const pointConds: any[] = pt.conditions ?? [];
  // the point's own value replaces a fixed condition of the same kind (and instance or name)
  const same = (a: any, b: any) => a.kind === b.kind && (a.instance ?? a.name ?? '') === (b.instance ?? b.name ?? '');
  const conds = [...fixed.filter((f) => !pointConds.some((p) => same(f, p))), ...pointConds];
  await startRun(studyId, 5, { realtime: false, conditions: conds, autoplay: true });
}
