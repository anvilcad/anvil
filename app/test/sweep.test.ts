import { describe, it, expect } from 'vitest';
import { rangeText, tornadoRows } from '../src/panels/Sensitivity';
import { sweepableInputs } from '../src/state/store';
const s = { output: 'max(T)', unit: 'degC', baseline: 166.3, min: 55.8, max: 295.1, swing_by_param: { h_air: 12, h_flame: 239.3, T_flame: 68.3 }, dominant: 'h_flame', text: 'one-at-a-time, combined extremes not explored' };
describe('sweep display', () => {
  it('value with range', () => expect(rangeText(s)).toBe('166.3 °C (55.8–295.1)'));
  it('tornado sorted by swing', () => expect(tornadoRows(s).map((r) => r.name)).toEqual(['h_flame', 'T_flame', 'h_air']));
  it('only ranged inputs are swept', () => expect(sweepableInputs({ id: 'x', constants: [{ name: 'h_flame', value: '150 W/(m**2*K)', range: ['35 W/(m**2*K)', '300 W/(m**2*K)'] }, { name: 'LHV', value: '45.7 MJ/kg' }] } as any)).toEqual([{ name: 'h_flame', low: '35 W/(m**2*K)', high: '300 W/(m**2*K)' }]));
});
