import { useEffect, useRef, useState, Suspense } from 'react';
import { lazyPart } from '../lib/lazyPart';
import { startRun } from './AskBox';
import { word, useMode } from '../lib/words';
import { useExplain } from '../state/explain';
import { checksOutdated } from '../state/store';
import { useEngineSweep } from '../state/engineSweep';
import { useStore, selectStudy, solveStudy, cancelSolve, deleteStudy, setSection, fetchSection, clearProbes, backToModelResult, parentStudy, type SectionState } from '../state/store';
import type { PlotSeries } from './Plot';
import { ResourcesSection } from './Resources';
import { FieldPicker, ModePicker, ModesSection, CouplingSection } from './ModalView';
import { isModes, isComplexScalar, scalarText, whatIfText } from '../lib/results';
const Plot = lazyPart(() => import('./Plot').then((m) => ({ default: m.Plot })), 'Plot');
import { rangeText } from './sweepText';
const Sensitivity = lazyPart(() => import('./Sensitivity').then((m) => ({ default: m.Sensitivity })), 'Sensitivity');
import { probeValue, autoDeformScale } from '../viewport/resultMath';
import type { FieldBlob } from '../lib/fieldBlob';
import { cssGradient, viridis, cyclic } from '../lib/colormap';
import { fmtNum, fmtUnit, fmtTime, wantsLogTime } from '../lib/format';
import { Icon } from './Icon';
import type { Check } from '../rpc/types';

/**
 * Drawn only from the results document: scalars become value cards, fields
 * become a heatmap with legend and time scrubber, checks become badges. No
 * part of this knows what the quantities mean.
 */
