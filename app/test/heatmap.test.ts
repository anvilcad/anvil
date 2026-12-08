import { describe, it, expect } from 'vitest';
import { heatShown, gapColor, pressureColor, heatColors, frameScale, currentScale, FIXED_SCALE } from '../src/state/heatmap';

describe('the heat map of one frame (motion 62867f1 run.heatmap)', () => {
  it('shows only while the cursor is on its frame of the same run, never while running', () => {
    const h = { runId: 'r1', t: 2.6, quantity: 'gap' as const };
    expect(heatShown(h, { id: 'r1', t: 2.605, state: 'done' })).toBe(true);
    expect(heatShown(h, { id: 'r1', t: 2.7, state: 'done' })).toBe(false);
    expect(heatShown(h, { id: 'r2', t: 2.6, state: 'done' })).toBe(false);
    expect(heatShown(h, { id: 'r1', t: 2.6, state: 'running' })).toBe(false);
    expect(heatShown({ ...h, quantity: null as any }, { id: 'r1', t: 2.6, state: 'done' })).toBe(false);
  });
  it('gap: inside red, touching white, clear blue, saturating at 20 mm', () => {
    expect(gapColor(0)).toEqual([1, 1, 1]);
    expect(gapColor(-0.05)[0]).toBe(1); expect(gapColor(-0.05)[1]).toBeCloseTo(0.28);
    expect(gapColor(0.05)[2]).toBe(1); expect(gapColor(0.05)[0]).toBeCloseTo(0.38);
  });
  it('pressure saturates at the top of the discomfort range', () => {
    expect(pressureColor(34000)).toEqual(pressureColor(736000));
  });
  it('colours one RGB triple per vertex', () => {
    expect(heatColors({ id: 'suit.cuff', quantity: 'gap', unit: 'm', values: [0, -0.02], range: [-0.02, 0] }).length).toBe(6);
  });
  it('fit to this frame: pressure to its highest, gap to its deepest point inside; fixed by default (manager-18)', () => {
    const parts = [{ id: 'suit.cuff', quantity: 'pressure' as const, unit: 'Pa', values: [0, 6100, 3000], range: [0, 6100] as [number, number] }];
    expect(frameScale(parts).pressurePa).toBe(6100);
    expect(frameScale([{ id: 'suit.cuff', quantity: 'gap', unit: 'm', values: [-0.0079, 0.041], range: [-0.0079, 0.041] }]).gapM).toBeCloseTo(0.0079);
    expect(frameScale([]).pressurePa).toBe(FIXED_SCALE.pressurePa);
    expect(currentScale({ fit: false, parts: { a: parts[0] } })).toBe(FIXED_SCALE);
    expect(pressureColor(6100, 6100)).toEqual(pressureColor(34000));
  });
});
