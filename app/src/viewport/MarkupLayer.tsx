import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { useThree } from '@react-three/fiber';
import { Html, Line } from '@react-three/drei';
import { useMarkup, addMark, setMarkNote, type MarkKind } from '../state/markup';
import { modelBox } from '../state/view';
import { useClipPlanes, isClipped } from './clip';

export const MARK_COLOR = '#f5b700';
type P3 = [number, number, number];

/**
 * Draws marks for the agent on the model. Every screen point is cast onto the
 * parts (userData.markPart); a miss lands on a camera-facing plane through the
 * model's centre, so a circle around a whole part still closes.
 */
export function MarkupLayer() {
  const tool = useMarkup((s) => s.tool);
  const items = useMarkup((s) => s.items);
  const draft = useMarkup((s) => s.draft);
  const { gl, camera, scene, controls } = useThree() as any;
  const clip = useClipPlanes();

  useEffect(() => {
    if (!tool) return;
    const el: HTMLCanvasElement = gl.domElement;
    if (controls) controls.enabled = false;
    el.style.cursor = 'crosshair';
    const ray = new THREE.Raycaster();
    const faces: { part: string; face_index: number }[] = [];
    const ndc = (x: number, y: number) => { const r = el.getBoundingClientRect(); return new THREE.Vector2(((x - r.left) / r.width) * 2 - 1, -((y - r.top) / r.height) * 2 + 1); };
    const cast = (x: number, y: number): P3 => {
      ray.setFromCamera(ndc(x, y), camera);
      const targets: THREE.Object3D[] = [];
      scene.traverse((o: THREE.Object3D) => { if (o.userData?.markPart && !o.userData.ghost) targets.push(o); });
      const hit = ray.intersectObjects(targets, false).find((h) => !isClipped(clip, h.point));
      if (hit) {
        const t = hit.object.userData.tess; const fi = hit.faceIndex != null ? t?.face_ids?.[hit.faceIndex] : undefined;
        if (fi !== undefined) faces.push({ part: hit.object.userData.markPart, face_index: fi });
        return hit.point.toArray() as P3;
      }
      const b = modelBox(); const c = b.isEmpty() ? new THREE.Vector3() : b.getCenter(new THREE.Vector3());
      const n = camera.getWorldDirection(new THREE.Vector3());
      const p = ray.ray.intersectPlane(new THREE.Plane().setFromNormalAndCoplanarPoint(n, c), new THREE.Vector3());
      return (p ?? c).toArray() as P3;
    };
    let down: { x: number; y: number } | null = null;
    let last = { x: 0, y: 0 };
    const kind = tool as MarkKind;
    // corner to corner, like a selection box: the ellipse fills the dragged rectangle (ux review: centre-out
    // circles started on a feature grew to cover the whole part)
    const circlePts = (x0: number, y0: number, x1: number, y1: number) => {
      const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2, rx = Math.abs(x1 - x0) / 2, ry = Math.abs(y1 - y0) / 2;
      return Array.from({ length: 49 }, (_, i) => { const a = (i / 48) * Math.PI * 2; return cast(cx + rx * Math.cos(a), cy + ry * Math.sin(a)); });
    };
    const onDown = (e: PointerEvent) => {
      if (e.button !== 0) return;
      e.preventDefault(); e.stopPropagation();
      el.setPointerCapture(e.pointerId);
      faces.length = 0;
      down = last = { x: e.clientX, y: e.clientY };
      if (kind === 'pin') { const p = cast(e.clientX, e.clientY); down = null; void addMark('pin', [p], [...faces]); return; }
      useMarkup.setState({ draft: { kind, points: [cast(e.clientX, e.clientY)] } });
    };
    const onMove = (e: PointerEvent) => {
      if (!down) return;
      const d = useMarkup.getState().draft; if (!d) return;
      if (kind === 'stroke') {
        if (Math.hypot(e.clientX - last.x, e.clientY - last.y) < 4) return;
        last = { x: e.clientX, y: e.clientY };
        useMarkup.setState({ draft: { kind, points: [...d.points, cast(e.clientX, e.clientY)] } });
      } else if (kind === 'arrow') {
        useMarkup.setState({ draft: { kind, points: [d.points[0], cast(e.clientX, e.clientY)] } });
      } else if (kind === 'circle') {
        faces.length = 0;
        cast(down.x, down.y);
        useMarkup.setState({ draft: { kind, points: circlePts(down.x, down.y, e.clientX, e.clientY) } });
      }
    };
    const onUp = (e: PointerEvent) => {
      if (!down) return;
      const moved = Math.hypot(e.clientX - down.x, e.clientY - down.y);
      let d = useMarkup.getState().draft;
      // the release point is where an arrow points: cast it even if no move event reached it
      if (d && kind === 'arrow') d = { kind, points: [d.points[0], cast(e.clientX, e.clientY)] };
      down = null;
      useMarkup.setState({ draft: null });
      if (!d || moved < 6) return; // a click is not a mark
      void addMark(kind, d.points, [...faces]);
    };
    const swallow = (e: Event) => e.stopPropagation(); // the click after a stroke must not select a face
    el.addEventListener('click', swallow, true);
    el.addEventListener('pointerdown', onDown, true);
    el.addEventListener('pointermove', onMove);
    el.addEventListener('pointerup', onUp);
    return () => {
      el.removeEventListener('click', swallow, true);
      el.removeEventListener('pointerdown', onDown, true);
      el.removeEventListener('pointermove', onMove);
      el.removeEventListener('pointerup', onUp);
      el.style.cursor = '';
      if (controls) controls.enabled = true;
    };
  }, [tool, gl, camera, scene, controls, clip]);

  return (
    <group renderOrder={20}>
      {items.map((m, i) => <MarkView key={m.id} kind={m.kind} points={m.points.map((p) => p.map((x) => x * 1000) as P3)} n={i + 1} note={m.note} id={m.id} />)}
      {draft && draft.points.length > 0 && <MarkView kind={draft.kind} points={draft.points} n={items.length + 1} />}
    </group>
  );
}

