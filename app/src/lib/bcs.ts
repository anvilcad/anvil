// Loads and supports drawn on the model (app/docs/design-notes-review.md, note 1). Pure helpers:
// what a boundary condition is, which way it points, where on a face to draw it.
import type { Tessellation } from '../rpc/types';

export type BcKind = 'support' | 'load' | 'fixed_value' | 'flux' | 'none';
export interface Bc { equation: string; on: string; type: string; expr?: string; components?: string[] }
export interface ClassifiedBc { bc: Bc; kind: BcKind; mech: boolean; quantity?: string; unit?: string; dir: { kind: 'normal'; sign: 1 | -1 } | { kind: 'vector'; v: [number, number, number] } | null }

/** Section 12 aliases: value/fixed -> dirichlet; neumann/traction/robin -> flux; insulated -> natural. */
export function bcType(t: string): 'dirichlet' | 'flux' | 'natural' {
  const s = t.toLowerCase();
  if (['dirichlet', 'value', 'fixed'].includes(s)) return 'dirichlet';
  if (['flux', 'neumann', 'traction', 'robin'].includes(s)) return 'flux';
  return 'natural';
}

type StudyLike = { equations?: { id: string; expr?: string }[]; quantities?: { name: string; kind?: string; shape?: string; unit?: string }[]; definitions?: { name: string; expr?: string }[] };

/** An equation's text with the definitions it uses expanded in (two levels): the real rocket study writes
 *  "0 = div(sig)" with sig = ... sym_grad(u) ... as a definition, so the field is only visible through it. */
export function expandedExpr(study: StudyLike, eqId: string): string {
  let text = study.equations?.find((e) => e.id === eqId)?.expr ?? '';
  for (let depth = 0; depth < 2; depth++) {
    for (const d of study.definitions ?? []) {
      if (d.expr && new RegExp(`(^|[^\\w])${d.name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}([^\\w]|$)`).test(text) && !text.includes(`{${d.name}}`)) text += ` {${d.name}} ${d.expr}`;
    }
  }
  return text;
}

/** The field an equation solves for: the first field quantity its expression differentiates. */
export function fieldOf(study: StudyLike, eqId: string): { name: string; shape?: string; unit?: string } | null {
  const text = expandedExpr(study, eqId);
  if (!text) return null;
  for (const q of study.quantities ?? []) {
    if (q.kind !== 'field') continue;
    const n = q.name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    if (new RegExp(`(dt|grad|sym_grad|laplacian|div)\\(\\s*${n}\\s*\\)`).test(text)) return q;
  }
  return null;
}

/** "[0, 0, -1]*p" -> [0, 0, -1]; numbers only: components that are expressions count by their sign. */
export function vectorOf(expr: string): [number, number, number] | null {
  const m = /\[([^\]]+)\]/.exec(expr);
  if (!m) return null;
  const parts = m[1].split(',').map((x) => x.trim());
  if (parts.length !== 3) return null;
  const v = parts.map((p) => { const n = parseFloat(p); if (Number.isFinite(n)) return n; if (/^0(\s|$)/.test(p)) return 0; return p.startsWith('-') ? -1 : 1; }) as [number, number, number];
  return v.some((x) => x !== 0) ? v : null;
}

export function classify(bc: Bc, study: StudyLike): ClassifiedBc {
  const q = fieldOf(study, bc.equation);
  const mech = q?.shape === 'vector' || /sym_grad|sigma/.test(expandedExpr(study, bc.equation));
  const t = bcType(bc.type);
  const kind: BcKind = t === 'natural' ? 'none' : mech ? (t === 'dirichlet' ? 'support' : 'load') : t === 'dirichlet' ? 'fixed_value' : 'flux';
  let dir: ClassifiedBc['dir'] = null;
  if (kind === 'load' && bc.expr) {
    const v = vectorOf(bc.expr);
    if (v) dir = { kind: 'vector', v };
    else if (/(^|[^\w])n([^\w]|$)/.test(bc.expr)) dir = { kind: 'normal', sign: bc.expr.trim().startsWith('-') ? -1 : 1 };
  }
  return { bc, kind, mech, quantity: q?.name, unit: q?.unit, dir };
}

