import { useMemo, useState } from 'react';
import * as THREE from 'three';
import { Grid, Html, Line } from '@react-three/drei';
import type { ThreeEvent } from '@react-three/fiber';
import { useStore, addSketchShape, type SketchShape } from '../state/store';
import { frameMatrix } from './meshes';
import { palette } from '../theme';

const snap = (x: number) => Math.round(x); // 1 mm grid
type P2 = [number, number];

function shapePoints(s: SketchShape): THREE.Vector3[] {
  if (s.type === 'rect') {
    const [cx, cy] = s.c, w = s.w / 2, h = s.h / 2;
    return [[cx - w, cy - h], [cx + w, cy - h], [cx + w, cy + h], [cx - w, cy + h], [cx - w, cy - h]].map(([x, y]) => new THREE.Vector3(x, y, 0));
  }
  if (s.type === 'circle') return Array.from({ length: 65 }, (_, i) => { const t = (i / 64) * Math.PI * 2; return new THREE.Vector3(s.c[0] + s.r * Math.cos(t), s.c[1] + s.r * Math.sin(t), 0); });
  return [new THREE.Vector3(s.a[0], s.a[1], 0), new THREE.Vector3(s.b[0], s.b[1], 0)];
}

export function SketchLayer() {
  const sk = useStore((s) => s.sketch);
  const tool = useStore((s) => s.tool);
  const [start, setStart] = useState<P2 | null>(null);
  const [cur, setCur] = useState<P2 | null>(null);
  const m = useMemo(() => (sk ? frameMatrix(sk.frame.origin, sk.frame.x_dir, sk.frame.normal) : new THREE.Matrix4()), [sk?.frame]);
  const inv = useMemo(() => m.clone().invert(), [m]);
  if (!sk) return null;

  const local = (e: ThreeEvent<PointerEvent>): P2 => { const p = e.point.clone().applyMatrix4(inv); return [snap(p.x), snap(p.y)]; };
  const draft: SketchShape | null = start && cur ? toShape(tool, start, cur) : null;

  return (
    <group matrixAutoUpdate={false} matrix={m}>
      <group position={[0, 0, 0.05]}>
      {/* drei Grid lies in its XZ plane; rotate it into the sketch's XY */}
      <Grid rotation={[Math.PI / 2, 0, 0]} args={[400, 400]} cellSize={1} sectionSize={10} cellColor={palette.grid} sectionColor={palette.accent} sectionThickness={0.6} cellThickness={0.4} fadeDistance={260} fadeStrength={1.5} infiniteGrid />
      <mesh
        onPointerDown={(e) => {
          if (tool === 'select') return;
          e.stopPropagation();
          const p = local(e);
          if (tool === 'line') {
            if (start) { if (p[0] !== start[0] || p[1] !== start[1]) addSketchShape({ type: 'line', a: start, b: p }); setStart(p); }
            else setStart(p);
            return;
          }
          setStart(p); setCur(p);
        }}
        onPointerMove={(e) => { if (tool !== 'select') { e.stopPropagation(); setCur(local(e)); } }}
        onPointerUp={(e) => {
          if (tool === 'line' || !start) return;
          e.stopPropagation();
          const s = toShape(tool, start, local(e));
          if (s && isReal(s)) addSketchShape(s);
          setStart(null);
        }}
        onDoubleClick={() => { if (tool === 'line') setStart(null); }}
        onContextMenu={() => setStart(null)}
      >
        <planeGeometry args={[4000, 4000]} />
        <meshBasicMaterial transparent opacity={0} depthWrite={false} side={THREE.DoubleSide} />
      </mesh>
      {sk.shapes.map((s, i) => <Line key={i} points={shapePoints(s)} color={palette.sketch} lineWidth={1.6} />)}
      {draft && isReal(draft) && <Line points={shapePoints(draft)} color={palette.sketchDraft} lineWidth={1.6} dashed dashSize={2} gapSize={1.2} />}
      {draft && isReal(draft) && cur && <Html position={[cur[0], cur[1], 0]} zIndexRange={[3, 0]} className="vp-dim">{describe(draft)}</Html>}
      {tool === 'line' && start && cur && <Line points={[new THREE.Vector3(start[0], start[1], 0), new THREE.Vector3(cur[0], cur[1], 0)]} color={palette.sketchDraft} lineWidth={1.6} dashed dashSize={2} gapSize={1.2} />}
      {cur && <mesh position={[cur[0], cur[1], 0]} raycast={() => null}><circleGeometry args={[0.6, 16]} /><meshBasicMaterial color={palette.accent} /></mesh>}
      </group>
    </group>
  );
}

function toShape(tool: string, a: P2, b: P2): SketchShape | null {
  if (tool === 'rect') return { type: 'rect', c: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], w: Math.abs(b[0] - a[0]), h: Math.abs(b[1] - a[1]) };
  if (tool === 'circle') return { type: 'circle', c: a, r: Math.hypot(b[0] - a[0], b[1] - a[1]) };
  if (tool === 'line') return { type: 'line', a, b };
  return null;
}
const isReal = (s: SketchShape) => (s.type === 'rect' ? s.w > 0 && s.h > 0 : s.type === 'circle' ? s.r > 0 : s.a[0] !== s.b[0] || s.a[1] !== s.b[1]);
function describe(s: SketchShape) {
  if (s.type === 'rect') return `${s.w} × ${s.h} mm`;
  if (s.type === 'circle') return `⌀ ${Number((2 * s.r).toFixed(2))} mm`;
  return `${Number(Math.hypot(s.b[0] - s.a[0], s.b[1] - s.a[1]).toFixed(2))} mm`;
}