function MarkView({ kind, points, n, note, id }: { kind: MarkKind; points: P3[]; n: number; note?: string; id?: string }) {
  const editing = useMarkup((s) => !!id && s.editing === id);
  const scale = useMemo(() => { const b = modelBox(); return b.isEmpty() ? 100 : b.getSize(new THREE.Vector3()).length(); }, []);
  const head = useMemo(() => {
    if (kind !== 'arrow' || points.length < 2) return null;
    const a = new THREE.Vector3(...points[0]), b = new THREE.Vector3(...points[points.length - 1]);
    const dir = b.clone().sub(a); if (dir.length() < 1e-6) return null;
    const q = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), dir.normalize());
    return { pos: b.toArray() as P3, q };
  }, [kind, points]);
  const label = points[0];
  return (
    <group>
      {kind === 'pin'
        ? <mesh position={points[0]} renderOrder={21}><sphereGeometry args={[scale * 0.008, 16, 12]} /><meshBasicMaterial color={MARK_COLOR} depthTest={false} transparent /></mesh>
        : points.length > 1 && <Line points={points} color={MARK_COLOR} lineWidth={3} depthTest={false} transparent renderOrder={21} />}
      {head && <mesh position={head.pos} quaternion={head.q} renderOrder={21}><coneGeometry args={[scale * 0.012, scale * 0.035, 16]} /><meshBasicMaterial color={MARK_COLOR} depthTest={false} transparent /></mesh>}
      {label && (
        <Html position={label} zIndexRange={[4, 0]} style={{ pointerEvents: editing ? 'auto' : 'none' }}>
          <div className="mark-label" onPointerDown={(e) => e.stopPropagation()}>
            <span className="mark-num">{n}</span>
            {editing ? <NoteInput id={id!} initial={note ?? ''} /> : note && <span className="mark-note">{note}</span>}
          </div>
        </Html>
      )}
    </group>
  );
}

function NoteInput({ id, initial }: { id: string; initial: string }) {
  const [v, setV] = useState(initial);
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => { ref.current?.focus(); }, []);
  return (
    <form onSubmit={(e) => { e.preventDefault(); setMarkNote(id, v.trim()); }}>
      <input ref={ref} className="mark-input" value={v} placeholder="note (optional), Enter" onChange={(e) => setV(e.target.value)} onBlur={() => setMarkNote(id, v.trim())} />
    </form>
  );
}
