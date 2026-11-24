import { useEffect, useMemo, useRef, useState } from 'react';
import * as THREE from 'three';
import { useThree, type ThreeEvent } from '@react-three/fiber';
import { Html } from '@react-three/drei';
import type { Tessellation, Pick } from '../rpc/types';
import { useStore, selectFace, addFeature, measurePick, requestPreview, rpc, toast, toggleFace } from '../state/store';
import { partGeometry, edgeGeometry, faceTriangles, geometryFromTriangles, centroid, extrudePreview } from './meshes';
import { palette } from '../theme';
import { useClipPlanes, useCutPlane, isClipped } from './clip';
import { useView, lookOf, usePartColor } from '../state/view';
import { SectionCap } from './SectionCap';

interface Props { tess: Tessellation; ghost?: boolean }

export function PartView({ tess, ghost: ghostProp }: Props) {
  // while sketching every part is see-through, so the sketch plane and strokes are never hidden behind a solid
  const sketchingNow = useStore((s) => !!s.sketch);
  const look = useView((v) => lookOf(v, tess.part));
  const color = usePartColor(tess.part);
  // ghost: faint and not pickable; x-ray: translucent but still pickable
  const ghost = ghostProp || !!tess.consumed_by || sketchingNow || look === 'ghost';
  const xray = !ghost && look === 'xray';
  // a locked Mechanical layer keeps its look but takes no picks or edits; fade is the layer's opacity
  const layerLocked = useView((v) => v.layers.mechanical.locked);
  const fade = useView((v) => v.layers.mechanical.opacity);
  const inert = ghost || layerLocked;
  const faded = !ghost && !xray && fade < 1;
  const geom = useMemo(() => {
    const g = partGeometry(tess);
    // Contract r8/r10: sketch profiles come after the solid's faces, so they form
    // one contiguous index range drawn with the flat translucent material.
    const sk = new Set(tess.sketch_faces ?? []);
    const first = sk.size ? tess.face_ids.findIndex((f) => sk.has(f)) : -1;
    const n = tess.face_ids.length;
    g.clearGroups();
    if (first < 0) g.addGroup(0, n * 3, 0);
    else { if (first > 0) g.addGroup(0, first * 3, 0); g.addGroup(first * 3, (n - first) * 3, 1); }
    return g;
  }, [tess]);
  const edges = useMemo(() => edgeGeometry(tess), [tess]);
  // the closed solid alone (sketch profiles are open sheets and would corrupt the cap's stencil count)
  const solidGeom = useMemo(() => {
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', geom.getAttribute('position'));
    g.setIndex(geom.getIndex());
    const grp = geom.groups.find((x) => x.materialIndex === 0);
    g.setDrawRange(grp?.start ?? 0, grp?.count ?? 0);
    return g;
  }, [geom]);
  const cutPlane = useCutPlane();
  const hover = useStore((s) => s.hover);
  const selection = useStore((s) => s.selection);
  const sketching = useStore((s) => !!s.sketch);
  const highlights = useStore((s) => s.highlights);
  const part = tess.part;
  const clip = useClipPlanes();
  const tp = useStore((s) => (s.transformPreview?.part === tess.part ? s.transformPreview : null));
  const previewMatrix = useMemo(() => {
    if (!tp) return null;
    const m = new THREE.Matrix4();
    if (tp.rotate) {
      const o = new THREE.Vector3(...tp.rotate.origin);
      m.makeTranslation(o.x, o.y, o.z).multiply(new THREE.Matrix4().makeRotationAxis(new THREE.Vector3(...tp.rotate.axis).normalize(), THREE.MathUtils.degToRad(tp.rotate.angle))).multiply(new THREE.Matrix4().makeTranslation(-o.x, -o.y, -o.z));
    }
    return new THREE.Matrix4().makeTranslation(...tp.translate).multiply(m);
  }, [tp]);
  const areas = useMemo(() => faceAreas(tess), [tess]);
  // Coplanar faces tie in the raycast (a sketch profile lying on the face it
  // was drawn on). Prefer the smallest one, so the inner region wins.
  const faceOf = (e: ThreeEvent<PointerEvent | MouseEvent>) => {
    // the move gizmo sits inside the part; when the ray also hits a handle, the handle wins
    if (e.intersections.some((h) => h.object.userData?.gizmo)) return null;
    // r3f keeps one intersection per object, so re-cast against this mesh to see every coplanar hit
    const hits = new THREE.Raycaster(e.ray.origin, e.ray.direction).intersectObject(e.object, false).filter((h) => h.faceIndex != null && !isClipped(clip, h.point));
    if (!hits.length) return e.faceIndex == null ? null : tess.face_ids[e.faceIndex] ?? null;
    const d0 = hits[0].distance;
    let best: number | null = null;
    for (const h of hits) {
      if (h.distance - d0 > 1e-3) break;
      const f = tess.face_ids[h.faceIndex!];
      if (f !== undefined && (best === null || areas[f] < areas[best])) best = f;
    }
    return best;
  };

  const hoverFace = hover?.part === part ? hover.face_index : null;
  const hoverEdgeHere = useStore((s) => s.hoverEdge?.part === part);
  const partMode = useStore((s) => s.pickCycle === 2 && (s.hover?.part === part || s.edgeCandidate?.part === part));
  const selFace = selection?.part === part ? selection.face_index : null;
  const multi = useStore((s) => (s.faceMulti?.part === part ? s.faceMulti.faces : null));

  if (look === 'hidden') return null;
  return (
    <group matrixAutoUpdate={!previewMatrix} matrix={previewMatrix ?? undefined} key={previewMatrix ? 'preview' : 'live'}>
      <mesh
        geometry={geom}
        userData={{ markPart: part, tess, ghost }}
        onPointerMove={(e) => {
          if (sketching || inert) return;
          const f = faceOf(e);
          if (f === null) return; // clipped away: let whatever is behind take it
          e.stopPropagation();
          const h = useStore.getState().hover;
          if (f !== null && (h?.part !== part || h.face_index !== f)) useStore.setState({ hover: { part, face_index: f } });
        }}
        onPointerOut={() => { if (useStore.getState().hover?.part === part) useStore.setState({ hover: null }); }}
        onClick={(e) => {
          if (sketching || inert || e.delta > 4) return;
          if (useStore.getState().hoverEdge) { e.stopPropagation(); return; }
          if (useStore.getState().pickCycle === 2) {
            // Tab chose the whole part
            e.stopPropagation();
            if (useStore.getState().tool === 'measure') void measurePick({ part, point: e.point.toArray() as [number, number, number] });
            else useStore.setState({ activePart: part, selection: null, edgeSel: null, pickCycle: 0 });
            return;
          }
          if (useStore.getState().tool === 'measure') {
            const f = faceOf(e);
            if (f === null) return;
            e.stopPropagation();
            void measurePick({ part, face_index: f, point: e.point.toArray() as [number, number, number] });
            return;
          }
          const f = faceOf(e);
          if (f === null) return;
          e.stopPropagation();
          const hook = useStore.getState().facePickHook;
          if (hook) { void rpc<Pick>('geometry.pick', { part, face_index: f }).then(hook).catch((err) => toast(String(err.message ?? err), 'error')); return; }
          if (e.shiftKey || e.ctrlKey || e.metaKey) { void toggleFace(part, f); return; } // multi-select (design note 2)
          useStore.setState({ edgeSel: null });
          void selectFace({ part, face_index: f });
        }}
      >
        <meshStandardMaterial
          key={ghost ? 'ghost' : xray ? 'xray' : faded ? 'faded' : 'solid'} /* three does not recompile when `transparent` flips; a new material does */
          attach="material-0"
          clippingPlanes={clip} clipShadows side={clip.length && !cutPlane ? THREE.DoubleSide : THREE.FrontSide}
          color={color} roughness={0.62} metalness={0.08}
          transparent={ghost || xray || faded} opacity={ghost ? 0.12 : xray ? 0.3 : faded ? fade : 1} depthWrite={!ghost && !xray && !faded}
          polygonOffset polygonOffsetFactor={1} polygonOffsetUnits={1}
        />
        <meshBasicMaterial attach="material-1" clippingPlanes={clip} color={palette.sketchFill} transparent opacity={ghost ? 0.05 : 0.28} depthWrite={false} side={THREE.DoubleSide} polygonOffset polygonOffsetFactor={-4} polygonOffsetUnits={-4} />
      </mesh>
      <lineSegments geometry={edges}>
        <lineBasicMaterial color={palette.edge} transparent opacity={ghost ? 0.25 : 0.9} clippingPlanes={clip} />
      </lineSegments>
      {cutPlane && !ghost && !xray && !faded && !previewMatrix && <SectionCap geometry={solidGeom} clip={clip} color={color} />}
      {partMode && <FaceOverlay tess={tess} faces={[...new Set(tess.face_ids)]} color={palette.hover} opacity={0.22} />}
      {!partMode && hoverFace !== null && hoverFace !== selFace && !hoverEdgeHere && <FaceOverlay tess={tess} faces={[hoverFace]} color={palette.hover} opacity={0.35} />}
      {selFace !== null && <FaceOverlay tess={tess} faces={[selFace]} color={palette.accent} opacity={0.55} />}
      {multi && multi.length > 0 && <FaceOverlay tess={tess} faces={multi.map((f) => f.face_index)} color={palette.accent} opacity={0.55} />}
      {highlights.map((h, i) => {
        const faces = h.faces.filter((f) => f.part === part).map((f) => f.face_index);
        return faces.length ? <FaceOverlay key={i} tess={tess} faces={faces} color={h.color} opacity={0.6} label={h.label} /> : null;
      })}
      {selFace !== null && selection?.pick?.frame && !sketching && !inert && <PushPull tess={tess} face={selFace} />}
      {selFace !== null && selection?.pick && (selection.pick.sketch || /\.profile\[\d+\]$/.test(selection.pick.ref)) && !sketching && !inert && <ProfileOps tess={tess} face={selFace} sketchId={selection.pick.feature} profileRef={selection.pick.ref} />}
    </group>
  );
}

