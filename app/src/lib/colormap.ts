// Viridis: perceptually uniform and readable with common colour-vision
// deficiencies. Polynomial fit by Matt Zucker (public domain, shadertoy WlfXRN).
const C = [
  [0.2777273272234177, 0.005407344544966578, 0.3340998053353061],
  [0.1050930431085774, 1.404613529898575, 1.384590162594685],
  [-0.3308618287255563, 0.214847559468213, 0.09509516302823659],
  [-4.634230498983486, -5.799100973351585, -19.33244095627987],
  [6.228269936347081, 14.17993336680509, 56.69055260068105],
  [4.776384997670288, -13.74514537774601, -65.35303263337234],
  [-5.435455855934631, 4.645852612178535, 26.3124352495832],
];
export function viridis(t: number): [number, number, number] {
  const x = Math.max(0, Math.min(1, t));
  const out: [number, number, number] = [0, 0, 0];
  for (let ch = 0; ch < 3; ch++) {
    let v = C[6][ch];
    for (let k = 5; k >= 0; k--) v = v * x + C[k][ch];
    out[ch] = Math.max(0, Math.min(1, v));
  }
  return out;
}
/**
 * Cyclic map for phase: the same colour at both ends (-180 deg = +180 deg).
 * A cosine palette, kept muted; mirrored in the heat shader.
 */
export function cyclic(t: number): [number, number, number] {
  const a = 2 * Math.PI * t;
  return [0.55 + 0.35 * Math.cos(a), 0.55 + 0.35 * Math.cos(a - 2.094), 0.55 + 0.35 * Math.cos(a + 2.094)];
}

export function cssGradient(n = 12, map: (t: number) => [number, number, number] = viridis): string {
  const stops = Array.from({ length: n + 1 }, (_, i) => {
    const [r, g, b] = map(i / n);
    return `rgb(${Math.round(r * 255)} ${Math.round(g * 255)} ${Math.round(b * 255)}) ${(100 * i) / n}%`;
  });
  return `linear-gradient(90deg, ${stops.join(', ')})`;
}
