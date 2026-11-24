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
