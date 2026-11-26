// Proposal cards against the MOCK engine through the real store + client.
import { describe, it, expect, beforeAll, afterAll } from 'vitest';
// @ts-ignore plain JS fixture
import { serve } from '../dev/mock-engine/server.mjs';
import { useStore, connect, askStart, askAppend, applyProposal, dismissProposal, rpc } from '../src/state/store';

const PORT = 17902;
let srv: any;
beforeAll(async () => {
  srv = await serve(PORT);
  await connect(`ws://127.0.0.1:${PORT}`);
  await new Promise<void>((r) => { const t = setInterval(() => { if (useStore.getState().status === 'open' && useStore.getState().project) { clearInterval(t); r(); } }, 20); });
});
afterAll(() => { useStore.getState().client?.close(); srv.wss.close(); });

const card = (id: number, pid: string) => useStore.getState().ask.find((a) => a.id === id)!.proposals.find((c) => c.p.id === pid)!;

describe('proposals', () => {
  it('calls: runs them in order and re-validates', async () => {
    const id = askStart('q');
    askAppend(id, { state: 'done', runId: 'run-1', proposals: [{ state: 'open', p: { id: 'p1', title: 'Add region', kind: 'calls', calls: [{ method: 'region.set', params: { name: 'body.top', part: 'body', select: 'face:e1.top' } }] } }] });
    await applyProposal(id, 'p1', () => {});
    expect(card(id, 'p1').state).toBe('applied');
    expect(card(id, 'p1').message).toMatch(/validate/);
    const regions = await rpc<any>('region.list');
    expect(regions.regions.some((r: any) => r.name === 'body.top')).toBe(true);
  });
  it('study_patch: get -> patch -> put -> validate', async () => {
    const id = askStart('q');
    askAppend(id, { state: 'done', proposals: [{ state: 'open', p: { id: 'p2', title: 'Longer run', kind: 'study_patch', study: 'mock-heat', patch: [{ op: 'replace', path: '/time/end', value: '120 s' }] } }] });
    await applyProposal(id, 'p2', () => {});
    expect(card(id, 'p2').state).toBe('applied');
    const st = (await rpc<any>('study.get', { id: 'mock-heat' })).study;
    expect((st.study ?? st).time.end).toBe('120 s');
  });
  it('a failing patch changes nothing and says why', async () => {
    const id = askStart('q');
    askAppend(id, { state: 'done', proposals: [{ state: 'open', p: { id: 'p3', title: 'Bad', kind: 'study_patch', study: 'mock-heat', patch: [{ op: 'test', path: '/time/end', value: 'nope' }] } }] });
    await applyProposal(id, 'p3', () => {});
    expect(card(id, 'p3').state).toBe('failed');
    expect(card(id, 'p3').message).toMatch(/test failed/);
  });
  it('research: hands the question to a new run; dismiss logs a reject', async () => {
    const id = askStart('q');
    let asked = '';
    let rejected: string[] = [];
    askAppend(id, { state: 'done', runId: 'run-9', proposals: [{ state: 'open', p: { id: 'p4', title: 'Research h', kind: 'research', question: 'film coefficient' } }, { state: 'open', p: { id: 'p5', title: 'x', kind: 'research', question: 'y' } }] });
    await applyProposal(id, 'p4', (_k, q) => { asked = q; });
    expect(asked).toBe('film coefficient');
    dismissProposal(id, 'p5', (run, pid) => { rejected = [run, pid]; });
    expect(card(id, 'p5').state).toBe('dismissed');
    expect(rejected).toEqual(['run-9', 'p5']);
  });
});

describe('advise proposals (contract r50)', () => {
  it('hand the need to the tool-gap advisor', async () => {
    const id = askStart('make a bracket');
    let got: [string, string] | null = null;
    askAppend(id, { state: 'done', runId: 'run-10', proposals: [{ state: 'open', p: { id: 'a1', title: 'Find a way to cast it', kind: 'advise', need: 'casting setup' } }] });
    await applyProposal(id, 'a1', (k, q) => { got = [k, q]; });
    expect(got).toEqual(['advise', 'casting setup']);
    expect(card(id, 'a1').state).toBe('applied');
  });
});

import { describeCircuitsCall } from '../src/panels/AskBox';
describe('circuits_calls proposals (anvil-circuits AGENT_TOOLS section 3)', () => {
  it('reads each call in words', () => {
    expect(describeCircuitsCall({ method: 'fw.write', params: { name: 'heater', file: 'heater.ino' } })).toBe('rewrite heater.ino in the heater firmware');
    expect(describeCircuitsCall({ method: 'wiring.op', params: { op: 'attr.set', id: 'heat', key: 'r_th_K_per_W', value: 31.5 } })).toBe('set r_th_K_per_W of heat to 31.5');
    expect(describeCircuitsCall({ method: 'link.push', params: { link_id: 'heater' } })).toBe('update the board "heater" in the model');
  });
  it('refuses a call circuitsd does not accept from a proposal', async () => {
    const id = askStart('q');
    askAppend(id, { state: 'done', runId: 'r', proposals: [{ state: 'open', p: { id: 'c1', title: 'x', kind: 'circuits_calls', calls: [{ method: 'project.open', params: {} }] } }] });
    await applyProposal(id, 'c1', () => {});
    expect(card(id, 'c1').state).toBe('failed');
    expect(card(id, 'c1').message).toMatch(/not a call the circuits service accepts/);
  });
});

import { waitingText } from '../src/ask/transport';
describe('agent waiting heartbeat (anvil-ba 05392a9)', () => {
  it('reads as the step, its time and the measured typical', () => {
    expect(waitingText({ label: 'Solving nozzle-burn-heat', step_s: 40, elapsed_s: 40, typical: { median_s: 38, p90_s: 221 } })).toBe('Solving nozzle-burn-heat: 40 s (typical answer 38 s, 90% within 3 min 41 s)');
    expect(waitingText({ label: 'Solving x', step_s: 12, elapsed_s: 70 })).toBe('Solving x: 12 s, 70 s in all');
    expect(waitingText({ elapsed_s: 9 })).toBe('9 s');
  });
});
