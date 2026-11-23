export function fmtNum(x: number, sig = 4): string {
  if (!Number.isFinite(x)) return String(x);
  const a = Math.abs(x);
  if (a !== 0 && (a < 1e-3 || a >= 1e6)) return x.toExponential(2).replace('e', '×10^').replace('^+', '^');
  return Number(x.toPrecision(sig)).toLocaleString('en-US', { maximumFractionDigits: 6 });
}
/** Pretty-print a unit string: kg/s, mm**2 -> mm², degC -> °C */
export function fmtUnit(u: string): string {
  if (!u || u === '1') return '';
  return u.replace(/\*\*2/g, '²').replace(/\*\*3/g, '³').replace(/\^2/g, '²').replace(/\^3/g, '³')
    .replace(/degC/g, '°C').replace(/degF/g, '°F').replace(/\*/g, '·');
}
export const mm = (m: number) => `${Number((m * 1000).toFixed(3))} mm`;
