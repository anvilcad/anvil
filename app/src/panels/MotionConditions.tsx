import { useEffect, useState } from 'react';
import { useMotion, movingOf, otherOf, type Surface } from '../state/motion';
import { useConditions, setCondition, conditionParams, studyDocument, startSweep, stopSweep, replayPoint, chipText, type SweepAxisChoice } from '../state/conditions';
import { SweepView } from './SweepView';
import { fmtNum } from '../lib/format';

// Conditions (CONTRACT 54.5): what this run runs under, without editing the project or the study. Load, gravity tilt
// and per-run surfaces are always offered; the study's "condition": true parameters appear by themselves.
export function ConditionsSection({ study }: { study: string }) {
  const c = useConditions();
  const asm = useMotion((s) => s.assembly);
  const seats = useMotion((s) => s.seats);
  const surfaces = useMotion((s) => s.surfaces);
  const movable = asm?.instances.filter((i) => !i.grounded) ?? [];
  useEffect(() => {
    let live = true;
    void (async () => {
      const defs = study ? conditionParams(await studyDocument(study)) : [];
      if (!live) return;
      useConditions.setState((s) => ({ paramDefs: defs, params: Object.fromEntries(defs.map((d) => [d.name, s.params[d.name] ?? d.num])) }));
    })();
    return () => { live = false; };
  }, [study]);
  useEffect(() => { if (!c.load.instance && movable[0]) useConditions.setState((s) => ({ load: { ...s.load, instance: movable[0].id } })); }, [movable.length]);
  return (
    <details className="cond-section">
      <summary>Conditions <span className="muted">{conditionsCount(c)}</span></summary>
      <div className="cond-row">
        <label><input type="checkbox" checked={c.load.on} onChange={(e) => setCondition({ load: { ...c.load, on: e.target.checked } })} /> Extra weight</label>
        <select value={c.load.instance} onChange={(e) => setCondition({ load: { ...c.load, instance: e.target.value } })} aria-label="On which part">{movable.map((i) => <option key={i.id}>{i.id}</option>)}</select>
        <span className="cond-slider"><input type="range" min={0} max={500} step={5} value={c.load.mass_g} aria-label="Mass" onChange={(e) => setCondition({ load: { ...c.load, mass_g: Number(e.target.value), on: true } })} /><output>{c.load.mass_g} g</output></span>
      </div>
      <div className="cond-row cond-sub">
        <span className="muted" title="Where the weight hangs, in the part's own frame">at</span>
        {[0, 1, 2].map((k) => <input key={k} className="cond-num" type="number" step={1} value={c.load.at_mm[k]} aria-label={`at ${'xyz'[k]} (mm)`}
          onChange={(e) => { const at = [...c.load.at_mm] as [number, number, number]; at[k] = Number(e.target.value); setCondition({ load: { ...c.load, at_mm: at } }); }} />)}
        <span className="muted">mm</span>
      </div>
      <div className="cond-row">
        <label><input type="checkbox" checked={c.tilt.on} onChange={(e) => setCondition({ tilt: { ...c.tilt, on: e.target.checked } })} /> Tilt</label>
        <select value={c.tilt.axis} onChange={(e) => setCondition({ tilt: { ...c.tilt, axis: e.target.value as 'x' | 'y' } })} aria-label="Tilt about">{['x', 'y'].map((a) => <option key={a} value={a}>about {a}</option>)}</select>
        <span className="cond-slider"><input type="range" min={-90} max={90} step={1} value={c.tilt.deg} aria-label="Tilt angle" onChange={(e) => setCondition({ tilt: { ...c.tilt, deg: Number(e.target.value), on: true } })} /><output>{c.tilt.deg}°</output></span>
      </div>
      {seats.map((s) => (
        <div key={s.id} className="cond-row">
          <span>{movingOf(s)} on {otherOf(s)}</span>
          <select value={c.surfaces[s.id] ?? ''} aria-label={`Surface of ${movingOf(s)} on ${otherOf(s)} for this run`} onChange={(e) => setCondition({ surfaces: { ...c.surfaces, [s.id]: e.target.value } })}>
            <option value="">as set in the assembly</option>
            {(surfaces as Surface[]).map((x) => <option key={x.id} value={x.id}>{x.label}{x.verified === false ? ' *' : ''}</option>)}
          </select>
        </div>
      ))}
      {c.paramDefs.map((p) => {
        const [lo, hi] = p.range ?? [p.num * 0.5, p.num * 1.5];
        const v = c.params[p.name] ?? p.num;
        return (
          <div key={p.name} className="cond-row" title={`${p.source ?? ''}${p.range ? '' : ' (no range declared: ±50 % around the study value)'}`}>
            <span>{p.label ?? p.name}</span>
            <span className="cond-slider"><input type="range" min={lo} max={hi} step={(hi - lo) / 100 || 0.01} value={v} aria-label={p.label ?? p.name} onChange={(e) => setCondition({ params: { ...c.params, [p.name]: Number(e.target.value) } })} /><output>{fmtNum(v, 3)} {p.unit}</output></span>
            {v !== p.num && <button className="link" onClick={() => setCondition({ params: { ...c.params, [p.name]: p.num } })} title={`Back to the study's ${p.value}`}>reset</button>}
          </div>
        );
      })}
      <p className="muted cond-note">A change while it plays starts the run again under the new conditions. Nothing here edits the project or the study.</p>
    </details>
  );
}
function conditionsCount(c: ReturnType<typeof useConditions.getState>) {
  const n = (c.load.on ? 1 : 0) + (c.tilt.on && c.tilt.deg ? 1 : 0) + Object.values(c.surfaces).filter(Boolean).length + c.paramDefs.filter((p) => (c.params[p.name] ?? p.num) !== p.num).length;
  return n ? `${n} on` : '';
}

