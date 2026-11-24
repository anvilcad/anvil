// Wire routing for the Run-stage diagram: Wokwi-level, not a router (manager note on screen 212).
// Each wire leaves its pin the way the pin faces (the nearest edge of its part), runs a short stub
// clear of the part, then makes one orthogonal turn. The stub length grows with the wire's lane, so
// wires leaving neighbouring pins in the same direction fan out instead of lying on top of each other.
export type Side = 'up' | 'down' | 'left' | 'right';
export type XY = [number, number];
const DIR: Record<Side, XY> = { up: [0, -1], down: [0, 1], left: [-1, 0], right: [1, 0] };
export const STUB = 14, LANE = 6;

/** The edge of its part (w x h) a pin at (x, y) is nearest to. */
export function pinSide(x: number, y: number, w: number, h: number): Side {
  const d: [Side, number][] = [['up', y], ['down', h - y], ['left', x], ['right', w - x]];
  return d.reduce((a, b) => (b[1] < a[1] ? b : a))[0];
}

export function routePoints(a: XY, sa: Side, b: XY, sb: Side, lane = 0): XY[] {
  const len = STUB + lane * LANE;
  const a1: XY = [a[0] + DIR[sa][0] * len, a[1] + DIR[sa][1] * len];
  const b1: XY = [b[0] + DIR[sb][0] * len, b[1] + DIR[sb][1] * len];
  const vertical = sa === 'up' || sa === 'down';
  const corner: XY = vertical ? [b1[0], a1[1]] : [a1[0], b1[1]];
  return [a, a1, corner, b1, b];
}

export const pathOf = (pts: XY[]) => pts.map((p, i) => `${i ? 'L' : 'M'}${Math.round(p[0])},${Math.round(p[1])}`).join(' ');
