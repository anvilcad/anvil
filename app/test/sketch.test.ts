import { describe, it, expect } from 'vitest';
import { shapeToContract } from '../src/state/store';
describe('sketch shapes -> contract', () => {
  it('plain numbers are mm strings', () => expect(shapeToContract({ type: 'rect', c: [0, 0], w: 10, h: 4 })).toEqual({ type: 'rect', c: ['0 mm', '0 mm'], w: '10 mm', h: '4 mm' }));
  it('bound dimensions keep their expression', () => expect(shapeToContract({ type: 'rect', c: [0, 0], w: 6, h: 4, expr: { w: 'body_d/4' } })).toMatchObject({ w: 'body_d/4', h: '4 mm' }));
  it('circle bound by diameter', () => expect(shapeToContract({ type: 'circle', c: [1, 2], r: 3, expr: { r: '(nozzle_d)/2' } })).toMatchObject({ r: '(nozzle_d)/2', c: ['1 mm', '2 mm'] }));
  it('bound line length keeps direction', () => expect(shapeToContract({ type: 'line', a: [0, 0], b: [0, 5], expr: { len: 'L1' } })).toEqual({ type: 'line', a: ['0 mm', '0 mm'], b: ['0 mm + 0*(L1)', '0 mm + 1*(L1)'] }));
});