/** Up to `n` points spread over the given faces (mm), each with its face normal: the largest triangles, spaced apart. */
export function samplePoints(t: Tessellation, faces: number[], n = 5): { p: [number, number, number]; normal: [number, number, number] }[] {
  const want = new Set(faces);
  const P = t.positions, N = t.normals;
  const tris: { c: [number, number, number]; nrm: [number, number, number]; area: number }[] = [];
  for (let k = 0; k < t.face_ids.length; k++) {
    if (!want.has(t.face_ids[k])) continue;
    const [a, b, c] = [t.indices[k * 3], t.indices[k * 3 + 1], t.indices[k * 3 + 2]];
    const v = (i: number, j: number) => P[i * 3 + j] * 1000;
    const ux = v(b, 0) - v(a, 0), uy = v(b, 1) - v(a, 1), uz = v(b, 2) - v(a, 2);
    const wx = v(c, 0) - v(a, 0), wy = v(c, 1) - v(a, 1), wz = v(c, 2) - v(a, 2);
    const cx = uy * wz - uz * wy, cy = uz * wx - ux * wz, cz = ux * wy - uy * wx;
    const len = Math.hypot(cx, cy, cz) || 1;
    const nrm: [number, number, number] = N?.length === P.length ? [(N[a * 3] + N[b * 3] + N[c * 3]) / 3, (N[a * 3 + 1] + N[b * 3 + 1] + N[c * 3 + 1]) / 3, (N[a * 3 + 2] + N[b * 3 + 2] + N[c * 3 + 2]) / 3] : [cx / len, cy / len, cz / len];
    const nl = Math.hypot(...nrm) || 1;
    tris.push({ c: [(v(a, 0) + v(b, 0) + v(c, 0)) / 3, (v(a, 1) + v(b, 1) + v(c, 1)) / 3, (v(a, 2) + v(b, 2) + v(c, 2)) / 3], nrm: [nrm[0] / nl, nrm[1] / nl, nrm[2] / nl], area: len / 2 });
  }
  tris.sort((x, y) => y.area - x.area);
  const out: { p: [number, number, number]; normal: [number, number, number] }[] = [];
  // spread: skip a candidate too close to one already taken (a fifth of the faces' extent)
  const ext = tris.length ? Math.max(...[0, 1, 2].map((j) => Math.max(...tris.map((x) => x.c[j])) - Math.min(...tris.map((x) => x.c[j])))) : 0;
  const minGap = ext / 5;
  for (const tr of tris) {
    if (out.length >= n) break;
    if (out.some((o) => Math.hypot(o.p[0] - tr.c[0], o.p[1] - tr.c[1], o.p[2] - tr.c[2]) < minGap)) continue;
    out.push({ p: tr.c, normal: tr.nrm });
  }
  return out;
}

/** [0, 0, -1] -> "down"; the dominant axis, in shop words for z, the axis name otherwise. */
export function directionWord(v: [number, number, number]): string {
  const i = [0, 1, 2].reduce((a, b) => (Math.abs(v[b]) > Math.abs(v[a]) ? b : a));
  if (i === 2) return v[2] < 0 ? 'down' : 'up';
  return `${v[i] < 0 ? '-' : '+'}${'xyz'[i]}`;
}

/** Plain and engineering words for a condition's label. */
export function bcLabel(c: ClassifiedBc, plain: boolean): string {
  const e = c.bc.expr ?? '';
  const comps = c.bc.components?.length ? ` in ${c.bc.components.join(', ')}` : '';
  switch (c.kind) {
    case 'support': return plain ? `Held fixed${comps}` : `${c.quantity ?? 'u'} = ${e || '0'}${comps}`;
    case 'load': {
      // the "total force over area" form the app writes (design note 1) reads back as a force and a direction
      const f = /^\s*\[[^\]]+\]\s*\*\s*(.+?)\s*\/\s*area\(/.exec(e);
      const way = c.dir?.kind === 'vector' ? directionWord(c.dir.v) : c.dir?.kind === 'normal' ? (c.dir.sign < 0 ? 'pressed in' : 'pulled out') : '';
      // a mass is shown with its weight in newtons, so "10 kg" is never read as 10 N (manager, screen 217)
      const kg = f ? /^\((\S+) kg\*9\.80665 m\/s\*\*2\)$/.exec(f[1]) : null;
      const verb = way === 'pressed in' ? 'pressing in' : way === 'pulled out' ? 'pulling out' : `pushing ${way}`;
      if (plain) {
        if (kg) return `${kg[1]} kg load (${Number((parseFloat(kg[1]) * 9.80665).toPrecision(3))} N) ${verb}`;
        return f ? `${f[1]} ${verb}` : `${verb}: ${e}`;
      }
      return `traction ${e}`;
    }
    case 'fixed_value': return plain ? `Kept at ${e}` : `${c.quantity ?? ''} = ${e}`;
    case 'flux': return plain ? `Heat in: ${e}` : `flux ${e}`;
    default: return '';
  }
}

/** Largest side (mm) of the box around the given faces of a tessellation. */
export function faceExtent(t: Tessellation, faces: number[]): number {
  const want = new Set(faces); const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
  for (let k = 0; k < t.face_ids.length; k++) {
    if (!want.has(t.face_ids[k])) continue;
    for (let v = 0; v < 3; v++) { const i = t.indices[k * 3 + v]; for (let j = 0; j < 3; j++) { const x = t.positions[i * 3 + j] * 1000; if (x < lo[j]) lo[j] = x; if (x > hi[j]) hi[j] = x; } }
  }
  return Number.isFinite(lo[0]) ? Math.max(hi[0] - lo[0], hi[1] - lo[1], hi[2] - lo[2]) : 0;
}
/** Glyph size for a condition: from its own faces, so a small face (a torch nozzle) gets small arrows when the
 *  camera fits it, clamped between 0.6 % and 2.5 % of the model so nothing vanishes or dwarfs the part. */
export function glyphSize(regionMm: number, modelMm: number): number {
  return Math.min(modelMm * 0.025, Math.max(modelMm * 0.006, regionMm * 0.12));
}
