import { describe, it, expect } from 'vitest';
import { fromMotionSweep, qty, sortedPoints, boundaryText, fmtQty } from '../src/lib/sweepModel';
import { conditionsOf, conditionParams, metricsOf, chipText } from '../src/state/conditions';

// sweep.result captured from the live motion service (sg90-hold, boundary mode, 2026-11-24)
const live = {
  sweep_id: 's1', status: 'ok', mode: 'boundary',
  axes: [{ condition: 'load on arm at [0.1, 0, 0]', values: ['0.0 kg', '0.049999999999999996 kg', '0.09999999999999999 kg', '0.15 kg'] }],
  points: [
    { values: ['0.15 kg'], status: 'ok', trusted: true, metrics: { 'abs(final(tau))': 0.1765 }, requirements: [{ name: 'holds', status: 'fail' }], checks_failed: [] },
    { values: ['0.0 kg'], status: 'ok', trusted: true, metrics: { 'abs(final(tau))': 0.0539 }, requirements: [{ name: 'holds', status: 'pass' }], checks_failed: [] },
    { values: ['0.11562499999999999 kg'], status: 'ok', trusted: true, metrics: { 'abs(final(tau))': 0.1671 }, requirements: [{ name: 'holds', status: 'pass' }], checks_failed: [] },
    { values: ['0.1171875 kg'], status: 'ok', trusted: false, metrics: { 'abs(final(tau))': 0.1686 }, requirements: [{ name: 'holds', status: 'fail' }], checks_failed: ['seat_kept'] },
  ],
  boundaries: [{ requirement: 'holds', axis: 'load on arm at [0.1, 0, 0]', flips: 1, crossings: [{ direction: 'pass->fail', bracket: ['0.115625 kg', '0.117188 kg'], value: '0.116406 kg' }] }],
};

describe('sweep model', () => {
  it('reads motion sweep.result: float noise gone, masses in g, points in axis order', () => {
    const m = fromMotionSweep(live);
    expect(m.axes[0].values[1].text).toBe('50 g');
    expect(sortedPoints(m).map((p) => p.at[0].text)).toEqual(['0 g', '115.6 g', '117.2 g', '150 g']);
    expect(m.points[3].trusted).toBe(false);
    expect(m.points[3].checksFailed).toEqual(['seat_kept']);
  });
  it('says every flip, with its bracket', () => {
    const m = fromMotionSweep(live);
    expect(boundaryText(m.boundaries[0])).toBe('holds stops passing at about 116.4 g (between 115.6 g and 117.2 g)');
    const two = { ...m.boundaries[0], flips: 2, crossings: [...m.boundaries[0].crossings, { direction: 'fail->pass' as const, bracket: [qty('0.24 kg'), qty('0.26 kg')] as [any, any], value: qty('0.25 kg') }] };
    expect(boundaryText(two)).toBe('holds stops passing at about 116.4 g (between 115.6 g and 117.2 g), then passes again at about 250 g (between 240 g and 260 g) (2 flips)');
    const unres = { ...m.boundaries[0], crossings: [{ bracket: [qty('0.1 kg'), qty('0.15 kg')] as [any, any], unresolved: 'its bracket needs an untrusted point' }] };
    expect(boundaryText(unres)).toContain('unresolved between 100 g and 150 g');
  });
  it('formats quantities', () => {
    expect(fmtQty(0.116406, 'kg')).toBe('116.4 g');
    expect(fmtQty(5, 'V')).toBe('5 V');
    expect(qty({ value: 0.05, unit: 'kg' }).text).toBe('50 g');
  });
});

describe('conditions', () => {
  const base = { load: { on: true, instance: 'arm', at_mm: [100, 0, 0] as [number, number, number], mass_g: 150 }, tilt: { on: true, axis: 'x' as const, deg: 30 }, surfaces: { 'arm/block': 'greased' }, params: { V_supply: 6 }, paramDefs: [{ name: 'V_supply', value: '5 V', unit: 'V', num: 5 }] };
  it('turns the panel into run.start conditions, in SI where the service wants numbers', () => {
    expect(conditionsOf(base, [{ id: 'arm/block', b: 'arm', faces: [] }])).toEqual([
      { kind: 'load', instance: 'arm', at: [0.1, 0, 0], mass: '150 g' },
      { kind: 'gravity', tilt: { axis: [1, 0, 0], angle: '30 deg' } },
      { kind: 'surface', instance: 'arm', faces: ['*'], condition: 'greased' },
      { kind: 'parameter', name: 'V_supply', value: '6 V' },
    ]);
  });
  it('leaves out what is off or unchanged', () => {
    expect(conditionsOf({ ...base, load: { ...base.load, on: false }, tilt: { ...base.tilt, deg: 0 }, surfaces: {}, params: { V_supply: 5 } }, [])).toEqual([]);
  });
  it('finds condition parameters and requirement metrics in a study', () => {
    const study = { parameters: { V_supply: { value: '5 V', condition: true, range: ['4.8 V', '6 V'], label: 'Supply' }, Kp: { value: '3 N*m/rad' } }, requirements: [{ name: 'holds', expr: 'abs(final(tau)) < 0.95*tau_s' }] };
    expect(conditionParams(study)).toEqual([{ name: 'V_supply', value: '5 V', unit: 'V', num: 5, range: [4.8, 6], label: 'Supply', source: undefined }]);
    expect(metricsOf(study)).toEqual(['abs(final(tau))']);
  });
  it('labels chips', () => {
    expect(chipText({ kind: 'load', instance: 'arm', mass: '150 g' })).toBe('150 g on arm');
    expect(chipText({ kind: 'gravity', tilt: { axis: [1, 0, 0], angle: '30 deg' } })).toBe('tilted 30 deg about x');
  });
});

import { shortAxis } from '../src/panels/SweepView';
describe('axis names', () => {
  it('reads the service condition string in words', () => {
    expect(shortAxis("gravity {'axis': [0, 1, 0]}")).toBe('tilt about y');
    expect(shortAxis('load on arm at [0.1, 0, 0]')).toBe('weight on arm');
  });
  it('shows angles in degrees and service objects in our own units', () => {
    expect(qty({ value: -0.7446, unit: 'rad', text: '-0.7446 rad' }).text).toBe('-42.66°');
    expect(qty({ value: 0.075, unit: 'kg', text: '0.075 kg' }).text).toBe('75 g');
  });
});

describe('axis label (a83d528)', () => {
  it('uses the service label when there is one', () => {
    const m = fromMotionSweep({ axes: [{ label: 'Supply voltage', kind: 'parameter', condition: 'parameter V_supply', values: [{ value: 4.8, unit: 'V' }] }], points: [], boundaries: [] });
    expect(m.axes[0].name).toBe('Supply voltage');
    expect(shortAxis(m.axes[0].name)).toBe('Supply voltage');
  });
});
