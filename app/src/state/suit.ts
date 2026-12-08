// The suit on the wearer (CR-motion-4 M3, motion 7acabe3 "wearer.suit"): what the run's series say about how the
// suit sits on the body. The app only reads and colours them; motion computes every number.

export type Band = 'interference' | 'touching' | 'clear';
/** motion's bands (e2, 7acabe3): |d| <= 5 mm touching, below -5 mm interference; d is + gap / - inside the skin */
export const TOUCH_M = 0.005;
export function clearanceBand(d: number): Band {
  return d < -TOUCH_M ? 'interference' : d <= TOUCH_M ? 'touching' : 'clear';
}
export const BAND_WORDS: Record<Band, string> = { interference: 'inside the skin', touching: 'touching the skin', clear: 'clear of the skin' };

/** The sustained-discomfort screen for cuff pressure, as motion quoted it: a screen, not a verdict. */
export const PRESSURE_SCREEN = { lo: 16000, hi: 34000, source: 'Kermavnar 2020, about 16-34 kPa sustained discomfort (not yet verified at source)' };

/** Series a suit run streams: the patterns a walk asks for when motion ships the suit. */
export const SUIT_STREAM = ['wearer.cuff_*', 'wearer.clearance:*', 'wearer.misalign:*'];

export const CLEARANCE = 'wearer.clearance:';
export const MISALIGN = 'wearer.misalign:';
export const isSuitSeries = (name: string) => name.startsWith(CLEARANCE) || name.startsWith(MISALIGN) || name.startsWith('wearer.cuff_');

export interface SeriesValues { t: number[]; v: number[] }
const last = (s: SeriesValues | undefined) => (s && s.v.length ? s.v[s.v.length - 1] : undefined);

/** The value at the cursor time: the last sample at or before t (a seek or a replay moves the cursor back). */
export function at(s: SeriesValues | undefined, t: number): number | undefined {
  if (!s || !s.t.length) return undefined;
  let lo = 0, hi = s.t.length - 1;
  if (t >= s.t[hi]) return s.v[hi];
  if (t < s.t[0]) return undefined;
  while (lo < hi) { const m = (lo + hi + 1) >> 1; if (s.t[m] <= t) lo = m; else hi = m - 1; }
  return s.v[lo];
}

export interface PartClearance { part: string; now?: number; band?: Band; min?: number; minT?: number; minBand?: Band }
/** Per suit part: the clearance at the cursor and the worst (smallest) so far, with its time. */
export function clearances(series: { name: string }[], values: Record<string, SeriesValues>, t: number): PartClearance[] {
  return series.filter((s) => s.name.startsWith(CLEARANCE)).map((s) => {
    const part = s.name.slice(CLEARANCE.length), vals = values[s.name];
    const now = at(vals, t);
    let min: number | undefined, minT: number | undefined;
    if (vals) for (let i = 0; i < vals.v.length; i++) if (min === undefined || vals.v[i] < min) { min = vals.v[i]; minT = vals.t[i]; }
    return { part, now, band: now === undefined ? undefined : clearanceBand(now), min, minT, minBand: min === undefined ? undefined : clearanceBand(min) };
  });
}

export interface BandEvent { t: number; part: string; from: Band; to: Band; text: string }
/** Band changes along a clearance series, derived here until motion sends motion.frame.events (CR 5.3). */
export function bandEvents(part: string, s: SeriesValues | undefined): BandEvent[] {
  const out: BandEvent[] = [];
  if (!s) return out;
  let prev: Band | null = null;
  for (let i = 0; i < s.v.length; i++) {
    const b = clearanceBand(s.v[i]);
    if (prev && b !== prev) out.push({ t: s.t[i], part, from: prev, to: b, text: `${part} ${b === 'clear' ? 'clears the skin' : b === 'touching' ? 'touches the skin' : 'goes inside the skin'} at ${s.t[i].toFixed(2)} s` });
    prev = b;
  }
  return out;
}

export interface CuffReading { force?: number; radial?: number; pressure?: number; torque?: number; peakPressure?: number }
export function cuffReading(values: Record<string, SeriesValues>, t: number): CuffReading | null {
  const f = values['wearer.cuff_force'], p = values['wearer.cuff_pressure'];
  if (!f && !p) return null;
  return { force: at(f, t), radial: at(values['wearer.cuff_force_radial'], t), pressure: at(p, t), torque: at(values['wearer.cuff_torque'], t),
    peakPressure: p && p.v.length ? Math.max(...p.v.map(Math.abs)) : undefined };
}

export function misalignments(series: { name: string }[], values: Record<string, SeriesValues>, t: number): { part: string; mm?: number; peakMm?: number }[] {
  return series.filter((s) => s.name.startsWith(MISALIGN)).map((s) => {
    const vals = values[s.name];
    return { part: s.name.slice(MISALIGN.length), mm: at(vals, t) !== undefined ? at(vals, t)! * 1000 : undefined, peakMm: vals?.v.length ? Math.max(...vals.v.map(Math.abs)) * 1000 : undefined };
  });
}

export { last as lastValue };
