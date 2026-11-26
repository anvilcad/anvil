// @vitest-environment happy-dom
// A fillet with skip_failing that skipped edges builds, but not entirely: the engine puts a warning on the part
// (geometry.tessellate "warnings", engine 05292b0, contract r94: "a partial casting-fillet set is never silent").
// The app read only "errors"; render the real model panel and check the step says it.
import { describe, it, expect } from 'vitest';
import { createElement, act } from 'react';
import { createRoot } from 'react-dom/client';
import { ModelPanel } from '../src/panels/ModelPanel';
import { useStore } from '../src/state/store';

describe('a partial fillet in the model panel', () => {
  it('shows the engine\'s warning on the fillet step', async () => {
    const msg = 'f1: fillet r 5 mm applied to 6 of 10 edges; 4 skipped: e4.side.0&e2.top, e4.side.1&e2.top, e4.side.2&e2.top, e4.side.3&e2.top';
    useStore.setState({
      project: { contract_version: 0, name: 'sole', parameters: {}, regions: {}, studies: [], parts: [{ id: 'sole', material: 'al-6061-t6', features: [
        { id: 's1', op: 'sketch', plane: 'XY', shapes: [] }, { id: 'e1', op: 'extrude', sketch: 's1', distance: '10 mm' },
        { id: 'f1', op: 'fillet', edges: ['e1.top.edge'], r: '5 mm', skip_failing: true }] }] } as any,
      activePart: 'sole',
      meshes: { sole: { part: 'sole', unit: 'm', positions: [], normals: [], indices: [], face_ids: [], edges: [], bbox: null, errors: {},
        warnings: { f1: { kind: 'fillet_skipped', applied: 6, skipped: 4, skipped_edges: [], message: msg } } } as any },
    } as any);
    const host = document.createElement('div'); document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => { root.render(createElement(ModelPanel)); });
    expect(host.querySelector('.feat-warn')?.textContent).toBe(msg);
    expect(host.querySelector('.feat.is-partial')).not.toBeNull();
    await act(async () => root.unmount()); host.remove();
  });
});
