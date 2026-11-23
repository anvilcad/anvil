import { describe, it, expect } from 'vitest';
import { evalLength } from '../src/lib/expr';
const P = { nozzle_d: '6 mm', body_d: '24 mm', len: '0.12 m' };
describe('evalLength (mm)', () => {
  it('units and params', () => { expect(evalLength('6 mm', P)).toBe(6); expect(evalLength('len', P)).toBeCloseTo(120); expect(evalLength('body_d/2 + 2 mm', P)).toBe(14); });
  it('bad input is null, not a guess', () => { expect(evalLength('6 mm + 2', P)).toBeNull(); expect(evalLength('nope', P)).toBeNull(); });
});
