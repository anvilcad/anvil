import { useMemo } from 'react';
import { useMotion, seekRun, type MotionCheck } from '../state/motion';
import { clearances, bandEvents, cuffReading, misalignments, skinPressures, cutAt, PRESSURE_SCREEN, BAND_WORDS, CLEARANCE, type Band } from '../state/suit';
import { fmtNum } from '../lib/format';
import { useHeatmap, requestHeatmap, clearHeatmap, heatShown, gapColor, pressureColor, currentScale } from '../state/heatmap';
import { PRESSURE_SCREEN as SCREEN } from '../state/suit';

// manager-18 saw the squat's check say 61/68 mm deep while this table said -54/-76 mm: they are different measures.
// The words below say which is which; motion's own definitions (asked of e2) replace them when its notes carry them.
const CLEARANCE_MEANING = 'Gap: the smallest signed distance from the part (its mesh vertices plus 1500 surface samples) to the thigh and shank skin, sampled at 20 Hz; minus means inside the skin (motion 97d6416). The interference check samples 400 contact points at 500 Hz after settling and reports depth into the tissue, so its numbers differ from this column. The run notes carry both definitions.';
const BAND_CLASS: Record<Band, string> = { interference: 'band-bad', touching: 'band-warn', clear: 'band-ok' };
const mm = (m: number) => `${m >= 0 ? '+' : ''}${fmtNum(m * 1000, 2)} mm`;

/** How the suit sits on the body during a run (CR-motion-4 M3): clearance per part coloured by band, the cuff's force
 *  against the discomfort screen, misalignment, and band changes. Shown only when the run streams suit series. */
