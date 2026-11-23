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
export function fakeField(tess, { times, lo, hi, components = 1 }) {
  const [min, max] = tess.bbox;
  const ext = [0, 1, 2].map((a) => max[a] - min[a]);
  const ax = ext.indexOf(Math.max(...ext));
  const L = ext[ax] || 1;
  const n = tess.positions.length / 3;
  const T = times[times.length - 1] || 1;
  const values = [];
  for (const t of times) {
    const s = 1 - Math.exp(-3 * t / T);
    for (let i = 0; i < n; i++) {
      const x = (tess.positions[3 * i + ax] - min[ax]) / L;
      const y = tess.positions[3 * i + ((ax + 1) % 3)];
      const f = s * Math.exp(-2.5 * x * (1.2 - s)) * (1 + 0.05 * Math.sin(40 * y));
      if (components === 1) values.push(lo + (hi - lo) * Math.min(1, Math.max(0, f)));
      else values.push(0, 0, (hi - lo) * f * x);
    }
  }
  let rmin = Infinity, rmax = -Infinity;
  for (let i = 0; i < values.length; i += components) {
    const m = components === 1 ? values[i] : Math.hypot(values[i], values[i + 1], values[i + 2]);
    rmin = Math.min(rmin, m); rmax = Math.max(rmax, m);
  }
  return { values, range: [rmin, rmax] };
}
