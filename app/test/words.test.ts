import { describe, it, expect } from 'vitest';
import { word, planeName, paramLabel } from '../src/lib/words';
import { plainOf } from '../src/panels/AskBox';

describe('plain mode words (r58)', () => {
  it('maps each control to a plain and an engineering word', () => {
    expect(word('sketchPlane', 'plain')).toBe('Draw on the floor');
    expect(word('sketchPlane', 'engineer')).toBe('Sketch on a plane');
    expect(word('solve', 'plain')).toBe('Run the check');
    expect(planeName('XZ', 'plain')).toBe('the front wall');
    expect(planeName('XZ', 'engineer')).toBe('XZ');
  });
  it('labels parameters, falling back to the name', () => {
    expect(paramLabel('L_arm', { L_arm: { label: 'Arm length' } })).toBe('Arm length');
    expect(paramLabel('wall_t', undefined)).toBe('wall t');
  });
  it('takes the PLAIN verdict from the field or the first line, and keeps the rest', () => {
    expect(plainOf('PLAIN: Yes, about 4x over.\nANSWER: details')).toEqual({ plain: 'Yes, about 4x over.', rest: 'ANSWER: details' });
    expect(plainOf('ANSWER: x', 'It holds.').plain).toBe('It holds.');
    expect(plainOf('ANSWER: x').plain).toBeNull();
  });
});