/** What the shown run ran under: one chip per condition (54.1). */
export function ConditionChips() {
  const run = useMotion((s) => s.run);
  const conds = (run?.params?.conditions as Record<string, any>[] | undefined) ?? [];
  if (!conds.length) return null;
  return <p className="cond-chips">{conds.map((c, k) => <span key={k} className="live-chip">{chipText(c)}</span>)}</p>;
}

/** Sweep (54.3): one axis, boundary or grid, progress with ETA, the answer, the table; a point replays on click. */
export function SweepSection({ study }: { study: string }) {
  const sweep = useConditions((s) => s.sweep);
  const defs = useConditions((s) => s.paramDefs);
  const load = useConditions((s) => s.load);
  const [axis, setAxis] = useState<SweepAxisChoice>({ kind: 'load', from: 0, to: 300, steps: 7 });
  const [mode, setMode] = useState<'boundary' | 'grid'>('boundary');
  const [picked, setPicked] = useState<number | null>(null);
  // the range fields keep what was typed: a number input reports a lone '-' as empty, so a controlled number turned
  // '-90' into '090' (seen live). Parsed when the sweep starts.
  const [fromText, setFromText] = useState('0'), [toText, setToText] = useState('300');
  const choose = (a: SweepAxisChoice) => { setAxis(a); setFromText(String(a.from)); setToText(String(a.to)); };
  const kinds: { key: string; label: string; unit: string; set: () => SweepAxisChoice }[] = [
    { key: 'load', label: `Weight on ${load.instance || 'a part'}`, unit: 'g', set: () => ({ kind: 'load', from: 0, to: 300, steps: 7 }) },
    { key: 'tilt', label: 'Tilt', unit: '°', set: () => ({ kind: 'tilt', from: 0, to: 90, steps: 7 }) },
    ...defs.map((p) => ({ key: `param:${p.name}`, label: p.label ?? p.name, unit: p.unit, set: (): SweepAxisChoice => ({ kind: 'param', name: p.name, from: p.range?.[0] ?? p.num * 0.5, to: p.range?.[1] ?? p.num * 1.5, steps: 7 }) })),
  ];
  const rangeOk = fromText.trim() !== '' && toText.trim() !== '' && Number.isFinite(Number(fromText)) && Number.isFinite(Number(toText)) && Number(fromText) !== Number(toText);
  const keyOf = (a: SweepAxisChoice) => (a.kind === 'param' ? `param:${a.name}` : a.kind);
  const unit = kinds.find((k) => k.key === keyOf(axis))?.unit ?? '';
  if (!study) return null;
  return (
    <details className="cond-section" open={!!sweep}>
      <summary>Sweep: where does it stop passing?</summary>
      <div className="cond-row">
        <select value={keyOf(axis)} aria-label="What to vary" onChange={(e) => choose(kinds.find((k) => k.key === e.target.value)!.set())}>{kinds.map((k) => <option key={k.key} value={k.key}>{k.label}</option>)}</select>
        <input className="cond-num" inputMode="decimal" value={fromText} aria-label="From" onChange={(e) => setFromText(e.target.value)} />
        <span className="muted">to</span>
        <input className="cond-num" inputMode="decimal" value={toText} aria-label="To" onChange={(e) => setToText(e.target.value)} />
        <span className="muted">{unit}</span>
      </div>
      <div className="cond-row">
        <select value={mode} onChange={(e) => setMode(e.target.value as 'boundary' | 'grid')} aria-label="Sweep mode" title="Find the boundary: the grid, then bisection on every pass/fail change, to 1 % of the span">
          <option value="boundary">find each boundary</option><option value="grid">grid only</option>
        </select>
        <input className="cond-num" type="number" min={2} max={50} value={axis.steps} aria-label="Points" onChange={(e) => setAxis({ ...axis, steps: Math.max(2, Number(e.target.value)) })} /><span className="muted">points</span>
        {sweep?.running ? <button className="ghost-btn" onClick={() => void stopSweep()}>Stop</button> : <button className="solid-btn" disabled={!rangeOk} title={rangeOk ? undefined : 'From and to must be two different numbers'} onClick={() => { setPicked(null); void startSweep(study, { ...axis, from: Number(fromText), to: Number(toText) }, mode); }}>Sweep</button>}
      </div>
      {sweep?.running && (
        <>
          <div className="progress" role="progressbar" aria-valuenow={sweep.of ? Math.round((sweep.done / sweep.of) * 100) : 0}><span style={{ width: `${sweep.of ? (sweep.done / sweep.of) * 100 : 0}%` }} /></div>
          <p className="muted">{sweep.done} of {sweep.of} runs{sweep.eta_s != null ? `, about ${Math.max(0, Math.round(sweep.eta_s))} s left` : ''}{sweep.done > sweep.of - 1 ? ' (bisecting)' : ''}</p>
        </>
      )}
      {sweep?.error && <p className="asm-warn">{sweep.error}</p>}
      {sweep?.model && (
        <>
          <p className="muted">{sweep.model.points.length} runs in {(((sweep.finished ?? Date.now()) - sweep.started) / 1000).toFixed(1)} s{sweep.model.status !== 'ok' ? `, ${sweep.model.status}` : ''}. Click a point to run it again and watch it.</p>
          <SweepView model={sweep.model} picked={picked} onPick={(p) => { setPicked(p.index); void replayPoint(p.index, study); }} />
        </>
      )}
    </details>
  );
}
