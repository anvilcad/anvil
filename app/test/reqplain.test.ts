import { describe, it, expect } from 'vitest';
import { plainReqDetail } from '../src/panels/Requirements';

describe('requirement detail in plain words', () => {
  const rocket = 'max(T, nozzle) = 1302.19 (SI) <= 1065 degC = 1338.15 (SI); margin +2.69%; max(T, nozzle) at t = 1.2 s (study rocket-wall)';
  it('says met, by how much, and when', () => {
    expect(plainReqDetail('pass', rocket)).toBe('Met, with 2.7% to spare (worst moment: 1.2 s).');
    expect(plainReqDetail('fail', 'x = 3 (SI) <= 2 (SI); margin -50%')).toBe('Not met: 50% over the limit.');
  });
  it('leaves details without a margin to the engineering text', () => {
    expect(plainReqDetail('pass', 'uses stale link heater')).toBeNull();
  });
});
