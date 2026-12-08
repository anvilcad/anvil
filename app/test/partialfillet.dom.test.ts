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
    // a long material name is cut to one line in the narrow panel (live: it overflowed the panel by 3 px); the tooltip keeps it whole
    expect(host.querySelector('.part-mat')?.getAttribute('title')).toBe('Material: al-6061-t6 (click to change)');
    await act(async () => root.unmount()); host.remove();
  });
});

import { stepProblems } from '../src/panels/ModelPanel';
describe('the step summary beside the heading (always in view)', () => {
  it('counts failed and partial steps across all parts, failed first', () => {
    const p = stepProblems({
      a: { errors: { e2: { message: 'boom' } }, warnings: {} },
      b: { errors: {}, warnings: { f1: { message: 'skipped 4' } } },
      c: undefined,
    } as any);
    expect(p.map((x) => `${x.part}.${x.feature}:${x.kind}`)).toEqual(['a.e2:failed', 'b.f1:partial']);
  });
  it('a step that built whole with a warning (r95 mesh_bodies) is a step warning, not "built only partly"', () => {
    const p = stepProblems({ cuff: { errors: {}, warnings: { m6: { kind: 'mesh_bodies', message: 'm6: cuff.stl: 2 separate bodies in one file' } } },
      sole: { errors: {}, warnings: { fr5: { kind: 'fillet_skipped', message: 'fr5: 70 skipped' } } } } as any);
    expect(p.map((x) => `${x.feature}:${x.kind}`)).toEqual(['fr5:partial', 'm6:step']);
  });
  it('shows in the real panel when the problem is on a part far down a long project', async () => {
    const parts = Array.from({ length: 48 }, (_, i) => ({ id: `p${i}`, material: 'al-6061-t6', features: [{ id: 's1', op: 'sketch', plane: 'XY', shapes: [] }] }));
    parts[47].features.push({ id: 'fr5', op: 'fillet', edges: 'all', r: '5 mm', skip_failing: true } as any);
    useStore.setState({
      project: { contract_version: 0, name: 'big', parameters: {}, regions: {}, studies: [], parts } as any,
      activePart: 'p0',
      meshes: { p47: { part: 'p47', unit: 'm', positions: [], normals: [], indices: [], face_ids: [], edges: [], bbox: null, errors: {},
        warnings: { fr5: { kind: 'fillet_skipped', message: 'fr5: fillet r 5 mm applied to 19 of 89 edges; 70 skipped: ...' } } } as any },
    } as any);
    const host = document.createElement('div'); document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => { root.render(createElement(ModelPanel)); });
    const badge = host.querySelector('.step-problems');
    expect(badge?.textContent).toBe('1 built only partly');
    expect(badge?.getAttribute('title')).toContain('p47 fr5: fr5: fillet r 5 mm applied to 19 of 89 edges');
    expect(host.querySelector('#step-p47-fr5')).not.toBeNull();
    // a click opens the part with the problem and scrolls its step into view
    const scrolled: string[] = [];
    (Element.prototype as any).scrollIntoView = function () { scrolled.push((this as Element).id); };
    await act(async () => { (badge as HTMLButtonElement).click(); });
    await new Promise((r) => setTimeout(r, 50));
    expect(useStore.getState().activePart).toBe('p47');
    expect(scrolled).toContain('step-p47-fr5');
    await act(async () => root.unmount()); host.remove();
  });
});

describe('a warning on the whole part (contract r95 "_slivers")', () => {
  it('shows under the part, counts as a part warning, and the summary scrolls to the part', async () => {
    const msg = '2 sliver face(s) under 0.001 mm2: e8.side.0 (0.0002 mm2), e8.top (0.0001 mm2). Usually a feature tangent to another face';
    expect(stepProblems({ a: { errors: {}, warnings: { _slivers: { message: msg }, f1: { message: 'skipped 4' } } } } as any)
      .map((x) => `${x.feature}:${x.kind}`)).toEqual(['f1:partial', '_slivers:part']);
    useStore.setState({
      project: { contract_version: 0, name: 'sole', parameters: {}, regions: {}, studies: [], parts: [
        { id: 'p0', material: 'al-6061-t6', features: [{ id: 's1', op: 'sketch', plane: 'XY', shapes: [] }] },
        { id: 'sole', material: 'al-6061-t6', features: [{ id: 's1', op: 'sketch', plane: 'XY', shapes: [] }, { id: 'e8', op: 'extrude', sketch: 's1', distance: '8 mm' }] }] } as any,
      activePart: 'p0',
      meshes: { sole: { part: 'sole', unit: 'm', positions: [], normals: [], indices: [], face_ids: [], edges: [], bbox: null, errors: {},
        warnings: { _slivers: { kind: 'sliver_faces', faces: ['e8.side.0', 'e8.top'], message: msg } } } as any },
    } as any);
    const host = document.createElement('div'); document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => { root.render(createElement(ModelPanel)); });
    expect(host.querySelector('#part-sole .part-warn')?.textContent).toBe(msg);
    expect(host.querySelector('.feat.is-partial')).toBeNull(); // no step is blamed for it
    const badge = host.querySelector('.step-problems') as HTMLButtonElement;
    expect(badge.textContent).toBe('1 part warning');
    const scrolled: string[] = [];
    (Element.prototype as any).scrollIntoView = function () { scrolled.push((this as Element).id); };
    await act(async () => { badge.click(); });
    await new Promise((r) => setTimeout(r, 50));
    expect(useStore.getState().activePart).toBe('sole');
    expect(scrolled).toContain('part-sole');
    await act(async () => root.unmount()); host.remove();
  });
});

