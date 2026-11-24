import { useEffect, useState } from 'react';
import { create } from 'zustand';
import { useStore, addFeature, updateFeature, requestPreview } from '../state/store';
import type { EdgePick, Pick, Feature } from '../rpc/types';

// Holes placed from edges (contract section 44) and repeated (section 48). A hole's position is two
// distances from two straight edges of its face, so it follows those edges when the part changes
// (manager: a hole that does not follow its edge is a silent wrong-geometry bug).
type Tool =
  | { kind: 'hole'; part: string; face: Pick; edit?: Feature }
  | { kind: 'pattern'; part: string; seed: string };
export const useHoleTool = create<{ tool: Tool | null }>(() => ({ tool: null }));
export const openHole = (part: string, face: Pick, edit?: Feature) => useHoleTool.setState({ tool: { kind: 'hole', part, face, edit } });
export const openPattern = (part: string, seed: string) => useHoleTool.setState({ tool: { kind: 'pattern', part, seed } });
const close = () => { useHoleTool.setState({ tool: null }); useStore.setState({ edgePickHook: null }); requestPreview('', null); };

export function HolePanel() {
  const tool = useHoleTool((s) => s.tool);
  useEffect(() => {
    if (!tool) return;
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); close(); } };
    window.addEventListener('keydown', h, true);
    return () => window.removeEventListener('keydown', h, true);
  }, [tool]);
  if (!tool) return null;
  return <div className="hole-panel" onPointerDown={(e) => e.stopPropagation()}>{tool.kind === 'hole' ? <HoleForm t={tool} /> : <PatternForm t={tool} />}</div>;
}

type Slot = { ref: string; distance: string } | null;
/** The hole feature this form describes; null until both edges are set. */
export function holeFeature(o: { on: string; d: string; through: boolean; depth: string; edges: Slot[]; id?: string }): Record<string, unknown> | null {
  if (!o.edges[0] || !o.edges[1] || !o.d.trim()) return null;
  return {
    op: 'hole', ...(o.id ? { id: o.id } : {}), on: o.on, d: o.d.trim(),
    ...(o.through ? { through: true } : { depth: o.depth.trim() }),
    at: { from: o.edges.map((e) => ({ edge: e!.ref, distance: e!.distance.trim() })) },
  };
}

function HoleForm({ t }: { t: Extract<Tool, { kind: 'hole' }> }) {
  const f = t.edit as any;
  const [d, setD] = useState<string>(f?.d ?? '6 mm');
  const [through, setThrough] = useState<boolean>(f ? !!f.through || !f.depth : true);
  const [depth, setDepth] = useState<string>(f?.depth ?? '10 mm');
  const [edges, setEdges] = useState<Slot[]>(f?.at?.from?.map((x: any) => ({ ref: x.edge, distance: String(x.distance) })) ?? [null, null]);
  const [picking, setPicking] = useState<number | null>(f?.at ? null : 0);
  const [err, setErr] = useState<string | null>(null);
  const on = f?.on ?? t.face.ref;
  // an edge click fills the slot being picked; only straight edges of this face are accepted
  useEffect(() => {
    if (picking === null) { useStore.setState({ edgePickHook: null }); return; }
    useStore.setState({ edgePickHook: (p: EdgePick) => {
      if (p.part !== t.part) { setErr('That edge is on another part.'); return; }
      if (p.curve !== 'line') { setErr('Pick a straight edge.'); return; }
      if (!p.faces.includes(on)) { setErr(`That edge is not on the face ${on}. Pick an edge of the face the hole goes in.`); return; }
      setErr(null);
      setEdges((cur) => { const n = [...cur]; n[picking] = { ref: p.ref, distance: n[picking]?.distance ?? '10 mm' }; return n; });
      setPicking(picking === 0 && !edges[1] ? 1 : null);
    } });
    return () => useStore.setState({ edgePickHook: null });
  }, [picking, on, t.part, edges]);
  const feat = holeFeature({ on, d, through, depth, edges, id: f?.id });
  useEffect(() => { requestPreview(t.part, feat, f?.id ? { replace: f.id } : {}); }, [JSON.stringify(feat)]);
  const apply = async () => {
    if (!feat) return;
    // the store's helpers report a refusal themselves (toast) and return its outcome; keep the form open on failure
    if (f?.id) {
      // feature.update merges: null removes a key. Moving a centre-placed hole to edges drops its "c".
      const { op: _op, id: _id, ...rest } = feat as Record<string, unknown>;
      const patch: Record<string, unknown> = { ...rest, c: null, ...(through ? { depth: null } : { through: null }) };
      if (await updateFeature(t.part, f.id, patch)) close();
    } else if (await addFeature(t.part, feat)) close();
  };
  const setDist = (k: number, v: string) => setEdges((cur) => { const n = [...cur]; if (n[k]) n[k] = { ...n[k]!, distance: v }; return n; });
  return (
    <form onSubmit={(e) => { e.preventDefault(); void apply(); }}>
      <header><b>{f?.id ? `Hole ${f.id}` : 'Hole'}</b> <span className="muted">on {on}</span></header>
      <label>Diameter<input value={d} onChange={(e) => setD(e.target.value)} aria-label="Diameter" /></label>
      <label className="hp-row"><input type="checkbox" checked={through} onChange={(e) => setThrough(e.target.checked)} /> through</label>
      {!through && <label>Depth<input value={depth} onChange={(e) => setDepth(e.target.value)} aria-label="Depth" /></label>}
      <p className="muted">Placed by its distance from two straight edges of the face, so it stays there when the part changes size.</p>
      {[0, 1].map((k) => (
        <div key={k} className="hp-edge">
          <span className="hp-k">Edge {k + 1}</span>
          {edges[k] ? <><code title={edges[k]!.ref}>{edges[k]!.ref.replace(/^edge:/, '')}</code><input value={edges[k]!.distance} onChange={(e) => setDist(k, e.target.value)} aria-label={`Distance from edge ${k + 1}`} /></> : <span className="muted">{picking === k ? 'click an edge on the model' : 'not set'}</span>}
          <button type="button" className={`ghost-btn${picking === k ? ' is-on' : ''}`} onClick={() => setPicking(picking === k ? null : k)}>{picking === k ? 'Picking…' : edges[k] ? 'Change' : 'Pick'}</button>
        </div>
      ))}
      {err && <p className="ws-error">{err}</p>}
      <div className="run-controls">
        <button className="solid-btn" type="submit" disabled={!feat}>{f?.id ? 'Save hole' : 'Add hole'}</button>
        <button className="link" type="button" onClick={close}>Cancel</button>
      </div>
    </form>
  );
}

