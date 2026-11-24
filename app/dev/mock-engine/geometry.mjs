// MOCK geometry kernel: prisms only. A part is a list of prisms (a 2D profile
// in a plane frame, swept along the frame normal). Enough to exercise the
// contract's tessellate / pick / push-pull / sketch-on-face round trip.
// Overlapping prisms are drawn overlapping (no booleans). The real kernel is
// build123d/OCP in engine/.

import { length, evaluate, ExprError } from './units.mjs';

function angleOf(expr, params) {
  const r = evaluate(expr, params);
  if (r.L !== 0) throw new ExprError(`"${expr}" is not an angle`);
  // bare numbers are degrees (engine default); deg/rad units already converted to radians
  return /deg|rad/.test(String(expr)) ? r.v : (r.v * Math.PI) / 180;
}

const CIRCLE_SEGS = 48;
export class GeomError extends Error { constructor(msg, kind = 'geometry') { super(msg); this.kind = kind; } }

const v = {
  add: (a, b) => [a[0] + b[0], a[1] + b[1], a[2] + b[2]],
  sub: (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]],
  mul: (a, s) => [a[0] * s, a[1] * s, a[2] * s],
  dot: (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2],
  cross: (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]],
  norm: (a) => { const l = Math.hypot(...a) || 1; return [a[0] / l, a[1] / l, a[2] / l]; },
};

const PLANES = {
  XY: { origin: [0, 0, 0], x: [1, 0, 0], n: [0, 0, 1] },
  XZ: { origin: [0, 0, 0], x: [1, 0, 0], n: [0, -1, 0] },
  YZ: { origin: [0, 0, 0], x: [0, 1, 0], n: [1, 0, 0] },
};

function frameY(f) { return v.cross(f.n, f.x); }
function to3(f, [a, b]) { return v.add(f.origin, v.add(v.mul(f.x, a), v.mul(frameY(f), b))); }

function polyArea(p) {
  let s = 0;
  for (let i = 0; i < p.length; i++) { const [x1, y1] = p[i], [x2, y2] = p[(i + 1) % p.length]; s += x1 * y2 - x2 * y1; }
  return s / 2;
}
function ccw(p) { return polyArea(p) < 0 ? [...p].reverse() : p; }

// ear clipping for simple polygons (rects and line chains drawn by hand)
function triangulate(p) {
  const idx = p.map((_, i) => i), tris = [];
  const cross2 = (o, a, b) => (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0]);
  const inside = (pt, a, b, c) => cross2(a, b, pt) >= 0 && cross2(b, c, pt) >= 0 && cross2(c, a, pt) >= 0;
  let guard = 0;
  while (idx.length > 3 && guard++ < 10000) {
    let clipped = false;
    for (let k = 0; k < idx.length; k++) {
      const i0 = idx[(k + idx.length - 1) % idx.length], i1 = idx[k], i2 = idx[(k + 1) % idx.length];
      const a = p[i0], b = p[i1], c = p[i2];
      if (cross2(a, b, c) <= 1e-15) continue;
      if (idx.some((j) => j !== i0 && j !== i1 && j !== i2 && inside(p[j], a, b, c))) continue;
      tris.push([i0, i1, i2]); idx.splice(k, 1); clipped = true; break;
    }
    if (!clipped) break;
  }
  if (idx.length === 3) tris.push(idx);
  return tris;
}

function circlePts(c, r) {
  const out = [];
  for (let i = 0; i < CIRCLE_SEGS; i++) { const t = (2 * Math.PI * i) / CIRCLE_SEGS; out.push([c[0] + r * Math.cos(t), c[1] + r * Math.sin(t)]); }
  return out;
}

function pt2(arr, params) { return arr ? [length(arr[0], params), length(arr[1], params)] : [0, 0]; }

