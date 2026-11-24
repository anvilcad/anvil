import { describe, it, expect } from 'vitest';
import { holeFeature, patternFeature } from '../src/panels/HolePanel';

describe('holes from edges and patterns (contract 44, 48)', () => {
  it('writes hole.at only when both edges are set', () => {
    expect(holeFeature({ on: 'e1.top', d: '6 mm', through: true, depth: '', edges: [{ ref: 'edge:e1.side.0&e1.top', distance: '8 mm' }, null] })).toBeNull();
    expect(holeFeature({ on: 'e1.top', d: '6 mm', through: false, depth: '10 mm', edges: [{ ref: 'edge:a&b', distance: '8 mm' }, { ref: 'edge:c&b', distance: 'edge_off' }] }))
      .toEqual({ op: 'hole', on: 'e1.top', d: '6 mm', depth: '10 mm', at: { from: [{ edge: 'edge:a&b', distance: '8 mm' }, { edge: 'edge:c&b', distance: 'edge_off' }] } });
  });
  it('writes linear, circular and mirror features in the contract shape', () => {
    const base = { seed: 'h1', count: 4, spacing: '15 mm', dir: '+x', angle: '360 deg', axis: '+z', origin: ['0 mm', '0 mm', '5 mm'] as [string, string, string], plane: 'XZ' };
    expect(patternFeature({ ...base, kind: 'linear' })).toEqual({ op: 'pattern', of: ['h1'], kind: 'linear', count: 4, spacing: '15 mm', direction: [1, 0, 0] });
    expect(patternFeature({ ...base, kind: 'circular' })).toEqual({ op: 'pattern', of: ['h1'], kind: 'circular', count: 4, angle: '360 deg', axis: { origin: ['0 mm', '0 mm', '5 mm'], direction: [0, 0, 1] } });
    expect(patternFeature({ ...base, kind: 'mirror' })).toEqual({ op: 'mirror', of: ['h1'], plane: 'XZ' });
  });
});
