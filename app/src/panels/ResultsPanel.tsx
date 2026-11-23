import { useEffect, useRef, useState } from 'react';
import { useStore, selectStudy, solveStudy } from '../state/store';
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

  if (!studies.length) return null;
  const failing = result ? result.checks.filter((c) => c.status === 'fail') : [];
  const flagged = !!result && (result.status !== 'ok' || failing.length > 0);
  const field = activeField ? fields[activeField] : null;

  return (
    <section className={`results ${flagged ? 'is-flagged' : ''}`} aria-label="Results">
      <div className="results-top">
        <label className="study-pick">
          <span className="sr-only">Study</span>
          <select value={active ?? ''} onChange={(e) => void selectStudy(e.target.value)}>
            {studies.map((s) => <option key={s.id} value={s.id}>{s.id}</option>)}
          </select>
        </label>
        {study?.question && <p className="study-q" title={study.question}>{study.question}</p>}
        <div className="results-actions">
          {result && Object.keys(fields).length > 0 && (
            <button className={`ghost-btn ${showResult ? 'is-on' : ''}`} aria-pressed={showResult} onClick={() => useStore.setState({ showResult: !showResult })}><Icon name="eye" size={14} />{showResult ? 'Hide result' : 'Show result'}</button>
          )}
          <button className="solid-btn" disabled={!!progress || !active} onClick={() => active && void solveStudy(active)}>
            {progress ? `Solving ${Math.round(progress.fraction * 100)}%` : result ? 'Solve again' : 'Solve'}
          </button>
        </div>
      </div>
      {progress && <div className="progress" role="progressbar" aria-valuenow={Math.round(progress.fraction * 100)}><span style={{ width: `${progress.fraction * 100}%` }} /><em>{progress.message}</em></div>}

      {result && (
        <>
          {flagged && (
            <div className="flag" role="alert">
              <strong>{result.status === 'error' ? 'Solve failed' : `${failing.length} ${failing.length === 1 ? 'check' : 'checks'} failed`}</strong>
              <span>{result.status === 'error' ? (result.error ?? 'see engine log') : failing.map((c) => `${c.name}${c.detail ? `: ${c.detail}` : ''}`).join(' · ')}</span>
              <span className="flag-note">Treat these numbers as unverified.</span>
            </div>
          )}
          {stale && <div className="stale">The model changed since this was solved. Solve again to update it.</div>}
          <div className="results-body">
            <div className="checks" aria-label="Checks">
              {result.checks.map((c) => <CheckBadge key={c.name} c={c} />)}
            </div>
            <div className="scalars">
              {Object.entries(result.scalars ?? {}).map(([k, v]) => (
                <div key={k} className={`scalar ${flagged ? 'is-flagged' : ''}`}>
                  <span className="scalar-name">{k}</span>
                  <span className="scalar-val">{fmtNum(v.value)}<small>{fmtUnit(v.unit)}</small></span>
                </div>
              ))}
            </div>
            {field && (
              <div className="fieldbox">
                {Object.keys(fields).length > 1 && (
                  <select aria-label="Field shown" value={activeField!} onChange={(e) => useStore.setState({ activeField: e.target.value })}>
                    {Object.keys(fields).map((f) => <option key={f}>{f}</option>)}
                  </select>
                )}
                <Legend name={field.name} unit={field.info.unit} range={field.info.range} flagged={flagged} components={field.blob.components} />
                {field.info.times.length > 1 && <Scrubber times={field.info.times} />}
              </div>
            )}
          </div>
        </>
      )}
      {!result && !progress && <p className="empty">Not solved yet.</p>}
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
  const ticks = [0, 0.25, 0.5, 0.75, 1];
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
