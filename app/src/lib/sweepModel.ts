// One sweep model for the table and plot, whoever ran the sweep: motion's sweep.start (CONTRACT 54.3) today, the
// engine's study.sweep (section 56) next. Adapters turn each service's result into this shape.
export interface Qty { value: number; unit: string; text: string }
export interface SweepAxis { name: string; values: Qty[] }
export type Convergence = 'checked' | 'inherited' | 'unverified' | 'not_requested' | undefined;
export interface SweepPoint {
  index: number;
  /** one per axis */
  at: Qty[];
  status: string;
  error?: string | null;
  /** false: an always-on check failed, so the point is not used as a bracket end (54.3) */
  trusted: boolean;
  checksFailed: string[];
  convergence?: Convergence;
  inheritsFrom?: number[];
  /** per check, where convergence ran: {time_convergence: 'fail', ...} */
  convergenceChecks?: Record<string, string>;
  metrics: Record<string, Qty | null>;
  requirements: { name: string; status: string; detail?: string }[];
}
export interface Crossing { value?: Qty; bracket: [Qty, Qty]; direction?: 'pass->fail' | 'fail->pass'; unresolved?: string }
export interface Boundary { requirement: string; axis: string; flips: number; crossings: Crossing[]; summary?: string }
export interface SweepModel { source: 'motion' | 'engine'; id: string; status: string; mode: string; axes: SweepAxis[]; points: SweepPoint[]; boundaries: Boundary[] }

/** "0.049999999999999996 kg", "5 V", 0.054 -> a number with its unit and a clean label. */
export function qty(v: unknown, unit = ''): Qty {
  if (v && typeof v === 'object' && 'value' in (v as any)) {
    // {value, unit, text} (motion e57b86a): our own label, so masses read in g and angles in degrees everywhere
    const o = v as { value: number; unit?: string; text?: string };
    return { value: Number(o.value), unit: o.unit ?? unit, text: fmtQty(Number(o.value), o.unit ?? unit) };
  }
  if (typeof v === 'number') return { value: v, unit, text: fmtQty(v, unit) };
  const m = String(v ?? '').trim().match(/^([-+]?[\d.]+(?:e[-+]?\d+)?)\s*(.*)$/i);
  if (!m) return { value: NaN, unit, text: String(v ?? '') };
  const n = Number(m[1]);
  return { value: n, unit: m[2] || unit, text: fmtQty(n, m[2] || unit) };
}

/** Readable, not long: masses under 1 kg in g, 4 significant figures, float noise gone. */
export function fmtQty(v: number, unit: string): string {
  if (!Number.isFinite(v)) return '–';
  if (Math.abs(v) < 1e-12) v = 0; // a numerical zero (an unloaded arm read 1.1e-19 N*m)
  let x = v, u = unit;
  if (unit === 'rad') { x = (v * 180) / Math.PI; u = '°'; return `${Number(x.toPrecision(4))}${u}`; }
  if (unit === 'kg' && Math.abs(v) < 1) { x = v * 1000; u = 'g'; }
  else if (unit === 'm' && Math.abs(v) < 1) { x = v * 1000; u = 'mm'; }
  const s = Math.abs(x) >= 1e5 || (Math.abs(x) < 1e-3 && x !== 0) ? x.toExponential(3) : String(Number(x.toPrecision(4)));
  return u && u !== '1' ? `${s} ${u}` : s;
}

/** Motion's sweep.result (54.3). */
export function fromMotionSweep(r: any): SweepModel {
  // a83d528: axes carry a plain label ('tilt about y', 'Supply voltage'); older services only the condition string
  const axes: SweepAxis[] = (r?.axes ?? []).map((a: any) => ({ name: a.label ?? a.condition ?? a.name ?? 'axis', values: (a.values ?? []).map((v: unknown) => qty(v)) }));
  const points: SweepPoint[] = (r?.points ?? []).map((p: any, index: number) => ({
    index,
    at: (p.values ?? []).map((v: unknown) => qty(v)),
    status: p.status ?? 'ok', error: p.error,
    trusted: p.trusted !== false,
    checksFailed: p.checks_failed ?? [],
    convergence: p.convergence, inheritsFrom: p.inherits_from, convergenceChecks: p.convergence_checks,
    metrics: Object.fromEntries(Object.entries(p.metrics ?? {}).map(([k, v]) => [k, v == null ? null : qty(v)])),
    requirements: p.requirements ?? [],
  }));
  const boundaries: Boundary[] = (r?.boundaries ?? []).map((b: any) => ({
    requirement: b.requirement, axis: b.axis, flips: b.flips ?? (b.crossings ?? []).length, summary: b.summary,
    crossings: (b.crossings ?? []).map((c: any) => ({ value: c.value != null ? qty(c.value) : undefined, bracket: [qty(c.bracket?.[0]), qty(c.bracket?.[1])] as [Qty, Qty], direction: c.direction, unresolved: c.unresolved })),
  }));
  return { source: 'motion', id: r?.sweep_id ?? '', status: r?.status ?? 'ok', mode: r?.mode ?? 'grid', axes, points, boundaries };
}

/** Points in axis order (a boundary sweep adds bisection points between the grid ones). */
export function sortedPoints(m: SweepModel): SweepPoint[] {
  return [...m.points].sort((a, b) => {
    for (let k = 0; k < Math.max(a.at.length, b.at.length); k++) {
      const d = (a.at[k]?.value ?? 0) - (b.at[k]?.value ?? 0);
      if (d) return d;
    }
    return a.index - b.index;
  });
}

/** Every flip, in words: "holds passes below 116.4 g (115.6 to 117.2 g)" or with several flips, each one. */
export function boundaryText(b: Boundary): string {
  if (!b.crossings.length) return `${b.requirement}: no flip in the range swept`;
  const parts = b.crossings.map((c) => {
    if (c.unresolved) return `unresolved between ${c.bracket[0].text} and ${c.bracket[1].text} (${c.unresolved})`;
    const where = c.value ? `about ${c.value.text}` : `between ${c.bracket[0].text} and ${c.bracket[1].text}`;
    const turn = c.direction === 'pass->fail' ? 'stops passing' : c.direction === 'fail->pass' ? 'passes again' : 'flips';
    return `${turn} at ${where} (between ${c.bracket[0].text} and ${c.bracket[1].text})`;
  });
  return `${b.requirement} ${parts.join(', then ')}${b.flips > 1 ? ` (${b.flips} flips)` : ''}`;
}
