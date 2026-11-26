// @vitest-environment happy-dom
// Renders the real results bar through the transitions that crashed it (React #310 in ffd8ea0: a hook after
// an early return): hidden (no studies), then shown, then a result with warn / not_run / requirement checks
// and a version stamp. Any hook-order or render error fails the test.
import { describe, it, expect } from 'vitest';
import { createElement, act } from 'react';
import { createRoot } from 'react-dom/client';
import { ResultsPanel } from '../src/panels/ResultsPanel';
import { useStore } from '../src/state/store';

(globalThis as any).IS_REACT_ACT_ENVIRONMENT = true;
const result = {
  study: 'rocket-wall', status: 'ok', checks_version: 1, engine_rev: 'old',
  scalars: { T_hot: { value: 833.1, unit: 'K' } }, fields: {},
  checks: [
    { name: 'field_bounds', status: 'warn', where: 'T', detail: 'computed 271.4..1302.2 against 293.15..3449.07' },
    { name: 'field_bounds', status: 'not_run', where: 'u', detail: 'vector field' },
    { name: 'units', status: 'pass' },
    { name: 'energy_balance', status: 'not_run', detail: 'no equation here has a source/flux balance' },
    { name: 'req:no_melt', status: 'pass', detail: 'margin +2.69%' },
  ],
};

describe('results bar renders on a real-shaped result', () => {
  it('survives hidden -> shown -> result -> stamped engine without a render error', async () => {
    const errors: unknown[] = [];
    const host = document.createElement('div'); document.body.appendChild(host);
    const root = createRoot(host, { onUncaughtError: (e: unknown) => errors.push(e), onCaughtError: (e: unknown) => errors.push(e) } as any);
    useStore.setState({ studies: [], result: null, activeStudy: null, sketch: null, engineChecksVersion: null });
    await act(async () => { root.render(createElement(ResultsPanel)); });
    await act(async () => { useStore.setState({ studies: [{ id: 'rocket-wall', has_result: true, stale: false } as any], activeStudy: 'rocket-wall' }); });
    await act(async () => { useStore.setState({ result: result as any }); });
    await act(async () => { useStore.setState({ engineChecksVersion: 2 }); });
    expect(errors).toEqual([]);
    expect(host.textContent).toMatch(/older engine version/);
    await act(async () => { useStore.setState({ studies: [] }); }); // and hidden again
    expect(errors).toEqual([]);
    root.unmount();
  });
});

describe('the solve phase line (engine heartbeat 041aaf1)', () => {
  it('shows the engine\'s progress message under the bar, heartbeat included', async () => {
    const { useStore } = await import('../src/state/store');
    const { ResultsPanel } = await import('../src/panels/ResultsPanel');
    const { createRoot } = await import('react-dom/client');
    const { act, createElement } = await import('react');
    useStore.setState({ studies: [{ id: 's1' } as any], activeStudy: 's1', result: null, progress: { s1: { fraction: 0.4, message: 'el: factorising, 3:40 elapsed' } } } as any);
    const host = document.createElement('div'); document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => { root.render(createElement(ResultsPanel)); });
    expect(host.querySelector('.solve-phase')?.textContent).toBe('el: factorising, 3:40 elapsed');
    await act(async () => root.unmount()); host.remove();
  });
});
