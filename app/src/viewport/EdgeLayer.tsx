import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { useThree } from '@react-three/fiber';
import { Html, Line } from '@react-three/drei';
import { useStore, selectEdge, applyEdgeOp, measurePick, requestPreview , rpc, toast} from '../state/store';
import type { EdgePick } from '../rpc/types';
import type { Tessellation } from '../rpc/types';
import { M2MM } from './meshes';
import { palette } from '../theme';
import { useClipPlanes, isClipped } from './clip';

const PICK_PX = 8;

/** Segments (mm) of one solid edge, for drawing it highlighted. */
function edgeSegments(t: Tessellation, edge: number): THREE.Vector3[] {
  const out: THREE.Vector3[] = [];
  const ids = t.edge_ids ?? [];
  for (let s = 0; s < ids.length; s++) if (ids[s] === edge) {
    const k = s * 6;
    out.push(new THREE.Vector3(t.edges[k], t.edges[k + 1], t.edges[k + 2]).multiplyScalar(M2MM), new THREE.Vector3(t.edges[k + 3], t.edges[k + 4], t.edges[k + 5]).multiplyScalar(M2MM));
  }
  return out;
}

/**
 * Edge picking: on every pointer move, the nearest solid-edge segment of any
 * visible part within 8 px of the cursor (screen space) becomes the hover
 * edge; a click on it selects it (Shift adds). Faces still pick when no edge
 * is that close. Needs tessellate.edge_ids (contract r19); absent, it is off.
 */
export function EdgeLayer() {
  const { camera, gl, size } = useThree();
  const meshes = useStore((s) => s.meshes);
  const hover = useStore((s) => s.hoverEdge);
  const sel = useStore((s) => s.edgeSel);
  const skipped = useStore((s) => s.skippedMarks);
  const tool = useStore((s) => s.tool);
  const sketching = useStore((s) => !!s.sketch);
  const clip = useClipPlanes();
  const down = useRef<{ x: number; y: number } | null>(null);

  useEffect(() => {
    const el = gl.domElement;
    const v = new THREE.Vector3(), w = new THREE.Vector3();
    const nearest = (ev: PointerEvent) => {
      const r = el.getBoundingClientRect();
      const mx = ev.clientX - r.left, my = ev.clientY - r.top;
      let best: { part: string; edge_index: number; d: number } | null = null;
      for (const t of Object.values(useStore.getState().meshes)) {
        if (!t.edge_ids || t.consumed_by) continue;
        for (let s = 0; s < t.edge_ids.length; s++) {
          const id = t.edge_ids[s];
          if (id < 0) continue;
          const k = s * 6;
          v.set(t.edges[k], t.edges[k + 1], t.edges[k + 2]).multiplyScalar(M2MM);
          w.set(t.edges[k + 3], t.edges[k + 4], t.edges[k + 5]).multiplyScalar(M2MM);
          if (isClipped(clip, v) && isClipped(clip, w)) continue;
          v.project(camera); w.project(camera);
          if (v.z > 1 || w.z > 1) continue;
          const ax = (v.x + 1) / 2 * r.width, ay = (1 - v.y) / 2 * r.height, bx = (w.x + 1) / 2 * r.width, by = (1 - w.y) / 2 * r.height;
          const dx = bx - ax, dy = by - ay, L = dx * dx + dy * dy;
          const u = L > 0 ? Math.max(0, Math.min(1, ((mx - ax) * dx + (my - ay) * dy) / L)) : 0;
          const d = Math.hypot(mx - (ax + u * dx), my - (ay + u * dy));
          if (d < PICK_PX && (!best || d < best.d)) best = { part: t.part, edge_index: id, d };
        }
      }
      return best;
    };
    let tabAt: { x: number; y: number } | null = null;
    const move = (ev: PointerEvent) => {
      const st = useStore.getState();
      if (st.sketch || (st.tool !== 'select' && st.tool !== 'measure') || ev.buttons) return;
      // a Tab choice holds until the pointer really moves
      if (st.pickCycle !== 0) {
        if (!tabAt) tabAt = { x: ev.clientX, y: ev.clientY };
        if (Math.hypot(ev.clientX - tabAt.x, ev.clientY - tabAt.y) < 6) return;
        tabAt = null;
        useStore.setState({ pickCycle: 0 });
      }
      const b = nearest(ev);
      const cand = b ? { part: b.part, edge_index: b.edge_index } : null;
      const c = st.edgeCandidate, h = st.hoverEdge;
      if (!cand) { if (h || c) useStore.setState({ hoverEdge: null, edgeCandidate: null }); return; }
      if (!c || c.part !== cand.part || c.edge_index !== cand.edge_index || !h) useStore.setState({ hoverEdge: cand, edgeCandidate: cand, hover: null });
    };
    const pdown = (ev: PointerEvent) => { down.current = { x: ev.clientX, y: ev.clientY }; };
    const pup = (ev: PointerEvent) => {
      const d = down.current; down.current = null;
      const h = useStore.getState().hoverEdge;
      if (!d || !h || ev.button !== 0 || Math.hypot(ev.clientX - d.x, ev.clientY - d.y) > 4) return;
      if (useStore.getState().tool === 'measure') {
        const t = useStore.getState().meshes[h.part];
        const seg = t ? edgeSegments(t, h.edge_index) : [];
        const mid = seg.length ? seg[Math.floor(seg.length / 2)] : new THREE.Vector3();
        void measurePick({ part: h.part, edge_index: h.edge_index, point: mid.toArray() as [number, number, number] });
        return;
      }
      const hook = useStore.getState().edgePickHook;
      if (hook) { void rpc<EdgePick>('geometry.pick_edge', { part: h.part, edge_index: h.edge_index }).then(hook).catch((err) => toast(String(err.message ?? err), 'error')); return; }
      void selectEdge(h.part, h.edge_index, ev.shiftKey || ev.ctrlKey || ev.metaKey);
    };
    el.addEventListener('pointermove', move);
    el.addEventListener('pointerdown', pdown);
    el.addEventListener('pointerup', pup);
    return () => { el.removeEventListener('pointermove', move); el.removeEventListener('pointerdown', pdown); el.removeEventListener('pointerup', pup); };
  }, [gl, camera, size, clip]);

  if (sketching || (tool !== 'select' && tool !== 'measure')) return null;
  return (
    <group>
      {hover && meshes[hover.part] && !(sel?.part === hover.part && sel.edges.some((e) => e.edge_index === hover.edge_index)) && (
        <Line points={edgeSegments(meshes[hover.part], hover.edge_index)} segments color={palette.hover} lineWidth={3} depthTest={false} renderOrder={7} />
      )}
      {sel && meshes[sel.part] && sel.edges.map((e) => (
        <Line key={e.edge_index} points={edgeSegments(meshes[sel.part], e.edge_index)} segments color={palette.accent} lineWidth={4} depthTest={false} renderOrder={8} />
      ))}
      {sel && meshes[sel.part] && tool === 'select' && <EdgeOpWidget />}
      {/* a partial fillet's skipped edges (only on the tessellation they were found on) */}
      {skipped && meshes[skipped.part] === skipped.mesh && skipped.edges.length > 0 && (
        <Line points={skipped.edges.flatMap((i) => edgeSegments(meshes[skipped.part], i))} segments color={palette.warn} lineWidth={4} depthTest={false} renderOrder={8} />
      )}
    </group>
  );
}

