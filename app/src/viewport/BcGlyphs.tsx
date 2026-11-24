import { useMemo } from 'react';
import * as THREE from 'three';
import { Html, Line } from '@react-three/drei';
import { useStore, regionFaces } from '../state/store';
import { useView } from '../state/view';
import { useMode } from '../lib/words';
import { classify, samplePoints, bcLabel, type Bc, type ClassifiedBc } from '../lib/bcs';

// The selected study's loads and supports, drawn on their faces (design note 1, read-only for now).
// Arrow length is one fixed fraction of the model until study.eval (approved CR) gives magnitudes.
const COLOR: Record<string, string> = { support: '#2dd4bf', load: '#f97316', flux: '#fbbf24', fixed_value: '#a78bfa' };
const UP = new THREE.Vector3(0, 1, 0);

export function BcGlyphs() {
  const study = useStore((s) => s.study) as any;
  const meshes = useStore((s) => s.meshes);
  const plain = (useMode((s) => s.mode) ?? 'plain') === 'plain';
  const size = useMemo(() => {
    let r = 0;
    for (const t of Object.values(meshes)) r = Math.max(r, ...[0, 1, 2].map((j) => (t.bbox[1][j] - t.bbox[0][j]) * 1000));
    return r || 100;
  }, [meshes]);
  const items = useMemo(() => {
    const bcs = (study?.boundary_conditions ?? []) as Bc[];
    return bcs.map((bc) => {
      const c = classify(bc, study);
      if (c.kind === 'none') return null;
      const faces = regionFaces(bc.on);
      const pts = Object.entries(groupByPart(faces)).flatMap(([part, f]) => (meshes[part] ? samplePoints(meshes[part], f, 5) : []));
      return pts.length ? { c, pts } : null;
    }).filter(Boolean) as { c: ClassifiedBc; pts: ReturnType<typeof samplePoints> }[];
  }, [study, meshes]);
  if (!items.length) return null;
  const s = size * 0.025, L = size * 0.12;
  return (
    <group>
      {items.map(({ c, pts }, i) => (
        <group key={i}>
          {pts.map((q, k) => <Glyph key={k} c={c} p={q.p} n={q.normal} s={s} L={L} />)}
          <Html position={offset(pts[0].p, pts[0].normal, c.kind === 'support' ? s * 1.6 : L * 1.1)} zIndexRange={[4, 0]} className="bc-label" center>
            <span style={{ borderColor: COLOR[c.kind] }} title={`${c.bc.type} on ${c.bc.on}${c.bc.expr ? `: ${c.bc.expr}` : ''}`}>{bcLabel(c, plain)}</span>
          </Html>
        </group>
      ))}
    </group>
  );
}

function groupByPart(faces: { part: string; face_index: number }[]): Record<string, number[]> {
  const out: Record<string, number[]> = {};
  for (const f of faces) (out[f.part] ??= []).push(f.face_index);
  return out;
}
const offset = (p: number[], n: number[], d: number): [number, number, number] => [p[0] + n[0] * d, p[1] + n[1] * d, p[2] + n[2] * d];

function Glyph({ c, p, n, s, L }: { c: ClassifiedBc; p: [number, number, number]; n: [number, number, number]; s: number; L: number }) {
  const color = COLOR[c.kind];
  if (c.kind === 'fixed_value') return null; // a tag is enough
  if (c.kind === 'support') {
    // a cone whose tip touches the face, pointing into it
    const into = new THREE.Vector3(-n[0], -n[1], -n[2]);
    const q = new THREE.Quaternion().setFromUnitVectors(UP, into.clone().negate());
    return (
      <mesh position={offset(p, n, s * 0.5)} quaternion={q} raycast={() => null}>
        <coneGeometry args={[s * 0.45, s, 12]} />
        <meshBasicMaterial color={color} transparent opacity={0.85} depthTest={false} />
      </mesh>
    );
  }
  // loads and heat: an arrow ending at the face; loads along their direction, heat into the face
  let d: THREE.Vector3;
  if (c.kind === 'load' && c.dir?.kind === 'vector') d = new THREE.Vector3(...c.dir.v).normalize();
  else if (c.kind === 'load' && c.dir?.kind === 'normal') d = new THREE.Vector3(...n).multiplyScalar(c.dir.sign);
  else d = new THREE.Vector3(-n[0], -n[1], -n[2]);
  // keep the arrow outside the part: a load pointing into the face ends at it (a push); one pointing out of the
  // face starts at it (a pull); otherwise a downward load on a bottom face was drawn inside the part
  const out = d.dot(new THREE.Vector3(...n)) > 0;
  const tip = out ? new THREE.Vector3(...p).addScaledVector(d, L) : new THREE.Vector3(...p);
  const tail = tip.clone().addScaledVector(d, -L);
  const head = tip.clone().addScaledVector(d, -s * 0.9);
  const q = new THREE.Quaternion().setFromUnitVectors(UP, d);
  return (
    <group>
      <Line points={[tail, head]} color={color} lineWidth={c.kind === 'flux' ? 1.6 : 2.4} dashed={c.kind === 'flux'} dashSize={s * 0.6} gapSize={s * 0.4} depthTest={false} />
      <mesh position={tip.clone().addScaledVector(d, -s * 0.45).toArray() as [number, number, number]} quaternion={q} raycast={() => null}>
        <coneGeometry args={[s * 0.4, s * 0.9, 12]} />
        <meshBasicMaterial color={color} depthTest={false} />
      </mesh>
    </group>
  );
}