export function ResultsPanel() {
  useMode((s) => s.mode);
  const studies = useStore((s) => s.studies);
  const active = useStore((s) => s.activeStudy);
  const result = useStore((s) => s.result);
  const invalid = useStore((s) => s.invalid);
  const study = useStore((s) => s.study);
  const progress = useStore((s) => (active ? s.progress[active] : undefined));
  const fields = useStore((s) => s.fields);
  const activeField = useStore((s) => s.activeField);
  const showResult = useStore((s) => s.showResult);
  const stale = studies.find((s) => s.id === active)?.stale;

  const sketching = useStore((s) => !!s.sketch);
  const expanded = useStore((s) => s.resultsDrawer);
  const setExpanded = (v: boolean) => useStore.setState({ resultsDrawer: v, ...(v ? { askDrawer: false } : {}) });
  const [confirmDel, setConfirmDel] = useState(false);
  const outdated = useStore((s) => checksOutdated(s.result, s.engineChecksVersion));
  if (!studies.length || sketching) return null;
  const failing = result ? result.checks.filter((c) => c.status === 'fail') : [];
  const flagged = !!result && (result.status !== 'ok' || failing.length > 0);
  const field = activeField ? fields[activeField] : null;

  const errText = result?.error ? (typeof result.error === 'string' ? result.error : `${result.error.message ?? 'unknown error'}${result.error.kind ? ` (${result.error.kind})` : ''}`) : '';
  const notRunChecks = result ? result.checks.filter((c) => c.status === 'not_run') : [];
  const notRun = notRunChecks.length;
  const warned = result ? result.checks.filter((c) => c.status === 'warn') : [];
  // Only an all-pass result may say "passed": warn and not_run are named, never folded into a pass.
  const status0 = !result ? null
    : result.status === 'error' ? { tone: 'fail', text: `Solve failed${errText ? `: ${errText}` : ''}` }
    : failing.length ? { tone: 'fail', text: `Failed: ${namesText(failing)}` }
    : warned.length ? { tone: 'warn', text: `Warning: ${namesText(warned)}${notRun ? `; not run: ${namesText(notRunChecks)}` : ''}` }
    : notRun ? { tone: 'warn', text: `Not run: ${namesText(notRunChecks)}` }
    : result.checks.length ? { tone: 'pass', text: passText(result.checks.map((c) => c.name)) }
    : { tone: 'warn', text: 'No checks ran' };
  // older check rules (manager, after 6a8afee): a pass from them is not trusted; a failure is still worth showing
  const status = status0 && outdated
    ? (status0.tone === 'fail' ? { ...status0, text: `${status0.text} (checked by an older engine version; solve again)` } : { tone: 'warn', text: 'Checked by an older engine version: solve again to refresh' })
    : status0;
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
        {result?.what_if && (
          <span className="whatif-chip" title="A what-if solve: the study was solved with these parameter values on a copy. Nothing in the model changed.">
            what if {whatIfText(result.overrides) || 'overrides'}
            {!!result.overridden_locks?.length && <span className="whatif-locked" title="These parameters are locked in the model; a what-if may vary them because it changes nothing">(locked: {result.overridden_locks.join(', ')})</span>}
            <button className="link" onClick={() => void backToModelResult()}>back to the model's result</button>
          </span>
        )}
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
        {/* what the engine is doing, with its heartbeat (041aaf1: ", 3:40 elapsed" every 45 s): a bar that sits
            still through a long factorisation otherwise reads as frozen */}
        {progress?.message && <span className="results-hint solve-phase" role="status">{progress.message}</span>}
        {progress && active && <button className="ghost-btn danger solve-cancel" onClick={() => void cancelSolve(active)} title="Stop this solve; the last finished result stays">Cancel</button>}
        {!result && !progress && <span className="results-hint">{word('notSolved')}</span>}
        {field && !progress && (
          <>
            <FieldPicker fields={fields} active={activeField!} />
            <Legend name={field.name} unit={isModes(field.info) ? 'relative' : field.info.unit} range={field.info.range} flagged={flagged} components={field.blob.components} cyclic={!!field.derived} />
            {isModes(field.info) ? <ModePicker field={field} /> : field.info.times.length > 1 ? <Scrubber times={field.info.times} /> : <span className="results-fill" />}
            <ReadingTools blob={field.blob} unit={field.info.unit} />
          </>
        )}
        {!field && scalars.length > 0 && !progress && (
          <span className="results-hint">{scalars.slice(0, 3).map(([k, v]) => `${k} ${scalarText(v)}`).join('   ')}</span>
        )}
        <div className="results-actions">
          {result && Object.keys(fields).length > 0 && (
            <button className="icon-btn" aria-pressed={showResult} aria-label={showResult ? 'Hide result on model' : 'Show result on model'} title={showResult ? 'Hide result on model' : 'Show result on model'} onClick={() => useStore.setState({ showResult: !showResult })}><Icon name="eye" size={16} /></button>
          )}
          {result && <button className="icon-btn" aria-label={expanded ? 'Collapse' : 'Details'} title={expanded ? 'Close details' : 'Checks, values and plots'} onClick={() => setExpanded(!expanded)}><Icon name={expanded ? 'close' : 'details'} size={16} /></button>}
          {active && <button className="ghost-btn" disabled={!!progress} onClick={() => useEngineSweep.setState({ open: true })} title="Solve this study for several values of one parameter and compare">Sweep…</button>}
          <button className="solid-btn" disabled={!!progress || !active} onClick={() => active && void solveStudy(active)}>
            {progress ? `${Math.round(progress.fraction * 100)}%` : result ? word('solveAgain') : word('solve')}
          </button>
        </div>
      </div>
      {field && <SectionBar blob={field.blob} />}
      {active && <ExplainLine study={active} />}
      {stale && result && <p className="results-line stale">The model changed since this was solved. Solve again to update it.</p>}
      {invalid && invalid.study === active && (
        <div className="results-invalid" role="alert">
          <b>This check can't run yet:</b>
          <ul>{invalid.errors.map((e, i) => <li key={i}>{e}</li>)}</ul>
          <span className="results-invalid-actions">
            <button className="ghost-btn" onClick={() => { useStore.setState({ invalid: null }); startRun('ask', `The study ${invalid.study} does not validate: ${invalid.errors.join('; ')}. Please fix it, and say in plain words what was wrong.`); }}>Ask the agent to fix it</button>
            <button className="link" onClick={() => useStore.setState({ invalid: null })}>Dismiss</button>
          </span>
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

function Legend({ name, unit, range, flagged, components, cyclic: isCyclic }: { name: string; unit: string; range: [number, number]; flagged: boolean; components: number; cyclic?: boolean }) {
  const ticks = [0, 0.5, 1];
  return (
    <figure className="legend">
      <figcaption><span className="legend-q">{components === 3 ? `|${name}|` : name}</span> <span className="legend-u">{fmtUnit(unit) || 'dimensionless'}</span></figcaption>
      <div className={`legend-bar ${flagged ? 'is-flagged' : ''}`} style={{ background: isCyclic ? cssGradient(24, cyclic) : cssGradient() }} />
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
      <output className="scrub-time" title={`sample ${idx + 1} of ${times.length}`}>t = {fmtTime(times[idx])}</output>
    </div>
  );
}

export { viridis };

/**
 * "All checks passed" only when the checks that verify a solve ran: mesh
 * convergence and a balance. Otherwise name what passed, so one units check
 * is not read as full verification.
 */
/** Check names for the pill: repeats collapse ("interp_range ×3"), one per call site in section 34. */
export function namesText(checks: { name: string }[]): string {
  const n = new Map<string, number>();
  for (const c of checks) n.set(c.name, (n.get(c.name) ?? 0) + 1);
  return [...n].map(([k, v]) => (v > 1 ? `${k} ×${v}` : k)).join(', ');
}

/** The check list with not_run rows of one check folded into one line (6a8afee adds a field_bounds row per field):
 *  "field_bounds: not run on 3 (T, u, c)" with the reasons, each once. Pass, warn and fail rows stay one per row. */
export function checkRows(checks: Check[]): Check[] {
  const out: Check[] = [];
  const folded = new Map<string, Check[]>();
  for (const c of checks) {
    if (c.status !== 'not_run') { out.push(c); continue; }
    if (!folded.has(c.name)) { folded.set(c.name, []); out.push({ name: c.name, status: 'not_run' }); }
    folded.get(c.name)!.push(c);
  }
  return out.map((c) => {
    const g = c.status === 'not_run' && !c.detail && !c.where ? folded.get(c.name) : undefined;
    if (!g) return c;
    if (g.length === 1) return g[0];
    const wheres = g.map((x) => x.where).filter(Boolean);
    const reasons = [...new Set(g.map((x) => x.detail).filter(Boolean))];
    return { name: c.name, status: 'not_run', where: `on ${g.length}${wheres.length ? ` (${wheres.join(', ')})` : ''}`, detail: reasons.join('; ') };
  });
}

export function passText(names: string[]): string {
  const full = names.includes('mesh_convergence') && names.some((n) => n.endsWith('balance'));
  if (full) return 'All checks passed';
  return `${names.length} ${names.length === 1 ? 'check' : 'checks'} passed (${names.join(', ')})`;
}

const PROBE_COLORS = ['#f5b83d', '#ff8a4c', '#9bbcff', '#3fb950', '#e5484d', '#dde2e8'];

function ReadingTools({ blob, unit }: { blob: FieldBlob; unit: string }) {
  const section = useStore((s) => s.section);
  const vv = useStore((s) => s.vectorView);
  const probes = useStore((s) => s.probes.length);
  const toggleSection = () => {
    if (section) { setSection(null); return; }
    const box = axisRange(blob, 'x');
    setSection({ axis: 'x', offset: Number(((box[0] + box[1]) / 2).toFixed(2)), flip: false });
    void fetchSection();
  };
  const setVV = (p: Partial<typeof vv>) => useStore.setState({ vectorView: { ...vv, ...p, scale: p.deform && !vv.scale ? autoDeformScale(blob, unit) : (p.scale ?? vv.scale) } });
  return (
    <span className="reading-tools">
      {probes > 0 && <button className="ghost-btn" onClick={clearProbes} title="Remove all probes">Clear {probes} {probes === 1 ? 'probe' : 'probes'}</button>}
      <button className={`icon-btn ${section ? 'is-on' : ''}`} aria-pressed={!!section} title="Section: cut the model with a plane" aria-label="Section" onClick={toggleSection}><Icon name="section" size={16} /></button>
      {blob.components === 3 && <>
        <button className={`icon-btn ${vv.arrows ? 'is-on' : ''}`} aria-pressed={vv.arrows} title="Show vectors as arrows" aria-label="Arrows" onClick={() => setVV({ arrows: !vv.arrows })}><Icon name="arrows" size={16} /></button>
        <button className={`icon-btn ${vv.deform ? 'is-on' : ''}`} aria-pressed={vv.deform} title="Deformed shape" aria-label="Deformed shape" onClick={() => setVV({ deform: !vv.deform })}><Icon name="deform" size={16} /></button>
        {vv.deform && (
          <label className="deform-scale" title="Displacement scale factor (1 = true scale)">×
            <input type="number" min={0} step="any" value={Number(vv.scale.toPrecision(3))} onChange={(e) => setVV({ scale: Math.max(0, Number(e.target.value) || 0) })} aria-label="Deform scale factor" />
          </label>
        )}
      </>}
    </span>
  );
}

function axisRange(blob: FieldBlob, axis: SectionState['axis']): [number, number] {
  const a = { x: 0, y: 1, z: 2 }[axis];
  let lo = Infinity, hi = -Infinity;
  for (let i = a; i < blob.positions.length; i += 3) { lo = Math.min(lo, blob.positions[i]); hi = Math.max(hi, blob.positions[i]); }
  return [lo * 1000, hi * 1000];
}

let sectionTimer: ReturnType<typeof setTimeout> | null = null;
function requestSectionSoon() { if (sectionTimer) clearTimeout(sectionTimer); sectionTimer = setTimeout(() => void fetchSection(), 350); }

function SectionBar({ blob }: { blob: FieldBlob }) {
  const sec = useStore((s) => s.section);
  const status = useStore((s) => s.sectionStatus);
  if (!sec) return null;
  const [lo, hi] = axisRange(blob, sec.axis);
  const step = Math.max((hi - lo) / 400, 0.01);
  const set = (p: Partial<SectionState>) => {
    const next = { ...sec, ...p };
    if (p.axis && p.axis !== sec.axis) { const r = axisRange(blob, p.axis); next.offset = Number(((r[0] + r[1]) / 2).toFixed(2)); }
    setSection(next); requestSectionSoon();
  };
  return (
    <div className="section-bar">
      <span className="section-label">Section</span>
      <span className="seg" role="group" aria-label="Section axis">
        {(['x', 'y', 'z'] as const).map((a) => <button key={a} className={sec.axis === a ? 'is-on' : ''} onClick={() => set({ axis: a })}>{a.toUpperCase()}</button>)}
      </span>
      <input type="range" min={lo} max={hi} step={step} value={sec.offset} aria-label="Section position" onChange={(e) => set({ offset: Number(e.target.value) })} />
      <output className="scrub-time">{fmtNum(sec.offset, 4)} mm</output>
      <button className="ghost-btn" onClick={() => set({ flip: !sec.flip })}>Flip</button>
      <span className="section-hint">
        {status === 'loading' ? 'Cutting the volume…'
          : status === 'unsupported' ? 'Showing the cut skin only: this engine does not serve interior values yet (study.section).'
          : status === 'error' ? 'The engine could not cut this field.'
          : 'Click the cut to read a value inside.'}
      </span>
    </div>
  );
}

function Plots({ fieldName }: { fieldName?: string }) {
  const [timeAxis, setTimeAxis] = useState<'auto' | 'linear' | 'log'>('auto');
  const probes = useStore((s) => s.probes);
  const fields = useStore((s) => s.fields);
  const sectionBlob = useStore((s) => s.sectionBlob);
  const result = useStore((s) => s.result);
  const timeIndex = useStore((s) => s.timeIndex);
  const field = fieldName ? fields[fieldName] : null;
  const plots: { key: string; title: string; unit: string; series: PlotSeries[]; cursor?: number }[] = [];
  if (field && field.info.times.length > 1) {
    const ps = probes.filter((p) => p.field === field.name);
    const series = ps.flatMap((p, i) => {
      const b = p.source === 'section' ? sectionBlob?.blob : field.blob;
      if (!b) return [];
      return [{ name: `probe ${i + 1}${p.source === 'section' ? ' (inside)' : ''}`, color: PROBE_COLORS[i % PROBE_COLORS.length], times: field.info.times, values: field.info.times.map((_, k) => probeValue(b, p, k)) }];
    });
    if (series.length) plots.push({ key: 'probes', title: `${field.name} at probes`, unit: field.info.unit, series, cursor: field.info.times[timeIndex] });
  }
  for (const [k, v] of Object.entries(result?.scalars ?? {})) {
    const sr = (v as any).series as { times: number[]; values: number[] } | undefined;
    if (sr && sr.times && sr.times.length > 1) plots.push({ key: k, title: k, unit: v.unit, series: [{ name: k, color: '#9bbcff', times: sr.times, values: sr.values }] });
  }
  if (!plots.length) return <p className="results-line muted">{field && field.info.times.length > 1 ? 'Click the model to place a probe; its value over time is plotted here.' : 'Nothing in this result varies over time.'}</p>;
  const allTimes = plots.flatMap((p) => p.series.flatMap((x) => x.times));
  const auto = wantsLogTime(allTimes);
  const logTime = timeAxis === 'auto' ? auto : timeAxis === 'log';
  return (
    <Suspense fallback={null}>
      {auto && (
        <span className="seg seg-sm time-axis" role="group" aria-label="Time axis" title="The samples span more than two decades of time: a log axis keeps the early part readable">
          <button className={!logTime ? 'is-on' : ''} onClick={() => setTimeAxis('linear')}>Linear time</button>
          <button className={logTime ? 'is-on' : ''} onClick={() => setTimeAxis('log')}>Log time</button>
        </span>
      )}
      <div className="plots">{plots.map((p) => <Plot key={p.key} title={p.title} series={p.series} unit={p.unit} cursor={p.cursor} width={284} logTime={logTime} cursorAll={useStore.getState().fields[fieldName ?? '']?.info.times[timeIndex]} />)}</div>
    </Suspense>
  );
}

/**
 * Result details live in the right-hand drawer (it replaces the model sheet
 * while open), so reading them never covers the model.
 */
export function ResultsDrawer() {
  const result = useStore((s) => s.result);
  const study = useStore((s) => s.study);
  const fields = useStore((s) => s.fields);
  const activeField = useStore((s) => s.activeField);
  if (!result) return null;
  const field = activeField ? fields[activeField] : null;
  const failing = result.checks.filter((c) => c.status === 'fail');
  const flagged = result.status !== 'ok' || failing.length > 0;
  const errText = result.error ? (typeof result.error === 'string' ? result.error : `${result.error.message ?? 'unknown error'}${result.error.kind ? ` (${result.error.kind})` : ''}`) : '';
  const scalars = Object.entries(result.scalars ?? {});
  const sweepRun = useStore.getState().sweeps[result.study];
  const sweptRange = (name: string) => { const s = sweepRun?.final?.summary.find((x) => x.output === name); return s ? <span title={s.text}>{rangeText(s)}</span> : null; };
  return (
    <aside className="sheet drawer" aria-label="Result details">
      <header className="sheet-head drawer-head">
        <h1>{result.what_if ? `${parentStudy(result.study)}, what if` : result.study}</h1>
        <button className="icon-btn" aria-label="Close details" title="Back to the model" onClick={() => useStore.setState({ resultsDrawer: false })}><Icon name="close" size={16} /></button>
      </header>
      <div className="drawer-body">
        {result.what_if && (
          <div className="whatif-banner" role="note">
            <strong>What if {whatIfText(result.overrides) || 'the overrides'}</strong>
            <span>A what-if solve on a copy: nothing in the model changed, and this is not the study's own result.</span>
            {!!result.overridden_locks?.length && <span>It varies {result.overridden_locks.join(', ')}, which {result.overridden_locks.length === 1 ? 'is' : 'are'} locked in the model; the lock still holds for real changes.</span>}
            <button className="ghost-btn" onClick={() => void backToModelResult()}>Back to the model's result</button>
          </div>
        )}
        {study?.question && <p className="study-q">{study.question}</p>}
        {flagged && (
          <div className="flag" role="alert">
            <strong>{result.status === 'error' ? 'Solve failed' : `${failing.length} ${failing.length === 1 ? 'check' : 'checks'} failed`}</strong>
            <span>{result.status === 'error' ? (errText || 'no error detail from the engine') : 'Treat these numbers as unverified.'}</span>
          </div>
        )}
        {(result.warnings ?? []).map((w, i) => <p key={i} className="results-line warn-line">{typeof w === 'string' ? w : `${w.where ? `${w.where}: ` : ''}${w.message}`}</p>)}
        <section className="sheet-section flush">
          <h2>Checks</h2>
          <ul className="check-list">
            {checkRows(result.checks).map((c, i) => (
              <li key={`${c.name}-${c.where ?? ''}-${i}`} className={`check-${c.status}`}>
                <span className="badge-dot" aria-hidden /><span className="check-name">{c.name}{c.where && <small className="check-where"> {c.where}</small>}</span>
                <span className="check-status">{c.status === 'not_run' ? 'not run' : c.status}</span>
                {c.detail && <p className="check-detail">{c.detail}</p>}
              </li>
            ))}
            {!result.checks.length && <li className="check-not_run"><span className="check-name">No checks ran</span></li>}
          </ul>
        </section>
        {scalars.length > 0 && (
          <section className="sheet-section flush">
            <h2>Values</h2>
            <dl className={`value-list ${flagged ? 'is-flagged' : ''}`}>
              {scalars.map(([k, v]) => (
                <div key={k} className="value-row">
                  <dt>{k}</dt>
                  <dd>{sweptRange(k) ?? (isComplexScalar(v)
                    ? <span title={scalarText(v, false)}>{scalarText(v)}</span>
                    : <>{fmtNum(v.value)}<small>{fmtUnit(v.unit)}</small>{v.modes && <small> (mode 1 of {v.modes.length})</small>}</>)}</dd>
                </div>
              ))}
            </dl>
          </section>
        )}
        <ModesSection result={result} field={field} />
        <Suspense fallback={null}><Sensitivity studyId={result.study} /></Suspense>
        {!(field && isModes(field.info)) && (
          <section className="sheet-section flush">
            <h2>Over time</h2>
            <Plots fieldName={field?.name} />
          </section>
        )}
        {result.coupling && <CouplingSection coupling={result.coupling} />}
        {result.resources && <ResourcesSection r={result.resources} plasticity={(result as any).plasticity} />}
      </div>
    </aside>
  );
}

/** The agent's plain reading of this result (plain mode), with an honest marker when a number is unverified. */
function ExplainLine({ study }: { study: string }) {
  const e = useExplain((s) => s[study]);
  if (!e || e.state === 'failed') return null;
  return (
    <p className="results-line explain" aria-live="polite">
      {e.state === 'running' ? <span className="muted">Putting this into words…</span> : <>{e.text}{e.unverified && <span className="explain-unverified" title="A number in this sentence matches nothing in the result; check the details"> unverified</span>}</>}
    </p>
  );
}
