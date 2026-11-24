import { describe, it, expect } from 'vitest';
import { lookOf, type ViewState } from '../src/state/view';

const v = (p: Partial<ViewState>): ViewState => ({ parts: {}, xray: false, isolate: null, cut: null, colorMode: 'material', colors: {}, layers: { mechanical: { visible: true, locked: false, opacity: 1 }, markup: { visible: true }, loads: { visible: true } }, ...p });

describe('lookOf', () => {
  it('a hidden Mechanical layer hides every part', () => expect(lookOf(v({ layers: { mechanical: { visible: false, locked: false, opacity: 1 }, markup: { visible: true }, loads: { visible: true } } }), 'a')).toBe('hidden'));
  it('defaults to solid', () => expect(lookOf(v({}), 'a')).toBe('solid'));
  it('global x-ray makes every shown part x-ray', () => expect(lookOf(v({ xray: true }), 'a')).toBe('xray'));
  it('hidden wins over x-ray and isolate', () => {
    expect(lookOf(v({ xray: true, parts: { a: 'hidden' } }), 'a')).toBe('hidden');
    expect(lookOf(v({ isolate: 'a', parts: { a: 'hidden' } }), 'a')).toBe('hidden');
  });
  it('isolate ghosts the others and leaves the isolated part as it was', () => {
    const s = v({ isolate: 'a', parts: { a: 'xray' } });
    expect(lookOf(s, 'b')).toBe('ghost');
    expect(lookOf(s, 'a')).toBe('xray');
  });
});
