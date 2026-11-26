#!/usr/bin/env node
// MOCK anvil engine: speaks docs/CONTRACT.md (JSON-RPC 2.0 over WebSocket)
// with a prism-only kernel and FAKE results. A test fixture for app/, not an
// engine. Port: $ANVIL_MOCK_PORT (default 17878: 7878 is the real engine and
// 7879 the agent service; pass --port 7878 to stand in for the engine).

import { WebSocketServer } from 'ws';
import fs from 'node:fs';
import path from 'node:path';
import { rebuild, tessellate, volume, selectorMatches, GeomError } from './geometry.mjs';
import { ExprError, evaluate } from './units.mjs';
import { encodeFieldBlob, fakeField, fakeSection } from './fakefield.mjs';

let workshop = { currency: 'EUR', budget: '300 EUR',
  machines: [{ id: 'mk4', kind: 'printer_fdm', name: 'Prusa MK4', envelope: ['250 mm', '210 mm', '220 mm'], materials: ['PLA', 'PETG'], params: { nozzle_d: '0.4 mm', min_wall: '0.8 mm', max_overhang_deg: 45 } }],
  stock: [{ material_id: 'al-6061-t6', form: 'bar', size: '20 mm x 20 mm x 1 m', qty: 2, unit: 'pcs' }],
  parts: [{ name: '608 bearing', spec: '8x22x7 mm', qty: 4 }],
  skills: [{ skill: 'soldering', level: 'competent' }, { skill: 'welding_mig', level: 'none' }],
  safety: [{ rule: 'no_mains_hv', text: 'no work on mains or high voltage' }] };
let workshopRev = 1;
const LENGTH = /^\s*-?\d+(\.\d+)?\s*(mm|cm|m|in)\s*$/;
function checkWorkshop(w) {
  if (!w || typeof w !== 'object') throw new RpcError('profile must be an object', 'invalid');
  const ids = new Set();
  for (const [i, m] of (w.machines ?? []).entries()) {
    if (!m.id) throw new RpcError(`machines[${i}]: id is required`, 'invalid');
    if (ids.has(m.id)) throw new RpcError(`machines[${i}]: id "${m.id}" is used twice`, 'invalid');
    ids.add(m.id);
    if (!['printer_fdm', 'printer_resin', 'cnc_mill', 'lathe', 'laser', 'welder', 'soldering', 'furnace', 'hand'].includes(m.kind)) throw new RpcError(`machines[${i}]: unknown kind ${m.kind}`, 'invalid');
    for (const [k, e] of (m.envelope ?? []).entries()) {
      if (!LENGTH.test(String(e))) throw new RpcError(`machines[${i}].envelope[${k}]: "${e}" is not a length (e.g. 200 mm)`, 'invalid');
      if (parseFloat(e) <= 0) throw new RpcError(`machines[${i}].envelope[${k}]: must be positive`, 'invalid');
    }
    for (const [k, v] of Object.entries(m.params ?? {})) if (typeof v === 'string' && /mm|m$/.test(v) && !LENGTH.test(v)) throw new RpcError(`machines[${i}].params.${k}: "${v}" does not parse`, 'invalid');
  }
  for (const [i, s] of (w.skills ?? []).entries()) if (!['none', 'basic', 'competent', 'expert'].includes(s.level)) throw new RpcError(`skills[${i}]: level must be none, basic, competent or expert`, 'invalid');
  for (const [i, s] of (w.stock ?? []).entries()) if (!(Number(s.qty) >= 0)) throw new RpcError(`stock[${i}]: qty must be a number`, 'invalid');
}
class RpcError extends Error { constructor(msg, kind = 'validation', code = -32000) { super(msg); this.kind = kind; this.code = code; } }

export function seedProject() {
  return {
    contract_version: 0,
    name: 'torch (mock)',
    parameters: { nozzle_d: '6 mm', body_len: '120 mm', body_d: '24 mm' },
    parts: [
      {
        id: 'body', material: 'aluminium-6061',
        features: [
          { op: 'sketch', id: 's1', plane: 'XY', shapes: [{ type: 'circle', r: 'body_d/2' }] },
          { op: 'extrude', id: 'e1', sketch: 's1', distance: 'body_len' },
        ],
      },
      {
        id: 'nozzle', material: 'brass-c360',
        features: [
          { op: 'sketch', id: 's2', plane: 'XY', shapes: [{ type: 'rect', c: ['0 mm', '0 mm'], w: '16 mm', h: '16 mm' }] },
          { op: 'extrude', id: 'e2', sketch: 's2', distance: '-30 mm' },
        ],
      },
    ],
    regions: {
      'body.outer': { part: 'body', select: 'faces_of:e1.side' },
      'nozzle.outer': { part: 'nozzle', select: 'faces_of:e2.side' },
      'nozzle.tip': { part: 'nozzle', select: 'face:e2.bottom' },
    },
    studies: ['mock-heat'],
  };
}