function faceAreas(t: Tessellation): number[] {
  const out: number[] = [];
  const p = t.positions;
  for (let tri = 0; tri < t.face_ids.length; tri++) {
    const [a, b, c] = [t.indices[tri * 3], t.indices[tri * 3 + 1], t.indices[tri * 3 + 2]];
    const ux = p[b * 3] - p[a * 3], uy = p[b * 3 + 1] - p[a * 3 + 1], uz = p[b * 3 + 2] - p[a * 3 + 2];
    const vx = p[c * 3] - p[a * 3], vy = p[c * 3 + 1] - p[a * 3 + 1], vz = p[c * 3 + 2] - p[a * 3 + 2];
    const ar = Math.hypot(uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx) / 2;
    const f = t.face_ids[tri];
    out[f] = (out[f] ?? 0) + ar;
  }
  return out;
}

function FaceOverlay({ tess, faces, color, opacity, label }: { tess: Tessellation; faces: number[]; color: string; opacity: number; label?: string }) {
  const key = faces.join(',');
  const tris = useMemo(() => faceTriangles(tess, new Set(faces)), [tess, key]);
  const g = useMemo(() => geometryFromTriangles(tris), [tris]);
  const c = useMemo(() => centroid(tris), [tris]);
  return (
    <group>
      <mesh geometry={g} raycast={() => null} renderOrder={2}>
        <meshBasicMaterial color={color} transparent opacity={opacity} depthWrite={false} side={THREE.DoubleSide} polygonOffset polygonOffsetFactor={-2} polygonOffsetUnits={-2} />
      </mesh>
      {label && <Html position={c} center zIndexRange={[3, 0]} className="vp-label" style={{ borderColor: color }}>{label}</Html>}
    </group>
  );
}

