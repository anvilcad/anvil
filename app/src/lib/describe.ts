// Plain sentences for proposal cards, built only from the contract's document
// shapes (boundary_conditions, constants, parameters, quantities, equations,
// regions, features). Nothing here knows any physics domain.
import type { PatchOp } from './jsonpatch';

const bcText = (b: any): string => {
  if (!b || typeof b !== 'object') return String(b);
  const t = String(b.type ?? '');
  if (/^(natural|insulated)$/.test(t)) return 'insulated (no flux)';
  if (/^(dirichlet|value|fixed)$/.test(t)) return `held at ${b.expr ?? b.value ?? '?'}`;
  if (/^(flux|neumann|robin|traction)$/.test(t)) return `flux ${b.expr ?? '?'}`;
  return `${t} ${b.expr ?? ''}`.trim();
};
const short = (v: unknown) => { const s = typeof v === 'string' ? v : JSON.stringify(v); return s.length > 60 ? `${s.slice(0, 60)}…` : s; };

function get(doc: any, path: string): any {
  if (!doc) return undefined;
  let cur = doc;
  for (const t of path.split('/').slice(1).map((x) => x.replace(/~1/g, '/').replace(/~0/g, '~'))) { if (cur == null) return undefined; cur = cur[t]; }
  return cur;
}

/** One sentence per op, using the study document (before the patch) for "from" values. */
export function describeStudyOp(op: PatchOp, before: any): string | null {
  if (op.op === 'test') return null; // a precondition, not a change
  const parts = op.path.split('/').slice(1);
  const [section, index, field] = parts;
  const old = get(before, op.path);
  const val = 'value' in op ? op.value : undefined;
  if (section === 'boundary_conditions') {
    const bOld = get(before, `/boundary_conditions/${index}`);
    const where = (val as any)?.on ?? bOld?.on ?? `condition ${index}`;
    if (op.op === 'remove') return `${where}: drop the condition (${bcText(bOld)})`;
    if (op.op === 'add') return `${(val as any)?.on ?? 'new condition'}: ${bcText(val)} (new)`;
    if (op.op === 'replace' && field === undefined) return `${where}: ${bOld ? `${bcText(bOld)} → ` : ''}${bcText(val)}`;
    if (op.op === 'replace') return `${where}: ${field} ${short(old)} → ${short(val)}`;
  }
  if (section === 'constants') {
    const cOld = get(before, `/constants/${index}`);
    const name = (val as any)?.name ?? cOld?.name ?? `constant ${index}`;
    if (op.op === 'remove') return `drop constant ${name}`;
    if (op.op === 'add') return `new constant ${name} = ${short((val as any)?.value)}${(val as any)?.source ? ` (source: ${short((val as any).source)})` : ''}`;
    if (field === 'value' || field === undefined) return `${name}: ${short(field ? old : cOld?.value)} → ${short(field ? val : (val as any)?.value)}`;
    return `${name}: ${field} → ${short(val)}`;
  }
  if (section === 'parameters') return op.op === 'remove' ? `drop parameter ${index}` : `${index}: ${old !== undefined ? `${short(old)} → ` : ''}${short(val)}`;
  if (section === 'quantities' || section === 'equations') {
    const it = get(before, `/${section}/${index}`);
    const name = (val as any)?.name ?? (val as any)?.id ?? it?.name ?? it?.id ?? `${section} ${index}`;
    if (op.op === 'remove') return `drop ${section === 'equations' ? 'equation' : 'quantity'} ${name}`;
    if (op.op === 'add') return `new ${section === 'equations' ? 'equation' : 'quantity'} ${name}${(val as any)?.expr ? `: ${short((val as any).expr)}` : ''}`;
    return `${name}: ${field ?? 'definition'} ${old !== undefined && field ? `${short(old)} → ` : '→ '}${short(field ? val : (val as any)?.expr ?? val)}`;
  }
  if (section === 'time' || section === 'solver') return `${section}.${index}: ${short(old)} → ${short(val)}`;
  if (op.op === 'move' || op.op === 'copy') return `${op.op} ${op.from} to ${op.path}`;
  if (op.op === 'remove') return `remove ${op.path}`;
  return `${op.path}: ${old !== undefined ? `${short(old)} → ` : ''}${short(val)}`;
}

const selText = (sel: string, part: string) => {
  const [kind, target] = String(sel ?? '').split(':');
  if (kind === 'faces_of') return `faces of ${target} on ${part}`;
  if (kind === 'face') return `face ${target} on ${part}`;
  return `${sel} on ${part}`;
};

export function describeCall(c: { method: string; params: any }): string {
  const p = c.params ?? {};
  switch (c.method) {
    case 'region.set': return `new region ${p.name} = ${selText(p.select, p.part)}`;
    case 'param.set': return `parameter ${p.name} → ${short(p.value)}`;
    case 'part.set_material': return `${p.part ?? p.id}: material → ${p.material}`;
    case 'part.add': return `new part ${p.part ?? p.id}${p.material ? ` (${p.material})` : ''}`;
    case 'part.delete': return `delete part ${p.part ?? p.id}`;
    case 'feature.add': return `${p.part}: add ${p.feature?.op ?? 'feature'}${p.feature?.distance ? ` ${p.feature.distance}` : ''}`;
    case 'feature.update': return `${p.part}: edit ${p.id} (${Object.entries(p.patch ?? {}).map(([k, v]) => `${k} → ${short(v)}`).join(', ')})`;
    case 'feature.delete': return `${p.part}: delete ${p.id}`;
    case 'study.put': return `replace study ${p.study?.id ?? ''}`;
    case 'study.delete': return `delete study ${p.id}`;
    case 'materials.put': return `add material data for ${p.record?.material_id ?? p.record?.id ?? 'a material'}`;
    default: return `${c.method} ${short(p)}`;
  }
}
