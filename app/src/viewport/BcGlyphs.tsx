import { useMemo, useState } from 'react';
import { setBoundaryCondition } from '../state/store';
import { DIRS, loadFrom, loadExpr, forceExpr } from '../panels/SelectionBar';
import * as THREE from 'three';
import { Html, Line } from '@react-three/drei';
import { useStore, regionFaces } from '../state/store';
import { useView } from '../state/view';
import { useMode } from '../lib/words';
import { classify, samplePoints, bcLabel, faceExtent, glyphSize, type Bc, type ClassifiedBc } from '../lib/bcs';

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
    for (const t of Object.values(meshes)) if (t.bbox) r = Math.max(r, ...[0, 1, 2].map((j) => (t.bbox![1][j] - t.bbox![0][j]) * 1000));
    return r || 100;
  }, [meshes]);
  const items = useMemo(() => {
    const bcs = (study?.boundary_conditions ?? []) as Bc[];
    return bcs.map((bc, index) => {
      const c = classify(bc, study);
      if (c.kind === 'none') return null;
      const faces = regionFaces(bc.on);
      // per face, so every face of a region shows (sampling across faces put all points on the biggest one)
      const per = Math.max(1, Math.min(3, Math.floor(6 / Math.max(1, faces.length))));
      const pts = faces.flatMap((f) => (meshes[f.part] ? samplePoints(meshes[f.part], [f.face_index], per) : []));
      const ext = Math.max(0, ...Object.entries(byPart(faces)).map(([part, f]) => (meshes[part] ? faceExtent(meshes[part], f) : 0)));
      return pts.length ? { c, pts, index, ext } : null;
    }).filter(Boolean) as { c: ClassifiedBc; pts: ReturnType<typeof samplePoints>; index: number; ext: number }[];
  }, [study, meshes]);
  const [open, setOpen] = useState<number | null>(null);
  if (!items.length) return null;
  return (
    <group>
      {items.map(({ c, pts, index, ext }, i) => { const s = glyphSize(ext, size), L = s * 4.8; return (
        <group key={i}>
          {pts.map((q, k) => <Glyph key={k} c={c} p={q.p} n={q.normal} s={s} L={L} />)}
          <Html position={offset(pts[0].p, pts[0].normal, c.kind === 'support' ? s * 1.6 : L * 1.1)} zIndexRange={[4, 0]} className="bc-label" center>
            {open === index
              ? <BcEditor c={c} studyId={study.id} index={index} onClose={() => setOpen(null)} />
              : <button className="bc-tag" onPointerDown={(e) => e.stopPropagation()} style={{ borderColor: COLOR[c.kind] }} title={`${c.bc.type} on ${c.bc.on}${c.bc.expr ? `: ${c.bc.expr}` : ''}. Click to change or delete.`} onClick={() => setOpen(index)}>{bcLabel(c, plain)}</button>}
          </Html>
        </group>
      ); })}
    </group>
  );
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
      {/* a dark halo under every arrow: amber on a hot heatmap was invisible (real rocket result) */}
      <Line points={[tail, head]} color="#0b0d10" lineWidth={(c.kind === 'flux' ? 1.6 : 2.4) + 2.5} depthTest={false} transparent opacity={0.85} renderOrder={6} />
      <Line points={[tail, head]} color={color} lineWidth={c.kind === 'flux' ? 1.6 : 2.4} dashed={c.kind === 'flux'} dashSize={s * 0.6} gapSize={s * 0.4} depthTest={false} transparent opacity={1} renderOrder={7} />
      <mesh position={tip.clone().addScaledVector(d, -s * 0.45).toArray() as [number, number, number]} quaternion={q} raycast={() => null} renderOrder={7}>
        <coneGeometry args={[s * 0.4, s * 0.9, 12]} />
        <meshBasicMaterial color={color} depthTest={false} transparent opacity={1} />
      </mesh>
      <mesh position={tip.clone().addScaledVector(d, -s * 0.45).toArray() as [number, number, number]} quaternion={q} scale={1.35} raycast={() => null} renderOrder={6}>
        <coneGeometry args={[s * 0.4, s * 0.9, 12]} />
        <meshBasicMaterial color="#0b0d10" depthTest={false} transparent opacity={0.85} />
      </mesh>
    </group>
  );
}

/** Change or delete one condition (design note 1, editing half). Writes through study.put + validate. */
function BcEditor({ c, studyId, index, onClose }: { c: ClassifiedBc; studyId: string; index: number; onClose: () => void }) {
  const back = c.kind === 'load' && c.bc.expr ? loadFrom(c.bc.expr) : null;
  const [amount, setAmount] = useState(back?.amount ?? '');
  const [dir, setDir] = useState(back?.dir ?? 'down');
  const [expr, setExpr] = useState(c.bc.expr ?? '');
  const [axes, setAxes] = useState<string[]>(c.bc.components ?? ['x', 'y', 'z']);
  const [err, setErr] = useState<string | null>(null);
  const save = async (next: Record<string, unknown> | null) => {
    const errs = await setBoundaryCondition(studyId, index, next);
    if (errs === null) return;
    if (errs.length) setErr(`Saved, but the study does not validate: ${errs.join('; ')}`); else onClose();
  };
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (c.kind === 'load' && back) {
      const x = loadExpr(amount, dir, c.bc.on);
      if (!x || !forceExpr(amount)) { setErr('Type a force (98 N) or a mass (10 kg).'); return; }
      void save({ ...c.bc, expr: x });
    } else if (c.kind === 'support') {
      const all = axes.length === 3;
      const { components: _c, ...rest } = c.bc;
      void save(all ? rest : { ...rest, components: axes });
    } else void save({ ...c.bc, expr });
  };
  return (
    <form className="bc-edit" onSubmit={submit} onPointerDown={(e) => e.stopPropagation()}>
      {c.kind === 'load' && back && <>
        <input autoFocus value={amount} onChange={(e) => setAmount(e.target.value)} aria-label="Total force or mass" style={{ width: 70 }} />
        <select value={dir} onChange={(e) => setDir(e.target.value)} aria-label="Direction">{DIRS.map((d) => <option key={d.k} value={d.k}>{d.label}</option>)}</select>
      </>}
      {c.kind === 'support' && ['x', 'y', 'z'].map((a) => (
        <label key={a} className="bc-axis"><input type="checkbox" checked={axes.includes(a)} onChange={(e) => setAxes(e.target.checked ? [...axes, a].sort() : axes.filter((x) => x !== a))} />{a}</label>
      ))}
      {(c.kind === 'flux' || c.kind === 'fixed_value' || (c.kind === 'load' && !back)) && <input autoFocus value={expr} onChange={(e) => setExpr(e.target.value)} aria-label="Expression" className="mono" style={{ width: 200 }} />}
      <button className="solid-btn" type="submit">Save</button>
      <button className="ghost-btn danger" type="button" onClick={() => void save(null)}>Delete</button>
      <button className="link" type="button" onClick={onClose}>Cancel</button>
      {err && <span className="sel-msg">{err}</span>}
    </form>
  );
}

function byPart(faces: { part: string; face_index: number }[]): Record<string, number[]> {
  const out: Record<string, number[]> = {};
  for (const f of faces) (out[f.part] ??= []).push(f.face_index);
  return out;
}
