import type { Resources, EquationResources, PlasticityReport } from '../rpc/types';
import { fmtNum } from '../lib/format';

/** Bytes as MiB below 1 GiB, GiB above. */
export function fmtBytes(b: number): string {
  const GiB = 2 ** 30, MiB = 2 ** 20;
  return b >= GiB ? `${fmtNum(b / GiB, 3)} GiB` : `${fmtNum(b / MiB, 3)} MiB`;
}
export function fmtSeconds(s: number): string { return s >= 90 ? `${fmtNum(s / 60, 2)} min` : `${fmtNum(s, 3)} s`; }

// max_iterations is absent where a path does not count them (plastic CG, 73003cf): say nothing rather than '?'
const methodText = (e: EquationResources) => `${e.method}${e.tol !== undefined ? `, tol ${fmtNum(e.tol, 2)}${e.max_iterations !== undefined ? `, ${e.max_iterations} iterations max` : ''}` : ''}`;

const e2 = (x: number) => x.toExponential(0).replace('e+', 'e');
/**
 * How well an iterative solve converged (engine 05d8d9a), in words: the residual reached against the one accepted,
 * and any direct cross-check with its difference. A check that could not run says so: never shown as verified.
 * Empty for a direct solve (nothing to converge).
 */
export function convergenceText(e: EquationResources): string[] {
  const out: string[] = [];
  if (e.inexact_newton && e.worst_residual_over_tol !== undefined) {
    // each inner solve had its own tolerance (73003cf): the largest residual against the loosest tolerance would
    // mix different solves, so say how close the worst one came to ITS OWN
    const r = e.worst_residual_over_tol;
    out.push(r <= 1 ? `every inner solve met its own tolerance (the worst reached ${Math.round(r * 100)} % of it)` : `an inner solve missed its tolerance (${fmtNum(r, 2)}× it)`);
  } else if (e.final_residual_max !== undefined && e.tol !== undefined) out.push(`residual ${e2(e.final_residual_max)} (accepted ${e2(e.tol)}${e.tol_target !== undefined && e.tol_target !== e.tol ? `, aimed at ${e2(e.tol_target)}` : ''})`);
  for (const c of e.direct_checks ?? []) {
    out.push(c.max_rel_difference === null
      ? `not verified: needed ${c.iterations} iterations, and the direct check did not run (${c.note?.replace(/^not checked: /, '') ?? 'no room'})`
      : `checked against a direct solve after ${c.iterations} iterations: differs by ${e2(c.max_rel_difference)}`);
  }
  return out;
}
/**
 * Plastic solves: the worst Newton residual against its tolerance, and the inner CG's. Under inexact Newton the
 * inner_cg block's accepted_below is not the per-solve tolerance actually used (seen live 2026-11-26: 'accepted
 * below 1e-8' beside a worst residual of 1e-3 that met its own 1e-2), so it is left out then: the equation's
 * convergence line says it right.
 */
export function plasticityText(p: PlasticityReport, inexact = false): string | null {
  const rs = (p.newton_final_residual ?? []).filter((x): x is number => typeof x === 'number');
  if (!rs.length && !p.inner_cg?.worst_residual) return null;
  const parts = [];
  if (rs.length) parts.push(`Newton residual up to ${e2(Math.max(...rs))}${p.newton_tol ? ` (accepted ${e2(p.newton_tol)})` : ''} over ${rs.length} increment${rs.length === 1 ? '' : 's'}${p.cutbacks ? `, ${p.cutbacks} cut back` : ''}`);
  if (p.inner_cg?.worst_residual != null && !inexact) parts.push(`inner solve up to ${e2(p.inner_cg.worst_residual)}${p.inner_cg.accepted_below ? ` (accepted below ${e2(p.inner_cg.accepted_below)})` : ''}`);
  return parts.join('; ');
}

/** What the solve cost (contract 23.1): peak memory against the budget, method, size, time. */
export function ResourcesSection({ r, plasticity }: { r: Resources; plasticity?: PlasticityReport | PlasticityReport[] }) {
  const conv = r.per_equation.map((e) => ({ eq: e.equation, lines: convergenceText(e), unverified: (e.direct_checks ?? []).some((c) => c.max_rel_difference === null) })).filter((x) => x.lines.length);
  // result.plasticity is one report per plastic equation (a list); an older engine sent one object
  const plast = (Array.isArray(plasticity) ? plasticity : plasticity ? [plasticity] : []).map((p) => {
    const eq = r.per_equation.find((e) => e.equation === p.equation);
    const t = plasticityText(p, !!eq?.inexact_newton);
    return t ? `${r.per_equation.length > 1 && p.equation ? `${p.equation}: ` : ''}${t}` : null;
  }).filter(Boolean).join('; ') || null;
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
        {conv.length > 0 && <><dt>Convergence</dt><dd>{conv.map((c) => <p key={c.eq} className={`res-conv${c.unverified ? ' is-unverified' : ''}`}>{r.per_equation.length > 1 ? <b>{c.eq}: </b> : null}{c.lines.join('; ')}</p>)}</dd></>}
        {plast && <><dt>Plasticity</dt><dd>{plast}</dd></>}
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