/** Fillet / chamfer size: type it, or drag the knob sideways (0.1 mm per px). */
function EdgeOpWidget() {
  const sel = useStore((s) => s.edgeSel)!;
  const t = useStore((s) => s.meshes[sel.part]);
  const [kind, setKind] = useState<'fillet' | 'chamfer'>('fillet');
  const [val, setVal] = useState('1');
  const anchor = useMemo(() => {
    const seg = edgeSegments(t, sel.edges[0].edge_index);
    if (!seg.length) return new THREE.Vector3();
    return seg[Math.floor(seg.length / 2)].clone().add(seg[Math.floor(seg.length / 2) + 1] ?? seg[0]).multiplyScalar(0.5);
  }, [t, sel]);
  const ready = sel.edges.every((e) => e.pick);
  const pvError = useStore((s) => (s.preview.part === sel.part ? s.preview.error : undefined));
  useEffect(() => {
    const v = parseFloat(val);
    const refs = sel.edges.map((e) => e.pick?.ref).filter(Boolean);
    if (!ready || !(v > 0)) { requestPreview(sel.part, null); return; }
    requestPreview(sel.part, kind === 'fillet' ? { op: 'fillet', edges: refs, r: `${v} mm` } : { op: 'chamfer', edges: refs, d: `${v} mm` });
    return () => requestPreview(sel.part, null);
  }, [val, kind, ready, sel]);
  // pointer capture: the drag always ends on this element, even if the release is lost elsewhere
  const knob = (ev: React.PointerEvent<HTMLSpanElement>) => {
    ev.stopPropagation(); ev.preventDefault();
    const el = ev.currentTarget;
    el.setPointerCapture(ev.pointerId);
    const x0 = ev.clientX, v0 = parseFloat(val) || 0;
    const mv = (e: PointerEvent) => setVal(String(Math.max(0, Number((v0 + (e.clientX - x0) * (e.shiftKey ? 0.01 : 0.1)).toFixed(2)))));
    const end = () => { el.removeEventListener('pointermove', mv); el.removeEventListener('pointerup', end); el.removeEventListener('lostpointercapture', end); };
    el.addEventListener('pointermove', mv); el.addEventListener('pointerup', end); el.addEventListener('lostpointercapture', end);
  };
  const go = () => { const v = parseFloat(val); if (Number.isFinite(v) && v > 0) void applyEdgeOp(kind, v); };
  return (
    <Html position={anchor} zIndexRange={[3, 0]} className="vp-edgeop">
      <form onSubmit={(e) => { e.preventDefault(); go(); }} onPointerDown={(e) => e.stopPropagation()} onPointerUp={(e) => e.stopPropagation()} onPointerMove={(e) => e.stopPropagation()}>
        <span className="seg">
          <button type="button" className={kind === 'fillet' ? 'is-on' : ''} onClick={() => setKind('fillet')}>Fillet</button>
          <button type="button" className={kind === 'chamfer' ? 'is-on' : ''} onClick={() => setKind('chamfer')}>Chamfer</button>
        </span>
        <span className="edgeop-knob" onPointerDown={knob} title="Drag sideways to change (Shift: fine)">{kind === 'fillet' ? 'r' : 'd'}</span>
        <input aria-label={kind === 'fillet' ? 'Fillet radius in mm' : 'Chamfer distance in mm'} value={val} onChange={(e) => setVal(e.target.value)} onKeyDown={(e) => { if (e.key === 'Escape') useStore.setState({ edgeSel: null }); }} />
        <span className="edgeop-unit">mm</span>
        {pvError && <span className="edgeop-err" title={pvError}>{/fillet|chamfer|radius|smaller/i.test(pvError) ? `too large for ${sel.edges.length > 1 ? "these edges" : "this edge"}` : "engine refused this"}</span>}
        <button type="submit" className="solid-btn" disabled={!ready}>{kind === 'fillet' ? 'Fillet' : 'Chamfer'} {sel.edges.length > 1 ? `${sel.edges.length} edges` : ''}</button>
      </form>
    </Html>
  );
}
