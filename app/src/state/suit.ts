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
export const SUIT_STREAM = ['wearer.cuff_*', 'wearer.clearance:*', 'wearer.misalign:*', 'wearer.contact_pressure:*'];

export const CLEARANCE = 'wearer.clearance:';
export const MISALIGN = 'wearer.misalign:';
export const CONTACT_P = 'wearer.contact_pressure:';
export const isSuitSeries = (name: string) => name.startsWith(CLEARANCE) || name.startsWith(MISALIGN) || name.startsWith(CONTACT_P) || name.startsWith('wearer.cuff_');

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

export interface PartClearance { part: string; now?: number; band?: Band; min?: number; minT?: number; minBand?: Band; /** the extreme while settling, shown apart */ settling?: number }
/** Per suit part: the clearance at the cursor and the worst (smallest) so far, with its time. */
/** Extremes over the run from `from` on (motion's settle_s: the first steps settle contact, not a finding). */
function minFrom(vals: SeriesValues | undefined, from: number): [number, number] | undefined {
  let best: [number, number] | undefined;
  if (vals) for (let i = 0; i < vals.v.length; i++) if (vals.t[i] >= from && (!best || vals.v[i] < best[0])) best = [vals.v[i], vals.t[i]];
  return best;
}
export function clearances(series: { name: string }[], values: Record<string, SeriesValues>, t: number, settle = 0): PartClearance[] {
  return series.filter((s) => s.name.startsWith(CLEARANCE)).map((s) => {
    const part = s.name.slice(CLEARANCE.length), vals = values[s.name];
    const now = at(vals, t);
    const m = minFrom(vals, settle), early = settle > 0 ? minFrom({ t: vals?.t.filter((x) => x < settle) ?? [], v: vals?.v.filter((_, i) => vals.t[i] < settle) ?? [] }, 0) : undefined;
    const [min, minT] = m ?? [undefined, undefined];
    return { part, now, band: now === undefined ? undefined : clearanceBand(now), min, minT, minBand: min === undefined ? undefined : clearanceBand(min),
      ...(early ? { settling: early[0] } : {}) };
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
/** Pascals per unit of a pressure series, from its declared unit (motion says Pa; a kPa series is not misread). */
export function paPer(unit: string | undefined): number { return unit === 'kPa' ? 1000 : unit === 'MPa' ? 1e6 : 1; }
const peakFrom = (s: SeriesValues | undefined, from: number) => { const v = s?.v.filter((_, i) => s.t[i] >= from).map(Math.abs) ?? []; return v.length ? Math.max(...v) : undefined; };
/** Pressure in Pa whatever the series' unit; peaks from the settling window on. */
export function cuffReading(values: Record<string, SeriesValues>, t: number, units: Record<string, string> = {}, settle = 0): CuffReading | null {
  const f = values['wearer.cuff_force'], p = values['wearer.cuff_pressure'];
  if (!f && !p) return null;
  const k = paPer(units['wearer.cuff_pressure']), pa = at(p, t), pk = peakFrom(p, settle);
  return { force: at(f, t), radial: at(values['wearer.cuff_force_radial'], t), pressure: pa === undefined ? undefined : pa * k, torque: at(values['wearer.cuff_torque'], t),
    peakPressure: pk === undefined ? undefined : pk * k };
}

export function misalignments(series: { name: string }[], values: Record<string, SeriesValues>, t: number, settle = 0): { part: string; mm?: number; peakMm?: number; peakT?: number }[] {
  return series.filter((s) => s.name.startsWith(MISALIGN)).map((s) => {
    const vals = values[s.name], pk = peakFrom(vals, settle);
    return { part: s.name.slice(MISALIGN.length), mm: at(vals, t) !== undefined ? at(vals, t)! * 1000 : undefined, peakMm: pk === undefined ? undefined : pk * 1000, peakT: peakTime(vals, settle) };
  });
}

export { last as lastValue };

/** Peak local skin pressure per suit part (wearer.contact_pressure:<part>, motion fa17f75): where a shell edge meets the
 *  skin, from the tissue law. This, not the strap's mean over the pad, is what the discomfort screen is for. */
export interface SkinPressure { part: string; pa?: number; peakPa?: number; peakT?: number }
export function skinPressures(series: { name: string; unit?: string }[], values: Record<string, SeriesValues>, t: number, settle = 0): SkinPressure[] {
  // motion fa17f75 streams contact_pressure:<part> without declaring it in run.start's series: take what streams too (Pa)
  const declared = series.filter((s) => s.name.startsWith(CONTACT_P));
  const all = [...declared, ...Object.keys(values).filter((n) => n.startsWith(CONTACT_P) && !declared.some((d) => d.name === n)).map((name) => ({ name, unit: 'Pa' }))];
  return all.map((s) => {
    const vals = values[s.name], k = paPer(s.unit), now = at(vals, t);
    let peak: [number, number] | undefined;
    if (vals) for (let i = 0; i < vals.v.length; i++) if (vals.t[i] >= settle && (!peak || Math.abs(vals.v[i]) > peak[0])) peak = [Math.abs(vals.v[i]), vals.t[i]];
    return { part: s.name.slice(CONTACT_P.length), pa: now === undefined ? undefined : now * k, peakPa: peak ? peak[0] * k : undefined, peakT: peak?.[1] };
  });
}
/** When a misalignment peaked (for a report, and to seek to it). */
export function peakTime(vals: SeriesValues | undefined, from = 0): number | undefined {
  let best: [number, number] | undefined;
  if (vals) for (let i = 0; i < vals.v.length; i++) if (vals.t[i] >= from && (!best || Math.abs(vals.v[i]) > best[0])) best = [Math.abs(vals.v[i]), vals.t[i]];
  return best?.[1];
}

/** Every series cut at `until` (the time a suit_interference check failed): extremes after a block are rattle, not fit
 *  (e2 97d6416: -54, -8, -52 mm within 50 ms), so the smallest gap and the peaks freeze there (manager-18). */
export function cutAt(values: Record<string, SeriesValues>, until: number): Record<string, SeriesValues> {
  if (!Number.isFinite(until)) return values;
  const out: Record<string, SeriesValues> = {};
  for (const [k, v] of Object.entries(values)) { let n = v.t.length; while (n > 0 && v.t[n - 1] > until) n--; out[k] = n === v.t.length ? v : { t: v.t.slice(0, n), v: v.v.slice(0, n) }; }
  return out;
}
