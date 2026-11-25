/**
 * Lock targets a mutating engine call would change (contract 23.2). The
 * engine refuses agent connections on these; the app uses the same mapping to
 * warn on proposal cards before Apply.
 */
export function touches(method: string, p: Record<string, any>): string[] {
  if (method === 'param.set') return [`param:${p.name}`];
  if (method === 'feature.add') return [`part:${p.part}`];
  if (method === 'feature.update' || method === 'feature.delete') return [`part:${p.part}`, `feature:${p.part}#${p.id}`];
  if (['part.delete', 'part.set_material', 'part.set_color'].includes(method)) return [`part:${p.part ?? p.id}`]; // 'part' from the engine's rename (anvil-f8); 'id' before it
  return [];
}
/** A target is locked if it, or the part that holds it, is locked. */
export function isLocked(locks: string[], target: string): boolean {
  if (locks.includes(target)) return true;
  const m = /^feature:([^#]+)#/.exec(target);
  return !!m && locks.includes(`part:${m[1]}`);
}
export function lockLabel(target: string): string {
  const [k, rest] = target.split(/:(.*)/);
  return k === 'param' ? `parameter ${rest}` : k === 'part' ? `part ${rest}` : `feature ${rest.replace('#', ' ')}`;
}
