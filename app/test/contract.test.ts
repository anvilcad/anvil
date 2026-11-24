// Runs the real app client code against the MOCK engine over a real socket.
// Proves the client speaks the contract; says nothing about physics.
import { describe, it, expect, beforeAll, afterAll } from 'vitest';
import WebSocket from 'ws';
// @ts-ignore plain JS fixture
import { serve } from '../dev/mock-engine/server.mjs';
import { EngineClient, RpcError } from '../src/rpc/client';
import { parseFieldBlob, base64ToArrayBuffer, stepScalars } from '../src/lib/fieldBlob';
import type { Pick, Tessellation, Result } from '../src/rpc/types';

const PORT = 17901;
let srv: any, c: EngineClient;
const notes: any[] = [];

beforeAll(async () => {
  srv = await serve(PORT);
  c = new EngineClient(`ws://127.0.0.1:${PORT}`, WebSocket as any);
  c.on('*', (m) => notes.push(m));
  c.connect();
  await new Promise<void>((r) => { const off = c.onStatus((s) => { if (s === 'open') { off(); r(); } }); });
});
afterAll(() => { c.close(); srv.wss.close(); });

describe('mock engine via EngineClient', () => {
  it('tessellates with face ids, edges, regions', async () => {
    const t = await c.call<Tessellation>('geometry.tessellate', { part: 'body' });
    expect(t.unit).toBe('m');
    expect(t.face_ids.length).toBe(t.indices.length / 3);
    expect(t.positions.length).toBe(t.normals.length);
    expect(t.regions!['body.outer']).toEqual([2]);
    expect(t.bbox![1][2]).toBeCloseTo(0.12);
  });

  it('picks a face, and push/pull on its ref round-trips', async () => {
    const t = await c.call<Tessellation>('geometry.tessellate', { part: 'body' });
    const faces = [...new Set(t.face_ids)];
    const picks = await Promise.all(faces.map((f) => c.call<Pick>('geometry.pick', { part: 'body', face_index: f })));
    const top = picks.find((p) => p.ref === 'e1.top')!;
    expect(top.frame!.normal).toEqual([0, 0, 1]);
    const { id } = await c.call<{ id: string }>('feature.add', { part: 'body', feature: { op: 'extrude', on: top.ref, distance: '10 mm' } });
    const t2 = await c.call<Tessellation>('geometry.tessellate', { part: 'body' });
    expect(t2.bbox![1][2]).toBeCloseTo(0.13);
    expect(notes.some((n) => n.method === 'project.changed' && n.params.parts.includes('body'))).toBe(true);
    // scrubbing back to before the pull shows the old geometry without changing state
    const t3 = await c.call<Tessellation>('geometry.tessellate', { part: 'body', upto: 'e1' });
    expect(t3.bbox![1][2]).toBeCloseTo(0.12);
    await c.call('feature.delete', { part: 'body', id });
  });

  it('sketch on a face, then extrude its profile', async () => {
    const { id: s } = await c.call<{ id: string }>('feature.add', { part: 'body', feature: { op: 'sketch', plane: 'e1.top', shapes: [{ type: 'rect', c: ['0 mm', '0 mm'], w: '8 mm', h: '4 mm' }] } });
    const { id: e } = await c.call<{ id: string }>('feature.add', { part: 'body', feature: { op: 'extrude', sketch: s, distance: '5 mm' } });
    const t = await c.call<Tessellation>('geometry.tessellate', { part: 'body' });
    expect(t.bbox![1][2]).toBeCloseTo(0.125);
    await c.call('feature.delete', { part: 'body', id: e });
    await c.call('feature.delete', { part: 'body', id: s });
  });

  it('rejects unsupported ops with a typed error and does not apply them', async () => {
    await expect(c.call('feature.add', { part: 'body', feature: { op: 'extrude', on: 'e1.side', distance: '5 mm' } })).rejects.toMatchObject({ kind: 'not_supported' });
    const p = (await c.call<any>('project.get')).document;
    expect(p.parts[0].features.length).toBe(2);
  });

  it('param.set rebuilds; bad units are a validation error', async () => {
    await c.call('param.set', { name: 'body_len', value: '80 mm' });
    expect((await c.call<Tessellation>('geometry.tessellate', { part: 'body' })).bbox![1][2]).toBeCloseTo(0.08);
    await expect(c.call('param.set', { name: 'body_len', value: '80 mm + 2' })).rejects.toBeInstanceOf(RpcError);
    await c.call('param.set', { name: 'body_len', value: '120 mm' });
  });

  it('solve -> result -> field blob decodes to the declared shape and range', async () => {
    const res = await c.call<any>('study.solve', { id: 'mock-heat' });
    expect(res).toEqual({ id: 'mock-heat', started: true });
    await new Promise<void>((r) => { const off = c.on('study.done', () => { off(); r(); }); });
    const done = await c.call<Result>('study.result', { id: 'mock-heat' });
    expect(done.status).toBe('failed_checks');
    expect(done.checks.find((x) => x.name === 'mock_not_physics')?.status).toBe('fail');
    expect(notes.some((n) => n.method === 'study.progress')).toBe(true);
    const info = done.fields.T;
    const { data_b64 } = await c.call<{ data_b64: string }>('study.field', { id: 'mock-heat', quantity: 'T' });
    const blob = parseFieldBlob(base64ToArrayBuffer(data_b64));
    expect(blob.timeSteps).toBe(info.times.length);
    expect(blob.indices.length).toBe(blob.triangleCount * 3);
    const last = stepScalars(blob, blob.timeSteps - 1);
    expect(Math.max(...last)).toBeCloseTo(info.range[1], 3);
  });

  it('ui.* methods come back as ui.command notifications', async () => {
    await c.call('ui.highlight', { regions: ['nozzle.tip'], label: 'tip' });
    await new Promise((r) => setTimeout(r, 30));
    const n = notes.find((m) => m.method === 'ui.command' && m.params.command === 'highlight');
    expect(n.params.args.regions).toEqual(['nozzle.tip']);
    await c.call('ui.report', { selection: [], camera: { position: [0, 0, 1], target: [0, 0, 0] } });
    expect((await c.call<any>('ui.state')).camera.position).toEqual([0, 0, 1]);
  });
});