// Push/pull: drag the selected planar face (or its arrow) along its normal.
// Releasing emits feature.add {op:"extrude", on:<face ref>, distance}.
function PushPull({ tess, face }: { tess: Tessellation; face: number }) {
  const pick = useStore((s) => s.selection?.pick);
  const { camera, gl, controls } = useThree() as any;
  const tris = useMemo(() => faceTriangles(tess, new Set([face])), [tess, face]);
  const c = useMemo(() => centroid(tris), [tris]);
  const n = useMemo(() => new THREE.Vector3(...(pick?.frame?.normal ?? [0, 0, 1])).normalize(), [pick]);
  const [d, setD] = useState(0);
  const [dragging, setDragging] = useState(false);
  const [typed, setTyped] = useState<string | null>(null);
  const [opts, setOpts] = useState<PullOpts>(DEFAULT_PULL);
  const [optsOpen, setOptsOpen] = useState(false);
  const plain = isPlainPull(opts);
  const feature = (dist: number) => pullFeature(pick!.ref, dist, opts);
  // instant client ghost of a straight prism; the engine preview (when available) replaces it with the real result
  const enginePv = useStore((s) => s.preview.supported && s.preview.part === tess.part && !!s.preview.tess);
  const preview = useMemo(() => (Math.abs(d) > 1e-6 && !enginePv && plain ? extrudePreview(tris, n, d) : null), [tris, n, d, enginePv, plain]);
  const needsDistance = opts.extent === 'distance';
  useEffect(() => {
    if (!pick || (needsDistance && Math.abs(d) < 0.01) || (opts.extent === 'until' && !opts.until)) { requestPreview(tess.part, null); return; }
    requestPreview(tess.part, feature(d)); // new_part too: the engine previews the would-be part (abe3029)
  }, [d, pick?.ref, tess.part, opts]);
  const pvError = useStore((s) => (s.preview.part === tess.part ? s.preview.error : undefined));
  useEffect(() => () => requestPreview(tess.part, null), [tess.part]);
  const quat = useMemo(() => new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), n), [n]);
  const quatInto = useMemo(() => new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), n.clone().negate()), [n]);
  const size = useMemo(() => { const b = new THREE.Box3().setFromArray(tris); return Math.max(6, Math.min(30, b.getSize(new THREE.Vector3()).length() * 0.35)); }, [tris]);
  const anchor = useRef<THREE.Vector3 | null>(null);

  const commit = async (dist: number) => {
    if (!pick || (needsDistance && Math.abs(dist) < 0.01) || (opts.extent === 'until' && !opts.until)) { setD(0); return; }
    await addFeature(tess.part, feature(dist));
    setD(0);
  };
  useEffect(() => () => { if (useStore.getState().facePickHook) useStore.setState({ facePickHook: null }); }, []);

  const distanceAt = (ev: PointerEvent) => {
    const rect = gl.domElement.getBoundingClientRect();
    const ndc = new THREE.Vector2(((ev.clientX - rect.left) / rect.width) * 2 - 1, -((ev.clientY - rect.top) / rect.height) * 2 + 1);
    const ray = new THREE.Raycaster(); ray.setFromCamera(ndc, camera);
    // closest point on the normal line through the anchor to the mouse ray
    const P0 = anchor.current!, dir = ray.ray.direction, Q0 = ray.ray.origin;
    const w0 = P0.clone().sub(Q0);
    const b = n.dot(dir), dd = n.dot(w0), e = dir.dot(w0);
    const den = 1 - b * b;
    if (den < 1e-6) return d;
    const t = (b * e - dd) / den;
    const step = ev.shiftKey ? 0.1 : 0.5;
    return Math.round(t / step) * step;
  };

  const begin = (e: ThreeEvent<PointerEvent>) => {
    e.stopPropagation();
    anchor.current = c.clone();
    setDragging(true);
    if (controls) controls.enabled = false;
    let last = 0;
    const move = (ev: PointerEvent) => { last = distanceAt(ev); setD(last); };
    const up = () => {
      window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up);
      setDragging(false);
      if (controls) controls.enabled = true;
      void commit(last);
    };
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
  };

  // a cut goes into the material (r30): the handle shows that direction, whatever the sign typed
  const into = opts.mode === 'cut';
  const shown = into ? -Math.abs(d) : d;
  const tip = c.clone().addScaledVector(n, Math.max(0, shown) + size);
  return (
    <group>
      {/* the face itself is a drag handle */}
      <mesh geometry={useMemo(() => geometryFromTriangles(tris), [tris])} onPointerDown={begin} renderOrder={3}>
        <meshBasicMaterial transparent opacity={0} depthWrite={false} side={THREE.DoubleSide} />
      </mesh>
      {/* a cut's handle stays outside the solid (it must be visible and draggable) and points down at the face */}
      <group position={into ? c.clone().addScaledVector(n, size * 1.05) : c.clone().addScaledVector(n, Math.max(0, shown))} quaternion={into ? quatInto : quat}>
        <mesh position={[0, size * 0.45, 0]} onPointerDown={begin}>
          <cylinderGeometry args={[size * 0.035, size * 0.035, size * 0.9, 12]} />
          <meshBasicMaterial color={palette.accent} />
        </mesh>
        <mesh position={[0, size * 0.95, 0]} onPointerDown={begin}>
          <coneGeometry args={[size * 0.11, size * 0.26, 20]} />
          <meshBasicMaterial color={palette.accent} />
        </mesh>
      </group>
      {preview && (
        <mesh geometry={preview} raycast={() => null} renderOrder={4}>
          <meshStandardMaterial color={d < 0 ? palette.cut : palette.accent} transparent opacity={0.38} depthWrite={false} side={THREE.DoubleSide} />
        </mesh>
      )}
      <Html position={tip} className="vp-pushpull" zIndexRange={[3, 0]}>
        <form
          onSubmit={(ev) => { ev.preventDefault(); const v = parseFloat(typed ?? ''); setTyped(null); if (Number.isFinite(v)) void commit(v); }}
          onPointerDown={(ev) => ev.stopPropagation()}
        >
          <input
            aria-label="Push/pull distance in millimetres"
            value={typed ?? (dragging || d ? d.toFixed(1) : '')}
            placeholder="0.0"
            onChange={(ev) => { setTyped(ev.target.value); const v = parseFloat(ev.target.value); setD(Number.isFinite(v) ? v : 0); }}
            onKeyDown={(ev) => { if (ev.key === 'Escape') { setTyped(null); setD(0); (ev.target as HTMLInputElement).blur(); } }}
          />
          <span>mm</span>
          <button type="button" className={`ghost-btn pull-opts-btn ${!plain ? 'is-set' : ''}`} onClick={() => setOptsOpen(!optsOpen)} title="Both sides, up to a face, through all, draft, cut or new part">{plain ? 'Options' : pullSummary(opts)}</button>
        </form>
      </Html>
      {/* anchored at the face, not the arrow tip, so it stays put while the distance changes */}
      {optsOpen && (
        <Html position={c} zIndexRange={[9, 6]} className="pull-opts-anchor">
          <PullOptions part={tess.part} fromSketch={/\.profile\[\d+\]$/.test(pick?.ref ?? '')} opts={opts} setOpts={setOpts} onApply={() => void commit(d)} error={pvError} />
        </Html>
      )}
    </group>
  );
}