const DIRS: Record<string, [number, number, number]> = { '+x': [1, 0, 0], '-x': [-1, 0, 0], '+y': [0, 1, 0], '-y': [0, -1, 0], '+z': [0, 0, 1], '-z': [0, 0, -1] };
/** The pattern or mirror feature this form describes. */
export function patternFeature(o: { kind: 'linear' | 'circular' | 'mirror'; seed: string; count: number; spacing: string; dir: string; angle: string; axis: string; origin: [string, string, string]; plane: string }): Record<string, unknown> {
  if (o.kind === 'mirror') return { op: 'mirror', of: [o.seed], plane: o.plane };
  if (o.kind === 'linear') return { op: 'pattern', of: [o.seed], kind: 'linear', count: o.count, spacing: o.spacing.trim(), direction: DIRS[o.dir] };
  return { op: 'pattern', of: [o.seed], kind: 'circular', count: o.count, angle: o.angle.trim(), axis: { origin: o.origin.map((x) => x.trim()), direction: DIRS[o.axis] } };
}

function PatternForm({ t }: { t: Extract<Tool, { kind: 'pattern' }> }) {
  const box = useStore((s) => s.meshes[t.part]?.bbox);
  const centre = (box ? [0, 1, 2].map((j) => `${Number((((box[0][j] + box[1][j]) / 2) * 1000).toFixed(2))} mm`) : ['0 mm', '0 mm', '0 mm']) as [string, string, string];
  const [kind, setKind] = useState<'linear' | 'circular' | 'mirror'>('linear');
  const [count, setCount] = useState(4);
  const [spacing, setSpacing] = useState('15 mm');
  const [dir, setDir] = useState('+x');
  const [angle, setAngle] = useState('360 deg');
  const [axis, setAxis] = useState('+z');
  const [origin, setOrigin] = useState<[string, string, string]>(centre);
  const [plane, setPlane] = useState('YZ');
  const [err, setErr] = useState<string | null>(null);
  const feat = patternFeature({ kind, seed: t.seed, count, spacing, dir, angle, axis, origin, plane });
  useEffect(() => { requestPreview(t.part, feat); }, [JSON.stringify(feat)]);
  const apply = async () => { if (await addFeature(t.part, feat)) close(); else setErr('The engine refused it: see the message at the top right.'); };
  return (
    <form onSubmit={(e) => { e.preventDefault(); void apply(); }}>
      <header><b>Repeat {t.seed}</b></header>
      <span className="seg seg-sm" role="group">
        <button type="button" className={kind === 'linear' ? 'is-on' : ''} onClick={() => setKind('linear')}>In a row</button>
        <button type="button" className={kind === 'circular' ? 'is-on' : ''} onClick={() => setKind('circular')}>Around</button>
        <button type="button" className={kind === 'mirror' ? 'is-on' : ''} onClick={() => setKind('mirror')}>Mirror</button>
      </span>
      {kind !== 'mirror' && <label>How many (with the first)<input type="number" min={2} max={200} value={count} onChange={(e) => setCount(Math.max(2, Number(e.target.value) || 2))} /></label>}
      {kind === 'linear' && <><label>Spacing<input value={spacing} onChange={(e) => setSpacing(e.target.value)} /></label>
        <label>Direction<select value={dir} onChange={(e) => setDir(e.target.value)}>{Object.keys(DIRS).map((k) => <option key={k}>{k}</option>)}</select></label></>}
      {kind === 'circular' && <><label>Spread over<input value={angle} onChange={(e) => setAngle(e.target.value)} title="360 deg spaces the copies evenly around a full circle" /></label>
        <label>Around the axis<select value={axis} onChange={(e) => setAxis(e.target.value)}>{['+x', '+y', '+z'].map((k) => <option key={k}>{k}</option>)}</select></label>
        <label>Through the point<span className="hp-xyz">{[0, 1, 2].map((j) => <input key={j} value={origin[j]} aria-label={`Axis point ${'xyz'[j]}`} onChange={(e) => setOrigin((o) => { const n = [...o] as [string, string, string]; n[j] = e.target.value; return n; })} />)}</span></label></>}
      {kind === 'mirror' && <label>Across the plane<select value={plane} onChange={(e) => setPlane(e.target.value)}>{['YZ', 'XZ', 'XY'].map((k) => <option key={k}>{k}</option>)}</select></label>}
      {err && <p className="ws-error">{err}</p>}
      <div className="run-controls"><button className="solid-btn" type="submit">{kind === 'mirror' ? 'Mirror' : 'Repeat'}</button><button className="link" type="button" onClick={close}>Cancel</button></div>
    </form>
  );
}
