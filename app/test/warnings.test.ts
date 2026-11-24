import { describe, it, expect } from 'vitest';
import { toast, warnText, useStore } from '../src/state/store';

describe('engine warnings as text (rocket-wall Solve crash, React #31)', () => {
  it('reads both warning shapes', () => {
    expect(warnText('plain')).toBe('plain');
    expect(warnText({ where: 'equations.stress', message: 'copper-c110#nu = 0.34 is an unverified value' })).toBe('equations.stress: copper-c110#nu = 0.34 is an unverified value');
    expect(warnText({ message: 'no where' })).toBe('no where');
  });
  it('toast never stores an object', () => {
    useStore.setState({ toasts: [] });
    toast({ where: 'equations.stress', message: 'unverified' } as unknown as string);
    expect(typeof useStore.getState().toasts[0].text).toBe('string');
    expect(useStore.getState().toasts[0].text).toBe('equations.stress: unverified');
  });
});

import { applyEngineProgress, engineWaitText } from '../src/state/store';
describe('engine.progress (CONTRACT 53)', () => {
  it('shows a wait from start until done, elapsed against typical', () => {
    let w = applyEngineProgress({}, { op: 'make_part', phase: 'start', message: 'Building the part from its mesh (5120 triangles)', typical_s: 17.6, part: 'p' }, 1000);
    expect(Object.keys(w)).toHaveLength(1);
    expect(engineWaitText(Object.values(w)[0], 9500)).toBe('Building the part from its mesh (5120 triangles): 8 s (typically 18 s)');
    w = applyEngineProgress(w, { op: 'make_part', phase: 'done', elapsed_s: 17.1, part: 'p' }, 18000);
    expect(w).toEqual({});
  });
});

import { modelBox } from '../src/state/view';
describe('a part with no geometry yet (engine bbox: null)', () => {
  it('does not break the model box', () => {
    useStore.setState({ meshes: { empty: { part: 'empty', unit: 'm', positions: [], normals: [], indices: [], face_ids: [], edges: [], bbox: null } as any } });
    expect(modelBox().isEmpty()).toBe(true);
  });
});
