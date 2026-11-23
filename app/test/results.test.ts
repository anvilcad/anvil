import { describe, it, expect } from 'vitest';
import { fieldGroups, phaseBlob, scalarText, stepsOf, isComplexScalar } from '../src/lib/results';
import type { FieldBlob } from '../src/lib/fieldBlob';

const blob = (v: number[]): FieldBlob => ({ vertexCount: v.length, triangleCount: 0, timeSteps: 1, components: 1, positions: new Float32Array(v.length * 3), indices: new Uint32Array(), values: new Float32Array(v) });

describe('r32/r33 result helpers', () => {
  it('groups complex fields and leaves the rest', () => {
    const g = fieldGroups(['T', 'B.re', 'B.im', 'B.abs', 'B.phase']);
    expect(g.map((x) => x.label)).toEqual(['T', 'B']);
    expect(g[1].members).toEqual({ abs: 'B.abs', re: 'B.re', im: 'B.im', phase: 'B.phase' });
    expect(fieldGroups(['x.re']).map((x) => x.label)).toEqual(['x.re']); // no .im: not complex
  });
  it('derives phase in degrees from re and im', () => {
    const p = phaseBlob(blob([1, 0, -1, 0]), blob([0, 1, 0, -1]))!;
    expect([...p.values].map((x) => Math.round(x))).toEqual([0, 90, 180, -90]);
  });
  it('writes complex scalars as magnitude and phase, or re + j im', () => {
    const z = { re: 1.8, im: 2.4, abs: 3, phase: Math.atan2(2.4, 1.8), unit: 'ohm' };
    expect(isComplexScalar(z)).toBe(true);
    expect(scalarText(z)).toMatch(/^3 .*∠ 53.1°$/);
    expect(scalarText(z, false)).toMatch(/^1.8 \+ j2.4/);
    expect(scalarText({ value: 412, unit: 'Hz', modes: [412, 1380] })).toMatch(/^412 Hz$/);
  });
  it('steps over modes or times', () => {
    expect(stepsOf({ region: 'b', unit: 'm', mesh: '', times: [], range: [0, 1], axis: 'modes', modes: [1, 2, 3] })).toEqual([1, 2, 3]);
    expect(stepsOf({ region: 'b', unit: 'K', mesh: '', times: [0, 5], range: [0, 1] })).toEqual([0, 5]);
  });
});

import { degenerateGroups } from '../src/panels/ModalView';
describe('degenerate modes', () => {
  it('groups frequencies within 1e-4 and keeps the rest single', () => {
    expect(degenerateGroups([791.5, 791.52, 4749, 4749.3, 6000])).toEqual([[0, 1], [2, 3], [4]]);
    expect(degenerateGroups([412, 1380])).toEqual([[0], [1]]);
  });
});
