import { describe, it, expect } from 'vitest';
import { pullFeature } from '../src/viewport/PartView';

const base = { direction: 'one', d2: '', extent: 'distance', until: null, draft: '', mode: 'add' } as const;
describe('pullFeature', () => {
  it('plain pull is just a distance', () => expect(pullFeature('e1.top', 12.5, { ...base })).toEqual({ op: 'extrude', on: 'e1.top', distance: '12.5 mm' }));
  it('a cut sends a positive depth whichever way it was dragged (r30)', () => {
    expect(pullFeature('e1.top', -7, { ...base, mode: 'cut' })).toMatchObject({ distance: '7 mm', mode: 'cut' });
  });
  it('a new part from a sketch profile is a sketch extrude (23.4)', () => {
    expect(pullFeature('s1.profile[0]', 10, { ...base, mode: 'new_part' })).toEqual({ op: 'extrude', sketch: 's1', profile: 0, distance: '10 mm', mode: 'new_part' });
  });
  it('carries every option per 23.4', () => {
    expect(pullFeature('e1.top', 10, { ...base, direction: 'both', d2: '4', draft: '2', mode: 'cut' }))
      .toEqual({ op: 'extrude', on: 'e1.top', distance: '10 mm', direction: 'both', distance2: '4 mm', draft: '2 deg', mode: 'cut' });
    expect(pullFeature('e1.top', 0, { ...base, extent: 'until', until: 'e3.bottom' })).toEqual({ op: 'extrude', on: 'e1.top', until: 'e3.bottom' });
    expect(pullFeature('s2.profile[0]', 0, { ...base, extent: 'through', mode: 'cut' })).toEqual({ op: 'extrude', on: 's2.profile[0]', through_all: true, mode: 'cut' });
  });
});
