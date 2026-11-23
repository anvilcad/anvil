// Tiny expression evaluator for the mock: numbers, parameters, + - * / ( ),
// and length/angle units. Tracks only the length exponent, which is all a
// prism kernel needs. Not pint; the real engine owns real unit handling.

const UNITS = {
  m: [1, 1], cm: [0.01, 1], mm: [0.001, 1], um: [1e-6, 1], in: [0.0254, 1],
  ft: [0.3048, 1], deg: [Math.PI / 180, 0], rad: [1, 0],
};

function tokenize(s) {
  const out = [];
  const re = /\s*(?:(\d+\.?\d*(?:e[+-]?\d+)?|\.\d+(?:e[+-]?\d+)?)|([A-Za-z_][A-Za-z0-9_]*)|(.))/gy;
  let m;
  while ((m = re.exec(s)) && m[0] !== '') {
    if (m[1] !== undefined) out.push({ t: 'num', v: parseFloat(m[1]) });
    else if (m[2] !== undefined) out.push({ t: 'id', v: m[2] });
    else if (m[3] !== undefined && m[3].trim()) out.push({ t: 'op', v: m[3] });
    if (re.lastIndex >= s.length) break;
  }
  return out;
}

export class ExprError extends Error {}

export function evaluate(expr, params = {}, depth = 0) {
  if (typeof expr === 'number') return { v: expr, L: 0 };
  if (expr && typeof expr === 'object' && 'value' in expr) return { v: Number(expr.value), L: 0 };
  if (depth > 20) throw new ExprError(`parameter recursion in "${expr}"`);
  const toks = tokenize(String(expr));
  let i = 0;
  const peek = () => toks[i];
  const next = () => toks[i++];

  function primary() {
    const t = next();
    if (!t) throw new ExprError(`unexpected end of "${expr}"`);
    if (t.t === 'op' && t.v === '(') {
      const v = sum();
      const c = next();
      if (!c || c.v !== ')') throw new ExprError(`missing ) in "${expr}"`);
      return v;
    }
    if (t.t === 'op' && t.v === '-') { const v = primary(); return { v: -v.v, L: v.L }; }
    if (t.t === 'num') {
      // "6 mm" / "6mm": a unit directly after a number binds to it
      const u = peek();
      if (u && u.t === 'id' && UNITS[u.v]) { next(); const [f, L] = UNITS[u.v]; return { v: t.v * f, L }; }
      return { v: t.v, L: 0 };
    }
    if (t.t === 'id') {
      if (t.v in params) return evaluate(params[t.v], params, depth + 1);
      if (UNITS[t.v]) { const [f, L] = UNITS[t.v]; return { v: f, L }; }
      if (t.v === 'pi') return { v: Math.PI, L: 0 };
      throw new ExprError(`unknown symbol "${t.v}" in "${expr}"`);
    }
    throw new ExprError(`unexpected "${t.v}" in "${expr}"`);
  }
  function product() {
    let a = primary();
    while (peek() && peek().t === 'op' && (peek().v === '*' || peek().v === '/')) {
      const op = next().v; const b = primary();
      a = op === '*' ? { v: a.v * b.v, L: a.L + b.L } : { v: a.v / b.v, L: a.L - b.L };
    }
    return a;
  }
  function sum() {
    let a = product();
    while (peek() && peek().t === 'op' && (peek().v === '+' || peek().v === '-')) {
      const op = next().v; const b = product();
      if (a.L !== b.L) throw new ExprError(`dimension mismatch in "${expr}"`);
      a = { v: op === '+' ? a.v + b.v : a.v - b.v, L: a.L };
    }
    return a;
  }
  const r = sum();
  if (i < toks.length) throw new ExprError(`trailing input in "${expr}"`);
  return r;
}

export function length(expr, params) {
  const r = evaluate(expr, params);
  if (r.L !== 1) throw new ExprError(`"${expr}" is not a length`);
  return r.v;
}
