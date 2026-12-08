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
interface HeatState { quantity: HeatQuantity | null; t: number | null; runId: string | null; parts: Record<string, HeatPart>; busy: boolean; ms?: number }
export const useHeatmap = create<HeatState>(() => ({ quantity: null, t: null, runId: null, parts: {}, busy: false }));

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

/** Gap colour scale, mm: inside the skin red, touching white, clear blue; saturates at +-20 mm. */
export const GAP_MM = 20;
export function gapColor(m: number): [number, number, number] {
  const x = Math.max(-1, Math.min(1, (m * 1000) / GAP_MM));
  return x < 0 ? [1, 1 + 0.72 * x, 1 + 0.72 * x] : [1 - 0.62 * x, 1 - 0.45 * x, 1];
}
/** Pressure colour scale: viridis from 0 to the top of the 16-34 kPa discomfort range; above it, saturated. */
export function pressureColor(pa: number): [number, number, number] { return viridis(Math.max(0, pa) / PRESSURE_SCREEN.hi); }

/** Per-vertex RGB for a part's values (the order of its wearer.get mesh vertices). */
export function heatColors(p: HeatPart): Float32Array {
  const out = new Float32Array(p.values.length * 3);
  for (let i = 0; i < p.values.length; i++) {
    const c = p.quantity === 'gap' ? gapColor(p.values[i]) : pressureColor(p.values[i]);
    out[3 * i] = c[0]; out[3 * i + 1] = c[1]; out[3 * i + 2] = c[2];
  }
  return out;
}