// ---------- extrude options (contract 23.4) ----------
type FaceTarget = string | { part: string; ref: string };
interface PullOpts { direction: 'one' | 'both' | 'symmetric'; d2: string; extent: 'distance' | 'until' | 'through'; until: FaceTarget | null; draft: string; mode: 'add' | 'cut' | 'new_part' }
const DEFAULT_PULL: PullOpts = { direction: 'one', d2: '', extent: 'distance', until: null, draft: '', mode: 'add' };
const isPlainPull = (o: PullOpts) => o.direction === 'one' && o.extent === 'distance' && !parseFloat(o.draft) && o.mode === 'add';
const mm = (x: number) => `${Number(x.toFixed(3))} mm`;
export function pullFeature(on: string, dist: number, o: Omit<PullOpts, 'until'> & { until: FaceTarget | null }): Record<string, unknown> {
  // contract 23.4: a new part starts from a sketch extrude {sketch, profile}; push/pull `on` a face cannot start one
  const prof = /^(.+)\.profile\[(\d+)\]$/.exec(on);
  const f: Record<string, unknown> = o.mode === 'new_part' && prof ? { op: 'extrude', sketch: prof[1], profile: Number(prof[2]) } : { op: 'extrude', on };
  // contract r30: a cut's distance is positive and goes into the material; a drag the other way still means depth
  if (o.extent === 'distance') f.distance = mm(o.mode === 'cut' ? Math.abs(dist) : dist);
  if (o.extent === 'until' && o.until) f.until = o.until;
  if (o.extent === 'through') f.through_all = true;
  if (o.direction !== 'one') f.direction = o.direction;
  if (o.direction === 'both') f.distance2 = mm(parseFloat(o.d2) || 0);
  if (parseFloat(o.draft)) f.draft = `${parseFloat(o.draft)} deg`;
  if (o.mode !== 'add') f.mode = o.mode;
  return f;
}
function pullSummary(o: PullOpts) {
  return [o.direction !== 'one' && o.direction, o.extent === 'until' && 'up to face', o.extent === 'through' && 'through all', parseFloat(o.draft) && `draft ${parseFloat(o.draft)}°`, o.mode !== 'add' && (o.mode === 'cut' ? 'cut' : 'new part')].filter(Boolean).join(', ');
}

