export function fmtNum(x: number, sig = 4): string {
  if (!Number.isFinite(x)) return String(x);
  const a = Math.abs(x);
  if (a !== 0 && (a < 1e-3 || a >= 1e6)) {
    const [m, e] = x.toExponential(2).split('e');
    const sup = String(Number(e)).replace(/[-0-9]/g, (ch) => '⁻⁰¹²³⁴⁵⁶⁷⁸⁹'['-0123456789'.indexOf(ch)]);
    return `${m}×10${sup}`;
  }
  return Number(x.toPrecision(sig)).toLocaleString('en-US', { maximumFractionDigits: 6 });
}
/** Pretty-print a unit string: kg/s, mm**2 -> mm², degC -> °C */
export function fmtUnit(u: string): string {
  if (!u || u === '1') return '';
  if (/^\s*(percent|pct)\s*$/i.test(u)) return '%';
  return u.replace(/\bpercent\b/g, '%').replace(/\*\*2/g, '²').replace(/\*\*3/g, '³').replace(/\^2/g, '²').replace(/\^3/g, '³')
    .replace(/degC/g, '°C').replace(/degF/g, '°F').replace(/\*/g, '·');
}
export const mm = (m: number) => `${Number((m * 1000).toFixed(3))} mm`;
/** "0.000753982 m**2" -> "754 mm²"; lengths/areas/volumes in metres are shown in mm. Other units pass through. */
export function fmtQty(q: string): string {
  const m = /^\s*([-+0-9.eE]+)\s*(.*)$/.exec(q ?? '');
  if (!m) return q;
  let v = parseFloat(m[1]); let u = m[2].trim();
  const scale: Record<string, [number, string]> = { 'm': [1e3, 'mm'], 'm**2': [1e6, 'mm**2'], 'm^2': [1e6, 'mm**2'], 'm**3': [1e9, 'mm**3'], 'm^3': [1e9, 'mm**3'] };
  if (scale[u]) { v *= scale[u][0]; u = scale[u][1]; }
  return `${fmtNum(v)} ${fmtUnit(u)}`;
}

/** A time in seconds with a unit that reads: 0.02 s, 45 s, 12 min, 3 h. */
export function fmtTime(t: number): string {
  const a = Math.abs(t);
  if (a >= 7200) return `${fmtNum(t / 3600, 3)} h`;
  if (a >= 120) return `${fmtNum(t / 60, 3)} min`;
  return `${fmtNum(t, 3)} s`;
}
/** True when samples span more than two decades of time (segmented grids, r47): a linear axis would squash the start. */
export function wantsLogTime(times: number[]): boolean {
  const pos = times.filter((t) => t > 0);
  if (pos.length < 3) return false;
  return Math.max(...pos) / Math.min(...pos) > 100;
}
