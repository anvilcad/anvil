import { describe, it, expect } from 'vitest';
import { fmtNum, fmtQty, fmtUnit } from '../src/lib/format';
describe('format', () => {
  it('uses superscript exponents', () => { expect(fmtNum(1.2e-18)).toBe('1.20×10⁻¹⁸'); expect(fmtNum(3.4e7)).toBe('3.40×10⁷'); });
  it('shows SI lengths/areas in mm', () => { expect(fmtQty('0.000753982 m**2')).toBe('754 mm²'); expect(fmtQty('0.03 m')).toBe('30 mm'); });
  it('pretty units', () => { expect(fmtUnit('degC')).toBe('°C'); expect(fmtUnit('W/(m**2*K)')).toBe('W/(m²·K)'); });
});

import { fmtTime, wantsLogTime } from '../src/lib/format';
describe('segmented time grids (r47)', () => {
  it('formats times with a unit that reads', () => {
    expect(fmtTime(0.02)).toBe('0.02 s');
    expect(fmtTime(10800)).toBe('3 h');
    expect(fmtTime(720)).toBe('12 min');
  });
  it('asks for a log axis only when samples span two decades', () => {
    expect(wantsLogTime([0, 0.02, 0.04, 1.2, 60, 10800])).toBe(true);
    expect(wantsLogTime([0, 1, 2, 3, 60])).toBe(false);
  });
});

describe('percent units', () => {
  it('shows % for percent', async () => {
    const { fmtUnit } = await import('../src/lib/format');
    expect(fmtUnit('percent')).toBe('%');
    expect(fmtUnit('percent/s')).toBe('%/s');
  });
});