function PullOptions({ part, fromSketch, opts, setOpts, onApply, error }: { part: string; fromSketch: boolean; opts: PullOpts; setOpts: (o: PullOpts) => void; onApply: () => void; error?: string }) {
  const set = (p: Partial<PullOpts>) => setOpts({ ...opts, ...p });
  const picking = useStore((s) => !!s.facePickHook);
  // contract r30b: a face of this part is a bare ref; another part's face is {part, ref} and makes that part a build dependency
  const pickUntil = () => useStore.setState({ facePickHook: (p) => {
    useStore.setState({ facePickHook: null });
    setOpts({ ...opts, extent: 'until', until: p.part === part ? p.ref : { part: p.part, ref: p.ref } });
  } });
  const Seg = <K extends keyof PullOpts>({ k, items }: { k: K; items: [PullOpts[K], string, string][] }) => (
    <span className="seg seg-sm">{items.map(([v, label, title]) => <button type="button" key={String(v)} className={opts[k] === v ? 'is-on' : ''} title={title} onClick={() => set({ [k]: v } as Partial<PullOpts>)}>{label}</button>)}</span>
  );
  return (
    <div className="pull-opts" onPointerDown={(e) => e.stopPropagation()}>
      <div className="pull-row"><span className="pull-k">Direction</span>
        <Seg k="direction" items={[['one', 'One side', 'Along the face normal'], ['both', 'Both', 'Two distances, one each way'], ['symmetric', 'Symmetric', 'Half the distance each way']]} />
      </div>
      {opts.direction === 'both' && <div className="pull-row"><span className="pull-k">Other side</span><input className="pull-in" value={opts.d2} onChange={(e) => set({ d2: e.target.value })} placeholder="0" aria-label="Distance on the other side, mm" /><span className="pull-u">mm</span></div>}
      <div className="pull-row"><span className="pull-k">Extent</span>
        <Seg k="extent" items={[['distance', 'Distance', 'The typed or dragged distance'], ['until', 'Up to face', 'Stop at a face you click'], ['through', 'Through all', 'Through the whole part (for cuts)']]} />
      </div>
      {opts.extent === 'until' && (
        <div className="pull-row"><span className="pull-k">Face</span>
          {opts.until ? <code className="pull-ref">{typeof opts.until === 'string' ? opts.until : `${opts.until.part} ${opts.until.ref}`}</code> : <span className="muted">none yet</span>}
          <button type="button" className={`ghost-btn ${picking ? 'is-on' : ''}`} onClick={pickUntil}>{picking ? 'Click a face…' : opts.until ? 'Pick another' : 'Pick a face'}</button>
        </div>
      )}
      <div className="pull-row"><span className="pull-k">Draft</span><input className="pull-in" value={opts.draft} onChange={(e) => set({ draft: e.target.value })} placeholder="0" aria-label="Draft angle in degrees" /><span className="pull-u">°</span></div>
      <div className="pull-row"><span className="pull-k">Result</span>
        <Seg k="mode" items={[['add', 'Add', 'Join to this part'], ['cut', 'Cut', 'Remove from this part'], ...(fromSketch ? [['new_part', 'New part', 'Make a separate part'] as ['new_part', string, string]] : [])]} />
        {!fromSketch && <span className="muted pull-u" title="The engine starts a new part only from a sketch profile, not from a face of a solid">new part: sketch profiles only</span>}
      </div>
      {error && <p className="pull-err" title={error}>{error.length > 140 ? `${error.slice(0, 140)}…` : error}</p>}
      <div className="pull-row"><button type="button" className="solid-btn" onClick={onApply} disabled={!!error} title={error ? 'The engine refuses this; change the options first' : undefined}>Apply</button><button type="button" className="ghost-btn" onClick={() => setOpts(DEFAULT_PULL)}>Reset</button></div>
    </div>
  );
}

