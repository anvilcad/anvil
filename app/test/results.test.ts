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

import { massText } from '../src/panels/ModalView';
import { passText } from '../src/panels/ResultsPanel';
describe('readable mode and check summaries', () => {
  it('mass fractions as percentages', () => {
    expect(massText([['x', 0.468], ['y', 0.144], ['z', 0]])).toBe('x 47% y 14%');
    expect(massText([['x', 0.001], ['y', 0.002], ['z', 0.003]])).toBe('<1%');
  });
  it('does not call one check full verification', () => {
    expect(passText(['units'])).toBe('1 check passed (units)');
    expect(passText(['units', 'energy_balance'])).toBe('2 checks passed (units, energy_balance)');
    expect(passText(['units', 'energy_balance', 'mesh_convergence'])).toBe('All checks passed');
  });
});

import { whatIfText } from '../src/lib/results';
describe('what-if labels', () => {
  it('lists the overrides', () => {
    expect(whatIfText({ box_w: '140 mm', n: 3 })).toBe('box_w = 140 mm, n = 3');
    expect(whatIfText(undefined)).toBe('');
  });
});

import { couplingSummary } from '../src/panels/ModalView';
describe('coupling summaries (r32, r43)', () => {
  it('steady and transient', () => {
    expect(couplingSummary({ loop: ['T', 'B'], iterations: 7, residuals: [1, 3.1e-4], relax: 'aitken' })).toMatch(/^T ↔ B: 7 iterations, last change/);
    expect(couplingSummary({ loop: ['T', 's'], transient: true, steps: 40, iterations_per_step: [], mean_iterations: 3.3, max_iterations: 9, step0_iterations: 9, worst_step: 0, residuals: [1], relax: 1 }))
      .toBe('T ↔ s: 40 steps, 3.3 iterations per step on average, at most 9 at step 0; step 0 took 9. Relaxation 1.');
  });
});

import { namesText } from '../src/panels/ResultsPanel';
describe('check names in the pill', () => {
  it('collapses repeats from per-call-site checks', () => {
    expect(namesText([{ name: 'interp_range' }, { name: 'interp_range' }, { name: 'units' }])).toBe('interp_range ×2, units');
  });
});

import { checkRows } from '../src/panels/ResultsPanel';
describe('not_run rows fold per check (6a8afee)', () => {
  it('one line per check, where and reasons listed once', () => {
    const rows = checkRows([
      { name: 'units', status: 'pass' },
      { name: 'field_bounds', status: 'not_run', where: 'T', detail: 'volume source' },
      { name: 'field_bounds', status: 'not_run', where: 'u', detail: 'vector field' },
      { name: 'field_bounds', status: 'not_run', where: 'c', detail: 'volume source' },
      { name: 'energy_balance', status: 'not_run', detail: 'no equation here has a source/flux balance' },
    ]);
    expect(rows.map((r) => r.name)).toEqual(['units', 'field_bounds', 'energy_balance']);
    expect(rows[1]).toEqual({ name: 'field_bounds', status: 'not_run', where: 'on 3 (T, u, c)', detail: 'volume source; vector field' });
    expect(rows[2].detail).toMatch(/no equation/);
  });
});

import { checksOutdated } from '../src/state/store';
describe('results checked by older rules', () => {
  it('flags unstamped or older results only when the engine reports a version', () => {
    expect(checksOutdated({}, 2)).toBe(true);
    expect(checksOutdated({ checks_version: 1 }, 2)).toBe(true);
    expect(checksOutdated({ checks_version: 2 }, 2)).toBe(false);
    expect(checksOutdated({}, null)).toBe(false);
  });
});
