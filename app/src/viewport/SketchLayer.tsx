import { useEffect, useMemo, useState } from 'react';
import * as THREE from 'three';
import { Grid, Html, Line } from '@react-three/drei';
import type { ThreeEvent } from '@react-three/fiber';
import { useStore, addSketchShape, updateSketchShape, setParam, toast, type SketchShape, type DimExpr } from '../state/store';
import { evalLength } from '../lib/expr';
import { frameMatrix } from './meshes';
import { palette } from '../theme';

type P2 = [number, number];
const GRID = 1;          // mm
const SNAP_PT = 1.5;     // mm: endpoint / corner / centre capture
const SNAP_HV_DEG = 6;   // degrees: horizontal / vertical capture for lines

function shapePoints(s: SketchShape): THREE.Vector3[] {
  if (s.type === 'rect') {
    const [cx, cy] = s.c, w = s.w / 2, h = s.h / 2;
    return [[cx - w, cy - h], [cx + w, cy - h], [cx + w, cy + h], [cx - w, cy + h], [cx - w, cy - h]].map(([x, y]) => new THREE.Vector3(x, y, 0));
  }
  if (s.type === 'circle') return Array.from({ length: 65 }, (_, i) => { const t = (i / 64) * Math.PI * 2; return new THREE.Vector3(s.c[0] + s.r * Math.cos(t), s.c[1] + s.r * Math.sin(t), 0); });
  return [new THREE.Vector3(s.a[0], s.a[1], 0), new THREE.Vector3(s.b[0], s.b[1], 0)];
}
/** Points other shapes can snap to: line ends, rect corners and centre, circle centre. */
function keyPoints(shapes: SketchShape[]): P2[] {
  const out: P2[] = [];
  for (const s of shapes) {
    if (s.type === 'line') out.push(s.a, s.b);
    else if (s.type === 'circle') out.push(s.c);
    else { const [cx, cy] = s.c, w = s.w / 2, h = s.h / 2; out.push(s.c, [cx - w, cy - h], [cx + w, cy - h], [cx + w, cy + h], [cx - w, cy + h]); }
  }
  return out;
}

type Snap = { p: P2; kind: 'grid' | 'point' | 'H' | 'V' };
function snapPoint(raw: P2, shapes: SketchShape[], from: P2 | null, tool: string): Snap {
  for (const k of keyPoints(shapes)) if (Math.hypot(k[0] - raw[0], k[1] - raw[1]) < SNAP_PT) return { p: k, kind: 'point' };
  if (from && tool === 'line') {
    const dx = raw[0] - from[0], dy = raw[1] - from[1];
    const ang = Math.abs(THREE.MathUtils.radToDeg(Math.atan2(dy, dx)));
    if (ang < SNAP_HV_DEG || ang > 180 - SNAP_HV_DEG) return { p: [Math.round(raw[0] / GRID) * GRID, from[1]], kind: 'H' };
    if (Math.abs(ang - 90) < SNAP_HV_DEG) return { p: [from[0], Math.round(raw[1] / GRID) * GRID], kind: 'V' };
  }
  return { p: [Math.round(raw[0] / GRID) * GRID, Math.round(raw[1] / GRID) * GRID], kind: 'grid' };
}