/**
 * Revolve a sketch about a principal axis through the origin (contract section
 * 3: revolve {sketch, axis, angle}). The engine revolves every closed profile
 * of the sketch. Axis = a sketch line waits on contract r19 item 2.
 */
/** Operations on a sketch profile: revolve, sweep along a path, loft to another profile (contract 3, 23.4). */
function ProfileOps({ tess, face, sketchId, profileRef }: { tess: Tessellation; face: number; sketchId: string; profileRef: string }) {
  const tris = useMemo(() => faceTriangles(tess, new Set([face])), [tess, face]);
  const c = useMemo(() => centroid(tris), [tris]);
  const [mode, setMode] = useState<null | 'revolve' | 'sweep' | 'loft'>(null);
  const open = mode === 'revolve';
  const setOpen = (v: boolean) => setMode(v ? 'revolve' : null);
  const [axis, setAxis] = useState<string>('Z');
  // lines drawn in this sketch can be the axis (contract r19 item 2): "<sketch>.line[k]"
  const sketchFeat = useStore((s) => s.project?.parts.find((p) => p.id === tess.part)?.features.find((q) => q.id === sketchId));
  const lineAxes = useMemo(() => {
    const shapes = ((sketchFeat?.shapes as { type?: string }[] | undefined) ?? []);
    return shapes.filter((x) => x.type === 'line').map((_, k) => `${sketchId}.line[${k}]`);
  }, [sketchFeat, sketchId]);
  const [angle, setAngle] = useState('360');
  const knob = (ev: React.PointerEvent<HTMLSpanElement>) => {
    ev.stopPropagation(); ev.preventDefault();
    const el = ev.currentTarget; el.setPointerCapture(ev.pointerId);
    const x0 = ev.clientX, a0 = parseFloat(angle) || 0;
    const mv = (e: PointerEvent) => setAngle(String(Math.max(1, Math.min(360, Math.round((a0 + (e.clientX - x0)) / (e.shiftKey ? 1 : 5)) * (e.shiftKey ? 1 : 5)))));
    const end = () => { el.removeEventListener('pointermove', mv); el.removeEventListener('pointerup', end); el.removeEventListener('lostpointercapture', end); };
    el.addEventListener('pointermove', mv); el.addEventListener('pointerup', end); el.addEventListener('lostpointercapture', end);
  };
  useEffect(() => {
    const a = parseFloat(angle);
    if (!open || !(a > 0 && a <= 360)) { requestPreview(tess.part, null); return; }
    requestPreview(tess.part, { op: 'revolve', sketch: sketchId, axis, angle: `${a} deg` });
    return () => requestPreview(tess.part, null);
  }, [open, axis, angle, sketchId, tess.part]);
  const go = async () => {
    const a = parseFloat(angle);
    if (!(a > 0 && a <= 360)) return;
    const id = await addFeature(tess.part, { op: 'revolve', sketch: sketchId, axis, angle: `${a} deg` });
    if (id) useStore.setState({ selection: null });
  };
  if (!mode) return (
    <Html position={c} zIndexRange={[9, 6]} className="vp-edgeop profile-ops-anchor">
      <span className="profile-ops" onPointerDown={(e) => e.stopPropagation()}>
        <button className="ghost-btn revolve-open" onClick={() => setOpen(true)} title="Revolve this sketch about an axis">Revolve…</button>
        <button className="ghost-btn revolve-open" onClick={() => setMode('sweep')} title="Sweep this profile along a path drawn in another sketch">Sweep…</button>
        <button className="ghost-btn revolve-open" onClick={() => setMode('loft')} title="Loft this profile to a profile in another sketch">Loft…</button>
      </span>
    </Html>
  );
  if (mode === 'sweep' || mode === 'loft') return (
    <Html position={c} zIndexRange={[9, 6]} className="vp-edgeop profile-ops-anchor">
      <SweepLoftForm kind={mode} part={tess.part} sketchId={sketchId} profileRef={profileRef} onClose={() => setMode(null)} />
    </Html>
  );
  return (
    <Html position={c} zIndexRange={[3, 0]} className="vp-edgeop">
      <form onSubmit={(e) => { e.preventDefault(); void go(); }} onPointerDown={(e) => e.stopPropagation()} onPointerUp={(e) => e.stopPropagation()} onPointerMove={(e) => e.stopPropagation()}
        title={`Revolves every closed profile of ${sketchId} about ${axis.includes('.line[') ? `the sketch line ${axis}` : `the ${axis} axis through the origin`}`}>
        <span className="edgeop-unit">Revolve {sketchId} about</span>
        <span className="seg">{['X', 'Y', 'Z', ...lineAxes].map((a) => <button type="button" key={a} className={axis === a ? 'is-on' : ''} onClick={() => setAxis(a)} title={a.includes('.line[') ? `the line ${a} drawn in this sketch` : `the ${a} axis through the origin`}>{a.includes('.line[') ? `line ${Number(a.match(/\[(\d+)\]/)![1]) + 1}` : a}</button>)}</span>
        <span className="edgeop-knob" onPointerDown={knob} title="Drag sideways (Shift: 1 degree steps)">°</span>
        <input aria-label="Revolve angle in degrees" value={angle} onChange={(e) => setAngle(e.target.value)} />
        <button type="submit" className="solid-btn">Revolve</button>
      </form>
    </Html>
  );
}