function seedStudies() {
  return {
    // CR-motion-1 section 4: a motion study is opaque to the engine; the mock motion service runs a fixture for it
    'swing': { id: 'swing', kind: 'motion', question: 'MOCK: how does the nozzle swing on the body after a push?', quantities: [], equations: [], time: { end: '3 s', dt: '1 ms' } },
    'mock-heat': {
      id: 'mock-heat',
      question: 'MOCK study: exercises heatmap, scrubber, scalars and checks. The numbers are fake.',
      quantities: [
        { name: 'mdot', kind: 'scalar', unit: 'kg/s' },
        { name: 'Q', kind: 'scalar', unit: 'W' },
        { name: 'T', kind: 'field', unit: 'K', region: 'nozzle', initial: '293 K' },
      ],
      equations: [],
      time: { end: '60 s', steps: 24 },
      outputs: [
        { quantity: 'T', viz: 'heatmap', display_unit: 'degC' },
        { quantity: 'mdot', viz: 'value' }, { quantity: 'Q', viz: 'value' },
      ],
      checks: ['units', 'energy_balance', 'mesh_convergence'],
    },
    'mock-modes': {
      id: 'mock-modes', mock: 'modes',
      question: 'MOCK study: eigen result shapes (contract r32/r33): mode shapes, per-mode scalars, participation. The numbers are fake.',
      quantities: [{ name: 'u', kind: 'field', unit: 'm', region: 'body', components: 3 }],
      equations: [], outputs: [{ quantity: 'u', viz: 'vector' }], checks: ['units'],
    },
    'mock-complex': {
      id: 'mock-complex', mock: 'complex',
      question: 'MOCK study: complex field and scalar shapes and a Picard report (contract r32/r33). The numbers are fake.',
      quantities: [{ name: 'B', kind: 'field', unit: 'T', region: 'nozzle' }],
      equations: [], outputs: [{ quantity: 'B', viz: 'heatmap' }], checks: ['units'],
    },
    'mock-disp': {
      id: 'mock-disp',
      question: 'MOCK study: a fake vector field (components 3) for arrows and the deformed view. The numbers are fake.',
      quantities: [
        { name: 'u', kind: 'field', unit: 'mm', region: 'body', components: 3 },
        { name: 'F_tip', kind: 'scalar', unit: 'N', series: true },
      ],
      equations: [],
      time: { end: '10 s', steps: 10 },
      outputs: [{ quantity: 'u', viz: 'vector', display_unit: 'mm' }, { quantity: 'F_tip', viz: 'value' }],
      checks: ['force_balance'],
    },
  };
}

// FAKE materials: shaped like the real DB (contract section 17), values are placeholders.
const MOCK_MATERIALS = {
  'mock-metal': { name: 'MOCK metal (fake values)', kind: 'solid', properties: {
    k: [{ row_id: 1, value: 100, unit: 'W/(m*K)', conditions: { T: '293 K' }, source: 'mock fixture', added_by: 'seed' }],
    emissivity: [
      { row_id: 2, value: 0.05, unit: 'dimensionless', conditions: { T: '20 degC', surface: 'polished' }, source: 'mock fixture', added_by: 'seed' },
      { row_id: 3, value: 0.8, unit: 'dimensionless', conditions: { T: '20 degC', surface: 'oxidised' }, source: 'mock fixture', added_by: 'research-agent' },
    ] } },
  'mock-plastic': { name: 'MOCK plastic (fake values)', kind: 'solid', properties: { k: [{ row_id: 4, value: 0.2, unit: 'W/(m*K)', source: 'mock fixture', added_by: 'seed' }] } },
};

