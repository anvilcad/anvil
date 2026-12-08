import { describe, it, expect } from 'vitest';
import { clearanceBand, clearances, bandEvents, cuffReading, misalignments, at } from '../src/state/suit';

const S = (t: number[], v: number[]) => ({ t, v });
describe('the suit on the body (M3, motion 7acabe3)', () => {
  it('bands clearance as motion does: |d| <= 5 mm touching, below -5 mm inside', () => {
    expect([0.012, 0.005, 0, -0.005, -0.0051].map(clearanceBand)).toEqual(['clear', 'touching', 'touching', 'touching', 'interference']);
  });
  it('reads the value at the cursor, not the newest, after a seek back', () => {
    const s = S([0, 0.01, 0.02], [1, 2, 3]);
    expect(at(s, 0.015)).toBe(2); expect(at(s, 1)).toBe(3); expect(at(s, -1)).toBeUndefined();
  });
  it('per part: now and the closest so far with its time', () => {
    const c = clearances([{ name: 'wearer.clearance:cuff' }, { name: 'wearer.cuff_force' }], { 'wearer.clearance:cuff': S([0, 0.1, 0.2], [0.01, -0.008, 0.003]) }, 0.2);
    expect(c).toEqual([{ part: 'cuff', now: 0.003, band: 'touching', min: -0.008, minT: 0.1, minBand: 'interference' }]);
  });
  it('derives band changes', () => {
    expect(bandEvents('pack', S([0, 1, 2, 3], [0.02, 0.004, -0.01, 0.02])).map((e) => e.text))
      .toEqual(['pack touches the skin at 1.00 s', 'pack goes inside the skin at 2.00 s', 'pack clears the skin at 3.00 s']);
  });
  it('cuff and misalignment readings, null without a suit', () => {
    expect(cuffReading({}, 0)).toBeNull();
    const r = cuffReading({ 'wearer.cuff_force': S([0], [12]), 'wearer.cuff_pressure': S([0, 1], [300, -400]) }, 1)!;
    expect(r.force).toBe(12); expect(r.pressure).toBe(-400); expect(r.peakPressure).toBe(400);
    expect(misalignments([{ name: 'wearer.misalign:pack' }], { 'wearer.misalign:pack': S([0, 1], [0.002, -0.003]) }, 0)).toEqual([{ part: 'pack', mm: 2, peakMm: 3 }]);
  });
});
