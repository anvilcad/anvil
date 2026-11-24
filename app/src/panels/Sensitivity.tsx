import { rangeText } from './sweepText';
import { useStore, startSweep, sweepableInputs } from '../state/store';
import type { SweepSummary } from '../ask/transport';
import { fmtNum, fmtUnit } from '../lib/format';

/** "167 °C (56–200)": baseline with the one-at-a-time min–max beside it. */
/** Bars of swing (max - min of the output when only that input moves), largest first. */
export function tornadoRows(s: SweepSummary) {
  return Object.entries(s.swing_by_param ?? {}).map(([name, swing]) => ({ name, swing: Math.abs(swing) })).sort((a, b) => b.swing - a.swing);
}

function Tornado({ s, failedBy }: { s: SweepSummary; failedBy: Record<string, string[]> }) {
  const rows = tornadoRows(s);
  const max = Math.max(...rows.map((r) => r.swing), 1e-30);
  return (
    <div className="tornado" role="img" aria-label={`Swing of ${s.output} by input`}>
      {rows.map((r) => (
        <div key={r.name} className={`tornado-row ${failedBy[r.name]?.length ? 'is-failed' : ''}`} title={failedBy[r.name]?.length ? `a variant of ${r.name} failed checks: ${failedBy[r.name].join(', ')}` : ''}>
          <span className="tornado-name">{r.name}</span>
          <span className="tornado-track"><span className="tornado-bar" style={{ width: `${(r.swing / max) * 100}%` }} /></span>
          <span className="tornado-val">{fmtNum(r.swing)} {fmtUnit(s.unit)}</span>
        </div>
      ))}
    </div>
  );
}

/**
 * Sensitivity section of the result drawer. Runs agent.sweep over the study's
 * labelled estimates (inputs carrying a range) and shows each output as
 * baseline (min–max), a tornado of swing by input, and the sweep's own
 * one-at-a-time sentence, so a range is never read as a joint worst case.
 */
export function Sensitivity({ studyId }: { studyId: string }) {
  const study = useStore((s) => s.study);
  const run = useStore((s) => s.sweeps[studyId]);
  const inputs = sweepableInputs(study);
  const failedBy: Record<string, string[]> = {};
  for (const p of run?.points ?? []) if (p.param && p.failed_checks?.length) failedBy[p.param] = [...(failedBy[p.param] ?? []), ...p.failed_checks];
  return (
    <section className="sheet-section flush">
      <h2>Sensitivity</h2>
      {!run && (inputs.length
        ? <button className="ghost-btn sweep-btn" onClick={() => void startSweep(studyId, inputs)} title={inputs.map((i) => `${i.name}: ${i.low} to ${i.high}`).join('\n')}>Sweep {inputs.length} estimated {inputs.length === 1 ? 'input' : 'inputs'} ({inputs.map((i) => i.name).join(', ')})<small className="sweep-cost">{1 + inputs.length * 2} solves, one at a time</small></button>
        : <p className="results-line muted">No input in this study carries a range, so there is nothing to sweep yet.</p>)}
      {run?.state === 'running' && <p className="results-line"><span className="ask-spin" aria-hidden /> Sweeping, {run.points.length} of {run.total} variants{run.current ? `: solving ${run.current.k}/${run.current.n}, ${run.current.param} = ${typeof run.current.value === 'string' ? run.current.value : JSON.stringify(run.current.value)}${run.current.eta_s != null ? `, about ${Math.round(run.current.eta_s)} s left` : ''}` : ''} {run.cancel && <button className="ghost-btn" onClick={() => run.cancel?.()}>Stop</button>}</p>}
      {(run?.state === 'error' || run?.state === 'unavailable') && <p className="results-line warn-line">{run.error ?? 'The sweep failed.'}</p>}
      {run?.final && (
        <div className="sweep">
          {run.final.summary.map((s) => (
            <div key={s.output} className="sweep-out">
              <div className="value-row"><dt>{s.output}</dt><dd>{rangeText(s)}</dd></div>
              {s.dominant ? <Tornado s={s} failedBy={failedBy} /> : null}
              <p className="sweep-note">{s.text}</p>
            </div>
          ))}
          {inputs.length > 0 && <button className="ghost-btn" onClick={() => void startSweep(studyId, inputs)}>Sweep again</button>}
        </div>
      )}
    </section>
  );
}

export { rangeText } from './sweepText';