export function SketchLayer() {
  const sk = useStore((s) => s.sketch);
  const tool = useStore((s) => s.tool);
  const [start, setStart] = useState<P2 | null>(null);
  const [cur, setCur] = useState<Snap | null>(null);
  // the snap marker belongs to the pointer: when a typed value moves the shape, or the pointer goes to a label,
  // it must not stay behind as a stray handle (ux review)
  useEffect(() => { setCur(null); }, [sk?.shapes]);
  useEffect(() => { setStart(null); }, [tool]);
  const m = useMemo(() => (sk ? frameMatrix(sk.frame.origin, sk.frame.x_dir, sk.frame.normal) : new THREE.Matrix4()), [sk?.frame]);
  const inv = useMemo(() => m.clone().invert(), [m]);
  if (!sk) return null;

  const local = (e: ThreeEvent<PointerEvent>, from: P2 | null): Snap => { const p = e.point.clone().applyMatrix4(inv); return snapPoint([p.x, p.y], sk.shapes, from, tool); };
  const draft: SketchShape | null = start && cur ? toShape(tool, start, cur.p) : null;

  return (
    <group matrixAutoUpdate={false} matrix={m}>
      <group position={[0, 0, 0.05]}>
      {/* drei Grid lies in its XZ plane; rotate it into the sketch's XY */}
      {/* no depth test: 0.05 mm above a face, depth precision fought the face and drew moire (ux review). Parts are
          see-through while sketching, so a grid drawn over them hides nothing */}
      <Grid renderOrder={5} onUpdate={(g: THREE.Mesh) => { const m = g.material as THREE.Material; m.depthTest = false; m.depthWrite = false; }} rotation={[Math.PI / 2, 0, 0]} args={[400, 400]} cellSize={1} sectionSize={10} cellColor={palette.grid} sectionColor={palette.accent} sectionThickness={0.6} cellThickness={0.4} fadeDistance={260} fadeStrength={1.5} infiniteGrid />
      <mesh
        onPointerDown={(e) => {
          if (tool === 'select') return;
          e.stopPropagation();
          const sp = local(e, tool === 'line' ? start : null);
          if (tool === 'line') {
            if (start) { if (sp.p[0] !== start[0] || sp.p[1] !== start[1]) addSketchShape({ type: 'line', a: start, b: sp.p }); setStart(sp.p); }
            else setStart(sp.p);
            return;
          }
          setStart(sp.p); setCur(sp);
        }}
        onPointerMove={(e) => { if (tool !== 'select') { e.stopPropagation(); setCur(local(e, tool === 'line' ? start : null)); } }}
        onPointerUp={(e) => {
          if (tool === 'line' || !start) return;
          e.stopPropagation();
          const s = toShape(tool, start, local(e, null).p);
          if (s && isReal(s)) addSketchShape(s);
          setStart(null);
        }}
        onPointerOut={() => { if (!start) setCur(null); }}
        onDoubleClick={() => { if (tool === 'line') setStart(null); }}
        onContextMenu={() => setStart(null)}
      >
        <planeGeometry args={[4000, 4000]} />
        <meshBasicMaterial transparent opacity={0} depthWrite={false} side={THREE.DoubleSide} />
      </mesh>
      {sk.shapes.map((s, i) => <Line key={i} points={shapePoints(s)} color={palette.sketch} lineWidth={1.6} />)}
      {!start && sk.shapes.map((s, i) => <Dims key={`d${i}`} i={i} s={s} />)}
      {draft && isReal(draft) && <Line points={shapePoints(draft)} color={palette.sketchDraft} lineWidth={1.6} dashed dashSize={2} gapSize={1.2} />}
      {draft && isReal(draft) && cur && <Html position={[cur.p[0], cur.p[1], 0]} zIndexRange={[3, 0]} className="vp-dim">{describe(draft)}{cur.kind === 'H' || cur.kind === 'V' ? ` · ${cur.kind}` : ''}</Html>}
      {tool === 'line' && start && cur && <Line points={[new THREE.Vector3(start[0], start[1], 0), new THREE.Vector3(cur.p[0], cur.p[1], 0)]} color={palette.sketchDraft} lineWidth={1.6} dashed dashSize={2} gapSize={1.2} />}
      {tool === 'line' && start && cur && <Html position={[cur.p[0], cur.p[1], 0]} zIndexRange={[3, 0]} className="vp-dim">{Number(Math.hypot(cur.p[0] - start[0], cur.p[1] - start[1]).toFixed(2))} mm{cur.kind === 'H' ? ' · H' : cur.kind === 'V' ? ' · V' : ''}</Html>}
      {cur && (
        <mesh position={[cur.p[0], cur.p[1], 0]} raycast={() => null}>
          {cur.kind === 'point' ? <ringGeometry args={[0.9, 1.3, 24]} /> : <circleGeometry args={[0.6, 16]} />}
          <meshBasicMaterial color={cur.kind === 'point' ? palette.hover : palette.accent} />
        </mesh>
      )}
      </group>
    </group>
  );
}

/** Editable dimension labels on a placed shape. */
function Dims({ i, s }: { i: number; s: SketchShape }) {
  if (s.type === 'rect') {
    const [cx, cy] = s.c;
    return (<>
      <Dim i={i} s={s} field="w" value={s.w} at={[cx, cy - s.h / 2]} label="width" />
      <Dim i={i} s={s} field="h" value={s.h} at={[cx + s.w / 2, cy]} label="height" />
    </>);
  }
  if (s.type === 'circle') return <Dim i={i} s={s} field="r" value={s.r * 2} at={[s.c[0] + s.r * 0.7, s.c[1] + s.r * 0.7]} label="⌀" diameter />;
  const L = Math.hypot(s.b[0] - s.a[0], s.b[1] - s.a[1]);
  return <Dim i={i} s={s} field="len" value={L} at={[(s.a[0] + s.b[0]) / 2, (s.a[1] + s.b[1]) / 2]} label="length" />;
}

