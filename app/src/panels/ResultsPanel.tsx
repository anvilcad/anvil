import { useEffect, useRef, useState } from 'react';
import { useStore, selectStudy, solveStudy, deleteStudy } from '../state/store';
import { cssGradient, viridis } from '../lib/colormap';
import { fmtNum, fmtUnit } from '../lib/format';
import { Icon } from './Icon';
import type { Check } from '../rpc/types';

/**
 * Drawn only from the results document: scalars become value cards, fields
 * become a heatmap with legend and time scrubber, checks become badges. No
 * part of this knows what the quantities mean.
 */
export function ResultsPanel() {
  const studies = useStore((s) => s.studies);
  const active = useStore((s) => s.activeStudy);
  const result = useStore((s) => s.result);
  const study = useStore((s) => s.study);
  const progress = useStore((s) => (active ? s.progress[active] : undefined));
  const fields = useStore((s) => s.fields);
  const activeField = useStore((s) => s.activeField);
  const showResult = useStore((s) => s.showResult);
  const stale = studies.find((s) => s.id === active)?.stale;

  const sketching = useStore((s) => !!s.sketch);
  const [expanded, setExpanded] = useState(false);
  const [confirmDel, setConfirmDel] = useState(false);
  if (!studies.length || sketching) return null;
  const failing = result ? result.checks.filter((c) => c.status === 'fail') : [];
  const flagged = !!result && (result.status !== 'ok' || failing.length > 0);
  const field = activeField ? fields[activeField] : null;

  const errText = result?.error ? (typeof result.error === 'string' ? result.error : `${result.error.message ?? 'unknown error'}${result.error.kind ? ` (${result.error.kind})` : ''}`) : '';
  const notRun = result ? result.checks.filter((c) => c.status === 'not_run').length : 0;
  const status = !result ? null
    : result.status === 'error' ? { tone: 'fail', text: `Solve failed${errText ? `: ${errText}` : ''}` }
    : failing.length ? { tone: 'fail', text: `Failed: ${failing.map((c) => c.name).join(', ')}` }
    : notRun ? { tone: 'warn', text: `${notRun} ${notRun === 1 ? 'check' : 'checks'} not run` }
    : { tone: 'pass', text: 'All checks passed' };
  const scalars = Object.entries(result?.scalars ?? {});

  return (
    <section className={`results ${flagged ? 'is-flagged' : ''} ${expanded ? 'is-expanded' : ''}`} aria-label="Results">
      <div className="results-row">
        <label className="study-pick">
          <span className="sr-only">Study</span>
          <select value={active ?? ''} onChange={(e) => void selectStudy(e.target.value)}>
            {studies.map((s) => <option key={s.id} value={s.id}>{s.id}</option>)}
          </select>
        </label>
        {active && (confirmDel
          ? <span className="confirm-del"><button className="ghost-btn danger is-armed" onClick={() => { setConfirmDel(false); void deleteStudy(active); }}>Delete {active} and its results</button><button className="ghost-btn" onClick={() => setConfirmDel(false)}>Keep</button></span>
          : <button className="icon-btn" aria-label={`Delete study ${active}`} title="Delete study" onClick={() => setConfirmDel(true)}><Icon name="trash" size={15} /></button>)}
        {status && (
          <button className={`status-pill tone-${status.tone}`} aria-expanded={expanded} onClick={() => setExpanded(!expanded)}
            title={flagged ? 'Treat these numbers as unverified. Click for details.' : 'Show checks and values'}>
            {status.text}
          </button>
        )}
        {progress && <div className="progress" role="progressbar" aria-valuenow={Math.round(progress.fraction * 100)}><span style={{ width: `${progress.fraction * 100}%` }} /></div>}
        {!result && !progress && <span className="results-hint">Not solved yet</span>}
        {field && !progress && (
          <>
            {Object.keys(fields).length > 1 && (
              <select aria-label="Field shown" value={activeField!} onChange={(e) => useStore.setState({ activeField: e.target.value })}>
                {Object.keys(fields).map((f) => <option key={f}>{f}</option>)}
              </select>
            )}
            <Legend name={field.name} unit={field.info.unit} range={field.info.range} flagged={flagged} components={field.blob.components} />
            {field.info.times.length > 1 && <Scrubber times={field.info.times} />}
          </>
        )}
        {!field && scalars.length > 0 && !progress && (
          <span className="results-hint">{scalars.slice(0, 3).map(([k, v]) => `${k} ${fmtNum(v.value)} ${fmtUnit(v.unit)}`).join('   ')}</span>
        )}
        <div className="results-actions">
          {result && Object.keys(fields).length > 0 && (
            <button className="icon-btn" aria-pressed={showResult} aria-label={showResult ? 'Hide result on model' : 'Show result on model'} title={showResult ? 'Hide result on model' : 'Show result on model'} onClick={() => useStore.setState({ showResult: !showResult })}><Icon name="eye" size={16} /></button>
          )}
          {result && <button className="icon-btn" aria-label={expanded ? 'Collapse' : 'Details'} title={expanded ? 'Collapse' : 'Checks and values'} onClick={() => setExpanded(!expanded)}><Icon name={expanded ? 'chevronDown' : 'chevronUp'} size={16} /></button>}
          <button className="solid-btn" disabled={!!progress || !active} onClick={() => active && void solveStudy(active)}>
            {progress ? `${Math.round(progress.fraction * 100)}%` : result ? 'Solve again' : 'Solve'}
          </button>
        </div>
      </div>
      {stale && <p className="results-line stale">The model changed since this was solved. Solve again to update it.</p>}
      {expanded && result && (
        <div className="results-more">
          {study?.question && <p className="study-q">{study.question}</p>}
          {flagged && (
            <div className="flag" role="alert">
              <strong>{result.status === 'error' ? 'Solve failed' : `${failing.length} ${failing.length === 1 ? 'check' : 'checks'} failed`}</strong>
              <span>{result.status === 'error' ? (errText || 'no error detail from the engine') : failing.map((c) => `${c.name}${c.detail ? `: ${c.detail}` : ''}`).join(' · ')}</span>
              <span className="flag-note">Treat these numbers as unverified.</span>
            </div>
          )}
          {(result.warnings ?? []).map((w, i) => <p key={i} className="results-line warn-line">{w}</p>)}
          <div className="checks" aria-label="Checks">{result.checks.map((c) => <CheckBadge key={c.name} c={c} />)}</div>
          {scalars.length > 0 && (
            <div className="scalars">
              {scalars.map(([k, v]) => (
                <div key={k} className={`scalar ${flagged ? 'is-flagged' : ''}`}>
                  <span className="scalar-name">{k}</span>
                  <span className="scalar-val">{fmtNum(v.value)}<small>{fmtUnit(v.unit)}</small></span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function CheckBadge({ c }: { c: Check }) {
  const cls = c.status === 'pass' ? 'pass' : c.status === 'fail' ? 'fail' : c.status === 'warn' ? 'warn' : 'other';
  return (
    <span className={`badge badge-${cls}`} title={c.detail ?? ''}>
      <span className="badge-dot" aria-hidden />{c.name}<span className="sr-only"> {c.status}</span>
      {cls !== 'pass' && cls !== 'fail' && <em>{c.status === 'not_run' ? 'not run' : c.status}</em>}
    </span>
  );
}

function Legend({ name, unit, range, flagged, components }: { name: string; unit: string; range: [number, number]; flagged: boolean; components: number }) {
  const ticks = [0, 0.5, 1];
  return (
    <figure className="legend">
      <figcaption><span className="legend-q">{components === 3 ? `|${name}|` : name}</span> <span className="legend-u">{fmtUnit(unit) || 'dimensionless'}</span></figcaption>
      <div className={`legend-bar ${flagged ? 'is-flagged' : ''}`} style={{ background: cssGradient() }} />
      <div className="legend-ticks">
        {ticks.map((t) => <span key={t} style={{ left: `${t * 100}%` }}>{fmtNum(range[0] + t * (range[1] - range[0]), 3)}</span>)}
      </div>
    </figure>
  );
}

function Scrubber({ times }: { times: number[] }) {
  const idx = useStore((s) => s.timeIndex);
  const [playing, setPlaying] = useState(false);
  const raf = useRef<number | null>(null);
  useEffect(() => {
    if (!playing) return;
    let last = performance.now();
    const tick = (now: number) => {
      if (now - last > 90) {
        last = now;
        const i = useStore.getState().timeIndex;
        if (i >= times.length - 1) { setPlaying(false); return; }
        useStore.setState({ timeIndex: i + 1 });
      }
      raf.current = requestAnimationFrame(tick);
    };
    raf.current = requestAnimationFrame(tick);
    return () => { if (raf.current) cancelAnimationFrame(raf.current); };
  }, [playing, times.length]);
  return (
    <div className="scrubber">
      <button className="icon-btn" aria-label={playing ? 'Pause' : 'Play'} onClick={() => { if (!playing && idx >= times.length - 1) useStore.setState({ timeIndex: 0 }); setPlaying(!playing); }}>
        <Icon name={playing ? 'pause' : 'play'} size={16} />
      </button>
      <input type="range" min={0} max={times.length - 1} value={idx} aria-label="Time" onChange={(e) => { setPlaying(false); useStore.setState({ timeIndex: Number(e.target.value) }); }} />
      <output className="scrub-time">t = {fmtNum(times[idx])} s</output>
    </div>
  );
}

export { viridis };
