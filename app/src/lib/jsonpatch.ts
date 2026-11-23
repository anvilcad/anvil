// RFC 6902 JSON Patch: add, remove, replace, move, copy, test. Works on a deep
// copy and throws on the first failing op, so a failed patch changes nothing
// (same semantics as agent/src/anvil_agent/jsonpatch.py).
export type PatchOp =
  | { op: 'add' | 'replace' | 'test'; path: string; value: unknown }
  | { op: 'remove'; path: string }
  | { op: 'move' | 'copy'; from: string; path: string };

export class PatchError extends Error {}

function parse(ptr: string): string[] {
  if (ptr === '') return [];
  if (!ptr.startsWith('/')) throw new PatchError(`bad pointer "${ptr}"`);
  return ptr.slice(1).split('/').map((t) => t.replace(/~1/g, '/').replace(/~0/g, '~'));
}
function walk(doc: any, toks: string[], ptr: string): any {
  let cur = doc;
  for (const t of toks) {
    if (cur === null || typeof cur !== 'object') throw new PatchError(`path "${ptr}" does not exist`);
    if (Array.isArray(cur)) { const i = Number(t); if (!Number.isInteger(i) || i < 0 || i >= cur.length) throw new PatchError(`index ${t} out of range in "${ptr}"`); cur = cur[i]; }
    else { if (!(t in cur)) throw new PatchError(`path "${ptr}" does not exist`); cur = cur[t]; }
  }
  return cur;
}
const clone = <T>(x: T): T => (x === undefined ? x : JSON.parse(JSON.stringify(x)));
const equal = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

function addAt(root: any, ptr: string, value: unknown): any {
  const toks = parse(ptr);
  if (!toks.length) return value;
  const parent = walk(root, toks.slice(0, -1), ptr), key = toks[toks.length - 1];
  if (Array.isArray(parent)) {
    const i = key === '-' ? parent.length : Number(key);
    if (!Number.isInteger(i) || i < 0 || i > parent.length) throw new PatchError(`index ${key} out of range in "${ptr}"`);
    parent.splice(i, 0, value);
  } else if (parent && typeof parent === 'object') parent[key] = value;
  else throw new PatchError(`cannot add at "${ptr}"`);
  return root;
}
function removeAt(root: any, ptr: string): unknown {
  const toks = parse(ptr);
  if (!toks.length) throw new PatchError('cannot remove the whole document');
  const parent = walk(root, toks.slice(0, -1), ptr), key = toks[toks.length - 1];
  const old = walk(root, toks, ptr);
  if (Array.isArray(parent)) parent.splice(Number(key), 1); else delete parent[key];
  return old;
}

export function applyPatch<T>(doc: T, ops: PatchOp[]): T {
  let root: any = clone(doc);
  for (const o of ops) {
    switch (o.op) {
      case 'add': root = addAt(root, o.path, clone(o.value)); break;
      case 'remove': removeAt(root, o.path); break;
      case 'replace': { const toks = parse(o.path); if (!toks.length) { root = clone(o.value); break; } walk(root, toks, o.path); removeAt(root, o.path); root = addAt(root, o.path, clone(o.value)); break; }
      case 'move': { if (o.path.startsWith(`${o.from}/`)) throw new PatchError('cannot move a value into itself'); const v = removeAt(root, o.from); root = addAt(root, o.path, v); break; }
      case 'copy': root = addAt(root, o.path, clone(walk(root, parse(o.from), o.from))); break;
      case 'test': if (!equal(walk(root, parse(o.path), o.path), o.value)) throw new PatchError(`test failed at "${o.path}"`); break;
      default: throw new PatchError(`unknown op ${(o as any).op}`);
    }
  }
  return root;
}
