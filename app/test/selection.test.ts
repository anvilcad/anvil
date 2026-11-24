import { describe, it, expect } from 'vitest';
import { forceExpr, loadExpr } from '../src/panels/SelectionBar';

describe('loads from the selection bar (design note 1)', () => {
  it('takes a force or a mass', () => {
    expect(forceExpr('98 N')).toBe('98 N');
    expect(forceExpr('10 kg')).toBe('(10 kg*9.80665 m/s**2)');
    expect(forceExpr('heavy')).toBeNull();
  });
  it('writes a total force over the live area, along a direction or into the face', () => {
    expect(loadExpr('10 kg', 'down', 'body.load1')).toBe('[0, 0, -1]*(10 kg*9.80665 m/s**2)/area(body.load1)');
    expect(loadExpr('98 N', 'in', 'body.load1')).toBe('-98 N/area(body.load1)*n');
  });
});

import { loadFrom } from '../src/panels/SelectionBar';
describe('editing a load reads it back', () => {
  it('round-trips the forms the bar writes', () => {
    expect(loadFrom(loadExpr('10 kg', 'down', 'r')!)).toEqual({ amount: '10 kg', dir: 'down' });
    expect(loadFrom(loadExpr('98 N', '+x', 'r')!)).toEqual({ amount: '98 N', dir: '+x' });
    expect(loadFrom(loadExpr('5 kg', 'in', 'r')!)).toEqual({ amount: '5 kg', dir: 'in' });
    expect(loadFrom('p*n')).toBeNull();
  });
});