describe('feature.preview (r23)', () => {
  it('shows the result without committing anything', async () => {
    const before = (await c.call<any>('project.get')).document.parts[0].features.length;
    const t = await c.call<Tessellation>('feature.preview', { part: 'body', feature: { op: 'extrude', on: 'e1.top', distance: '7 mm' } });
    expect(t.bbox![1][2]).toBeCloseTo(0.127);
    expect((await c.call<any>('project.get')).document.parts[0].features.length).toBe(before);
    expect((await c.call<Tessellation>('geometry.tessellate', { part: 'body' })).bbox![1][2]).toBeCloseTo(0.12);
  });
  it('a failing preview errors like feature.add', async () => {
    await expect(c.call('feature.preview', { part: 'body', feature: { op: 'extrude', on: 'e1.side', distance: '5 mm' } })).rejects.toMatchObject({ kind: 'not_supported' });
  });
});

describe('study.delete', () => {
  it('removes the study and its result', async () => {
    await c.call('study.put', { study: { id: 'tmp', quantities: [], equations: [] } });
    await c.call('study.delete', { id: 'tmp' });
    const l = await c.call<any>('study.list');
    expect(l.studies.some((s: any) => s.id === 'tmp')).toBe(false);
    await expect(c.call('study.result', { id: 'tmp' })).rejects.toBeInstanceOf(RpcError);
  });
});

describe('field blob parser', () => {
  it('rejects a misaligned header and a truncated body', () => {
    const json = '{"vertex_count":1,"triangle_count":0,"time_steps":1}';
    const bad = new Uint8Array(4 + json.length); new DataView(bad.buffer).setUint32(0, json.length, true);
    bad.set(new TextEncoder().encode(json), 4);
    expect(() => parseFieldBlob(bad.buffer)).toThrow(/aligned|truncated/);
  });
  it('vector fields give magnitudes', () => {
    let json = '{"vertex_count":1,"triangle_count":0,"time_steps":1,"components":3}';
    while ((4 + json.length) % 4) json += ' ';
    const buf = new ArrayBuffer(4 + json.length + 12 + 12);
    const dv = new DataView(buf); dv.setUint32(0, json.length, true);
    new Uint8Array(buf, 4, json.length).set(new TextEncoder().encode(json));
    const o = 4 + json.length + 12; dv.setFloat32(o, 3, true); dv.setFloat32(o + 4, 4, true); dv.setFloat32(o + 8, 0, true);
    expect(stepScalars(parseFieldBlob(buf), 0)[0]).toBeCloseTo(5);
  });
});

describe('annotations (23.3, mock)', () => {
  it('stores marks and the snapshot for the session', async () => {
    const item = { id: 'm1', kind: 'circle', points: [[0, 0, 0.12], [0.01, 0, 0.12]], faces: [{ part: 'body', ref: 'e1.top' }], note: 'here' };
    // a real 1x1 PNG, so width/height come from its header
    const png1 = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';
    const r = await c.call<any>('annotations.set', { items: [item], snapshot: png1 });
    expect(r).toEqual({ count: 1, snapshot: true });
    const l = await c.call<any>('annotations.list');
    expect(l.items[0].note).toBe('here');
    expect(l.snapshot).toMatchObject({ mime: 'image/png', data_b64: png1, width: 1, height: 1 });
    await c.call('annotations.clear');
    expect((await c.call<any>('annotations.list')).items).toEqual([]);
  });
  it('rejects points that are not metres triples', async () => {
    await expect(c.call('annotations.set', { items: [{ id: 'x', kind: 'pin', points: [[1, 2]], faces: [] }] })).rejects.toThrow(/metres/);
  });
});