export function createEngine({ log = () => {} } = {}) {
  let project = seedProject();
  let studies = seedStudies();
  const results = {}, blobs = {}, sections = {};
  let uiState = null, projectPath = null;
  const clients = new Set();
  const notify = (method, params) => { const msg = JSON.stringify({ jsonrpc: '2.0', method, params }); for (const c of clients) c.send(msg); };
  // the project revision as the real engine keeps it: +1 per change, saved_revision set by a save (the app's unsaved dot reads both)
  let revision = 0, savedRevision = null;
  const changed = (parts, reason) => { revision++; for (const k of Object.keys(results)) if (k.includes('~whatif-')) delete results[k]; notify('project.changed', { parts, reason, revision }); };
  const part = (id) => { const p = project.parts.find((q) => q.id === id); if (!p) throw new RpcError(`no part "${id}"`); return p; };
  const built = (p, upto) => rebuild(p, project.parameters, upto);
  let nextId = 1;
  const freshId = (p, op) => {
    const prefix = { sketch: 's', extrude: 'e' }[op] || 'f';
    const used = new Set(project.parts.flatMap((q) => q.features.map((f) => f.id)));
    let id; do { id = `${prefix}${nextId++}`; } while (used.has(id));
    return id;
  };
  const featureErrors = () => Object.fromEntries(project.parts.map((p) => [p.id, built(p).errors]));
  const field = (st, q) => st.quantities.find((x) => x.name === q);
  // FAKE r32/r33 result shapes: invented numbers, only to draw the eigen and complex views
  function mockShapes(st, res, id) {
    const pid = st.quantities[0].region;
    const tess = tessellate(pid, built(part(pid)), {});
    const P = tess.positions, nv = P.length / 3;
    let zmin = Infinity, zmax = -Infinity;
    for (let i = 2; i < P.length; i += 3) { zmin = Math.min(zmin, P[i]); zmax = Math.max(zmax, P[i]); }
    const L = zmax - zmin || 1;
    if (st.mock === 'modes') {
      const n = 4, values = new Float32Array(n * nv * 3);
      let vmax = 0;
      for (let k = 0; k < n; k++) for (let v = 0; v < nv; v++) {
        const s_ = (P[v * 3 + 2] - zmin) / L, a = Math.sin(((2 * k + 1) * Math.PI * s_) / 2) * 0.004;
        values[(k * nv + v) * 3 + (k % 2 ? 1 : 0)] = a; vmax = Math.max(vmax, Math.abs(a));
      }
      res.fields = { u: { region: pid, unit: 'm', mesh: 'fields/u.mesh.bin', axis: 'modes', modes: [1, 2, 3, 4], range: [0, vmax],
        participation: [{ x: 0.61, y: 0, z: 0 }, { x: 0, y: 0.19, z: 0 }, { x: 0.07, y: 0, z: 0 }, { x: 0, y: 0.03, z: 0.4 }] } };
      blobs[`${id}/u`] = encodeFieldBlob({ positions: P, indices: tess.indices, values, timeSteps: n, components: 3 }).toString('base64');
      const f = [412, 1380, 2610, 3990];
      res.scalars = { lam: { value: (2 * Math.PI * f[0]) ** 2, unit: '1/s**2', modes: f.map((x) => (2 * Math.PI * x) ** 2) }, f: { value: f[0], unit: 'Hz', modes: f } };
    } else {
      const re = new Float32Array(nv), im = new Float32Array(nv), ab = new Float32Array(nv);
      for (let v = 0; v < nv; v++) { const s_ = (P[v * 3 + 2] - zmin) / L, m = 0.02 * (1 - 0.6 * s_), ph = s_ * 2.5 - 0.3; re[v] = m * Math.cos(ph); im[v] = m * Math.sin(ph); ab[v] = m; }
      res.fields = {};
      for (const [k, arr] of [['re', re], ['im', im], ['abs', ab]]) {
        let lo = Infinity, hi = -Infinity; for (const x of arr) { lo = Math.min(lo, x); hi = Math.max(hi, x); }
        res.fields[`B.${k}`] = { region: pid, unit: 'T', mesh: `fields/B.${k}.mesh.bin`, axis: 'times', times: [0], range: [lo, hi] };
        blobs[`${id}/B.${k}`] = encodeFieldBlob({ positions: P, indices: tess.indices, values: arr, timeSteps: 1, components: 1 }).toString('base64');
      }
      res.scalars = { Z: { re: 1.8, im: 2.4, abs: 3.0, phase: Math.atan2(2.4, 1.8), unit: 'ohm' } };
      const per = Array.from({ length: 40 }, (_, k) => (k === 0 ? 9 : 3 + (k % 7 === 3 ? 2 : 0)));
      res.coupling = [{ loop: ['T', 'B'], iterations: 7, residuals: [1, 0.31, 0.083, 0.021, 0.0052, 0.0013, 3.1e-4], relax: 'aitken', tol: 1e-3 },
        { loop: ['T', 'sigma'], transient: true, steps: per.length, iterations_per_step: per, mean_iterations: per.reduce((a, b) => a + b, 0) / per.length, max_iterations: 9, step0_iterations: 9, worst_step: 0, residuals: [1, 0.4, 0.15, 0.05, 0.018, 0.006, 0.002, 7e-4, 2.4e-4], relax: 1, tol: 1e-3 }];
    }
  }
  const cancelled = new Set();
  async function solveInBackground(id, outId = id, overrides = null) {
    const st = studies[id];
      const steps = Math.max(1, Math.min(60, Number(st.time?.steps) || 1));
    const end = st.time?.end ? evaluate(String(st.time.end).replace(/\bs\b/, ''), {}).v : 0;
    const times = st.time ? Array.from({ length: steps + 1 }, (_, i) => (end * i) / steps) : [0];
    // MOCK_SOLVE_MS slows the fake solve so Cancel can be exercised; study.cancel stops it (shape guessed: {id})
    const stepMs = Number(process.env.MOCK_SOLVE_MS || 600) / 5;
    cancelled.delete(outId);
    for (let k = 1; k <= 5; k++) {
      await new Promise((r) => setTimeout(r, stepMs));
      if (cancelled.has(outId)) { cancelled.delete(outId); notify('study.done', { id: outId, status: 'cancelled' }); return; }
      notify('study.progress', { id: outId, fraction: k / 5, message: `mock step ${k}/5` });
    }
    const res = { study: outId, status: 'failed_checks', scalars: {}, fields: {}, checks: [] };
    const outs = st.outputs?.length ? st.outputs : st.quantities.map((q) => ({ quantity: q.name }));
    for (const o of outs) {
      const q = field(st, o.quantity); if (!q) continue;
      const unit = o.display_unit || q.unit;
      if (q.kind === 'scalar') { res.scalars[q.name] = { value: Number((Math.abs(Math.sin(q.name.length * 12.9898)) * 100).toPrecision(3)), unit }; continue; }
      const region = q.region; const pid = project.parts.find((p) => p.id === region)?.id || project.regions[region]?.part || project.parts[0]?.id;
      if (!pid) continue;
      const tess = tessellate(pid, built(part(pid)), {});
      const components = q.components || 1;
      const [lo, hi] = components === 3 ? [0, 2] : [20, 400];
      const { values, range } = fakeField(tess, { times, lo, hi, components });
      sections[`${outId}/${q.name}`] = { tess, opts: { times, lo, hi, components } };
      blobs[`${outId}/${q.name}`] = encodeFieldBlob({ positions: tess.positions, indices: tess.indices, values, timeSteps: times.length, components }).toString('base64');
      res.fields[q.name] = { region: pid, unit, mesh: `fields/${q.name}.mesh.bin`, times, range };
    }
    if (st.mock === 'modes' || st.mock === 'complex') mockShapes(st, res, outId);
    for (const c of st.checks || []) res.checks.push({ name: c, status: 'not_run', detail: 'mock engine runs no checks' });
    res.checks.unshift({ name: 'mock_not_physics', status: 'fail', detail: 'mock engine: fields and scalars are synthetic' });
    // contract 23.1 shape; the numbers are invented (the mock solves nothing) and say so in the method
    res.resources = { peak_rss: 412 * 2 ** 20, peak_rss_over_start: 96 * 2 ** 20, budget: 6 * 2 ** 30, method: 'mock (nothing was solved)', dofs: 0, elements: 0, wall_s: 0.4,
      per_equation: [{ equation: 'mock', elements: 0, method: 'mock (nothing was solved)', dofs: 0, estimate_bytes: 0 }] };
    if (overrides) { res.what_if = true; res.overrides = overrides; res.overridden_locks = Object.keys(overrides).filter((k) => locks().some((l) => l.target === `param:${k}`)); res.warnings = [...(res.warnings || []), 'mock: overrides are recorded, not applied to the fake numbers']; }
    results[outId] = res;
    notify('study.done', { id: outId, status: res.status, ...(overrides ? { parent: id, what_if: true } : {}) });
  }

  let annotations = [], annotationSnapshot = null, whatIfSeq = 0;
  // contract 23.2. The mock evaluates only volume(<part>) against a volume
  // limit; every other expression reports not_run, saying so.
  const VOL = { 'mm**3': 1e-9, 'cm**3': 1e-6, 'm**3': 1, l: 1e-3, ml: 1e-6 };
  const reqStatus = (r) => {
    if (!r.expr) return { id: r.id, status: 'guidance', detail: 'no expression: shown to the agent, not checked' };
    if (r.kind === 'performance') return { id: r.id, status: 'not_run', detail: 'evaluated after a solve; the mock engine does not solve' };
    const m = /^\s*volume\(\s*([\w-]+)\s*\)\s*(<=|>=|<|>)\s*([-+\d.eE]+)\s*(mm\*\*3|cm\*\*3|m\*\*3|l|ml)\s*$/.exec(r.expr);
    if (!m) return { id: r.id, status: 'not_run', detail: 'the mock engine only evaluates volume(<part>) <op> <number> mm**3' };
    const p = project.parts.find((q) => q.id === m[1]);
    if (!p) return { id: r.id, status: 'fail', detail: `no part "${m[1]}"` };
    const v = volume(built(p)), lim = Number(m[3]) * VOL[m[4]];
    const ok = { '<=': v <= lim, '>=': v >= lim, '<': v < lim, '>': v > lim }[m[2]];
    return { id: r.id, status: ok ? 'pass' : 'fail', value: v, detail: `volume(${m[1]}) = ${(v * 1e9).toPrecision(5)} mm**3, limit ${m[3]} ${m[4]}; margin ${(((lim - v) / lim) * 100).toFixed(1)}% (mock)` };
  };
  const reqs = () => (project.requirements ??= []);
  const locks = () => (project.locks ??= []);
  const methods = {
    'project.new': ({ name } = {}) => { savedRevision = null; project = { contract_version: 0, name: name || 'untitled', parameters: {}, parts: [], regions: {}, studies: [] }; studies = {}; changed([], 'part'); return project; },
    'project.open': ({ path }) => { project = JSON.parse(fs.readFileSync(path, 'utf8')); projectPath = path; changed(project.parts.map((p) => p.id), 'part'); savedRevision = revision; return project; },
    'project.save': ({ path } = {}) => { const p = path || projectPath; if (!p) throw new RpcError('project.save: no path yet; pass {path}'); fs.writeFileSync(p, JSON.stringify(project, null, 2)); savedRevision = revision; projectPath = p; return { path: p }; },
    'project.get': () => ({ document: project, path: projectPath, revision, saved_revision: savedRevision, stale_studies: Object.values(results).filter((r) => r?.stale).map((r) => r.study ?? r.id).filter(Boolean) }),
    'param.set': ({ name, value }) => {
      const old = project.parameters[name];
      project.parameters[name] = value;
      try { evaluate(value, project.parameters); } catch (e) { if (old === undefined) delete project.parameters[name]; else project.parameters[name] = old; throw new RpcError(e.message); }
      for (const r of Object.values(results)) r.stale = true;
      changed(project.parts.map((p) => p.id), 'param');
      return { ok: true };
    },
    'part.add': ({ part, id = part, material }) => { if (project.parts.some((p) => p.id === id)) throw new RpcError(`part "${id}" exists`); project.parts.push({ id, material, features: [] }); changed([id], 'part'); return { id }; },
    'part.delete': ({ part, id = part }) => { project.parts = project.parts.filter((p) => p.id !== id); changed([id], 'part'); return { ok: true }; },
    'feature.add': ({ part: pid, feature, after }) => {
      const p = part(pid);
      const f = { ...feature, id: feature.id || freshId(p, feature.op) };
      const at = after ? p.features.findIndex((q) => q.id === after) + 1 : p.features.length;
      p.features.splice(at, 0, f);
      const err = built(p).errors[f.id];
      if (err) { p.features.splice(at, 1); throw new RpcError(err.message, err.kind); }
      changed([pid], 'feature');
      return { id: f.id };
    },
    // contract r23: tessellate as if the feature were applied; nothing is committed
    // contract 23.3: session-only marks from the UI. `snapshot` (base64 PNG) is the
    // shape is contract r28 (2 MB cap).
    'annotations.set': ({ items, snapshot }) => {
      if (!Array.isArray(items)) throw new RpcError('items must be a list');
      for (const a of items) {
        if (!['circle', 'arrow', 'stroke', 'pin'].includes(a.kind)) throw new RpcError(`unknown annotation kind ${a.kind}`);
        if (!Array.isArray(a.points) || !a.points.every((p) => Array.isArray(p) && p.length === 3)) throw new RpcError(`annotation ${a.id}: points must be [x,y,z] in metres`);
      }
      if (snapshot && Buffer.from(snapshot, 'base64').length > 2 * 1024 * 1024) throw new RpcError('snapshot is over the 2 MB cap (contract r28)', 'invalid');
      annotations = items;
      if (snapshot !== undefined) annotationSnapshot = snapshot || null;
      return { count: items.length, snapshot: !!annotationSnapshot };
    },
    'annotations.list': () => {
      if (!annotationSnapshot) return { items: annotations, snapshot: null };
      const b = Buffer.from(annotationSnapshot, 'base64');
      // PNG IHDR: width and height are the big-endian words at bytes 16 and 20
      const png = b.length > 24 && b.readUInt32BE(12) === 0x49484452;
      return { items: annotations, snapshot: { mime: 'image/png', data_b64: annotationSnapshot, width: png ? b.readUInt32BE(16) : null, height: png ? b.readUInt32BE(20) : null } };
    },
    'annotations.clear': () => { annotations = []; annotationSnapshot = null; return { ok: true }; },
    'engine.hello': ({ client } = {}, conn) => { if (conn) conn.client = client ?? 'ui'; return { ok: true, client: client ?? 'ui', contract_version: 0, checks_version: 2, engine_rev: 'mock', lang_rev: 'mock' }; },
    'requirements.list': () => ({ requirements: reqs() }),
    'requirements.put': ({ requirement: r }) => {
      if (!r?.id || !r.text) throw new RpcError('requirement needs id and text');
      if (!['geometry', 'performance'].includes(r.kind)) throw new RpcError('kind must be geometry or performance');
      const list = reqs(); const i = list.findIndex((q) => q.id === r.id);
      const clean = { id: r.id, text: r.text, kind: r.kind, hard: !!r.hard, ...(r.expr ? { expr: r.expr } : {}) };
      if (i < 0) list.push(clean); else list[i] = clean;
      changed([], 'requirement');
      return { id: r.id };
    },
    'requirements.delete': ({ id }) => { project.requirements = reqs().filter((q) => q.id !== id); changed([], 'requirement'); return { ok: true }; },
    'requirements.eval': () => ({ status: reqs().map(reqStatus) }),
    // CR-16 proposal: the contract has the locks list but no methods to edit it
    'locks.list': () => ({ locks: locks() }),
    'locks.set': ({ target, locked }) => {
      if (!/^(part:[\w-]+|feature:[\w-]+#[\w-]+|param:[\w-]+)$/.test(target ?? '')) throw new RpcError(`bad lock target "${target}"`);
      project.locks = locks().filter((l) => l.target !== target);
      if (locked) project.locks.push({ target, by: 'user' });
      changed([], 'lock');
      return { locks: project.locks };
    },
    'feature.preview': ({ part: pid, feature, after, replace }) => {
      const p = part(pid);
      const feats = p.features.map((f) => ({ ...f }));
      const f = { ...feature, id: feature.id || replace || '__preview' };
      if (replace) { const i = feats.findIndex((q) => q.id === replace); if (i < 0) throw new RpcError(`no feature "${replace}"`); feats[i] = { ...feats[i], ...feature, id: replace }; }
      else feats.splice(after ? feats.findIndex((q) => q.id === after) + 1 : feats.length, 0, f);
      const b = rebuild({ ...p, features: feats }, project.parameters);
      const err = b.errors[f.id];
      if (err) throw new RpcError(err.message, err.kind);
      return tessellate(pid, b, project.regions);
    },
    'feature.update': ({ part: pid, id, patch }) => {
      const p = part(pid); const f = p.features.find((q) => q.id === id);
      if (!f) throw new RpcError(`no feature "${id}" in ${pid}`);
      const before = { ...f }; Object.assign(f, patch);
      const err = built(p).errors[id];
      if (err) { Object.keys(f).forEach((k) => delete f[k]); Object.assign(f, before); throw new RpcError(err.message, err.kind); }
      changed([pid], 'feature');
      return { ok: true };
    },
    'feature.delete': ({ part: pid, id }) => { const p = part(pid); p.features = p.features.filter((q) => q.id !== id); changed([pid], 'feature'); return { ok: true }; },
    'region.set': ({ name, part: pid, select }) => { part(pid); project.regions[name] = { part: pid, select }; changed([pid], 'region'); return { ok: true }; },
    'region.list': () => ({ regions: Object.entries(project.regions).map(([name, r]) => ({ name, ...r })) }),
    'geometry.tessellate': ({ part: pid, upto }) => tessellate(pid, built(part(pid), upto), project.regions),
    'geometry.pick': ({ part: pid, face_index }) => {
      const b = built(part(pid)); const fc = b.faces[face_index];
      if (!fc) throw new RpcError(`face_index ${face_index} out of range`, 'geometry');
      const regions = Object.entries(project.regions).filter(([, r]) => r.part === pid && selectorMatches(r.select, fc.ref)).map(([n]) => n);
      return {
        part: pid, face_index, ref: fc.ref, feature: fc.ref.split(/[.[]/)[0], surface: fc.surface,
        area: `${(fc.area * 1e6).toPrecision(4)} mm**2`, regions, ...(fc.frame ? { frame: fc.frame } : {}),
      };
    },
    'geometry.measure': ({ part: pid }) => {
      const b = built(part(pid)); const t = tessellate(pid, b, {});
      const size = t.bbox[1].map((x, i) => x - t.bbox[0][i]);
      // the real reply's keys and unit forms (agent/tests/fixtures/replies/geometry.measure.json); MOCK: overlapping prisms are summed
      const m = part(pid).material ? volume(b) * 2700 : null;
      return { part: pid, volume: `${volume(b).toPrecision(6)} m**3`, area: null, mass: m === null ? null : `${m.toPrecision(6)} kg`, size: size.map((x) => `${x.toPrecision(6)} m`), bbox: t.bbox, frame: `part ${pid} (its own frame)` };
    },
    'study.put': ({ study }) => { studies[study.id] = study; if (!project.studies.includes(study.id)) project.studies.push(study.id); changed([], 'study'); return { id: study.id }; },
    'study.list': () => ({ studies: Object.values(studies).map((s) => ({ id: s.id, question: s.question, has_result: !!results[s.id], stale: !!results[s.id]?.stale, status: results[s.id] ? 'ok' : null })) }),
    'study.get': ({ id }) => { const s = studies[id]; if (!s) throw new RpcError(`no study "${id}"`); return { study: s }; },
    'study.validate': ({ id }) => { if (!studies[id]) throw new RpcError(`no study "${id}"`); return { id, valid: true, errors: [], warnings: ['mock engine: nothing was validated'] }; },
    // contract section 10: reply at start, finish with study.done
    'study.solve': ({ id, overrides }) => {
      if (!studies[id]) throw new RpcError(`no study "${id}"`);
      // contract r37: a what-if goes to a scratch result id and never replaces the study's own result
      if (overrides && Object.keys(overrides).length) {
        const scratch = `${id}~whatif-${++whatIfSeq}`;
        solveInBackground(id, scratch, overrides).catch((e) => log(`what-if ${scratch} failed: ${e.stack}`));
        return { result_id: scratch, what_if: true, overrides, overridden_locks: Object.keys(overrides).filter((k) => locks().some((l) => l.target === `param:${k}`)) };
      }
      solveInBackground(id).catch((e) => { log(`solve ${id} failed: ${e.stack}`); results[id] = { study: id, status: 'error', error: e.message, scalars: {}, fields: {}, checks: [] }; notify('study.done', { id, status: 'error' }); });
      return { id, started: true };
    },

    'study.cancel': ({ id }) => { cancelled.add(id); return { ok: true }; },
    'study.delete': ({ id }) => { if (!studies[id]) throw new RpcError(`no study "${id}"`); delete studies[id]; delete results[id]; for (const k of Object.keys(blobs)) if (k.startsWith(`${id}/`)) delete blobs[k]; project.studies = project.studies.filter((s) => s !== id); changed([], 'study'); return { ok: true }; },
    'study.result': ({ id }) => { const r = results[id]; if (!r) throw new RpcError(`study "${id}" has no result yet`); return r; },
    'study.section': ({ id, quantity, plane }) => {
      const sc = sections[`${id}/${quantity}`]; if (!sc) throw new RpcError(`no field ${quantity} for ${id}`);
      const cut = fakeSection(sc.tess, plane, sc.opts);
      if (!cut) throw new RpcError('section plane does not cut the part', 'geometry');
      return { data_b64: encodeFieldBlob(cut).toString('base64') };
    },
    'study.field': ({ id, quantity }) => { const b = blobs[`${id}/${quantity}`]; if (!b) throw new RpcError(`no field ${quantity} for ${id}`); return { data_b64: b }; },
    'materials.get': ({ id, all_rows }) => {
      const m = MOCK_MATERIALS[id];
      if (!m) throw new RpcError(`no material ${id}`);
      const props = Object.fromEntries(Object.entries(m.properties).map(([k, rows]) => [k, all_rows ? rows : rows[0]]));
      return { id, name: m.name, kind: m.kind, properties: props };
    },
    'materials.search': ({ q = '' } = {}) => ({ results: Object.entries(MOCK_MATERIALS).filter(([id, m]) => !q || id.includes(q) || m.name.toLowerCase().includes(q.toLowerCase())).map(([id, m]) => ({ id, kind: m.kind, name: m.name, properties: Object.keys(m.properties).length })) }),
    'part.set_material': ({ part: pid, id = pid, material }) => { const p = part(id); if (!MOCK_MATERIALS[material]) throw new RpcError(`no material ${material}`); p.material = material; changed([id], 'part'); return { id }; },
    'materials.put': () => { throw new RpcError('mock: materials DB not implemented', 'not_supported'); },
    'ui.report': (p) => { uiState = p; return { ok: true }; },
    'ui.state': () => uiState,
  };
  // contract section 40 (r53): links to external services. The mock keeps the records and statuses; its
  // link.update only stamps origin on parts that already exist (it does not rebuild geometry).
  const links = () => (project.links ??= []);
  const linkById = (id) => { const l = links().find((x) => x.id === id); if (!l) throw new RpcError(`no link ${id}`, 'invalid'); return l; };
  const linkChanged = (l) => { notify('link.changed', { id: l.id, status: l.status }); changed(l.parts.filter((pid) => project.parts.some((x) => x.id === pid)), 'link'); };
  methods['link.list'] = () => ({ links: links() });
  methods['link.get'] = ({ id }) => ({ link: linkById(id) });
  methods['link.put'] = ({ link }) => {
    if (!link?.id || !link.service || !link.source?.file) throw new RpcError('link needs id, service and source.file', 'invalid');
    const l = { parts: [], parameters: [], status: 'fresh', ...link };
    const i = links().findIndex((x) => x.id === l.id);
    if (i >= 0) links()[i] = l; else links().push(l);
    linkChanged(l); return { id: l.id };
  };
  methods['link.mark_stale'] = ({ id, source_hash, detail }) => {
    const l = linkById(id); l.status = detail ? 'broken' : 'stale'; if (detail) l.status_detail = detail; else delete l.status_detail;
    l.pending_hash = source_hash; linkChanged(l); return { ok: true };
  };
  methods['link.update'] = ({ id, source }) => {
    const l = linkById(id);
    for (const pid of l.parts) { const pt = project.parts.find((x) => x.id === pid); if (pt) pt.origin = { link: id, ref: pt.origin?.ref ?? pid, ...(pt.origin?.override ? { override: true } : {}) }; }
    l.status = 'fresh'; delete l.status_detail; if (source?.hash) l.source.hash = source.hash; l.updated = new Date().toISOString();
    linkChanged(l); return { revision: Date.now(), added: [], changed: [], removed: [], skipped_overrides: project.parts.filter((x) => x.origin?.link === id && x.origin.override).map((x) => `part:${x.id}`) };
  };
  methods['link.delete'] = ({ id, keep_items }) => {
    const l = linkById(id);
    project.links = links().filter((x) => x.id !== id);
    if (!keep_items) project.parts = project.parts.filter((x) => !(x.origin?.link === id && !x.origin.override));
    for (const x of project.parts) if (x.origin?.link === id) delete x.origin;
    notify('link.changed', { id, status: 'deleted' }); changed(l.parts, 'link'); return { ok: true };
  };
  // contract section 38 (r51): export and BOM facts. The mock writes a labelled placeholder file, not
  // real geometry, and measures from the tessellation's bounding box (volume = box volume, said so).
  const DENSITY = { 'aluminium-6061': 2700, 'al-6061-t6': 2700, 'brass-c360': 8500, 'steel-304': 8000, 'copper-c110': 8910 };
  methods['geometry.export'] = ({ target, format, tolerance = '0.05 mm', split = false }) => {
    if (!['stl', 'step', '3mf'].includes(format)) throw new RpcError(`format must be stl, step or 3mf, not ${format}`, 'invalid');
    const ids = target === 'all' ? project.parts.map((p) => p.id) : target?.part ? [target.part] : target?.parts ?? [];
    for (const id of ids) part(id);
    if (!ids.length) throw new RpcError('nothing to export', 'invalid');
    const body = `MOCK anvil export (app/dev/mock-engine): no geometry, ${format}, parts ${ids.join(', ')}, tolerance ${tolerance}\n`;
    if (!projectPath) return { data_b64: Buffer.from(body).toString('base64') };
    const dir = path.join(path.dirname(projectPath), 'exports');
    fs.mkdirSync(dir, { recursive: true });
    const groups = format === 'step' && split ? ids.map((i) => [i]) : [ids];
    const files = groups.map((g) => {
      const stem = g.length === 1 ? g[0] : (project.name || 'model').replace(/\W+/g, '-').replace(/^-+|-+$/g, '');
      let f = path.join(dir, `${stem}.${format}`), n = 0;
      while (fs.existsSync(f)) f = path.join(dir, `${stem}-${++n}.${format}`);
      fs.writeFileSync(f, body);
      return { path: f, parts: g, format, bytes: body.length, ...(format !== 'step' ? { triangles: g.reduce((a, id) => a + (tessellate(id, built(part(id)), project.regions).indices.length / 3), 0), tolerance } : {}) };
    });
    return { files };
  };
  methods['geometry.bom'] = () => ({
    parts: project.parts.map((p) => {
      const t = tessellate(p.id, built(p), project.regions);
      const d = t.bbox[1].map((x, i) => x - t.bbox[0][i]);
      const vol = d[0] * d[1] * d[2];
      const rho = DENSITY[p.material];
      const caps = { extrude: 'milling_2_5d', revolve: 'turning', fillet: 'edge_radius', chamfer: 'edge_chamfer', shell: 'thin_wall', sweep: 'multi_axis_or_printing', loft: 'multi_axis_or_printing' };
      // the engine's field names as built (checked against 52e2144): mass_kg, oriented_bbox_mm, min_wall_estimate_mm, ...
      return { id: p.id, name: p.id, color: p.color ?? null, material: p.material ? { id: p.material, name: p.material } : null,
        volume_m3: vol, mass_kg: rho ? vol * rho : null, mass_note: rho ? null : p.material ? `no density for ${p.material} in the mock` : 'no material set',
        surface_area_m2: 2 * (d[0] * d[1] + d[1] * d[2] + d[0] * d[2]), bbox_mm: d.map((x) => x * 1000), oriented_bbox_mm: d.map((x) => x * 1000),
        features: p.features.filter((f) => caps[f.op]).map((f) => ({ id: f.id, op: f.op, capability: f.distance && String(f.distance).startsWith('-') && f.op === 'extrude' ? 'pocket' : caps[f.op], params: {} })),
        min_wall_estimate_mm: Math.min(...d) * 1000, min_wall_sampling_mm: 2 };
    }),
    purchased: project.purchased ?? [],
  });
  methods['purchased.get'] = () => ({ purchased: project.purchased ?? [] });
  methods['purchased.set'] = ({ items }) => {
    if (!Array.isArray(items)) throw new RpcError('items must be a list', 'invalid');
    for (const [i, x] of items.entries()) {
      if (!x?.name || typeof x.name !== 'string') throw new RpcError(`items[${i}]: name is required`, 'invalid');
      if (!(Number(x.qty) > 0)) throw new RpcError(`items[${i}]: qty must be a positive number`, 'invalid');
    }
    project.purchased = items.map((x) => ({ name: x.name, spec: x.spec ?? '', qty: Number(x.qty), ...(x.url ? { url: x.url } : {}) }));
    return { ok: true };
  };
  // contract r50 section 37: the user-level workshop profile. The mock validates what the engine says it
  // validates (units parse, envelopes positive, ids unique) and applies one RFC 6902 op per patch.
  // CR-motion-1 section 2: the assembly in the project document (E owns it). One history entry per call in
  // the real engine; the mock keeps the data and notifies assembly.changed.
  const asm = () => (project.assembly ??= { revision: 0, instances: [], surfaces: [] });
  const asmChanged = () => { asm().revision++; notify('assembly.changed', { revision: asm().revision }); };
  const inst = (id) => { const i = asm().instances.find((x) => x.id === id); if (!i) throw new RpcError(`no instance ${id}`, 'invalid'); return i; };
  methods['assembly.get'] = () => ({ assembly: asm() });
  methods['assembly.instance_add'] = ({ part: pid, pose, grounded }) => {
    part(pid);
    const n = asm().instances.filter((x) => x.part === pid).length;
    const id = n ? `${pid}${n + 1}` : pid;
    asm().instances.push({ id, part: pid, pose: pose ?? { pos: [0, 0, 0], quat: [1, 0, 0, 0] }, ...(grounded ?? asm().instances.length === 0 ? { grounded: true } : {}) });
    asmChanged(); return { id, revision: asm().revision };
  };
  methods['assembly.instance_set_pose'] = ({ id, pose }) => { inst(id).pose = pose; asmChanged(); return { revision: asm().revision }; };
  methods['assembly.instance_delete'] = ({ id }) => { inst(id); asm().instances = asm().instances.filter((x) => x.id !== id); asmChanged(); return { revision: asm().revision }; };
  methods['assembly.set_grounded'] = ({ id, grounded }) => { const i = inst(id); if (grounded) i.grounded = true; else delete i.grounded; asmChanged(); return { revision: asm().revision }; };
  methods['assembly.surface_set'] = ({ instance, faces, condition, record }) => {
    inst(instance);
    asm().surfaces = asm().surfaces.filter((x) => !(x.instance === instance && faces.includes(x.face)));
    for (const f of faces) asm().surfaces.push({ instance, face: f, condition: condition ?? 'record', ...(record ? { record } : {}) });
    asmChanged(); return { revision: asm().revision };
  };
  methods['workshop.get'] = () => ({ profile: structuredClone(workshop), revision: workshopRev });
  methods['workshop.put'] = ({ profile }) => { checkWorkshop(profile); workshop = structuredClone(profile); return { revision: ++workshopRev }; };
  methods['workshop.patch'] = ({ op, path, value }) => {
    const next = structuredClone(workshop);
    const keys = String(path).split('/').slice(1).map((k) => k.replace(/~1/g, '/').replace(/~0/g, '~'));
    if (!keys.length) throw new RpcError('path must not be the whole profile; use workshop.put', 'invalid');
    const last = keys.pop();
    let parent = next;
    for (const k of keys) { parent = parent?.[Array.isArray(parent) ? Number(k) : k]; if (parent === undefined) throw new RpcError(`no such path: ${path}`, 'invalid'); }
    if (Array.isArray(parent)) {
      const i = last === '-' ? parent.length : Number(last);
      if (!(i >= 0 && i <= parent.length) || (op !== 'add' && i >= parent.length)) throw new RpcError(`index out of range: ${path}`, 'invalid');
      if (op === 'add') parent.splice(i, 0, value); else if (op === 'remove') parent.splice(i, 1); else if (op === 'replace') parent[i] = value; else throw new RpcError(`unsupported op ${op}`, 'invalid');
    } else {
      if (op !== 'add' && !(last in parent)) throw new RpcError(`no such path: ${path}`, 'invalid');
      if (op === 'remove') delete parent[last]; else if (op === 'add' || op === 'replace') parent[last] = value; else throw new RpcError(`unsupported op ${op}`, 'invalid');
    }
    checkWorkshop(next);
    workshop = next;
    return { revision: ++workshopRev };
  };
  for (const c of ['camera', 'highlight', 'select', 'show_result']) methods[`ui.${c}`] = (args = {}) => { notify('ui.command', { command: c, args }); return { ok: true }; };

  // contract 23.2: what a mutating call would change, as lock targets
  const touches = (method, p) => {
    if (method === 'param.set') return [`param:${p.name}`];
    if (['feature.add', 'feature.update', 'feature.delete'].includes(method)) return [`part:${p.part}`, ...(p.id ? [`feature:${p.part}#${p.id}`] : [])];
    if (['part.delete', 'part.set_material', 'part.set_color'].includes(method)) return [`part:${p.part ?? p.id}`];
    return [];
  };
  async function handle(msg, conn) {
    const { id, method, params } = msg;
    const fn = methods[method];
    try {
      if (!fn) throw new RpcError(`method not found: ${method}`, 'not_supported', -32601);
      if (conn?.client === 'agent') {
        const hit = touches(method, params || {}).find((t) => locks().some((l) => l.target === t));
        if (hit) throw new RpcError(`${hit} is locked by the user; ${method} refused`, 'locked');
      }
      const result = await fn(params || {}, conn);
      return { jsonrpc: '2.0', id, result: result ?? null };
    } catch (e) {
      const known = e instanceof RpcError || e instanceof GeomError || e instanceof ExprError;
      if (!known) log(`internal error in ${method}: ${e.stack}`);
      return { jsonrpc: '2.0', id, error: { code: e.code || -32000, message: e.message, data: { kind: e.kind || (known ? 'validation' : 'internal') } } };
    }
  }

  return {
    attach(ws) {
      clients.add(ws);
      ws.on('close', () => clients.delete(ws));
      ws.on('message', async (data) => {
        let msg; try { msg = JSON.parse(String(data)); } catch { ws.send(JSON.stringify({ jsonrpc: '2.0', id: null, error: { code: -32700, message: 'parse error', data: { kind: 'internal' } } })); return; }
        log(`<- ${msg.method}`);
        const reply = await handle(msg, ws);
        if (msg.id !== undefined && msg.id !== null) ws.send(JSON.stringify(reply));
      });
    },
    handle,
  };
}

export function serve(port, opts = {}) {
  const engine = createEngine(opts);
  const wss = new WebSocketServer({ host: '127.0.0.1', port });
  wss.on('connection', (ws) => engine.attach(ws));
  return new Promise((resolve, reject) => { wss.on('listening', () => resolve({ wss, engine })); wss.on('error', reject); });
}

if (import.meta.url === `file://${process.argv[1]}`) {
  const i = process.argv.indexOf('--port');
  const port = Number(i > 0 ? process.argv[i + 1] : process.env.ANVIL_MOCK_PORT || 17878);
  const quiet = process.argv.includes('--quiet');
  serve(port, { log: quiet ? () => {} : (s) => console.log(s) }).then(() => console.log(`MOCK anvil engine (fake physics) on ws://127.0.0.1:${port}`));
}