/**
 * Sweep {profile, path: "<sketch id>"} (the path sketch's open strokes) or
 * loft {profiles: [this, other], ruled?} (contract 23.4). Candidates are the
 * part's other sketches; the engine previews the exact feature.
 */
function SweepLoftForm({ kind, part, sketchId, profileRef, onClose }: { kind: 'sweep' | 'loft'; part: string; sketchId: string; profileRef: string; onClose: () => void }) {
  const features = useStore((s) => s.project?.parts.find((p) => p.id === part)?.features);
  const sketches = useMemo(() => (features ?? []).filter((f) => f.op === 'sketch' && f.id !== sketchId), [features, sketchId]);
  const paths = useMemo(() => sketches.filter((f) => ((f.shapes as { type?: string }[] | undefined) ?? []).some((x) => x.type === 'line')), [sketches]);
  // a loft target needs a closed profile: a sketch of only lines (a sweep path) has none
  const closed = useMemo(() => sketches.filter((f) => ((f.shapes as { type?: string }[] | undefined) ?? []).some((x) => x.type !== 'line')), [sketches]);
  const choices = kind === 'sweep' ? paths.map((f) => f.id) : closed.map((f) => `${f.id}.profile[0]`);
  const [pick, setPick] = useState<string>(choices[0] ?? '');
  const [ruled, setRuled] = useState(false);
  const feature = useMemo(() => (!pick ? null : kind === 'sweep'
    ? { op: 'sweep', profile: profileRef, path: pick }
    : { op: 'loft', profiles: [profileRef, pick], ...(ruled ? { ruled: true } : {}) }), [kind, pick, ruled, profileRef]);
  const pvError = useStore((s) => (s.preview.part === part ? s.preview.error : undefined));
  useEffect(() => {
    requestPreview(part, feature);
    return () => requestPreview(part, null);
  }, [part, feature]);
  const go = async () => { if (feature && (await addFeature(part, feature))) { useStore.setState({ selection: null }); onClose(); } };
  return (
    <form className="sweep-form" onSubmit={(e) => { e.preventDefault(); void go(); }} onPointerDown={(e) => e.stopPropagation()} onPointerUp={(e) => e.stopPropagation()}>
      <span className="edgeop-unit">{kind === 'sweep' ? `Sweep ${profileRef} along` : `Loft ${profileRef} to`}</span>
      {choices.length
        ? <select value={pick} onChange={(e) => setPick(e.target.value)} aria-label={kind === 'sweep' ? 'Path sketch' : 'Second profile'}>{choices.map((x) => <option key={x} value={x}>{x}</option>)}</select>
        : <span className="muted">{kind === 'sweep' ? 'no other sketch with lines in this part: draw the path as lines in a new sketch' : 'no other sketch in this part: sketch the second profile on another plane'}</span>}
      {kind === 'loft' && choices.length > 0 && <label className="req-hard"><input type="checkbox" checked={ruled} onChange={(e) => setRuled(e.target.checked)} /> ruled</label>}
      {pvError && <span className="edgeop-err sweep-err" title={pvError}>{pvError.replace(/^part '[^']*' feature '[^']*' \([^)]*\): /, '')}</span>}
      <button type="submit" className="solid-btn" disabled={!feature || !!pvError}>{kind === 'sweep' ? 'Sweep' : 'Loft'}</button>
      <button type="button" className="ghost-btn" onClick={onClose}>Cancel</button>
    </form>
  );
}
