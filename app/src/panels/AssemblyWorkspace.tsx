import { useEffect, useState, Suspense } from 'react';
import { lazyPart } from '../lib/lazyPart';
import { useStore, toast } from '../state/store';
import { useMotion, connectMotion, motionUrl, addInstance, deleteInstance, setGrounded, setSurface, startRun, pauseRun, resumeRun, stopRun, seekRun, clearLive, loadAssembly, applyRemedy, playRun, movingOf, otherOf, checkClearance, useClearance, seatUnit, exportVideo, useVideo, CAMERAS, type Seat, startPlay, stepRun, restartRun, replayWithInputs } from '../state/motion';
import { useLive } from '../state/live';
import { isTypingTarget } from '../lib/bindings';
import { LiveControls, LiveWatch } from './LivePanel';
import { ConditionsSection, ConditionChips, SweepSection } from './MotionConditions';
import { fmtNum, fmtUnit } from '../lib/format';
import { Icon } from './Icon';
import { WearerSection } from './WearerSection';
import { SuitOverlay } from './SuitOverlay';
import { isMomentSeries, useWearer, clipRunLabel } from '../state/wearer';
const Plot = lazyPart(() => import('./Plot').then((m) => ({ default: m.Plot })), 'Plot');

/** Assembly (CR-motion-1, section 7): put parts in or around each other, grease them, press Play. No joint tool. */
export function AssemblySheet() {
  useEffect(() => { connectMotion(); }, []);
  const status = useMotion((s) => s.status);
  const asm = useMotion((s) => s.assembly);
  const seats = useMotion((s) => s.seats);
  const surfaces = useMotion((s) => s.surfaces);
  const warnings = useMotion((s) => s.warnings);
  const selected = useMotion((s) => s.selected);
  // motion says an empty assembly has nothing to move; with a wearer in, the body is what moves
  const hasWearer = useWearer((w) => !!w.body);
  const parts = useStore((s) => s.project?.parts ?? NO_PARTS);
  const [adding, setAdding] = useState(false);
  // a seat with no face refs (a service that does not name them) keeps its condition under "*" for the instance
  const condOf = (instance: string, faces: string[]) => asm?.surfaces.find((x) => x.instance === instance && (faces.length ? faces.includes(x.face) : x.face === '*'))?.condition ?? 'dry';
  return (
    <aside className="sheet asm-sheet" aria-label="Assembly">
      <header className="sheet-head"><h1>Assembly</h1>
        <span className={`conn-mini conn-${status}`} title={motionUrl()}>{status === 'open' ? 'motion ready' : status === 'connecting' ? 'connecting…' : 'motion not running'}</span>
      </header>
      {warnings.filter((w) => !(hasWearer && NO_INSTANCES.test(w))).map((w) => <p key={w} className="asm-warn">{w}</p>)}
      <section className="sheet-section">
        <div className="section-row"><h2>Parts in the assembly</h2><button className="ghost-btn" onClick={() => setAdding(!adding)}><Icon name="plus" size={14} />Place</button></div>
        {adding && (
          <ul className="asm-pick">{parts.map((p) => <li key={p.id}><button className="link" onClick={() => { setAdding(false); void addInstance(p.id); }}>{p.id}</button></li>)}</ul>
        )}
        {!asm?.instances.length && <p className="muted">Nothing placed yet. Place a part, then move another part onto or into it: it seats where it fits.</p>}
        <ul className="asm-list">
          {asm?.instances.map((i) => (
            <li key={i.id} className={i.id === selected ? 'is-sel' : ''} onClick={() => useMotion.setState({ selected: i.id })}>
              <span className="asm-name">{i.id}{i.part !== i.id && <small> ({i.part})</small>}</span>
              {i.grounded ? <span className="asm-ground" title="Held in place: the rest moves relative to it">grounded</span> : null}
              <button className="link" onClick={(e) => { e.stopPropagation(); void setGrounded(i.id, !i.grounded); }}>{i.grounded ? 'free it' : 'hold in place'}</button>
              <button className="icon-btn" aria-label={`Remove ${i.id}`} onClick={(e) => { e.stopPropagation(); void deleteInstance(i.id); }}><Icon name="trash" size={13} /></button>
            </li>
          ))}
        </ul>
      </section>
      <section className="sheet-section">
        <h2>How it fits together</h2>
        {!seats.length && <p className="muted">Nothing is seated yet: move a part onto a pin, into a hole or against a face.</p>}
        {seats.map((s) => {
          const faces = (s.faces as any[]).map((f) => (typeof f === 'string' ? f : f.face));
          const cond = condOf(movingOf(s), faces);
          return (
            <div key={s.id} className="asm-seat">
              <p><b>{movingOf(s)}</b> sits on <b>{otherOf(s)}</b>: {s.freedoms.map((f) => (f.kind === 'rot' ? 'turns' : 'slides')).join(' and ') || 'held'}{s.fit === 'press' ? ', pressed in (no play)' : s.clearance !== undefined ? `, ${fmtNum(s.clearance * 1000, 2)} mm play` : ''}.</p>
              {surfaces.length > 3 ? (
                // cited surface records make the list long (anvil-lang 3197c2d): a menu, not a row of buttons
                <select className="asm-surface" value={cond} aria-label={`Surfaces of ${movingOf(s)} on ${otherOf(s)}`}
                  title={(() => { const c = surfaces.find((x) => x.id === cond); return c ? `${c.mu_kinetic != null ? `friction ${c.mu_kinetic}. ` : ''}${c.source}` : ''; })()}
                  onChange={(e) => void setSurface(movingOf(s), faces.length ? faces : ['*'], e.target.value)}>
                  {surfaces.map((c) => <option key={c.id} value={c.id}>{c.label}{c.verified === false ? ' *' : ''}{c.mu_kinetic != null ? ` (friction ${c.mu_kinetic})` : ''}</option>)}
                </select>
              ) : (
              <span className="seg seg-sm" role="group" aria-label={`Surfaces of ${movingOf(s)} on ${otherOf(s)}`}>
                {(surfaces.length ? surfaces : [{ id: 'dry', label: 'Dry', source: '' }]).map((c) => (
                  <button key={c.id} className={cond === c.id ? 'is-on' : ''} title={`${c.label}${c.mu_kinetic != null ? `: friction ${c.mu_kinetic}` : ''}. ${c.verified === false ? 'Not a verified value yet. ' : ''}${c.source}`}
                    onClick={() => void setSurface(movingOf(s), faces.length ? faces : ['*'], c.id)}>{c.label}{c.verified === false ? '*' : ''}</button>
                ))}
              </span>
              )}
              {surfaces.some((c) => c.verified === false) && <p className="muted asm-unverified">* a placeholder value, not yet a cited record</p>}
              {s.freedoms.length > 0 && <ClearanceCheck seat={s} />}
            </div>
          );
        })}
      </section>
      <WearerSection />
      <RunSection />
      <section className="sheet-section"><button className="ghost-btn" onClick={() => void loadAssembly()}>Reload</button></section>
    </aside>
  );
}
const NO_PARTS: { id: string }[] = [];
const NO_INSTANCES = /no instances yet/i;

