import { describe, it, expect } from 'vitest';
import { propertyRows, rowRef, conditionText } from '../src/lib/materials';
describe('materials rows', () => {
  it('accepts both the one-row and the all_rows shape', () => {
    const r = propertyRows({ id: 'cu', properties: { k: { value: 391, unit: 'W/(m*K)' }, emissivity: [{ row_id: 7, value: 0.03 }, { row_id: 9, value: 0.78 }] } });
    expect(r.map(([k, rows]) => [k, rows.length])).toEqual([['emissivity', 2], ['k', 1]]);
  });
  it('row reference', () => expect(rowRef('copper-c110', 'emissivity', { row_id: 9, value: 0.78 })).toBe('materials:copper-c110#emissivity@9'));
  it('conditions text skips notes', () => expect(conditionText({ T: '20 degC', surface: 'heavily oxidized', note: 'long' })).toBe('@ 20 degC, surface: heavily oxidized'));
});
