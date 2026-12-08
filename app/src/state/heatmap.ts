import { create } from 'zustand';
import { mrpc, useMotion } from './motion';
import { toast } from './store';
import { viridis } from '../lib/colormap';
import { PRESSURE_SCREEN } from './suit';

// A per-vertex heat map of one frame (CR-motion-4 5.1, "on request for one frame, not streamed"; motion 62867f1
// run.heatmap). The skin and the suit are coloured by the gap or the pressure at that moment; it clears when the
// cursor moves or a run plays, since it describes one frame only.

export type HeatQuantity = 'gap' | 'pressure';
export interface HeatPart { id: string; quantity: HeatQuantity; unit: string; values: number[]; range: [number, number] }
interface HeatState { quantity: HeatQuantity | null; t: number | null; runId: string | null; parts: Record<string, HeatPart>; busy: boolean; ms?: number;
  /** "fit to this frame" (manager-18): auto-range to the frame to find where contact is; the default is the fixed scale, so frames compare */
  fit: boolean }
export const useHeatmap = create<HeatState>(() => ({ quantity: null, t: null, runId: null, parts: {}, busy: false, fit: false }));

export function clearHeatmap() { useHeatmap.setState({ quantity: null, t: null, runId: null, parts: {} }); }

export async function requestHeatmap(quantity: HeatQuantity) {
  const run = useMotion.getState().run;
  if (!run || (run.state !== 'done' && run.state !== 'paused')) return;
  useHeatmap.setState({ busy: true });
  const t0 = performance.now();
  try {
    const r = await mrpc<{ t: number; parts: HeatPart[] }>('run.heatmap', { run_id: run.id, t: run.t, quantity });
    useHeatmap.setState({ quantity, t: r.t, runId: run.id, parts: Object.fromEntries(r.parts.map((p) => [p.id, p])), ms: performance.now() - t0 });
  } catch (e) { toast(`No heat map: ${(e as Error).message}`, 'error'); }
  finally { useHeatmap.setState({ busy: false }); }
}

/** The heat map still describes what is on screen: the same run, the cursor on its frame (within a 60 Hz frame). */
export function heatShown(h: Pick<HeatState, 'runId' | 't' | 'quantity'>, run: { id: string; t: number; state: string } | null): boolean {
  return !!h.quantity && !!run && h.runId === run.id && run.state !== 'running' && h.t !== null && Math.abs(run.t - h.t) < 0.017;
}

/** The scale: fixed (gap +-20 mm, pressure 0 to the top of the 16-34 kPa range) or fitted to this frame's values. */
export interface HeatScale { gapM: number; pressurePa: number }
export const FIXED_SCALE: HeatScale = { gapM: 0.02, pressurePa: 34000 };
export const GAP_MM = 20;
export function frameScale(parts: HeatPart[]): HeatScale {
  // the gap fits to the deepest point inside the skin when there is one (that is what "find the contact" means; a
  // +41 mm far side would wash it out), else to the largest gap
  let gIn = 0, gOut = 0, p = 0;
  for (const x of parts) for (const v of x.values) { if (x.quantity === 'gap') { if (v < 0) gIn = Math.max(gIn, -v); else gOut = Math.max(gOut, v); } else p = Math.max(p, v); }
  const g = gIn > 0 ? gIn : gOut;
  // a frame with nothing in it keeps the fixed scale rather than dividing by zero
  return { gapM: g > 1e-6 ? g : FIXED_SCALE.gapM, pressurePa: p > 1 ? p : FIXED_SCALE.pressurePa };
}

/** Gap: inside the skin red, touching white, clear blue; saturates at the scale. */
export function gapColor(m: number, scale = FIXED_SCALE.gapM): [number, number, number] {
  const x = Math.max(-1, Math.min(1, m / scale));
  return x < 0 ? [1, 1 + 0.72 * x, 1 + 0.72 * x] : [1 - 0.62 * x, 1 - 0.45 * x, 1];
}
/** Pressure: viridis from 0 to the scale; above it, saturated. */
export function pressureColor(pa: number, scale = FIXED_SCALE.pressurePa): [number, number, number] { return viridis(Math.max(0, pa) / scale); }

/** Per-vertex RGB for a part's values (the order of its wearer.get mesh vertices). */
export function heatColors(p: HeatPart, scale: HeatScale = FIXED_SCALE): Float32Array {
  const out = new Float32Array(p.values.length * 3);
  for (let i = 0; i < p.values.length; i++) {
    const c = p.quantity === 'gap' ? gapColor(p.values[i], scale.gapM) : pressureColor(p.values[i], scale.pressurePa);
    out[3 * i] = c[0]; out[3 * i + 1] = c[1]; out[3 * i + 2] = c[2];
  }
  return out;
}
/** The scale in use now. */
export function currentScale(h: Pick<HeatState, 'fit' | 'parts'>): HeatScale { return h.fit ? frameScale(Object.values(h.parts)) : FIXED_SCALE; }