describe('showing a partial fillet\'s skipped edges', () => {
  it('names each solid edge with geometry.pick_edge and marks the ones the warning skipped', async () => {
    // edges 0..4 (segments repeat ids; -1 is a sketch profile); the warning skipped 1 and 3, plus one name with no edge left
    const refs = ['edge:a&b', 'edge:e2.top&e4.side.0', 'edge:c&d', 'edge:e2.side.0&e2.top[1]', 'edge:e&f'];
    const calls: number[] = [];
    const client = { call: async (m: string, p: any) => { expect(m).toBe('geometry.pick_edge'); calls.push(p.edge_index); return { part: p.part, edge_index: p.edge_index, ref: refs[p.edge_index] }; } };
    const skipped = ['edge:e2.top&e4.side.0', 'edge:e2.side.0&e2.top[1]', 'edge:gone&x'];
    const mesh = { part: 'heel', unit: 'm', positions: [], normals: [], indices: [], face_ids: [], edges: new Array(42).fill(0), edge_ids: [0, 0, 1, 2, 3, 3, -1], bbox: null, errors: {},
      warnings: { fr5: { kind: 'fillet_skipped', message: 'fr5: ... 3 skipped', skipped_edges: skipped } } };
    useStore.setState({
      client, activePart: 'heel', skippedMarks: null, meshes: { heel: mesh },
      project: { contract_version: 0, name: 'h', parameters: {}, regions: {}, studies: [], parts: [{ id: 'heel', material: 'al-6061-t6', features: [{ id: 'fr5', op: 'fillet', edges: 'all', r: '5 mm', skip_failing: true }] }] },
    } as any);
    const host = document.createElement('div'); document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => { root.render(createElement(ModelPanel)); });
    const btn = [...host.querySelectorAll('.feat-skipped button')][0] as HTMLButtonElement;
    expect(btn.textContent).toBe('Show the 3 skipped edges');
    await act(async () => { btn.click(); });
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(calls.sort()).toEqual([0, 1, 2, 3]); // every solid edge once; the sketch profile (-1) is not asked about
    const marks = useStore.getState().skippedMarks!;
    expect(marks.edges).toEqual([1, 3]);
    expect(marks.unmatched).toEqual(['edge:gone&x']);
    expect(host.querySelector('.feat-skipped .results-hint')?.textContent).toBe('2 of 3 shown in amber; 1 not found on the built part: edge:gone&x');
    expect(btn.textContent).toBe('Hide the 3 skipped edges');
    await act(async () => { btn.click(); });
    expect(useStore.getState().skippedMarks).toBeNull();
    await act(async () => root.unmount()); host.remove();
    useStore.setState({ client: null } as any);
  });
  it('uses the engine\'s built-body indices when the warning has them (r96), and asks the engine nothing', async () => {
    // the first name is a junction the neighbouring fillet rebuilt: not on the built body by name, but the engine found it as edge 4
    const calls: string[] = [];
    const client = { call: async (m: string) => { calls.push(m); return {}; } };
    const mesh = { part: 'heel', unit: 'm', positions: [], normals: [], indices: [], face_ids: [], edges: new Array(42).fill(0), edge_ids: [0, 0, 1, 2, 3, 3, 4, -1], bbox: null, errors: {},
      warnings: { fr5: { kind: 'fillet_skipped', message: 'fr5: ... 3 skipped; 1 not found on the built part', unmatched_edges: 1,
        skipped_edges: ['edge:e2.top&e4.side.0', 'edge:e2.side.0&e2.top[1]', 'edge:gone&x'], skipped_edge_indices: [4, 1, null] } } };
    useStore.setState({
      client, activePart: 'heel', skippedMarks: null, meshes: { heel: mesh },
      project: { contract_version: 0, name: 'h', parameters: {}, regions: {}, studies: [], parts: [{ id: 'heel', material: 'al-6061-t6', features: [{ id: 'fr5', op: 'fillet', edges: 'all', r: '5 mm', skip_failing: true }] }] },
    } as any);
    const host = document.createElement('div'); document.body.appendChild(host);
    const root = createRoot(host);
    await act(async () => { root.render(createElement(ModelPanel)); });
    const btn = host.querySelector('.feat-skipped button') as HTMLButtonElement;
    await act(async () => { btn.click(); });
    await act(async () => { await new Promise((r) => setTimeout(r, 20)); });
    expect(calls).toEqual([]);
    const marks = useStore.getState().skippedMarks!;
    expect(marks.edges).toEqual([1, 4]);
    expect(marks.unmatched).toEqual(['edge:gone&x']);
    expect(host.querySelector('.feat-skipped .results-hint')?.textContent).toBe('2 of 3 shown in amber; 1 not found on the built part: edge:gone&x');
    await act(async () => root.unmount()); host.remove();
    useStore.setState({ client: null, skippedMarks: null } as any);
  });
});
