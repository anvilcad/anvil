// @vitest-environment happy-dom
// "+ Part" crashed the model panel with React error 185 (maximum update depth): its selector built a fresh
// array on every call. Render the real form on a real-shaped project; any render error fails the test.
import { describe, it, expect } from 'vitest';
import { createElement, act } from 'react';
import { createRoot } from 'react-dom/client';
import { NewPart } from '../src/panels/ModelPanel';
import { useStore } from '../src/state/store';

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
describe('+ Part form', () => {
  it('renders and suggests a free name without looping', async () => {
    const errors: unknown[] = [];
    const host = document.createElement('div'); document.body.appendChild(host);
    const root = createRoot(host, { onUncaughtError: (e: unknown) => errors.push(e), onCaughtError: (e: unknown) => errors.push(e) } as any);
    useStore.setState({ project: { contract_version: 0, name: 'p', parameters: {}, regions: {}, studies: [], parts: [{ id: 'part1', features: [] }] } as any });
    await act(async () => { root.render(createElement(NewPart, { onDone: () => {} })); });
    expect(errors).toEqual([]);
    expect((host.querySelector('input') as HTMLInputElement).value).toBe('part2');
    root.unmount();
  });
});