function RunSection() {
  const run = useMotion((s) => s.run);
  const status = useMotion((s) => s.status);
  const [studies, setStudies] = useState<string[]>([]);
  const [study, setStudy] = useState('');
  const list = useStore((s) => s.studies);
  useEffect(() => {
    // motion studies are study documents with kind "motion" (CR section 4); study.list may not carry kind, so ask
    void (async () => {
      const { rpc } = await import('../state/store');
      const out: string[] = [];
      for (const s of list) { // study.get answers {study: {...}} (the engine's wrapped getter form); accept bare too
        const g = (s as any).kind ? null : await rpc<any>('study.get', { id: s.id }).catch(() => null);
        const k = (s as any).kind ?? (g?.study ?? g)?.kind; if (k === 'motion') out.push(s.id); }
      setStudies(out);
    })();
  }, [list]);
  const playing = run?.state === 'running';
  // a run the Wearer section started plays a clip: say which, not the scenario menu's "Just gravity"
  const clipRun = clipRunLabel(run?.params?.study);
  const speed = useMotion((s) => s.speed);
  const wanted = useLive((s) => s.wanted);
  const liveOn = useLive((s) => s.on);
  const timeline = useLive((s) => s.timeline);
  // Space: Play / Pause / Resume, in this workspace only, never from a text field or a focused button (55.4)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.code !== 'Space' || e.repeat || isTypingTarget(e.target) || e.defaultPrevented) return;
      e.preventDefault();
      const r = useMotion.getState().run;
      if (r?.state === 'running') void pauseRun(); else if (r?.state === 'paused') void resumeRun(); else if (useMotion.getState().status === 'open') void startPlay(study);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [study]);
  return (
    <section className="sheet-section sheet-grow">
      <h2>Play</h2>
      {(
        <div className="run-controls">
          {clipRun ? <span className="run-what" title="The wearer plays a recorded clip (Wearer section)">{clipRun}</span> : (
          <select value={study} onChange={(e) => setStudy(e.target.value)} aria-label="What to run" title="Just gravity: the parts move under gravity, contact and friction for 5 s. A motion study adds forces, motors or firmware.">
            <option value="">Just gravity (5 s)</option>
            {studies.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>)}
          {playing ? <button className="solid-btn" onClick={() => void pauseRun()}>Pause</button>
            : run?.state === 'paused' ? <button className="solid-btn" onClick={() => void resumeRun()}>Resume</button>
              : <button className="solid-btn" disabled={status !== 'open'} onClick={() => void startPlay(study)} title="Space">Play</button>}
          {run?.state === 'paused' && <button className="ghost-btn" onClick={() => void stepRun()} title="One exchange with the board (5 ms), then paused again">Step</button>}
          {run && run.state !== 'done' && <button className="ghost-btn" onClick={() => void stopRun()}>Stop</button>}
          {run && <button className="ghost-btn" onClick={() => void restartRun()} title="The same run again from the start">Restart</button>}
          {run && run.state === 'done' && <button className="ghost-btn" onClick={() => { clearLive(); useMotion.setState({ run: null }); }}>Back to rest</button>}
        </div>
      )}
      <ConditionsSection study={study} />
      <label className="live-toggle" title="Press the board's buttons, turn its knobs and move the study's controls while it plays">
        <input type="checkbox" checked={wanted} disabled={playing} onChange={(e) => useLive.setState({ wanted: e.target.checked })} /> Live: let me press things while it plays (up to a minute; Stop ends it)
      </label>
      {liveOn && run && <><LiveControls /><LiveWatch /></>}
      {run?.state === 'done' && liveOn && timeline.length > 0 && (
        <button className="ghost-btn live-replay" onClick={() => void replayWithInputs()} title="The same inputs at the same simulated times: did the change work for the same presses?">Replay with the same {timeline.length === 1 ? 'input' : `${timeline.length} inputs`}</button>
      )}
      {run?.state === 'done' && (
        <>
        <div className="run-controls asm-replay">
          <button className="ghost-btn" disabled={!!run.playing} onClick={() => void playRun()}>{run.playing ? 'Playing…' : 'Replay'}</button>
          <select value={speed} onChange={(e) => useMotion.setState({ speed: Number(e.target.value) })} aria-label="Playback speed" title="How fast the recorded run plays back">
            {[[0, 'slow enough to see'], [1, 'true speed'], [0.5, 'half speed'], [0.1, '10x slower'], [0.01, '100x slower']].map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </div>
          <VideoExport />
        </>
      )}
      {run && (
        <>
          {run.state === 'running' && run.computing && (
            <p className="muted asm-computing">Too slow to compute live, so it is computed first, at {run.computing.rate < 0.1 ? run.computing.rate.toFixed(2) : run.computing.rate.toFixed(1)}x real time{run.eta_s != null ? `, about ${Math.round(run.eta_s)} s left` : run.computing.eta_s != null ? `, about ${Math.round(run.computing.eta_s)} s left` : ''}. It plays back {speed === 0 ? 'slowed down to watch' : speed === 1 ? 'at true speed' : `at ${speed}x`} when ready.</p>
          )}
          {run.state === 'running' && run.progress !== undefined && (
            <div className="progress asm-progress" role="progressbar" aria-valuenow={Math.round(run.progress * 100)} title={run.eta_s != null ? `about ${Math.round(run.eta_s)} s left` : undefined}><span style={{ width: `${run.progress * 100}%` }} /></div>
          )}
          <ConditionChips />
          <SuitOverlay />
          <div className="asm-scrub">
            <input type="range" min={0} max={run.duration ?? Math.max(run.t, 0.001)} step={0.001} value={run.t} disabled={run.state === 'running'} aria-label="Time"
              onChange={(e) => void seekRun(Number(e.target.value))} />
            <output>{run.state === 'paused' ? run.t.toFixed(3) : fmtNum(run.t, 3)} s{run.duration ? ` of ${fmtNum(run.duration, 3)} s` : ''}{run.state === 'running' && run.eta_s != null && run.eta_s > 1 ? `, ${Math.round(run.eta_s)} s left` : ''}</output>
          </div>
          <Suspense fallback={null}>
            {run.series.filter((s) => !isMomentSeries(s.name)).map((s) => run.values[s.name] && (
              <Plot key={s.name} title={s.label ?? s.name} unit={fmtUnit(s.unit)} width={284} height={90}
                series={[{ name: s.label ?? s.name, color: '#9bbcff', times: run.values[s.name].t, values: run.values[s.name].v }]} cursor={run.t} />
            ))}
            {run.series.some((s) => isMomentSeries(s.name)) && (
              // one drive moment per hinge (20+ with a wearer): folded, so they do not push the rest out of sight
              <details className="wearer-moments"><summary>Joint moments ({run.series.filter((s) => isMomentSeries(s.name) && run.values[s.name]).length} live of {run.series.filter((s) => isMomentSeries(s.name)).length})</summary>
                {run.series.filter((s) => isMomentSeries(s.name)).map((s) => run.values[s.name] && (
                  <Plot key={s.name} title={s.name.replace(/^wearer\.moment:/, '').replace(/_/g, ' ')} unit={fmtUnit(s.unit)} width={284} height={70}
                    series={[{ name: s.name, color: '#e0b07a', times: run.values[s.name].t, values: run.values[s.name].v }]} cursor={run.t} />
                ))}
              </details>
            )}
          </Suspense>
          {run.checks.length > 0 && <ul className="asm-checks">{run.checks.map((c) => (
            <li key={c.name} className={`check-${c.status}`}><b>{c.name.replace(/_/g, ' ')}</b> {c.status === 'not_run' ? 'not run' : c.status}{c.detail ? `: ${c.detail}` : ''}
              {c.remedy && run.state !== 'running' && <button className="link asm-remedy" onClick={() => void applyRemedy(c.remedy!)} title={JSON.stringify(c.remedy.run_start)}>{c.remedy.label}</button>}
            </li>))}</ul>}
        </>
      )}
      <SweepSection study={study} />
    </section>
  );
}

/** "Does it hit anything over its travel?" (motion seat.clearance): the seat swept with every other joint held. */
function ClearanceCheck({ seat }: { seat: Seat }) {
  const st = useClearance((c) => c.bySeat[seat.id]);
  const status = useMotion((m) => m.status);
  const [open, setOpen] = useState(false);
  const [from, setFrom] = useState(''), [to, setTo] = useState('');
  const unit = seatUnit(seat);
  const r = st?.result;
  return (
    <div className="asm-clear">
      <div className="cond-row">
        <button className="ghost-btn" disabled={status !== 'open' || st?.running} onClick={() => void checkClearance(seat, from, to)}
          title={`Turn ${movingOf(seat)} through its travel with everything else held, and find where it first touches something`}>
          {st?.running ? 'Checking…' : 'Check clearance'}
        </button>
        <button className="link" onClick={() => setOpen(!open)}>{open ? 'its full travel' : 'a range…'}</button>
      </div>
      {open && (
        <div className="cond-row">
          <input className="cond-num" inputMode="decimal" placeholder="from" value={from} aria-label="From" onChange={(e) => setFrom(e.target.value)} />
          <span className="muted">to</span>
          <input className="cond-num" inputMode="decimal" placeholder="to" value={to} aria-label="To" onChange={(e) => setTo(e.target.value)} />
          <span className="muted">{unit === 'deg' ? '°' : 'mm'} (empty: its limits)</span>
        </div>
      )}
      {st?.error && <p className="asm-warn">{st.error}</p>}
      {r && <p className={r.first_contact ? 'asm-clear-hit' : 'asm-clear-ok'}>{r.summary ?? (r.first_contact ? 'It touches something in that range.' : 'Clear over that range.')}</p>}
      {r && (r.first_contact || r.min) && <p className="muted asm-clear-note">Marked in the view. Gaps under about 1 mm are within the collision shapes' own accuracy: read them as touching or nearly.</p>}
    </div>
  );
}

/** A finished run as a video file (motion run.render): the speed of Replay, a camera, progress, then the file. */
function VideoExport() {
  const v = useVideo();
  const bridge = (window as any).anvil;
  return (
    <div className="asm-video">
      <div className="cond-row">
        <button className="ghost-btn" disabled={v.busy} onClick={() => void exportVideo()} title="Render this run to an mp4 at the replay speed">{v.busy ? 'Rendering…' : 'Export video'}</button>
        <select value={v.camera} onChange={(e) => useVideo.setState({ camera: e.target.value })} aria-label="Camera">{CAMERAS.map(([k, l]) => <option key={k} value={k}>{l}</option>)}</select>
      </div>
      {v.busy && v.of ? <div className="progress" role="progressbar" aria-valuenow={Math.round(((v.frame ?? 0) / v.of) * 100)}><span style={{ width: `${((v.frame ?? 0) / v.of) * 100}%` }} /></div> : null}
      {v.busy && <p className="muted">{v.of ? `frame ${v.frame} of ${v.of}` : 'starting the renderer…'}</p>}
      {v.error && <p className="asm-warn">{v.error}</p>}
      {v.result?.mp4 && (
        <p className="muted asm-video-done">
          {v.result.seconds_of_video.toFixed(1)} s of video ({v.result.frames} frames{v.result.speed !== 1 ? `, ${v.result.speed < 1 ? `${Math.round(1 / v.result.speed)}x slower` : `${v.result.speed}x`} than real time` : ''}), made in {v.result.wall_s.toFixed(1)} s{v.result.gl === 'cpu' || /llvmpipe|soft/i.test(v.result.gl) ? ' without the GPU' : ''}.{' '}
          {bridge?.reveal ? <button className="link" onClick={() => void bridge.reveal(v.result!.mp4).then((ok: boolean) => !ok && toast('That file is not on this computer.'))}>Show in folder</button> : <span title={v.result.mp4}>{v.result.mp4.split('/').pop()}</span>}
        </p>
      )}
    </div>
  );
}
