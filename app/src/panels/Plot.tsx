import { fmtNum, fmtUnit, fmtTime } from '../lib/format';

export interface PlotSeries { name: string; color: string; times: number[]; values: number[] }

/** Small line plot over time. One y unit per plot; a vertical cursor marks the scrubber time. */
export function Plot({ series, unit, cursor, cursorAll, title, width = 360, height = 120, logTime = false }: { series: PlotSeries[]; unit: string; cursor?: number; cursorAll?: number; title?: string; width?: number; height?: number; logTime?: boolean }) {
  cursor = cursor ?? cursorAll;
  const all = series.flatMap((s) => s.values).filter(Number.isFinite);
  const ts = series.flatMap((s) => s.times);
  if (!all.length || !ts.length) return null;
  let lo = Math.min(...all), hi = Math.max(...all);
  const big = Math.max(Math.abs(lo), Math.abs(hi));
  if (Math.abs(lo) < 1e-9 * big) lo = 0; // a numerical zero (1e-18) is shown as 0
  if (Math.abs(hi) < 1e-9 * big) hi = 0;
  if (hi - lo < 1e-12 * Math.max(1, Math.abs(hi))) { lo -= 1; hi += 1; }
  const t0 = Math.min(...ts), t1 = Math.max(...ts) || 1;
  // log time (segmented grids, r47): t = 0 sits at the left edge, at the first positive sample
  const tPos = ts.filter((t) => t > 0);
  const tMin = tPos.length ? Math.min(...tPos) : 1;
  const useLog = logTime && tPos.length > 1 && t1 > tMin;
  const pad = { l: 46, r: 8, t: 8, b: 18 };
  const W = width - pad.l - pad.r, H = height - pad.t - pad.b;
  const x = (t: number) => useLog
    ? pad.l + ((Math.log10(Math.max(t, tMin)) - Math.log10(tMin)) / (Math.log10(t1) - Math.log10(tMin))) * W
    : pad.l + ((t - t0) / (t1 - t0 || 1)) * W;
  const y = (v: number) => pad.t + (1 - (v - lo) / (hi - lo)) * H;
  return (
    <figure className="plot">
      {title && <figcaption className="plot-title">{title} <span>{fmtUnit(unit) || 'dimensionless'}</span></figcaption>}
      <svg width={width} height={height} role="img" aria-label={`${series.map((s) => s.name).join(', ')} over time`}>
        <line x1={pad.l} x2={pad.l + W} y1={pad.t + H} y2={pad.t + H} className="plot-axis" />
        <line x1={pad.l} x2={pad.l} y1={pad.t} y2={pad.t + H} className="plot-axis" />
        <text x={pad.l - 6} y={pad.t + 4} className="plot-tick" textAnchor="end">{fmtNum(hi, 3)}</text>
        <text x={pad.l - 6} y={pad.t + H} className="plot-tick" textAnchor="end">{fmtNum(lo, 3)}</text>
        <text x={pad.l} y={height - 4} className="plot-tick">{useLog ? fmtTime(tMin) : fmtTime(t0)}</text>
        {useLog && <text x={pad.l + W / 2} y={height - 4} className="plot-tick" textAnchor="middle">log time</text>}
        <text x={pad.l + W} y={height - 4} className="plot-tick" textAnchor="end">{fmtTime(t1)}</text>
        {cursor !== undefined && <line x1={x(cursor)} x2={x(cursor)} y1={pad.t} y2={pad.t + H} className="plot-cursor" />}
        {series.map((s) => (
          <polyline key={s.name} fill="none" stroke={s.color} strokeWidth={1.6}
            points={s.times.map((t, i) => `${x(t).toFixed(1)},${y(s.values[i]).toFixed(1)}`).join(' ')} />
        ))}
      </svg>
      <figcaption className="plot-keys">
        {series.length > 1 && series.map((s) => <span key={s.name} className="plot-key"><i style={{ background: s.color }} />{s.name}</span>)}
      </figcaption>
    </figure>
  );
}