// Sketch shapes -> closed profiles. Lines are chained; a chain that closes on
// itself becomes a polygon, an open chain stays a wire (drawn, not extrudable).
function sketchProfiles(shapes, params) {
  const profiles = [], wires = [], lines = [];
  for (const s of shapes) {
    if (s.type === 'rect') {
      const c = pt2(s.c, params), w = length(s.w, params), h = length(s.h, params);
      profiles.push({ kind: 'poly', pts: ccw([[c[0] - w / 2, c[1] - h / 2], [c[0] + w / 2, c[1] - h / 2], [c[0] + w / 2, c[1] + h / 2], [c[0] - w / 2, c[1] + h / 2]]) });
    } else if (s.type === 'circle') {
      profiles.push({ kind: 'circle', c: pt2(s.c, params), r: length(s.r, params) });
    } else if (s.type === 'line') {
      lines.push([pt2(s.a, params), pt2(s.b, params)]);
    } else if (s.type === 'polygon') {
      profiles.push({ kind: 'poly', pts: ccw(s.points.map((q) => pt2(q, params))) });
    } else {
      throw new GeomError(`mock: sketch shape "${s.type}" not supported`, 'not_supported');
    }
  }
  const eq = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]) < 1e-7;
  const pool = [...lines];
  while (pool.length) {
    const chain = [...pool.shift()];
    let grew = true;
    while (grew) {
      grew = false;
      for (let k = 0; k < pool.length; k++) {
        const [a, b] = pool[k], end = chain[chain.length - 1];
        if (eq(a, end)) { chain.push(b); pool.splice(k, 1); grew = true; break; }
        if (eq(b, end)) { chain.push(a); pool.splice(k, 1); grew = true; break; }
      }
    }
    if (chain.length >= 4 && eq(chain[0], chain[chain.length - 1])) profiles.push({ kind: 'poly', pts: ccw(chain.slice(0, -1)) });
    else wires.push(chain);
  }
  return { profiles, wires };
}

function profilePts(p) { return p.kind === 'circle' ? circlePts(p.c, p.r) : p.pts; }
function profileArea(p) { return p.kind === 'circle' ? Math.PI * p.r * p.r : Math.abs(polyArea(p.pts)); }

// Faces of a prism, each {ref, surface, tris:[[p,p,p]...], normals per vertex, loops:[[p..]], frame?, area}
function prismFaces(pr) {
  const { frame: f, profile, h, ref } = pr;
  const pts = profilePts(profile);
  const top = { ...f, origin: v.add(f.origin, v.mul(f.n, h)) };
  const tri2 = profile.kind === 'circle'
    ? pts.map((_, i) => [-1, i, (i + 1) % pts.length]) // fan around centre
    : triangulate(pts);
  const at = (fr, i) => (i === -1 ? to3(fr, profile.c) : to3(fr, pts[i]));
  const faces = [];
  const cap = (fr, name, flip) => {
    const n = flip ? v.mul(f.n, -1) : f.n;
    const tris = tri2.map(([a, b, c]) => (flip ? [at(fr, a), at(fr, c), at(fr, b)] : [at(fr, a), at(fr, b), at(fr, c)]));
    faces.push({
      ref: `${ref}.${name}`, surface: 'plane', tris, normals: tris.map(() => [n, n, n]),
      loops: [pts.map((_, i) => at(fr, i))], area: profileArea(profile),
      frame: { origin: fr.origin, x_dir: f.x, normal: n },
      profile: flip ? { ...profile, mirrored: true } : profile,
    });
  };
  cap(f, 'bottom', true);
  cap(top, 'top', false);
  const m = pts.length;
  if (profile.kind === 'circle') {
    const tris = [], normals = [];
    for (let i = 0; i < m; i++) {
      const j = (i + 1) % m;
      const a = at(f, i), b = at(f, j), c = at(top, j), d = at(top, i);
      const na = v.norm(v.sub(a, to3(f, profile.c))), nb = v.norm(v.sub(b, to3(f, profile.c)));
      tris.push([a, b, c], [a, c, d]); normals.push([na, nb, nb], [na, nb, na]);
    }
    faces.push({ ref: `${ref}.side`, surface: 'cylinder', tris, normals, loops: [], area: 2 * Math.PI * profile.r * h });
  } else {
    for (let i = 0; i < m; i++) {
      const j = (i + 1) % m;
      const a = at(f, i), b = at(f, j), c = at(top, j), d = at(top, i);
      const ex = v.norm(v.sub(b, a));
      const n = v.norm(v.cross(ex, f.n));
      const len = Math.hypot(...v.sub(b, a));
      faces.push({
        ref: `${ref}.side[${i}]`, surface: 'plane', tris: [[a, b, c], [a, c, d]], normals: [[n, n, n], [n, n, n]],
        loops: [[a, b, c, d]], area: len * h,
        frame: { origin: a, x_dir: ex, normal: n },
        profile: { kind: 'poly', pts: [[0, 0], [len, 0], [len, h], [0, h]] },
      });
    }
  }
  return faces;
}

