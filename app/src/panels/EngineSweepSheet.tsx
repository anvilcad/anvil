import { useEffect, useMemo, useState } from 'react';
import { useStore } from '../state/store';
import { useEngineSweep, sweepParams, sweepValues, sweepPoints, sweepEstimate, startEngineSweep, cancelEngineSweep, lastSolveSeconds } from '../state/engineSweep';
import { SweepView } from './SweepView';

/** Sweep an engine study over one parameter (CONTRACT 56): what to vary, how many points and about how long, then the table. */
// rendered at the app level, beside the Export sheet: inside the results bar the scrim was boxed into the bar
export function EngineSweepSheet() {
  const sw = useEngineSweep();
  const studyId = useStore((s) => s.activeStudy) ?? '';
  const project = useStore((s) => s.project);
  const study = useStore((s) => s.study);
  const params = useMemo(() => sweepParams(project, study?.id === studyId ? study : null), [project, study, studyId]);
  const [name, setName] = useState('');
  const [mode, setMode] = useState<'range' | 'list'>('range');
  const [from, setFrom] = useState(''), [to, setTo] = useState(''), [steps, setSteps] = useState('5'), [list, setList] = useState('');
  const p = params.find((x) => x.name === name) ?? params[0];
  useEffect(() => { if (p && p.name !== name) { setName(p.name); setFrom(String(p.num * 0.5)); setTo(String(p.num * 1.5)); } }, [p?.name]);
  useEffect(() => {
    if (!sw.open) return;
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape' && !sw.running) useEngineSweep.setState({ open: false }); };
    window.addEventListener('keydown', h, true); return () => window.removeEventListener('keydown', h, true);
  }, [sw.open, sw.running]);
  if (!sw.open || !studyId) return null;
  const values = p ? sweepValues(mode === 'range' ? { mode, from: Number(from), to: Number(to), steps: Number(steps) } : { mode, text: list }, p.unit) : [];
  const count = values.length ? sweepPoints(p!.name, values).length : 0;
  const last = lastSolveSeconds();
  const est = sweepEstimate(count, last);
  const ok = !!p && values.length > 0 && (mode === 'list' || (Number.isFinite(Number(from)) && Number.isFinite(Number(to)) && Number(from) !== Number(to)));
  return (
    <div className="keysheet-scrim" onPointerDown={(e) => { if (e.target === e.currentTarget && !sw.running) useEngineSweep.setState({ open: false }); }}>
      <section className="keysheet export-sheet esweep" role="dialog" aria-label={`Sweep ${studyId}`}>
        <header className="keysheet-head"><b>Sweep {studyId}</b><button className="icon-btn" aria-label="Close" disabled={!!sw.running} onClick={() => useEngineSweep.setState({ open: false })}>×</button></header>
        {!params.length && <p className="muted">This study and project have no plain-number parameters to vary. Add one under Sizes, or give the study a parameter.</p>}
        {params.length > 0 && (
          <>
            <div className="cond-row">
              <select value={p?.name} onChange={(e) => setName(e.target.value)} aria-label="Parameter to vary">
                {params.map((x) => <option key={x.name} value={x.name}>{x.name} (now {x.value}{x.from === 'study' ? ', in the study' : ''})</option>)}
              </select>
              <span className="seg seg-sm" role="group" aria-label="How to give the values">
                <button className={mode === 'range' ? 'is-on' : ''} onClick={() => setMode('range')}>from–to</button>
                <button className={mode === 'list' ? 'is-on' : ''} onClick={() => setMode('list')}>a list</button>
              </span>
            </div>
            {mode === 'range' ? (
              <div className="cond-row">
                <input className="cond-num" inputMode="decimal" value={from} aria-label="From" onChange={(e) => setFrom(e.target.value)} /><span className="muted">to</span>
                <input className="cond-num" inputMode="decimal" value={to} aria-label="To" onChange={(e) => setTo(e.target.value)} /><span className="muted">{p?.unit}, in</span>
                <input className="cond-num" inputMode="numeric" value={steps} aria-label="Steps" onChange={(e) => setSteps(e.target.value)} /><span className="muted">steps</span>
              </div>
            ) : (
              <div className="cond-row"><input value={list} placeholder={`e.g. ${p?.num}, ${p ? Number((p.num * 1.2).toPrecision(3)) : ''}`} aria-label="Values" onChange={(e) => setList(e.target.value)} style={{ flex: 1 }} /><span className="muted">{p?.unit}</span></div>
            )}
            <p className="muted">
              {count ? `${count} solves: the study as it is, then ${values.join(', ')}. ` : ''}
              {est !== null ? (est < 1 ? 'Under a second in all (each solve takes a moment). ' : `About ${est < 120 ? `${Math.round(est)} s` : `${Math.round(est / 60)} min`} one after another (the last solve took ${last! < 10 ? last!.toFixed(1) : Math.round(last!)} s); the engine runs several at once when memory allows.`) : 'No solve of this study yet to time it by.'}
            </p>
            <div className="cond-row">
              {sw.running ? <button className="ghost-btn danger" onClick={() => void cancelEngineSweep()}>Stop the sweep</button>
                : <button className="solid-btn" disabled={!ok} onClick={() => void startEngineSweep(studyId, p!.name, values)}>Sweep</button>}
            </div>
          </>
        )}
        {sw.running && (
          <>
            <div className="progress" role="progressbar" aria-valuenow={Math.round((sw.running.done / Math.max(1, sw.running.total)) * 100)}><span style={{ width: `${(sw.running.done / Math.max(1, sw.running.total)) * 100}%` }} /></div>
            <p className="muted">{sw.running.done} of {sw.running.total} solved{sw.running.runningNow ? `, ${sw.running.runningNow} running` : ''}{sw.running.last ? `; last: ${sw.running.last}` : ''}</p>
          </>
        )}
        {sw.error && <p className="asm-warn">{sw.error}</p>}
        {sw.model && (
          <>
            <p className="muted">{sw.model.points.length} solves{sw.finishedIn ? ` in ${sw.finishedIn.toFixed(1)} s` : ''}{sw.model.status !== 'ok' ? ` (${sw.model.status})` : ''}. Hollow red points failed a check: they are not to be trusted.{sw.model.points.some((x) => x.convergence === 'inherited') ? ' "inherited" points were not mesh-checked themselves: they lean on a checked neighbour.' : ''}</p>
            <SweepView model={sw.model} />
          </>
        )}
      </section>
    </div>
  );
}
