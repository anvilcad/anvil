import { describe, it, expect } from 'vitest';
import { parseSupplies, wattText, powerRows } from '../src/lib/power';

describe('power table (circuits power.table)', () => {
  it('parses supplies as name = volts', () => {
    expect(parseSupplies('+12V = 12, VBAT=3.7 V')).toEqual({ ok: true, supplies: { '+12V': 12, VBAT: 3.7 } });
    expect(parseSupplies('+12V twelve')).toEqual({ ok: false, bad: '+12V twelve' });
    expect(parseSupplies('')).toEqual({ ok: true, supplies: {} });
  });
  it('formats watts without strings of zeros', () => {
    expect(wattText(3.06)).toBe('3.06 W');
    expect(wattText(0.12)).toBe('120 mW');
    expect(wattText(2.18e-6)).toBe('2.18 µW');
    expect(wattText(2.26e-69)).toBe('≈ 0 W');
  });
  it('sorts rows largest first and totals them', () => {
    const r = powerRows({ components: { U1: { P_W: 0.1, basis: 'estimate' }, Q1: { P_W: 0.5, basis: 'run' } } });
    expect(r.rows.map(([k]) => k)).toEqual(['Q1', 'U1']);
    expect(r.total).toBeCloseTo(0.6);
  });
});
