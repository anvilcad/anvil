import { useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { useThree, type ThreeEvent } from '@react-three/fiber';
import { Html } from '@react-three/drei';
import { useStore, commitTransform } from '../state/store';
import type { Vec3 } from '../rpc/types';
import { M2MM } from './meshes';

const AXES: { key: 'x' | 'y' | 'z'; dir: Vec3; color: string }[] = [
  { key: 'x', dir: [1, 0, 0], color: '#e5484d' },
  { key: 'y', dir: [0, 1, 0], color: '#3fb950' },
  { key: 'z', dir: [0, 0, 1], color: '#3c7bff' },
];
type Drag = { kind: 'move' | 'rotate'; axis: number; start: number; value: number; snapNote?: string };

function boxOf(part: string): THREE.Box3 | null {
  const t = useStore.getState().meshes[part];
  if (!t || !t.positions.length) return null;
  return new THREE.Box3().setFromArray(t.positions.map((x) => x * M2MM));
}

/**
 * Snap targets for moving along one axis: the moving part's min/max land on
 * any other part's min/max (flush contact or alignment) within 1.5 mm.
 */
function snapMove(part: string, axis: number, d: number): { d: number; note?: string } {
  const me = boxOf(part);
  if (!me) return { d };
  const a = (['x', 'y', 'z'] as const)[axis];
  let best: { d: number; note: string; err: number } | null = null;
  // snap window scales with the scene: a fixed mm window is too tight on big drags
  const scene = new THREE.Box3();
  for (const id of Object.keys(useStore.getState().meshes)) { const b = boxOf(id); if (b) scene.union(b); }
  const tol = Math.max(1.5, 0.04 * scene.getSize(new THREE.Vector3()).length());
  for (const other of Object.keys(useStore.getState().meshes)) {
    if (other === part) continue;
    const ob = boxOf(other);
    if (!ob) continue;
    for (const [mine, mineName] of [[me.min[a], 'min'], [me.max[a], 'max'], [(me.min[a] + me.max[a]) / 2, 'centre']] as const) {
      for (const [theirs, theirName] of [[ob.min[a], 'min'], [ob.max[a], 'max'], [(ob.min[a] + ob.max[a]) / 2, 'centre']] as const) {
        // centres align with centres; extents go flush with extents
        if ((mineName === 'centre') !== (theirName === 'centre')) continue;
        const target = theirs - mine;
        const err = Math.abs(target - d);
        if (err < tol && (!best || err < best.err)) best = { d: target, err, note: mineName === 'centre' ? `centred on ${other} in ${a}` : `${mineName} ${a} flush with ${other} ${theirName} ${a}` };
      }
    }
  }
  return best ? { d: best.d, note: best.note } : { d };
}

export function TransformGizmo({ part }: { part: string }) {
  const { camera, gl, controls } = useThree() as any;
  const tess = useStore((s) => s.meshes[part]);
  const center = useMemo(() => { const b = boxOf(part); return b ? b.getCenter(new THREE.Vector3()) : new THREE.Vector3(); }, [tess, part]);
  const size = useMemo(() => { const b = boxOf(part); return b ? Math.max(12, Math.min(60, b.getSize(new THREE.Vector3()).length() * 0.45)) : 20; }, [tess, part]);
  const [drag, setDrag] = useState<Drag | null>(null);
  const [typed, setTyped] = useState<{ kind: Drag['kind']; axis: number; text: string } | null>(null);
  const dragRef = useRef<Drag | null>(null);

  const ray = (ev: PointerEvent) => {
    const r = gl.domElement.getBoundingClientRect();
    const rc = new THREE.Raycaster();
    rc.setFromCamera(new THREE.Vector2(((ev.clientX - r.left) / r.width) * 2 - 1, -((ev.clientY - r.top) / r.height) * 2 + 1), camera);
    return rc.ray;
  };
  // parameter along an axis line through the centre, closest to the mouse ray
  const alongAxis = (ev: PointerEvent, axis: number) => {
    const n = new THREE.Vector3(...AXES[axis].dir), rr = ray(ev);
    const w0 = center.clone().sub(rr.origin), b = n.dot(rr.direction), dd = n.dot(w0), e = rr.direction.dot(w0);
    const den = 1 - b * b;
    return den < 1e-6 ? 0 : (b * e - dd) / den;
  };
  // angle of the mouse ray's hit on the ring's plane, around the axis
  const angleAround = (ev: PointerEvent, axis: number) => {
    const n = new THREE.Vector3(...AXES[axis].dir);
    const hit = ray(ev).intersectPlane(new THREE.Plane().setFromNormalAndCoplanarPoint(n, center), new THREE.Vector3());
    if (!hit) return null;
    const u = new THREE.Vector3(...AXES[(axis + 1) % 3].dir), v = new THREE.Vector3().crossVectors(n, u);
    const p = hit.sub(center);
    return THREE.MathUtils.radToDeg(Math.atan2(p.dot(v), p.dot(u)));
  };

  const preview = (kind: Drag['kind'], axis: number, value: number) => {
    const dir = AXES[axis].dir;
    useStore.setState({ transformPreview: kind === 'move'
      ? { part, translate: dir.map((x) => x * value) as Vec3 }
      : { part, translate: [0, 0, 0], rotate: { axis: dir, origin: center.toArray() as Vec3, angle: value } } });
  };
  const commit = (kind: Drag['kind'], axis: number, value: number) => {
    if (Math.abs(value) < 1e-6) { useStore.setState({ transformPreview: null }); return; }
    const dir = AXES[axis].dir;
    void commitTransform(part, kind === 'move'
      ? { translate: dir.map((x) => x * value) as Vec3 }
      : { rotate: { axis: dir, origin: center.toArray() as Vec3, angle: value } });
  };

  const begin = (kind: Drag['kind'], axis: number) => (e: ThreeEvent<PointerEvent>) => {
    e.stopPropagation();
    const start = kind === 'move' ? alongAxis(e.nativeEvent, axis) : angleAround(e.nativeEvent, axis) ?? 0;
    dragRef.current = { kind, axis, start, value: 0 };
    setDrag(dragRef.current);
    if (controls) controls.enabled = false;
    const move = (ev: PointerEvent) => {
      const d0 = dragRef.current!;
      let value: number, snapNote: string | undefined;
      if (kind === 'move') {
        const raw = alongAxis(ev, axis) - d0.start;
        const step = ev.shiftKey ? 0.1 : 1;
        const s = ev.altKey ? { d: raw } : snapMove(part, axis, raw);
        value = s.note ? s.d : Math.round(raw / step) * step;
        snapNote = s.note;
      } else {
        const a = angleAround(ev, axis);
        if (a === null) return;
        let raw = a - d0.start; while (raw > 180) raw -= 360; while (raw < -180) raw += 360;
        const step = ev.shiftKey ? 1 : 5;
        value = Math.round(raw / step) * step;
      }
      dragRef.current = { ...d0, value, snapNote };
      setDrag(dragRef.current);
      preview(kind, axis, value);
    };
    const up = () => {
      window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up);
      if (controls) controls.enabled = true;
      const d0 = dragRef.current!;
      dragRef.current = null; setDrag(null);
      commit(d0.kind, d0.axis, d0.value);
    };
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
  };

  const label = drag ? (drag.kind === 'move' ? `${drag.value >= 0 ? '+' : ''}${Number(drag.value.toFixed(2))} mm ${AXES[drag.axis].key}` : `${drag.value >= 0 ? '+' : ''}${drag.value}° about ${AXES[drag.axis].key}`) : null;
  return (
    <group position={center}>
      {AXES.map((ax, i) => {
        const q = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), new THREE.Vector3(...ax.dir));
        const rq = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 0, 1), new THREE.Vector3(...ax.dir));
        const active = drag?.axis === i;
        return (
          <group key={ax.key}>
            <group quaternion={q}>
              <mesh userData={{ gizmo: true }} position={[0, size * 0.55, 0]} onPointerDown={begin('move', i)} onDoubleClick={() => setTyped({ kind: 'move', axis: i, text: '' })} renderOrder={6}>
                <cylinderGeometry args={[size * 0.025, size * 0.025, size * 1.1, 10]} />
                <meshBasicMaterial color={ax.color} depthTest={false} transparent opacity={active && drag?.kind === 'move' ? 1 : 0.85} />
              </mesh>
              <mesh userData={{ gizmo: true }} position={[0, size * 1.15, 0]} onPointerDown={begin('move', i)} onDoubleClick={() => setTyped({ kind: 'move', axis: i, text: '' })} renderOrder={6}>
                <coneGeometry args={[size * 0.08, size * 0.2, 16]} />
                <meshBasicMaterial color={ax.color} depthTest={false} />
              </mesh>
            </group>
            <mesh userData={{ gizmo: true }} quaternion={rq} onPointerDown={begin('rotate', i)} onDoubleClick={() => setTyped({ kind: 'rotate', axis: i, text: '' })} renderOrder={6}>
              <torusGeometry args={[size * 0.8, size * 0.018, 8, 64]} />
              <meshBasicMaterial color={ax.color} depthTest={false} transparent opacity={active && drag?.kind === 'rotate' ? 1 : 0.45} />
            </mesh>
          </group>
        );
      })}
      {label && <Html zIndexRange={[3, 0]} className="vp-dim" position={[0, 0, 0]}>{label}{drag?.snapNote ? ` · ${drag.snapNote}` : ''}</Html>}
      {typed && (
        <Html zIndexRange={[3, 0]} className="vp-pushpull" position={[0, 0, 0]}>
          <form onSubmit={(ev) => { ev.preventDefault(); const v = parseFloat(typed.text); setTyped(null); if (Number.isFinite(v)) commit(typed.kind, typed.axis, v); }} onPointerDown={(ev) => ev.stopPropagation()}>
            <input autoFocus aria-label={`${typed.kind === 'move' ? 'Move' : 'Rotate'} along ${AXES[typed.axis].key}`} value={typed.text} placeholder="0" onChange={(ev) => { setTyped({ ...typed, text: ev.target.value }); const v = parseFloat(ev.target.value); preview(typed.kind, typed.axis, Number.isFinite(v) ? v : 0); }}
              onKeyDown={(ev) => { if (ev.key === 'Escape') { setTyped(null); useStore.setState({ transformPreview: null }); } }} />
            <span>{typed.kind === 'move' ? `mm ${AXES[typed.axis].key}` : `° ${AXES[typed.axis].key}`}</span>
          </form>
        </Html>
      )}
    </group>
  );
}
