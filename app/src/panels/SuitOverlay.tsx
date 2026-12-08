import { useMemo } from 'react';
import { useMotion, seekRun } from '../state/motion';
import { clearances, bandEvents, cuffReading, misalignments, PRESSURE_SCREEN, BAND_WORDS, CLEARANCE, type Band } from '../state/suit';
import { fmtNum } from '../lib/format';

const BAND_CLASS: Record<Band, string> = { interference: 'band-bad', touching: 'band-warn', clear: 'band-ok' };
const mm = (m: number) => `${m >= 0 ? '+' : ''}${fmtNum(m * 1000, 2)} mm`;

/** How the suit sits on the body during a run (CR-motion-4 M3): clearance per part coloured by band, the cuff's force
 *  against the discomfort screen, misalignment, and band changes. Shown only when the run streams suit series. */
export function SuitOverlay() {
  const run = useMotion((s) => s.run);
  const settle = run?.settle_s ?? 0;
  const parts = useMemo(() => (run ? clearances(run.series, run.values, run.t, settle) : []), [run, settle]);
  const units = run ? Object.fromEntries(run.series.map((x) => [x.name, x.unit])) : {};
  const cuff = run ? cuffReading(run.values, run.t, units, settle) : null;
  const mis = run ? misalignments(run.series, run.values, run.t, settle) : [];
  const events = useMemo(() => (run ? run.series.filter((s) => s.name.startsWith(CLEARANCE)).flatMap((s) => bandEvents(s.name.slice(CLEARANCE.length), run.values[s.name])).sort((a, b) => a.t - b.t) : []), [run?.values, run?.series]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!run || (!parts.length && !cuff && !mis.length)) return null;
  const p = cuff?.pressure, scale = PRESSURE_SCREEN.hi * 1.15;
  return (
    <div className="suit-overlay" aria-label="The suit on the body">
      <h3>The suit on the body</h3>
      {parts.length > 0 && (
        <table className="suit-clear"><thead><tr><th>part</th><th>now</th><th>closest so far{settle ? ` (after ${fmtNum(settle, 2)} s settling)` : ''}</th></tr></thead>
          <tbody>{parts.map((c) => (
            <tr key={c.part}>
              <td>{c.part}</td>
              <td className={c.band ? BAND_CLASS[c.band] : ''} title={c.band ? BAND_WORDS[c.band] : 'no value yet'}>{c.now !== undefined ? mm(c.now) : '–'}</td>
              <td className={c.minBand ? BAND_CLASS[c.minBand] : ''}>{c.min !== undefined ? <button className="link" title="Go to that moment" disabled={run.state === 'running'} onClick={() => void seekRun(c.minT!)}>{mm(c.min)} at {fmtNum(c.minT!, 3)} s</button> : '–'}</td>
            </tr>))}</tbody>
        </table>
      )}
      {cuff && (
        <div className="suit-cuff">
          <div className="suit-gauge" role="meter" aria-valuenow={p ?? 0} aria-valuemax={scale} title={PRESSURE_SCREEN.source}>
            <span className={`suit-gauge-fill ${p !== undefined && p >= PRESSURE_SCREEN.lo ? 'band-bad' : 'band-ok'}`} style={{ width: `${Math.min(100, ((p ?? 0) / scale) * 100)}%` }} />
            <span className="suit-gauge-screen" style={{ left: `${(PRESSURE_SCREEN.lo / scale) * 100}%`, width: `${((PRESSURE_SCREEN.hi - PRESSURE_SCREEN.lo) / scale) * 100}%` }} />
          </div>
          <p className="suit-cuff-text">Cuff pressure {p !== undefined ? `${fmtNum(p / 1000, 2)} kPa` : '–'}{cuff.peakPressure !== undefined ? ` (peak ${fmtNum(cuff.peakPressure / 1000, 2)})` : ''} against the 16-34 kPa discomfort screen; force {cuff.force !== undefined ? `${fmtNum(cuff.force, 3)} N` : '–'}{cuff.radial !== undefined ? ` (${fmtNum(cuff.radial, 3)} N radial)` : ''}, torque {cuff.torque !== undefined ? `${fmtNum(cuff.torque, 2)} N·m` : '–'}.</p>
        </div>
      )}
      {mis.length > 0 && <p className="suit-mis">Misalignment: {mis.map((m) => `${m.part} ${m.mm !== undefined ? `${fmtNum(m.mm, 2)} mm` : '–'}${m.peakMm !== undefined ? ` (peak ${fmtNum(m.peakMm, 2)})` : ''}`).join(', ')}.</p>}
      {events.length > 0 && (
        <details className="suit-events"><summary>{events.length === 1 ? '1 band change' : `${events.length} band changes`} (derived from the clearance)</summary>
          <ul>{events.slice(-50).map((e, i) => <li key={i} className={BAND_CLASS[e.to]}>{e.text}</li>)}</ul>
        </details>
      )}
      {parts.some((c) => c.settling !== undefined) && <p className="muted suit-settle">While settling (first {fmtNum(settle, 2)} s): {parts.filter((c) => c.settling !== undefined).map((c) => `${c.part} ${mm(c.settling!)}`).join(', ')}. Start-up, not part of the walk.</p>}
      {run.notes?.length ? (
        <details className="suit-notes"><summary>What this run simulates (motion's notes)</summary><ul>{run.notes.map((n, i) => <li key={i}>{n}</li>)}</ul></details>
      ) : <p className="muted suit-caveat">This motion service does not say what the run simulates (no notes yet): read the values as a screen.</p>}
      <p className="muted suit-caveat">The pressure screen is a literature range to catch obviously bad fits, not a comfort verdict.</p>
    </div>
  );
}
