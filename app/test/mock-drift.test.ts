import { describe, it, expect, beforeAll, afterAll } from 'vitest';
import { spawn, type ChildProcess } from 'node:child_process';
import path from 'node:path';
import { serve } from '../dev/mock-engine/server.mjs';
import { EngineClient } from '../src/rpc/client';
import { recorded, hasFixture, drift } from './drift';

// The app's mocks must not send keys the real engine and motion service do not (manager-18, 2026-11-26, after
// anvil-ba found the agent's BOM reading keys that never came). Compared with replies recorded from the real
// services by agent/dev/record_fixtures.py.
// Optional fields the recordings happen not to use are allowed, each with its reason:
const OPTIONAL: [string, RegExp, string][] = [
  ['project.get', /^document\.assembly/, 'the recorded project (rocket) has no assembly; assembly.get covers its shape'],
  ['project.get', /^document\.parts\[\]\.features\[\]\./, 'feature fields depend on the op: checked against the engine\'s own feature schema (engine.feature_ops) below'],
  ['study.get', /^study\.(time|quantities\[\]\.(initial|region)|outputs\[\]\.display_unit)/, 'optional study-document fields (section 4); the recorded study is algebraic'],
  ['workshop.get', /^profile\.(machines\[\]\.(materials|name|params)|parts|safety)/, 'optional profile fields; the engine\'s workshop.validate accepts them (checked 2026-11-26)'],
];
const allowed = (name: string, key: string) => OPTIONAL.some(([n, re]) => n === name && re.test(key));

const EP = 17927, MP = 17928;
let srv: any, eng: EngineClient, mot: EngineClient, motion: ChildProcess, asmLoad: any, seat = '';
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
beforeAll(async () => {
  srv = await serve(EP);
  eng = new EngineClient(`ws://127.0.0.1:${EP}`); eng.connect(); await wait(200);
  await eng.call('assembly.instance_add', { part: 'body' }); await eng.call('assembly.instance_add', { part: 'nozzle' });
  motion = spawn(process.execPath, [path.join(__dirname, '../dev/mock-motion/server.mjs'), '--port', String(MP), '--engine', `ws://127.0.0.1:${EP}`], { stdio: 'ignore' });
  await wait(600);
  mot = new EngineClient(`ws://127.0.0.1:${MP}`); mot.connect(); await wait(200);
  await mot.call('motion.hello', {});
  asmLoad = await mot.call('assembly.load', {}); seat = asmLoad.seats?.[0]?.id ?? '';
  await eng.call('study.solve', { id: 'mock-heat' }); await wait(2500);
}, 20000);
afterAll(async () => { motion?.kill(); (eng as any)?.close?.(); (mot as any)?.close?.(); await srv?.close?.(); });

const e = (m: string, p: any = {}) => () => eng.call<any>(m, p);
const m = (x: string, p: any = {}) => () => mot.call<any>(x, p);
const PLAN: [string, () => Promise<any>][] = [
  ['engine.hello', e('engine.hello')], ['project.get', e('project.get')], ['study.list', e('study.list')],
  ['study.get', e('study.get', { id: 'mock-heat' })], ['study.validate', e('study.validate', { id: 'mock-heat' })],
  ['study.result.fea', e('study.result', { id: 'mock-heat' })], ['geometry.tessellate', e('geometry.tessellate', { part: 'body' })],
  ['geometry.bom', e('geometry.bom')], ['geometry.measure', e('geometry.measure', { part: 'body' })],
  ['materials.search', e('materials.search', { q: '' })], ['region.list', e('region.list')], ['requirements.list', e('requirements.list')],
  ['locks.list', e('locks.list')], ['annotations.list', e('annotations.list')], ['assembly.get', e('assembly.get')],
  ['workshop.get', e('workshop.get')], ['purchased.get', e('purchased.get')],
  ['motion.hello', m('motion.hello')], ['assembly.load', async () => asmLoad], ['seats.list', m('seats.list')],
  ['place.preview', m('place.preview', { instance: 'nozzle', pose: { pos: [0, 0, 0.05], quat: [1, 0, 0, 0] } })],
  ['seat.clearance', () => mot.call('seat.clearance', { seat })], ['run.list', m('run.list')],
];

describe('the app mocks send only keys the real services send', () => {
  for (const [name, call] of PLAN) {
    it(name, async () => {
      if (!hasFixture(name)) return; // no recording yet: nothing to compare against
      const d = drift(await call(), recorded(name));
      expect(d.mockOnly.filter((k) => !allowed(name, k))).toEqual([]);
    });
  }
});

describe('the mock project\'s features use only fields the real engine\'s feature schema has', () => {
  it('every feature field is a field of its op (engine.feature_ops)', async () => {
    if (!hasFixture('engine.feature_ops')) return;
    const schema = recorded('engine.feature_ops');
    const doc = (await eng.call<any>('project.get', {})).document;
    const bad: string[] = [];
    for (const p of doc.parts ?? []) for (const f of p.features ?? []) {
      const op = schema.ops?.[f.op];
      if (!op) { bad.push(`${p.id}.${f.id}: op ${f.op} is not an engine op`); continue; }
      const ok = new Set([...(schema.generic_fields ?? ['id', 'op']), ...Object.keys(op.fields ?? {})]);
      for (const k of Object.keys(f)) if (!ok.has(k)) bad.push(`${p.id}.${f.id} (${f.op}): ${k}`);
    }
    expect(bad).toEqual([]);
  });
});
