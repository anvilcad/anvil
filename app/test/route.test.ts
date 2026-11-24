import { describe, it, expect } from 'vitest';
import { pinSide, routePoints, STUB, LANE } from '../src/lib/route';

describe('Run-stage wire routing', () => {
  it('finds the edge a pin faces', () => {
    expect(pinSide(125, 9, 274, 210)).toBe('up');     // an Uno header pin
    expect(pinSide(24, 42, 40, 50)).toBe('down');     // an LED leg
    expect(pinSide(0, 20, 110, 64)).toBe('left');     // the heater's IN
  });
  it('leaves each pin outward, turns once, and fans parallel wires out by lane', () => {
    const p0 = routePoints([100, 100], 'up', [300, 20], 'down', 0);
    expect(p0[1]).toEqual([100, 100 - STUB]);
    expect(p0[2]).toEqual([300, 100 - STUB]);
    expect(p0[3]).toEqual([300, 20 + STUB]);
    const p1 = routePoints([110, 100], 'up', [320, 20], 'down', 1);
    expect(p1[1][1]).toBe(100 - STUB - LANE);
  });
});
