import { describe, it, expect } from 'vitest';
import { bcType, fieldOf, vectorOf, classify, samplePoints, bcLabel } from '../src/lib/bcs';

const study = {
  quantities: [{ name: 'u', kind: 'field', shape: 'vector', unit: 'm' }, { name: 'T', kind: 'field', unit: 'K' }],
  equations: [{ id: 'elastic', expr: 'div(sigma(u)) = 0' }, { id: 'heat', expr: 'rho*cp*dt(T) = div(k*grad(T))' }],
};

describe('loads and supports (design note 1)', () => {
  it('normalises section 12 aliases', () => {
    expect(bcType('fixed')).toBe('dirichlet');
    expect(bcType('traction')).toBe('flux');
    expect(bcType('insulated')).toBe('natural');
  });
  it('finds the field an equation solves for', () => {
    expect(fieldOf(study, 'heat')?.name).toBe('T');
    expect(fieldOf(study, 'elastic')).toBeNull(); // sigma(u) is not a differential operator on u; classify still sees "sigma"
  });
  it('classifies supports, loads, fixed values and fluxes', () => {
    expect(classify({ equation: 'elastic', on: 'wall', type: 'fixed' }, study).kind).toBe('support');
    const load = classify({ equation: 'elastic', on: 'tip', type: 'flux', expr: '[0, 0, -1]*98 N/area(tip)' }, study);
    expect(load.kind).toBe('load');
    expect(load.dir).toEqual({ kind: 'vector', v: [0, 0, -1] });
    expect(classify({ equation: 'elastic', on: 'top', type: 'traction', expr: '-p*n' }, study).dir).toEqual({ kind: 'normal', sign: -1 });
    expect(classify({ equation: 'heat', on: 'bore', type: 'flux', expr: 'h*(T_gas - T)' }, study).kind).toBe('flux');
    expect(classify({ equation: 'heat', on: 'base', type: 'value', expr: '353 K' }, study).kind).toBe('fixed_value');
  });
  it('reads vector directions with symbolic components', () => {
    expect(vectorOf('[F_x, 0, -F_z]')).toEqual([1, 0, -1]);
    expect(vectorOf('[0, 0, 0]')).toBeNull();
  });
  it('spreads sample points over a face, in mm', () => {
    // a 10 mm square in z = 0 split into two triangles, face 0
    const t = { part: 'p', unit: 'm' as const, positions: [0, 0, 0, 0.01, 0, 0, 0.01, 0.01, 0, 0, 0.01, 0], normals: [], indices: [0, 1, 2, 0, 2, 3], face_ids: [0, 0], edges: [], bbox: [[0, 0, 0], [0.01, 0.01, 0]] as any };
    const pts = samplePoints(t, [0], 5);
    expect(pts.length).toBe(2);
    expect(pts[0].p[2]).toBeCloseTo(0);
    expect(Math.abs(pts[0].normal[2])).toBeCloseTo(1);
  });
  it('labels in both modes', () => {
    const c = classify({ equation: 'elastic', on: 'wall', type: 'fixed', components: ['x', 'z'] }, study);
    expect(bcLabel(c, true)).toBe('Held fixed in x, z');
    const load = classify({ equation: 'elastic', on: 'tip', type: 'flux', expr: '[0, 0, -1]*98 N/area(tip)' }, study);
    expect(bcLabel(load, true)).toBe('98 N pushing down');
    const mass = classify({ equation: 'elastic', on: 'tip', type: 'flux', expr: '[0, 0, -1]*(10 kg*9.80665 m/s**2)/area(tip)' }, study);
    expect(bcLabel(mass, true)).toBe('10 kg load (98.1 N) pushing down');
  });
});

describe('real study forms', () => {
  it('finds the displacement field through a definition (rocket-wall: 0 = div(sig))', () => {
    const rocket = {
      quantities: [{ name: 'T', kind: 'field', unit: 'K' }, { name: 'u', kind: 'field', shape: 'vector', unit: 'm' }],
      equations: [{ id: 'stress', expr: '0 = div(sig)' }],
      definitions: [{ name: 'eps', expr: 'sym_grad(u) - alpha*(T - T0)*I' }, { name: 'sig', expr: 'lam*tr(eps)*I + 2*mu*eps' }],
    };
    expect(fieldOf(rocket, 'stress')?.name).toBe('u');
    expect(classify({ equation: 'stress', on: 'nozzle.flange', type: 'dirichlet', expr: '0' }, rocket).kind).toBe('support');
  });
});

import { glyphSize } from '../src/lib/bcs';
describe('glyph size follows the loaded faces', () => {
  it('small faces get small glyphs, within the model-relative clamp', () => {
    expect(glyphSize(8, 150)).toBeCloseTo(0.96);      // an 8 mm nozzle tip on a 150 mm torch
    expect(glyphSize(150, 150)).toBeCloseTo(3.75);    // a whole side: capped at 2.5 % of the model
    expect(glyphSize(0.5, 150)).toBeCloseTo(0.9);     // a sliver: floored at 0.6 %
  });
});
