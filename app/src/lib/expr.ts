// Length expressions for sketch previews: numbers, parameters, + - * / ( ),
// and length units. Returns millimetres. The engine (pint) is the authority;
// this only lets the sketch draw what a bound dimension currently means.
const UNITS: Record<string, [number, number]> = { m: [1000, 1], cm: [10, 1], mm: [1, 1], um: [0.001, 1], in: [25.4, 1], ft: [304.8, 1] };
type Q = { v: number; L: number };

export function evalLength(expr: string, params: Record<string, unknown>, depth = 0): number | null {
  try { const q = ev(String(expr), params, depth); return q.L === 1 ? q.v : q.L === 0 ? q.v : null; } catch { return null; }
}

function ev(s: string, params: Record<string, unknown>, depth: number): Q {
  if (depth > 20) throw new Error('recursion');
  const toks = s.match(/\d+\.?\d*(?:e[+-]?\d+)?|\.\d+|[A-Za-z_]\w*|[-+*/()]/g) ?? [];
  let i = 0;
  const peek = () => toks[i], next = () => toks[i++];
  const prim = (): Q => {
    const t = next();
    if (t === undefined) throw new Error('end');
    if (t === '(') { const v = sum(); if (next() !== ')') throw new Error(')'); return v; }
    if (t === '-') { const v = prim(); return { v: -v.v, L: v.L }; }
    if (/^[\d.]/.test(t)) {
      const n = parseFloat(t), u = peek();
      if (u && UNITS[u]) { next(); return { v: n * UNITS[u][0], L: 1 }; }
      return { v: n, L: 0 };
    }
    if (t in params) {
      const p = params[t] as any;
      return ev(typeof p === 'object' && p && 'value' in p ? String(p.value) : String(p), params, depth + 1);
    }
    if (UNITS[t]) return { v: UNITS[t][0], L: 1 };
    throw new Error(`unknown ${t}`);
  };
  const prod = (): Q => {
    let a = prim();
    while (peek() === '*' || peek() === '/') { const op = next(); const b = prim(); a = op === '*' ? { v: a.v * b.v, L: a.L + b.L } : { v: a.v / b.v, L: a.L - b.L }; }
    return a;
  };
  const sum = (): Q => {
    let a = prod();
    while (peek() === '+' || peek() === '-') { const op = next(); const b = prod(); if (a.L !== b.L) throw new Error('dims'); a = { v: op === '+' ? a.v + b.v : a.v - b.v, L: a.L }; }
    return a;
  };
  const r = sum();
  if (i < toks.length) throw new Error('trailing');
  return r;
}
