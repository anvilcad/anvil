import { useEffect } from 'react';
import { useMotion } from '../state/motion';
import { useWearer, loadProfiles, loadClips, loadSuits, chooseWearer, chooseSuit, standUp, startWalk, blendPartners, pullStillShown } from '../state/wearer';
import { fmtNum } from '../lib/format';

/** Who wears it (CR-motion-4 5.1): a body from a profile, drawn in the view; pull a limb to pose it. */
export function WearerSection() {
  const status = useMotion((s) => s.status);
  const run = useMotion((s) => s.run);
  const features = useMotion((s) => s.features);
  const w = useWearer();
  useEffect(() => { if (status === 'open' && !w.profiles.length) void loadProfiles(); if (status === 'open' && !w.clips.length) void loadClips(); if (status === 'open' && !w.suits.length) void loadSuits(); }, [status]); // eslint-disable-line react-hooks/exhaustive-deps
  const clip = w.clips.find((c) => c.id === w.clip);
  const partners = blendPartners(w.clips, w.clip);
  const shown = pullStillShown(w.pulledOn, run);
  const cur = w.profiles.find((p) => p.id === w.chosen);
  const deg = (r: number) => `${fmtNum((r * 180) / Math.PI, 3)}°`;
  // joint_angles also carries the knee's coupled slides (metres, following flexion: anvil-motion-e2): hinges only,
  // and none that follows another joint
  const hinge = new Set((w.body?.joints ?? []).filter((j) => j.kind === 'hinge' && !j.coupled_to).map((j) => j.id));
  const angles = Object.entries(w.angles).filter(([j]) => hinge.has(j));
  const limited = w.atLimit.map((j) => j.replace(/^wearer\./, '').replace(/_/g, ' '));
  if (status === 'open' && !w.profiles.length) return (
    <section className="sheet-section wearer"><h2>Wearer</h2><p className="muted">This motion service has no wearer (it needs anvil-motion b440e39 or newer).</p></section>
  );
  return (
    <section className="sheet-section wearer">
      <div className="section-row"><h2>Wearer</h2>{w.busy && <span className="muted">building…</span>}</div>
      <span className="seg seg-sm" role="group" aria-label="Wearer body">
        <button className={!w.chosen ? 'is-on' : ''} disabled={status !== 'open' || w.busy} onClick={() => void chooseWearer(null)}>None</button>
        {w.profiles.map((p) => (
          <button key={p.id} className={w.chosen === p.id ? 'is-on' : ''} disabled={status !== 'open' || w.busy} title={`${p.label}. ${p.source}`}
            onClick={() => void chooseWearer(p.id)}>{p.id.match(/p\d+$/)?.[0] ?? p.id}</button>
        ))}
      </span>
      {w.body && w.suits.length > 0 && (
        <div className="cond-row wearer-suit">
          <select value={typeof w.suit === 'string' ? w.suit : w.suit ? '__config' : ''} aria-label="Suit" disabled={!!run || w.busy}
            title={(() => { const x = w.suits.find((p) => p.id === w.suit); return x ? `${x.label}. ${x.note ?? ''} ${x.source ?? ''}` : 'The suit on this body'; })()}
            onChange={(e) => void chooseSuit(e.target.value || null)}>
            <option value="">No suit</option>
            {w.suit && typeof w.suit !== 'string' && <option value="__config" disabled>a suit config (set by a tool)</option>}
            {w.suits.some((p) => p.preset === false) && <optgroup label="In this project">{w.suits.filter((p) => p.preset === false).map((p) => <option key={p.id} value={p.id}>{p.label ?? p.id}</option>)}</optgroup>}
            {w.suits.some((p) => p.preset !== false) && <optgroup label="Demo presets">{w.suits.filter((p) => p.preset !== false).map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}</optgroup>}
          </select>
        </div>
      )}
      {(() => { const x = w.suits.find((p) => p.id === w.suit); return x?.problems?.length ? (
        <ul className="asm-warn wearer-suit-problems" aria-label="Suit parts left out">{x.problems.map((p) => <li key={p.part_id}>Left out of the suit: {p.part_id}: {p.message}</li>)}</ul>) : null; })()}
      {cur && <p className="muted wearer-sum">{fmtNum(cur.stature * 1000, 4)} mm tall, {fmtNum(cur.mass, 3)} kg: {cur.label}.</p>}
      {w.body && (run
        ? <p className="muted">{run.state === 'paused' && features.includes('wearer.grab_paused') ? 'Paused: drag a limb to move the body in this run. Resume carries on from there (a clip takes the body back over half a second).' : run.state === 'running' ? 'The run moves the body. Pause to pull a limb.' : 'The run moves the body. Back to rest to pull it by hand.'}</p>
        : <p className="muted">Drag any part of the body to pose it: it bends only within its joint ranges. <button className="link" onClick={() => void standUp()}>Stand up</button></p>)}
      {w.body && w.clips.length > 0 && (
        <div className="wearer-clip">
          <div className="cond-row">
            <select value={w.clip ?? ''} aria-label="Motion clip" onChange={(e) => useWearer.setState({ clip: e.target.value, blendWith: null })}
              title={clip ? `${clip.dataset}, ${clip.licence}${clip.subject ? `, subject ${clip.subject}` : ''}${clip.has_grf ? ', with force plates' : ''}` : ''}>
              {w.clips.map((c) => <option key={c.id} value={c.id}>{c.task}: {c.id} ({fmtNum(c.duration_s, 3)} s)</option>)}
            </select>
            {!run && <button className="solid-btn" disabled={status !== 'open' || !w.clip} onClick={() => void startWalk()} title="Play the clip on this body, looping, until Stop (up to a minute). Its speed (and the blend) are live controls you can bind to a stick.">{clip?.task === 'walk' || !clip ? 'Walk' : 'Play'}</button>}
          </div>
          {partners.length > 0 && (
            <div className="cond-row">
              <select value={w.blendWith ?? ''} aria-label="Blend with" disabled={!!run} onChange={(e) => useWearer.setState({ blendWith: e.target.value || null })}
                title="A second clip of the same task, phase-aligned by heel strikes: the blend between them is a live control (0 = the first clip)">
                <option value="">no blend</option>
                {partners.map((c) => <option key={c.id} value={c.id}>blend with {c.id}</option>)}
              </select>
            </div>
          )}
          <label className="live-toggle" title="During a run the view moves with the pelvis, so the body stays in frame and the floor under its feet"><input type="checkbox" checked={w.follow} onChange={(e) => useWearer.setState({ follow: e.target.checked })} /> Follow the body</label>
          <label className="live-toggle" title="Off: walks in place, as on a treadmill. On: moves forward at the belt speed."><input type="checkbox" checked={w.travel} disabled={!!run} onChange={(e) => useWearer.setState({ travel: e.target.checked })} /> Walk over the floor</label>
        </div>
      )}
      {shown && limited.length > 0 && <p className="asm-warn wearer-limit">At its limit: {limited.join(', ')}</p>}
      {shown && angles.length > 0 && (
        <details className="wearer-angles"><summary>Joint angles</summary>
          <ul>{angles.map(([j, a]) => <li key={j}><span>{j.replace(/^wearer\./, '').replace(/_/g, ' ')}</span> <output>{deg(a)}</output></li>)}</ul>
        </details>
      )}
    </section>
  );
}