export function SuitOverlay() {
  const run = useMotion((s) => s.run);
  const settle = run?.settle_s ?? 0;
  const interference = (() => {
    const c = run?.checks.find((x) => x.name === 'suit_interference' && x.status === 'fail') as (MotionCheck & { parts?: { t?: number }[] }) | undefined;
    if (!c) return null;
    const ts = (c.parts ?? []).map((p) => p.t).filter((t): t is number => typeof t === 'number');
    return { detail: c.detail, from: ts.length ? Math.min(...ts) : 0 };
  })();
  // after a block the values are rattle: extremes freeze at its time, and the values now are greyed (manager-18)
  const until = interference ? interference.from : Infinity;
  const blocked = !!interference && !!run && run.t > until;
  const ext = useMemo(() => (run ? cutAt(run.values, until) : {}), [run?.values, until]); // eslint-disable-line react-hooks/exhaustive-deps
  const parts = useMemo(() => {
    if (!run) return [];
    const now = clearances(run.series, run.values, run.t, settle), lim = clearances(run.series, ext, run.t, settle);
    return now.map((c, i) => ({ ...lim[i], now: c.now, band: c.band }));
  }, [run, settle, ext]);
  const units = run ? Object.fromEntries(run.series.map((x) => [x.name, x.unit])) : {};
  const cuff = run ? (() => { const n = cuffReading(run.values, run.t, units, settle), l = cuffReading(ext, run.t, units, settle); return n && { ...n, peakPressure: l?.peakPressure }; })() : null;
  const mis = run ? (() => { const n = misalignments(run.series, run.values, run.t, settle), l = misalignments(run.series, ext, run.t, settle); return n.map((m, i) => ({ ...m, peakMm: l[i]?.peakMm, peakT: l[i]?.peakT })); })() : [];
  const skin = run ? (() => { const n = skinPressures(run.series, run.values, run.t, settle), l = skinPressures(run.series, ext, run.t, settle); return n.map((k, i) => ({ ...k, peakPa: l.find((x) => x.part === k.part)?.peakPa, peakT: l.find((x) => x.part === k.part)?.peakT })); })() : [];
  const seekable = (text: string, t: number) => <button className="link" title="Go to that moment" disabled={run?.state === 'running'} onClick={() => void seekRun(t)}>{text}</button>;
  const events = useMemo(() => (run ? run.series.filter((s) => s.name.startsWith(CLEARANCE)).flatMap((s) => bandEvents(s.name.slice(CLEARANCE.length), run.values[s.name])).sort((a, b) => a.t - b.t) : []), [run?.values, run?.series]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!run || (!parts.length && !cuff && !mis.length && !skin.length && !interference)) return null;
  const p = cuff?.pressure, scale = PRESSURE_SCREEN.hi * 1.15;
  return (
    <div className={`suit-overlay${blocked ? ' is-blocked' : ''}`} aria-label="The suit on the body">
      <h3>The suit on the body</h3>
      {interference && run.t >= interference.from && (
        // motion f4b89cd: suit_interference fails when a part goes deeper than the tissue under it after settling.
        // Checks arrive with motion.done, so on a replay the line appears from the moment it happened, not from t = 0.
        <p className="asm-warn suit-interference" role="alert" title="Depth into the tissue at the contact points, the check's own measure; not the gap column below"><b>suit_interference FAILED</b>{interference.detail ? `: ${interference.detail}` : ''} <span className="muted">(depth at contact points, not the gap below)</span></p>
      )}
      {interference && run.t >= interference.from && <p className="muted suit-blocked-note">After the suit was blocked (from {fmtNum(interference.from, 3)} s) the values now are not meaningful: the parts rattle between samples. Smallest gaps and peaks stop at the block.</p>}
      {parts.length > 0 && (
        <table className="suit-clear" title={CLEARANCE_MEANING}><caption>Gap to the skin (minus: inside it)</caption><thead><tr><th>part</th><th>now</th><th>smallest so far{settle ? ` (after ${fmtNum(settle, 2)} s settling)` : ''}</th></tr></thead>
          <tbody>{parts.map((c) => (
            <tr key={c.part}>
              <td>{c.part}</td>
              <td className={c.band ? BAND_CLASS[c.band] : ''} title={c.band ? BAND_WORDS[c.band] : 'no value yet'}>{c.now !== undefined ? mm(c.now) : '–'}</td>
              <td className={c.minBand ? BAND_CLASS[c.minBand] : ''}>{c.min !== undefined ? <button className="link" title="Go to that moment" disabled={run.state === 'running'} onClick={() => void seekRun(c.minT!)}>{mm(c.min)} at {fmtNum(c.minT!, 3)} s</button> : '–'}</td>
            </tr>))}</tbody>
        </table>
      )}
      {skin.map((k) => (
        // the discomfort screen applies to local skin pressure, not to the strap's mean (e2, fa17f75)
        <div key={k.part} className="suit-cuff">
          <div className="suit-gauge" role="meter" aria-label={`Skin pressure under ${k.part}`} aria-valuenow={k.pa ?? 0} aria-valuemax={scale} title={PRESSURE_SCREEN.source}>
            <span className={`suit-gauge-fill ${k.pa !== undefined && k.pa >= PRESSURE_SCREEN.lo ? 'band-bad' : 'band-ok'}`} style={{ width: `${Math.min(100, ((k.pa ?? 0) / scale) * 100)}%` }} />
            <span className="suit-gauge-screen" style={{ left: `${(PRESSURE_SCREEN.lo / scale) * 100}%`, width: `${((PRESSURE_SCREEN.hi - PRESSURE_SCREEN.lo) / scale) * 100}%` }} />
          </div>
          <p className="suit-cuff-text">Skin pressure under {k.part}, peak spot: {k.pa !== undefined ? `${fmtNum(k.pa / 1000, 2)} kPa` : '–'}{k.peakPa !== undefined ? <> (highest {seekable(`${fmtNum(k.peakPa / 1000, 2)} kPa at ${fmtNum(k.peakT!, 3)} s`, k.peakT!)})</> : null}, against the 16-34 kPa sustained-discomfort range.</p>
        </div>
      ))}
      {cuff && <p className="suit-cuff-text muted">Strap load, mean over the pad: {p !== undefined ? `${fmtNum(p / 1000, 2)} kPa` : '–'}; force {cuff.force !== undefined ? `${fmtNum(cuff.force, 3)} N` : '–'}{cuff.radial !== undefined ? ` (${fmtNum(cuff.radial, 3)} N radial)` : ''}, torque {cuff.torque !== undefined ? `${fmtNum(cuff.torque, 2)} N·m` : '–'}.</p>}
      {mis.length > 0 && <p className="suit-mis">Misalignment with the knee: {mis.map((m, i) => <span key={m.part}>{i ? ', ' : ''}{m.part} {m.mm !== undefined ? `${fmtNum(m.mm, 2)} mm` : '–'}{m.peakMm !== undefined && m.peakT !== undefined ? <> (peak {seekable(`${fmtNum(m.peakMm, 2)} mm at ${fmtNum(m.peakT, 3)} s`, m.peakT)})</> : null}</span>)}.</p>}
      <HeatControls />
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

const grad = (f: (x: number) => [number, number, number], lo: number, hi: number) =>
  `linear-gradient(90deg, ${Array.from({ length: 11 }, (_, i) => { const [r, g, b] = f(lo + ((hi - lo) * i) / 10); return `rgb(${Math.round(r * 255)} ${Math.round(g * 255)} ${Math.round(b * 255)}) ${i * 10}%`; }).join(', ')})`;

/** "Heat map at this moment" (motion run.heatmap): one frame, on request; clears when the cursor moves or a run plays. */
function HeatControls() {
  const run = useMotion((s) => s.run);
  const features = useMotion((s) => s.features);
  const h = useHeatmap();
  if (!run || !features.includes('wearer.heatmap')) return null;
  const can = run.state === 'done' || run.state === 'paused';
  const shown = heatShown(h, run);
  return (
    <div className="suit-heat">
      <div className="cond-row">
        <span className="muted">Heat map at this moment:</span>
        {(['gap', 'pressure'] as const).map((q) => (
          <button key={q} className={`ghost-btn${shown && h.quantity === q ? ' is-on' : ''}`} disabled={!can || h.busy}
            title={can ? `Colour the skin and the suit by the ${q === 'gap' ? 'gap to each other' : 'contact pressure'} at ${fmtNum(run.t, 3)} s` : 'Pause the run, or let it finish, first'}
            onClick={() => void requestHeatmap(q)}>{q === 'gap' ? 'gap' : 'pressure'}</button>
        ))}
        {shown && <button className="link" onClick={() => clearHeatmap()}>clear</button>}
      </div>
      {shown && <label className="live-toggle" title="Off: the fixed scale, so frames compare. On: the scale fits this frame's values, to find where contact is."><input type="checkbox" checked={h.fit} onChange={(e) => useHeatmap.setState({ fit: e.target.checked })} /> Fit to this frame</label>}
      {shown && h.quantity === 'gap' && (() => { const mm = currentScale(h).gapM * 1000; return (
        <div className="suit-legend"><span className="suit-legend-bar" style={{ background: grad((x) => gapColor(x / 1000, mm / 1000), -mm, mm) }} />
          <span className="suit-legend-ticks"><span>-{fmtNum(mm, 2)} mm (inside)</span><span>0</span><span>+{fmtNum(mm, 2)} mm</span></span></div>); })()}
      {shown && h.quantity === 'pressure' && (() => { const top = currentScale(h).pressurePa; const lo = Math.min(1, SCREEN.lo / top), hi = Math.min(1, SCREEN.hi / top); return (
        <div className="suit-legend"><span className="suit-legend-bar" style={{ background: grad((x) => pressureColor(x, top), 0, top), position: 'relative' }}>
            {lo < 1 && <span className="suit-legend-band" title="16-34 kPa sustained-discomfort range" style={{ left: `${lo * 100}%`, width: `${(hi - lo) * 100}%` }} />}</span>
          <span className="suit-legend-ticks"><span>0</span><span>{fmtNum(top / 2000, 2)} kPa</span><span>{fmtNum(top / 1000, 2)} kPa{h.fit ? '' : ' and up'}</span></span>
          {lo >= 1 && <span className="suit-legend-ticks muted"><span>the 16-34 kPa range is above this frame's highest</span></span>}</div>); })()}
      {shown && <p className="muted suit-heat-note">At {fmtNum(h.t!, 3)} s{h.ms !== undefined ? `, ${Math.round(h.ms)} ms` : ''}. Where the suit is in the skin, the skin shows the same depth and pressure as the suit point pressing there; elsewhere, its distance to the nearest suit point. Moving the cursor clears it.</p>}
    </div>
  );
}
