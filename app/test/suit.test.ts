import { describe, it, expect } from 'vitest';
import { clearanceBand, clearances, bandEvents, cuffReading, misalignments, at, paPer, skinPressures, cutAt } from '../src/state/suit';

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
    expect(misalignments([{ name: 'wearer.misalign:pack' }], { 'wearer.misalign:pack': S([0, 1], [0.002, -0.003]) }, 0)).toEqual([{ part: 'pack', mm: 2, peakMm: 3, peakT: 1 }]);
  });
  it('keeps start-up settling out of the extremes, and shows it apart (manager-18 on -19 mm at 0.001 s)', () => {
    const v = { 'wearer.clearance:cuff': S([0.001, 0.1, 0.5, 1], [-0.019, -0.009, -0.006, -0.008]), 'wearer.misalign:pack': S([0.001, 0.5], [0.034, 0.012]) };
    const c = clearances([{ name: 'wearer.clearance:cuff' }], v, 1, 0.2)[0];
    expect([c.min, c.minT, c.settling]).toEqual([-0.008, 1, -0.019]);
    expect(misalignments([{ name: 'wearer.misalign:pack' }], v, 1, 0.2)[0].peakMm).toBe(12);
    expect(misalignments([{ name: 'wearer.misalign:pack' }], v, 1, 0.2)[0].peakT).toBe(0.5);
  });
  it('reads pressure in its declared unit', () => {
    expect([paPer('Pa'), paPer('kPa'), paPer(undefined)]).toEqual([1, 1000, 1]);
    expect(cuffReading({ 'wearer.cuff_pressure': S([0], [3.4]) }, 0, { 'wearer.cuff_pressure': 'kPa' })!.pressure).toBe(3400);
  });
  it('skin pressure per part, peak after settling with its time (fa17f75)', () => {
    const r = skinPressures([{ name: 'wearer.contact_pressure:cuff', unit: 'Pa' }], { 'wearer.contact_pressure:cuff': S([0.1, 0.6, 1.2], [30000, 9000, 4000]) }, 1.2, 0.5);
    expect(r).toEqual([{ part: 'cuff', pa: 4000, peakPa: 9000, peakT: 0.6 }]);
  });
  it('skin pressure streamed but not declared is still shown (motion fa17f75)', () => {
    expect(skinPressures([], { 'wearer.contact_pressure:cuff': S([0.6], [5000]) }, 0.6, 0.5)).toEqual([{ part: 'cuff', pa: 5000, peakPa: 5000, peakT: 0.6 }]);
  });
  it('after a block, extremes stop at the block time (manager-18 on the rattling squat)', () => {
    const v = { 'wearer.clearance:cuff': S([1, 2.5, 2.6, 2.65], [-0.01, -0.03, -0.054, -0.008]) };
    const cut = cutAt(v, 2.55);
    expect(clearances([{ name: 'wearer.clearance:cuff' }], cut, 2.65, 0.5)[0].min).toBe(-0.03);
    expect(cutAt(v, Infinity)).toBe(v);
  });
});
