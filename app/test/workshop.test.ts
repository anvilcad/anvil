import { describe, it, expect } from 'vitest';
import { pointer, newMachine, costText, missingSafety, sortGaps, workshopSummary, emptyWorkshop } from '../src/lib/workshop';
import { ruleId } from '../src/panels/WorkshopSheet';

describe('workshop profile helpers (contract section 37)', () => {
  it('escapes JSON pointers per RFC 6901', () => {
    expect(pointer('machines', 0, 'params', 'a/b~c')).toBe('/machines/0/params/a~1b~0c');
  });
  it('gives new machines unique ids and the printer its parameters', () => {
    const m = newMachine('printer_fdm', ['printer', 'printer2']);
    expect(m.id).toBe('printer3');
    expect(m.params).toEqual({ nozzle_d: '0.4 mm', min_wall: '0.8 mm', max_overhang_deg: 45 });
    expect(newMachine('hand', []).envelope).toBeUndefined();
  });
  it('makes rule ids from words, unique', () => {
    expect(ruleId('No work on mains voltage!', [])).toBe('no_work_on_mains_voltage');
    expect(ruleId('no fire', ['no_fire'])).toBe('no_fire_2');
  });
  it('summarises for the button tooltip', () => {
    expect(workshopSummary(null)).toMatch(/Not set up/);
    expect(workshopSummary(emptyWorkshop())).toMatch(/Empty/);
    expect(workshopSummary({ ...emptyWorkshop(), budget: '300 EUR', machines: [newMachine('laser', [])] })).toBe('Laser cutter, budget 300 EUR');
  });
});

describe('tool-gap advice', () => {
  it('never shows a bare price: sourced, dated, or called an estimate', () => {
    expect(costText({ low: 120, high: 250, currency: 'EUR', as_of: '2026-11-24', sources: ['https://a', 'https://b'] })).toBe('120–250 EUR, as of 2026-11-24, from 2 sources');
    expect(costText({ low: 60, high: 120, currency: 'EUR', estimate: true })).toBe('about 60–120 EUR (an estimate, no source)');
    expect(costText({ low: 60, high: 120, currency: 'EUR' })).toMatch(/estimate, no source/);
    expect(costText('estimate')).toBe('cost not known');
  });
  it('flags a high-risk option without safety notes', () => {
    expect(missingSafety({ options: [{ route: 'build', what: 'x', safety_level: 'high' }], safety: [] })).toBe(true);
    expect(missingSafety({ options: [{ route: 'build', what: 'x', safety_level: 'high' }], safety: [{ hazard: 'h', mitigation: 'm' }] })).toBe(false);
  });
  it('puts blocking gaps first', () => {
    expect(sortGaps([{ need: 'a', why: '', severity: 'low' }, { need: 'b', why: '', severity: 'blocker' }]).map((g) => g.need)).toEqual(['b', 'a']);
  });
});
