import { describe, it, expect } from 'vitest';
import { materialLook, UNSET } from '../src/lib/colors';

describe('materialLook', () => {
  it.each([
    ['brass-c360', 'Free-cutting brass C36000', 'brass'],
    ['al-6061-t6', 'Aluminium 6061-T6', 'aluminium'],
    ['aluminium-6061', null, 'aluminium'],
    ['copper-c110', 'Copper C11000 (ETP)', 'copper'],
    ['steel-304', 'Stainless steel AISI 304', 'steel'],
    ['abs', 'ABS, generic injection moulded', 'ABS'],
    ['gap-pad-3000s30', 'Bergquist Gap Pad 3000S30 thermal pad', 'silicone pad'],
    ['silicon', 'Silicon (crystalline)', 'silicon'],
    ['alumina-96', 'Alumina 96%', 'ceramic'],
  ])('%s -> %s', (id, name, fam) => expect(materialLook(id, name).family).toBe(fam));
  it('unknown and missing fall back to neutral', () => {
    expect(materialLook('unobtainium').color).toBe(UNSET);
    expect(materialLook(undefined).family).toBe(null);
  });
});
