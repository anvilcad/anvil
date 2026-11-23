import type { Resources, EquationResources } from '../rpc/types';
import { fmtNum } from '../lib/format';

/** Bytes as MiB below 1 GiB, GiB above. */
export function fmtBytes(b: number): string {
  const GiB = 2 ** 30, MiB = 2 ** 20;
  return b >= GiB ? `${fmtNum(b / GiB, 3)} GiB` : `${fmtNum(b / MiB, 3)} MiB`;
}
export function fmtSeconds(s: number): string { return s >= 90 ? `${fmtNum(s / 60, 2)} min` : `${fmtNum(s, 3)} s`; }

const methodText = (e: EquationResources) => `${e.method}${e.tol !== undefined ? `, tol ${fmtNum(e.tol, 2)}, ${e.max_iterations ?? '?'} iterations max` : ''}`;

/** What the solve cost (contract 23.1): peak memory against the budget, method, size, time. */
export function ResourcesSection({ r }: { r: Resources }) {
  const share = r.budget > 0 ? r.peak_rss / r.budget : 0;
  return (
    <section className="sheet-section flush resources">
      <h2>What the solve cost</h2>
      <dl className="res-grid">
        <dt>Peak memory</dt>
        <dd>{fmtBytes(r.peak_rss)} <span className="muted">of a {fmtBytes(r.budget)} budget{r.peak_rss_over_start ? `, ${fmtBytes(r.peak_rss_over_start)} above the engine at rest` : ''}</span>
          <span className={`res-bar ${share > 0.8 ? 'is-high' : ''}`} aria-hidden><i style={{ width: `${Math.min(100, share * 100)}%` }} /></span></dd>
        <dt>Method</dt><dd>{r.method}</dd>
        <dt>Size</dt><dd>{fmtNum(r.dofs)} unknowns, {fmtNum(r.elements)} elements</dd>
        <dt>Time</dt><dd>{fmtSeconds(r.wall_s)}</dd>
        {r.refined && <><dt>Refined check</dt><dd>×{fmtNum(r.refined.refine_factor, 3)} mesh, peak {fmtBytes(r.refined.peak_rss)}{r.refined.per_equation.length ? `, ${r.refined.per_equation.map(methodText).join('; ')}` : ''}</dd></>}
      </dl>
      {r.per_equation.length > 1 && (
        <table className="res-eq">
          <thead><tr><th>Equation</th><th>Method</th><th>Unknowns</th><th>Estimate</th></tr></thead>
          <tbody>{r.per_equation.map((e) => <tr key={e.equation}><td>{e.equation}</td><td>{methodText(e)}</td><td>{fmtNum(e.dofs)}</td><td>{fmtBytes(e.estimate_bytes)}</td></tr>)}</tbody>
        </table>
      )}
    </section>
  );
}
