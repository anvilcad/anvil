import { useEffect } from 'react';
import { useMotion } from '../state/motion';
import { useWearer, loadProfiles, chooseWearer, standUp } from '../state/wearer';
import { fmtNum } from '../lib/format';

/** Who wears it (CR-motion-4 5.1): a body from a profile, drawn in the view; pull a limb to pose it. */
export function WearerSection() {
  const status = useMotion((s) => s.status);
  const run = useMotion((s) => s.run);
  const w = useWearer();
  useEffect(() => { if (status === 'open' && !w.profiles.length) void loadProfiles(); }, [status]); // eslint-disable-line react-hooks/exhaustive-deps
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
      {cur && <p className="muted wearer-sum">{fmtNum(cur.stature * 1000, 4)} mm tall, {fmtNum(cur.mass, 3)} kg: {cur.label}.</p>}
      {w.body && (run
        ? <p className="muted">The run moves the body. Back to rest to pull it by hand.</p>
        : <p className="muted">Drag any part of the body to pose it: it bends only within its joint ranges. <button className="link" onClick={() => void standUp()}>Stand up</button></p>)}
      {limited.length > 0 && <p className="asm-warn wearer-limit">At its limit: {limited.join(', ')}</p>}
      {angles.length > 0 && (
        <details className="wearer-angles"><summary>Joint angles</summary>
          <ul>{angles.map(([j, a]) => <li key={j}><span>{j.replace(/^wearer\./, '').replace(/_/g, ' ')}</span> <output>{deg(a)}</output></li>)}</ul>
        </details>
      )}
    </section>
  );
}