let paramSeq = 1;
function Dim({ i, s, field, value, at, label, diameter }: { i: number; s: SketchShape; field: keyof DimExpr; value: number; at: P2; label: string; diameter?: boolean }) {
  const params = useStore((st) => st.project?.parameters) ?? {};
  const [edit, setEdit] = useState<string | null>(null);
  const bound = s.expr?.[field];
  const shown = bound ? (diameter ? `2*(${bound})` : bound) : null;

  // apply a typed value: plain number = mm; anything else is an expression over parameters
  const apply = (text: string, extra: Record<string, string> = {}) => {
    const t = text.trim();
    // read parameters fresh: a parameter created a moment ago is not in this render's props yet
    const params = { ...(useStore.getState().project?.parameters ?? {}), ...extra };
    if (!t) return false;
    const plain = /^-?\d*\.?\d+(\s*mm)?$/.test(t);
    const mm = plain ? parseFloat(t) : evalLength(t, params);
    if (mm === null || !(mm > 0)) { toast(`"${t}" is not a positive length here`, 'error'); return false; }
    const want = diameter ? mm / 2 : mm;                       // circles are edited by diameter, stored by radius
    const exprText = plain ? undefined : diameter ? `(${t})/2` : t;
    const expr = { ...(s.expr ?? {}), [field]: exprText };
    if (!exprText) delete expr[field];
    updateSketchShape(i, resize(s, field, want, expr));
    return true;
  };
  // bind to a new parameter carrying the value being typed (ux review: it used the old value, so typing 3.2 and
  // pressing "+ parameter" made d1 = 2 mm); an empty or unreadable entry falls back to the current value
  const toParam = async (typed: string | null) => {
    let name = '';
    do { name = `${s.type === 'circle' ? 'd' : field === 'len' ? 'L' : field}${paramSeq++}`; } while (name in params);
    const t = (typed ?? '').trim();
    const fresh = useStore.getState().project?.parameters ?? {};
    const mm = !t ? null : /^-?\d*\.?\d+(\s*mm)?$/.test(t) ? parseFloat(t) : evalLength(t, fresh);
    const v = `${Number((mm !== null && mm > 0 ? mm : value).toFixed(3))} mm`;
    const ok = await setParam(name, v);
    if (ok && apply(name, { [name]: v })) toast(`New parameter ${name} = ${v}, bound to this dimension`);
  };

  return (
    <Html position={[at[0], at[1], 0]} zIndexRange={[3, 0]} center className="vp-sdim">
      {/* r3f listens on the canvas container, so DOM events from overlays must not bubble into the sketch plane */}
      <span onPointerDown={(e) => e.stopPropagation()} onPointerUp={(e) => e.stopPropagation()} onPointerMove={(e) => e.stopPropagation()}>
      {edit === null ? (
        <button className={`sdim ${bound ? 'is-bound' : ''}`} onClick={() => setEdit(bound ?? String(Number(value.toFixed(3))))} title="Click to type a value, a parameter name or an expression">
          <small className="sdim-label">{label}</small>{Number(value.toFixed(2))} mm{bound ? <em> = {shown}</em> : null}
        </button>
      ) : (
        <form onSubmit={(e) => { e.preventDefault(); if (apply(edit)) setEdit(null); }} onPointerDown={(e) => e.stopPropagation()}>
          <span>{label}</span>
          <input autoFocus value={edit} onChange={(e) => setEdit(e.target.value)} onKeyDown={(e) => { if (e.key === 'Escape') setEdit(null); e.stopPropagation(); }} aria-label={`${label} in mm, a parameter or an expression`} />
          <button type="button" className="ghost-btn" title="Make a new parameter from this value and bind to it" onClick={() => { void toParam(edit); setEdit(null); }}>+ parameter</button>
        </form>
      )}
      </span>
    </Html>
  );
}

function resize(s: SketchShape, field: keyof DimExpr, v: number, expr: DimExpr): SketchShape {
  if (s.type === 'rect') return { ...s, [field]: v, expr } as SketchShape;
  if (s.type === 'circle') return { ...s, r: v, expr };
  const L = Math.hypot(s.b[0] - s.a[0], s.b[1] - s.a[1]) || 1;
  return { ...s, b: [s.a[0] + ((s.b[0] - s.a[0]) / L) * v, s.a[1] + ((s.b[1] - s.a[1]) / L) * v], expr };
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