function sketchFaces(sk) {
  return sk.profiles.map((profile, k) => {
    const pts = profilePts(profile);
    const tri2 = profile.kind === 'circle' ? pts.map((_, i) => [-1, i, (i + 1) % pts.length]) : triangulate(pts);
    const at = (i) => (i === -1 ? to3(sk.frame, profile.c) : to3(sk.frame, pts[i]));
    const tris = tri2.map(([a, b, c]) => [at(a), at(b), at(c)]);
    const n = sk.frame.n;
    return {
      ref: `${sk.id}.profile[${k}]`, surface: 'plane', tris, normals: tris.map(() => [n, n, n]),
      loops: [pts.map((_, i) => at(i))], area: profileArea(profile), sketch: sk.id, profileIndex: k,
      frame: { origin: sk.frame.origin, x_dir: sk.frame.x, normal: n }, profile,
    };
  });
}

function frameFromFace(face) {
  return { origin: face.frame.origin, x: face.frame.x_dir, n: face.frame.normal };
}

// Rebuild a part's history (up to and including `upto`). Returns faces,
// sketch wires and per-feature errors. Errors do not abort the rebuild: a
// broken feature is skipped and reported, as a CAD history would.
export function rebuild(part, params, upto) {
  const prisms = [], sketches = new Map(), consumed = new Set(), errors = {};
  const faceIndex = () => {
    const m = new Map();
    for (const pr of prisms) for (const fc of prismFaces(pr)) m.set(fc.ref, fc);
    for (const sk of sketches.values()) for (const fc of sketchFaces(sk)) m.set(fc.ref, fc);
    return m;
  };
  for (const feat of part.features) {
    try {
      if (feat.suppressed) { /* skipped */ }
      else if (feat.op === 'sketch') {
        let frame;
        if (PLANES[feat.plane]) frame = PLANES[feat.plane];
        else {
          const fc = faceIndex().get(feat.plane);
          if (!fc) throw new GeomError(`sketch plane "${feat.plane}" does not resolve to a face`);
          if (!fc.frame) throw new GeomError(`sketch plane "${feat.plane}" is not planar`);
          frame = frameFromFace(fc);
        }
        const { profiles, wires } = sketchProfiles(feat.shapes || [], params);
        sketches.set(feat.id, { id: feat.id, frame, profiles, wires });
      } else if (feat.op === 'extrude') {
        // contract 23.4 options. The mock does direction, up-to-face and add/cut
        // by sign; anything it cannot build it refuses rather than approximates.
        if (feat.draft) throw new GeomError('mock: draft is not supported', 'not_supported');
        if (feat.through_all) throw new GeomError('mock: through_all is not supported', 'not_supported');
        if (feat.mode === 'new_part') throw new GeomError('mock: mode "new_part" is not supported', 'not_supported');
        let d;
        if (feat.until && typeof feat.until === 'object') throw new GeomError('mock: until on another part is not supported', 'not_supported');
        if (feat.until) {
          const src = feat.on && faceIndex().get(feat.on), dst = faceIndex().get(feat.until);
          if (!src?.frame || !dst?.frame) throw new GeomError(`extrude until: "${feat.until}" is not a planar face the mock knows`, 'not_supported');
          const n = src.frame.n ?? src.frame.normal;
          const dn = dst.frame.n ?? dst.frame.normal;
          if (Math.abs(Math.abs(v.dot(n, dn)) - 1) > 1e-6) throw new GeomError(`extrude until: "${feat.until}" is not parallel to "${feat.on}"`, 'geometry');
          d = v.dot(v.sub(dst.frame.origin, src.frame.origin), n);
        } else d = length(feat.distance, params);
        if (feat.mode === 'cut') {
          if (d < 0) throw new GeomError('extrude: a cut takes a positive distance into the material (contract r30)', 'validation');
          d = -d;
        }
        const dir = feat.direction ?? 'one';
        if (dir !== 'one' && (feat.mode === 'cut' || d < 0)) throw new GeomError('mock: both/symmetric only for adding material', 'not_supported');
        // both/symmetric: start below the face by `back`, total height d + back
        const back = dir === 'symmetric' ? d / 2 : dir === 'both' ? length(feat.distance2 ?? '0 mm', params) : 0;
        if (dir === 'symmetric') d = d / 2;
        const shift = (fr) => (back ? { ...fr, origin: v.add(fr.origin, v.mul(fr.n, -back)) } : fr);
        if (feat.sketch) {
          const sk = sketches.get(feat.sketch);
          if (!sk) throw new GeomError(`extrude: sketch "${feat.sketch}" not found before ${feat.id}`);
          const which = feat.profile === undefined ? sk.profiles.map((_, k) => k) : [feat.profile];
          if (!which.length) throw new GeomError(`extrude: sketch "${feat.sketch}" has no closed profile`);
          which.forEach((k, j) => {
            const p = sk.profiles[k];
            if (!p) throw new GeomError(`extrude: sketch "${feat.sketch}" has no profile ${k}`);
            const frame = d >= 0 ? shift(sk.frame) : { origin: v.add(sk.frame.origin, v.mul(sk.frame.n, d)), x: sk.frame.x, n: sk.frame.n };
            prisms.push({ ref: j === 0 ? feat.id : `${feat.id}[${j}]`, frame, profile: p, h: Math.abs(d) + back, feature: feat.id });
            consumed.add(`${feat.sketch}:${k}`);
          });
        } else if (feat.on) {
          const fc = faceIndex().get(feat.on);
          if (!fc) throw new GeomError(`push/pull: face "${feat.on}" no longer exists`);
          if (!fc.frame) throw new GeomError(`push/pull on a ${fc.surface} face is not supported by the mock`, 'not_supported');
          if (fc.sketch) {
            const sk = sketches.get(fc.sketch);
            prisms.push({ ref: feat.id, frame: shift(sk.frame), profile: fc.profile, h: Math.abs(d) + back, feature: feat.id, ...(d < 0 ? { frame: { ...sk.frame, origin: v.add(sk.frame.origin, v.mul(sk.frame.n, d)) } } : {}) });
            consumed.add(`${fc.sketch}:${fc.profileIndex}`);
          } else if (d >= 0) {
            let profile = fc.profile;
            if (profile.mirrored) {
              // bottom cap: its frame normal points away from the prism; mirror the profile so it stays CCW about that normal
              profile = profile.kind === 'circle' ? { kind: 'circle', c: [profile.c[0], -profile.c[1]], r: profile.r } : { kind: 'poly', pts: ccw(profile.pts.map(([a, b]) => [a, -b])) };
            }
            prisms.push({ ref: feat.id, frame: shift(frameFromFace(fc)), profile, h: d + back, feature: feat.id });
          } else {
            // Negative push on a prism's top cap: shorten that prism. Anything else would need booleans.
            const m = /^(.*)\.top$/.exec(feat.on);
            const pr = m && prisms.find((p) => p.ref === m[1]);
            if (!pr) throw new GeomError('mock: cutting (negative push/pull) is only supported on a top cap', 'not_supported');
            if (pr.h + d <= 1e-9) throw new GeomError(`push/pull ${feat.distance} removes the whole of ${pr.ref}`);
            pr.h += d;
          }
        } else throw new GeomError('extrude needs `sketch` or `on`', 'validation');
      } else if (feat.op === 'transform') {
        // rotate first, then translate (same order as the engine's op_transform)
        const move = (fr) => {
          let { origin, x, n } = fr;
          if (feat.rotate) {
            const ax = v.norm((feat.rotate.axis ?? [0, 0, 1]).map(Number));
            const o = (feat.rotate.origin ?? ['0 m', '0 m', '0 m']).map((q) => length(q, params));
            const a = angleOf(feat.rotate.angle, params);
            const rot = (p) => { const c = Math.cos(a), sn = Math.sin(a); return v.add(v.add(v.mul(p, c), v.mul(v.cross(ax, p), sn)), v.mul(ax, v.dot(ax, p) * (1 - c))); };
            origin = v.add(rot(v.sub(origin, o)), o); x = rot(x); n = rot(n);
          }
          if (feat.translate) origin = v.add(origin, feat.translate.map((q) => length(q, params)));
          return { origin, x, n };
        };
        for (const pr of prisms) pr.frame = move(pr.frame);
        for (const sk of sketches.values()) sk.frame = move(sk.frame);
      } else {
        throw new GeomError(`mock: feature op "${feat.op}" not supported`, 'not_supported');
      }
    } catch (e) {
      if (!(e instanceof GeomError || e instanceof ExprError)) throw e;
      errors[feat.id] = { kind: e.kind || 'validation', message: e.message };
    }
    if (upto && feat.id === upto) break;
  }
  const faces = [];
  for (const pr of prisms) faces.push(...prismFaces(pr));
  for (const sk of sketches.values()) faces.push(...sketchFaces(sk).filter((fc) => !consumed.has(`${sk.id}:${fc.profileIndex}`)));
  const wires = [];
  for (const sk of sketches.values()) for (const w of sk.wires) wires.push(w.map((q) => to3(sk.frame, q)));
  return { faces, wires, errors, prisms };
}

