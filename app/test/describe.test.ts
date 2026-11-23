import { describe, it, expect } from 'vitest';
import { describeStudyOp, describeCall } from '../src/lib/describe';
const study = { boundary_conditions: [{}, {}, {}, { equation: 'heat', on: 'nozzle.base', type: 'natural' }], constants: [{ name: 'h_air', value: '10 W/(m**2*K)' }] };
describe('plain sentences', () => {
  it('boundary condition replace', () => expect(describeStudyOp({ op: 'replace', path: '/boundary_conditions/3', value: { equation: 'heat', on: 'nozzle.base', type: 'dirichlet', expr: 'T_air' } }, study)).toBe('nozzle.base: insulated (no flux) → held at T_air'));
  it('constant value', () => expect(describeStudyOp({ op: 'replace', path: '/constants/0/value', value: '25 W/(m**2*K)' }, study)).toBe('h_air: 10 W/(m**2*K) → 25 W/(m**2*K)'));
  it('tests are not changes', () => expect(describeStudyOp({ op: 'test', path: '/x', value: 1 }, study)).toBeNull());
  it('region.set', () => expect(describeCall({ method: 'region.set', params: { name: 'body.top', part: 'body', select: 'faces_of:e1.top' } })).toBe('new region body.top = faces of e1.top on body'));
});