describe('requirements and locks (23.2, mock)', () => {
  it('evaluates a volume requirement and reports guidance and not_run honestly', async () => {
    const vol = (await c.call<any>('geometry.measure', { part: 'body' })).volume as string;
    const mm3 = parseFloat(vol) * 1e9;
    await c.call('requirements.put', { requirement: { id: 'r1', text: 'body stays small', kind: 'geometry', hard: true, expr: `volume(body) <= ${Math.ceil(mm3 + 1)} mm**3` } });
    await c.call('requirements.put', { requirement: { id: 'r2', text: 'body is tiny', kind: 'geometry', hard: false, expr: `volume(body) <= 1 mm**3` } });
    await c.call('requirements.put', { requirement: { id: 'r3', text: 'looks like a torch', kind: 'geometry', hard: false } });
    await c.call('requirements.put', { requirement: { id: 'r4', text: 'tip cool', kind: 'performance', hard: true, expr: 'max(T, nozzle) <= 200 degC' } });
    const st = Object.fromEntries((await c.call<any>('requirements.eval')).status.map((s: any) => [s.id, s.status]));
    expect(st).toEqual({ r1: 'pass', r2: 'fail', r3: 'guidance', r4: 'not_run' });
    for (const id of ['r1', 'r2', 'r3', 'r4']) await c.call('requirements.delete', { id });
    expect((await c.call<any>('requirements.list')).requirements).toEqual([]);
  });
  it('refuses an agent connection changing a locked target, and lets the UI', async () => {
    await c.call('locks.set', { target: 'param:body_len', locked: true });
    const agent = new EngineClient(`ws://127.0.0.1:${PORT}`, WebSocket as any);
    agent.connect();
    await new Promise<void>((r) => { const off = agent.onStatus((s) => { if (s === 'open') { off(); r(); } }); });
    await agent.call('engine.hello', { client: 'agent' });
    await expect(agent.call('param.set', { name: 'body_len', value: '100 mm' })).rejects.toMatchObject({ kind: 'locked' });
    await agent.call('param.set', { name: 'body_d', value: '24 mm' }); // not locked
    await c.call('param.set', { name: 'body_len', value: '120 mm' }); // the user may
    await c.call('locks.set', { target: 'param:body_len', locked: false });
    await agent.call('param.set', { name: 'body_len', value: '120 mm' });
    agent.close?.();
  });
});

describe('extrude options (23.4, mock)', () => {
  const pv = (f: Record<string, unknown>) => c.call<Tessellation>('feature.preview', { part: 'body', feature: { op: 'extrude', on: 'e1.top', ...f } });
  it('symmetric and both extend around the face', async () => {
    expect((await pv({ distance: '10 mm', direction: 'symmetric' })).bbox![1][2]).toBeCloseTo(0.125);
    expect((await pv({ distance: '10 mm', direction: 'both', distance2: '4 mm' })).bbox![1][2]).toBeCloseTo(0.13);
  });
  it('cut takes a positive depth into the face', async () => {
    expect((await pv({ distance: '20 mm', mode: 'cut' })).bbox![1][2]).toBeCloseTo(0.1);
    await expect(pv({ distance: '-20 mm', mode: 'cut' })).rejects.toMatchObject({ kind: 'validation' }); // r30
  });
  it('up to a face that is not parallel is an error', async () => {
    await expect(pv({ until: 'e1.side' })).rejects.toThrow(/parallel|planar/);
  });
  it('refuses what the mock cannot build instead of approximating', async () => {
    await expect(pv({ distance: '5 mm', draft: '3 deg' })).rejects.toMatchObject({ kind: 'not_supported' });
    await expect(pv({ through_all: true, mode: 'cut' })).rejects.toMatchObject({ kind: 'not_supported' });
  });
});

describe('what-if solves (r37, mock)', () => {
  it('store a scratch result and leave the study\'s own result alone', async () => {
    const r = await c.call<any>('study.solve', { id: 'mock-heat', overrides: { body_len: '140 mm' } });
    expect(r.result_id).toMatch(/^mock-heat~whatif-\d+$/);
    await new Promise<void>((res) => { const off = c.on('study.done', (p: any) => { if (p.id === r.result_id) { expect(p).toMatchObject({ parent: 'mock-heat', what_if: true }); off(); res(); } }); });
    const w = await c.call<any>('study.result', { id: r.result_id });
    expect(w).toMatchObject({ what_if: true, overrides: { body_len: '140 mm' } });
    const field = Object.keys(w.fields)[0];
    expect((await c.call<any>('study.field', { id: r.result_id, quantity: field })).data_b64.length).toBeGreaterThan(100);
    await c.call('param.set', { name: 'body_d', value: '24 mm' }); // any project change drops scratch results
    await expect(c.call('study.result', { id: r.result_id })).rejects.toBeTruthy();
  });
});