export function selectorMatches(selector, ref) {
  // the engine's union: "a | b" matches either (contract section 3 selectors, as the engine resolves them)
  if (selector.includes('|')) return selector.split('|').some((x) => selectorMatches(x.trim(), ref));
  if (!selector.includes(":")) return ref === selector || ref.startsWith(`${selector}.`) || ref.startsWith(`${selector}[`);
  const [kind, target] = selector.split(':');
  if (kind === 'face') return ref === target;
  if (kind === 'faces_of') return ref === target || ref.startsWith(`${target}.`) || ref.startsWith(`${target}[`);
  return false;
}

export function tessellate(partId, built, regions) {
  const positions = [], normals = [], indices = [], face_ids = [], edges = [];
  const min = [Infinity, Infinity, Infinity], max = [-Infinity, -Infinity, -Infinity];
  built.faces.forEach((fc, fi) => {
    fc.tris.forEach((tri, ti) => {
      tri.forEach((p, k) => {
        positions.push(...p); normals.push(...fc.normals[ti][k]);
        for (let a = 0; a < 3; a++) { min[a] = Math.min(min[a], p[a]); max[a] = Math.max(max[a], p[a]); }
      });
      const base = positions.length / 3 - 3;
      indices.push(base, base + 1, base + 2); face_ids.push(fi);
    });
    for (const loop of fc.loops) for (let i = 0; i < loop.length; i++) edges.push(...loop[i], ...loop[(i + 1) % loop.length]);
  });
  for (const w of built.wires) for (let i = 0; i + 1 < w.length; i++) edges.push(...w[i], ...w[i + 1]);
  const reg = {};
  for (const [name, r] of Object.entries(regions)) {
    if (r.part !== partId) continue;
    reg[name] = built.faces.map((fc, i) => (selectorMatches(r.select, fc.ref) ? i : -1)).filter((i) => i >= 0);
  }
  if (!positions.length) { min.fill(0); max.fill(0); }
  return { part: partId, unit: 'm', positions, normals, indices, face_ids, edges, bbox: [min, max], regions: reg, errors: built.errors,
    sketch_faces: built.faces.map((fc, i) => (fc.sketch ? i : -1)).filter((i) => i >= 0) };
}

export function volume(built) {
  return built.prisms.reduce((s, pr) => s + profileArea(pr.profile) * pr.h, 0);
}
