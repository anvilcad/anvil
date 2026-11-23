// FAKE RESULTS. This is not physics and must never be mistaken for it.
// It exists so the UI's generic result drawing (heatmap, legend, scrubber,
// scalar cards, check badges) can be developed and tested before the real
// engine solves anything. Every result it produces carries a failing check
// named "mock_not_physics", so the UI draws it flagged.

export function encodeFieldBlob({ positions, indices, values, timeSteps, components = 1 }) {
  const vertex_count = positions.length / 3;
  const header = { vertex_count, triangle_count: indices.length / 3, time_steps: timeSteps, components };
  let json = JSON.stringify(header);
  while ((4 + json.length) % 4 !== 0) json += ' ';
  const jsonBytes = Buffer.from(json, 'utf8');
  const buf = Buffer.alloc(4 + jsonBytes.length + positions.length * 4 + indices.length * 4 + values.length * 4);
  let o = 0;
  buf.writeUInt32LE(jsonBytes.length, o); o += 4;
  jsonBytes.copy(buf, o); o += jsonBytes.length;
  for (const x of positions) { buf.writeFloatLE(x, o); o += 4; }
  for (const x of indices) { buf.writeUInt32LE(x, o); o += 4; }
  for (const x of values) { buf.writeFloatLE(x, o); o += 4; }
  return buf;
}

// A smooth, obviously synthetic pattern: a front that creeps along the part's
// longest axis from its min end, saturating over time.
function fakeAt(p, bbox, t, T, lo, hi, components) {
  const [min, max] = bbox;
  const ext = [0, 1, 2].map((a) => max[a] - min[a]);
  const ax = ext.indexOf(Math.max(...ext));
  const L = ext[ax] || 1;
  const x = (p[ax] - min[ax]) / L;
  const y = p[(ax + 1) % 3];
  const s = 1 - Math.exp(-3 * t / (T || 1));
  const f = s * Math.exp(-2.5 * x * (1.2 - s)) * (1 + 0.05 * Math.sin(40 * y));
  if (components === 1) return [lo + (hi - lo) * Math.min(1, Math.max(0, f))];
  // fake "displacement": bending-like, grows with x, sideways along the next axis
  const u = [0, 0, 0]; u[(ax + 1) % 3] = (hi - lo) * s * x * x; u[ax] = 0.1 * (hi - lo) * s * x;
  return u;
}

export function fakeField(tess, { times, lo, hi, components = 1 }) {
  const n = tess.positions.length / 3;
  const T = times[times.length - 1] || 1;
  const values = [];
  for (const t of times) for (let i = 0; i < n; i++) values.push(...fakeAt(tess.positions.slice(3 * i, 3 * i + 3), tess.bbox, t, T, lo, hi, components));
  return { values, range: rangeOf(values, components) };
}

function rangeOf(values, components) {
  let rmin = Infinity, rmax = -Infinity;
  for (let i = 0; i < values.length; i += components) {
    const m = components === 1 ? values[i] : Math.hypot(values[i], values[i + 1], values[i + 2]);
    rmin = Math.min(rmin, m); rmax = Math.max(rmax, m);
  }
  return [rmin, rmax];
}

// FAKE section: the plane cut through the part's bounding box (not its real
// volume), as an N x N grid, with the same fake pattern. Enough to exercise
// the UI's section drawing and inside-probing.
export function fakeSection(tess, plane, { times, lo, hi, components = 1 }, N = 24) {
  const [min, max] = tess.bbox;
  const n = plane.normal.map((x) => Math.abs(x));
  const a = n.indexOf(Math.max(...n));
  const u = (a + 1) % 3, v = (a + 2) % 3;
  const c = plane.origin[a];
  if (c < min[a] || c > max[a]) return null;
  const positions = [], indices = [];
  for (let j = 0; j <= N; j++) for (let i = 0; i <= N; i++) {
    const p = [0, 0, 0]; p[a] = c; p[u] = min[u] + ((max[u] - min[u]) * i) / N; p[v] = min[v] + ((max[v] - min[v]) * j) / N;
    positions.push(...p);
  }
  for (let j = 0; j < N; j++) for (let i = 0; i < N; i++) { const k = j * (N + 1) + i; indices.push(k, k + 1, k + N + 2, k, k + N + 2, k + N + 1); }
  const T = times[times.length - 1] || 1;
  const values = [];
  for (const t of times) for (let i = 0; i < positions.length / 3; i++) values.push(...fakeAt(positions.slice(3 * i, 3 * i + 3), tess.bbox, t, T, lo, hi, components));
  return { positions, indices, values, timeSteps: times.length, components };
}
