import { useMemo, useState } from 'react';
import { sortedPoints, boundaryText, fmtQty, type SweepModel, type SweepPoint } from '../lib/sweepModel';

// A sweep's answer, whoever ran it (motion 54.3 now, engine 56 later): every boundary in words, a plot of a metric
// against the axis with a pass/fail band per requirement and the boundary's bracket, and the table. Untrusted and
// unchecked points are marked, never silently mixed in. Clicking a point asks the caller to replay it.
export function SweepView({ model, onPick, picked }: { model: SweepModel; onPick?: (p: SweepPoint) => void; picked?: number | null }) {
  const pts = useMemo(() => sortedPoints(model), [model]);
  const metricNames = useMemo(() => [...new Set(pts.flatMap((p) => Object.keys(p.metrics)))], [pts]);
  const reqNames = useMemo(() => [...new Set(pts.flatMap((p) => p.requirements.map((r) => r.name)))], [pts]);
  // open on the first metric that changes across the sweep: a constant one (Tc over a nozzle size) plots a flat line
  const firstVarying = useMemo(() => Math.max(0, metricNames.findIndex((m) => new Set(pts.map((p) => p.metrics[m]?.value).filter((v) => v !== undefined && Number.isFinite(v)).map((v) => Number(v).toPrecision(6))).size > 1)), [metricNames, pts]);
  const [metric, setMetric] = useState<number | null>(null);
  const mi = metric ?? firstVarying;
  const anyConvergence = pts.some((p) => p.convergence && p.convergence !== 'not_requested');
  return (
    <div className="sweep-view">
      {model.boundaries.length > 0 && (
        <ul className="sweep-answers">{model.boundaries.map((b) => <li key={b.requirement}>{boundaryText(b)}</li>)}</ul>
      )}
      {model.boundaries.length === 0 && model.mode === 'boundary' && <p className="muted">No requirement changes between pass and fail in the range swept.</p>}
      {model.axes.length === 1 && metricNames.length > 0 && (
        <>
          {metricNames.length > 1 && (
            <select value={mi} onChange={(e) => setMetric(Number(e.target.value))} aria-label="Metric to plot">{metricNames.map((m, k) => <option key={m} value={k}>{m}</option>)}</select>
          )}
          <SweepPlot model={model} pts={pts} metric={metricNames[mi]} reqNames={reqNames} onPick={onPick} picked={picked} />
        </>
      )}
      <table className="sweep-table">
        <thead>
          <tr>
            {model.axes.map((a) => <th key={a.name} title={a.name}>{shortAxis(a.name)}</th>)}
            {metricNames.map((m) => <th key={m} className="num">{m}</th>)}
            {reqNames.map((r) => <th key={r}>{r}</th>)}
            <th title="Untrusted: an always-on check failed, so the point is not used for a boundary">trust</th>
            {anyConvergence && <th title="Convergence-checked here, or inherited from a checked neighbour">checked</th>}
          </tr>
        </thead>
        <tbody>
          {pts.map((p) => (
            <tr key={p.index} className={`${p.trusted ? '' : 'is-untrusted'}${picked === p.index ? ' is-picked' : ''}${p.status !== 'ok' ? ' is-error' : ''}`}
              onClick={() => onPick?.(p)} title={onPick ? 'Run this point again, recorded, and play it' : undefined}>
              {p.at.map((q, k) => <td key={k} className="num">{q.text}</td>)}
              {metricNames.map((m) => <td key={m} className="num">{p.metrics[m]?.text ?? '–'}</td>)}
              {reqNames.map((r) => { const s = p.requirements.find((x) => x.name === r); return <td key={r} className={`req-${s?.status ?? 'none'}`} title={s?.detail}>{s?.status ?? '–'}</td>; })}
              <td className={p.trusted ? 'muted' : 'req-fail'} title={p.checksFailed.join(', ') || undefined}>{p.status !== 'ok' ? (p.error ?? p.status) : p.trusted ? 'ok' : `untrusted${p.checksFailed.length ? `: ${p.checksFailed.join(', ')}` : ''}`}</td>
              {anyConvergence && <td className={convFailed(p) ? 'req-fail' : 'muted'} title={convTitle(p)}>{convWord(p)}</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
/** The service names an axis by its condition ("load on arm at [0.1, 0, 0]", "gravity {'axis': [0, 1, 0]}"): in words. */
export function shortAxis(s: string) {
  const g = s.match(/^gravity.*axis'?:?\s*\[\s*([-\d.]+)\s*,\s*([-\d.]+)\s*,\s*([-\d.]+)\s*\]/);
  if (g) { const [x, y, z] = g.slice(1).map(Number); return `tilt about ${x ? 'x' : y ? 'y' : z ? 'z' : '?'}`; }
  return s.replace(/ at \[[^\]]*\]/, '').replace(/^load on /, 'weight on ');
}

// drawn at about the sheet's width, so the 9-unit text stays readable (at 280 wide it was squeezed to ~5 px)
const W = 200, H = 96, PAD = { l: 30, r: 4, t: 6, b: 14 };
function SweepPlot({ model, pts, metric, reqNames, onPick, picked }: { model: SweepModel; pts: SweepPoint[]; metric: string; reqNames: string[]; onPick?: (p: SweepPoint) => void; picked?: number | null }) {
  const xs = pts.map((p) => p.at[0]?.value ?? NaN), ys = pts.map((p) => p.metrics[metric]?.value ?? NaN);
  const ok = (v: number) => Number.isFinite(v);
  const [x0, x1] = [Math.min(...xs.filter(ok)), Math.max(...xs.filter(ok))];
  const [y0, y1] = [Math.min(...ys.filter(ok)), Math.max(...ys.filter(ok))];
  if (!ok(x0) || !ok(y0)) return null;
  const sx = (v: number) => PAD.l + ((v - x0) / (x1 - x0 || 1)) * (W - PAD.l - PAD.r);
  const sy = (v: number) => H - PAD.b - ((v - y0) / (y1 - y0 || 1)) * (H - PAD.t - PAD.b);
  const bandH = 5;
  // the unit from a point that has a value: the baseline's "study value" has none
  const unitX = pts.find((p) => Number.isFinite(p.at[0]?.value))?.at[0]?.unit ?? '';
  const unitY = pts.find((p) => p.metrics[metric])?.metrics[metric]?.unit ?? '';
  // a value 1e-12 of the range away from zero is zero (the unloaded arm read 1.1e-19 N*m)
  const tidy = (v: number, span: number) => (Math.abs(v) < Math.abs(span) * 1e-9 ? 0 : v);
  return (
    <svg className="sweep-plot" viewBox={`0 0 ${W} ${H + reqNames.length * (bandH + 2)}`} role="img" aria-label={`${metric} against ${model.axes[0]?.name}`}>
      {model.boundaries.flatMap((b) => b.crossings.map((c, k) => (
        <g key={`${b.requirement}${k}`} className={c.unresolved ? 'sweep-unresolved' : 'sweep-boundary'}>
          <rect x={sx(c.bracket[0].value)} y={PAD.t} width={Math.max(1, sx(c.bracket[1].value) - sx(c.bracket[0].value))} height={H - PAD.t - PAD.b}><title>{`${b.requirement}: ${c.unresolved ? `unresolved (${c.unresolved})` : `between ${c.bracket[0].text} and ${c.bracket[1].text}`}`}</title></rect>
          {c.value && <line x1={sx(c.value.value)} x2={sx(c.value.value)} y1={PAD.t} y2={H - PAD.b} />}
        </g>
      )))}
      <polyline className="sweep-line" points={pts.filter((p, k) => ok(xs[k]) && ok(ys[k])).map((p) => `${sx(p.at[0].value)},${sy(p.metrics[metric]!.value)}`).join(' ')} />
      {pts.map((p, k) => ok(xs[k]) && ok(ys[k]) && (
        <circle key={p.index} cx={sx(xs[k])} cy={sy(ys[k])} r={picked === p.index ? 3.5 : 2.2} className={`sweep-dot${p.trusted ? '' : ' is-untrusted'}${p.convergence === 'checked' ? ' is-checked' : ''}`} onClick={() => onPick?.(p)}>
          <title>{`${p.at[0].text}: ${p.metrics[metric]?.text}${p.trusted ? '' : ' (untrusted)'}${p.convergence ? `, ${p.convergence}` : ''}`}</title>
        </circle>
      ))}
      <text x={PAD.l - 3} y={PAD.t + 7} className="sweep-tick" textAnchor="end">{fmtTick(tidy(y1, y1 - y0))}</text>
      <text x={PAD.l - 3} y={H - PAD.b} className="sweep-tick" textAnchor="end">{fmtTick(tidy(y0, y1 - y0))}</text>
      {unitY && unitY !== '1' && <text x={PAD.l + 2} y={PAD.t + 7} className="sweep-tick">{unitY}</text>}
      <text x={PAD.l} y={H - 3} className="sweep-tick">{fmtQty(tidy(x0, x1 - x0), unitX)}</text>
      <text x={W - PAD.r} y={H - 3} className="sweep-tick" textAnchor="end">{fmtQty(x1, unitX)}</text>
      {reqNames.map((r, j) => {
        const y = H + j * (bandH + 2);
        // the band: each point's status, drawn to halfway to its neighbours
        return (
          <g key={r} className="sweep-band">
            {pts.map((p, k) => {
              if (!ok(xs[k])) return null;
              const left = k === 0 ? xs[k] : (xs[k - 1] + xs[k]) / 2, right = k === pts.length - 1 ? xs[k] : (xs[k] + xs[k + 1]) / 2;
              const st = p.requirements.find((x) => x.name === r)?.status ?? 'none';
              return <rect key={p.index} x={sx(left)} y={y} width={Math.max(0.5, sx(right) - sx(left))} height={bandH} className={`band-${p.trusted ? st : 'untrusted'}`}><title>{`${r} at ${p.at[0].text}: ${st}${p.trusted ? '' : ' (untrusted)'}`}</title></rect>;
            })}
            <text x={PAD.l - 3} y={y + bandH} className="sweep-tick" textAnchor="end">{r}</text>
          </g>
        );
      })}
    </svg>
  );
}
const fmtTick = (v: number) => (Math.abs(v) >= 1e4 || (Math.abs(v) < 1e-2 && v !== 0) ? v.toExponential(1) : String(Number(v.toPrecision(3))));

const convFailed = (p: SweepPoint) => Object.values(p.convergenceChecks ?? {}).some((s) => s === 'fail');
function convWord(p: SweepPoint) {
  if (convFailed(p)) return `failed: ${Object.entries(p.convergenceChecks ?? {}).filter(([, s]) => s === 'fail').map(([n]) => n.replace(/_/g, ' ')).join(', ')}`;
  return p.convergence === 'checked' ? 'checked' : p.convergence === 'inherited' ? 'inherited' : p.convergence === 'unverified' ? 'not checked' : '–';
}
function convTitle(p: SweepPoint) {
  const parts = [p.inheritsFrom?.length ? `inherits from points ${p.inheritsFrom.join(', ')}` : '', ...Object.entries(p.convergenceChecks ?? {}).map(([n, s]) => `${n}: ${s}`)].filter(Boolean);
  return parts.join('; ') || undefined;
}
