// Mock-vs-real drift (anvil-ba's idea, manager-18 2026-11-26): the app's mocks answer with keys the real engine and
// motion service may not send, and tests written against the mocks then pass on keys that never come. The real
// replies are recorded by agent/dev/record_fixtures.py into agent/tests/fixtures/replies (its _recorded.json names
// the revisions). Shared by test/mock-drift.test.ts and test/real-replies.test.ts.
import fs from 'node:fs';
import path from 'node:path';

export const FIXTURES = path.resolve(__dirname, '../../agent/tests/fixtures/replies');
export const recorded = (name: string): any => JSON.parse(fs.readFileSync(path.join(FIXTURES, `${name}.json`), 'utf8'));
export const hasFixture = (name: string) => fs.existsSync(path.join(FIXTURES, `${name}.json`));

/**
 * Maps keyed by data, not by schema (a part id, a field name, an instance id): their keys are values, so only their
 * VALUES' shape is compared, under one "{*}" segment. Each entry says why, so a real schema key is never hidden here.
 */
export const DYNAMIC: Record<string, string> = {
  'regions': 'region names chosen by the user',
  'fields': 'one entry per quantity the study solved for',
  'poses': 'one entry per assembly instance',
  'values': 'one entry per motion series name',
  'metrics': 'one entry per metric expression',
  'parameters': 'the project parameters, by name',
  'meshes': 'one entry per part',
  'by_part': 'one entry per part',
  'servos': 'one entry per servo part',
  'pins': 'one entry per board pin',
  'duty': 'one entry per board pin',
  'convergence_checks': 'one entry per check name',
  'limits': 'one entry per freedom (lower/upper)',
  'scalars': 'one entry per scalar quantity the study computed',
};

/** Every key path in a value: objects by key, arrays as [] (all elements merged), dynamic maps as {*}. */
export function keyPaths(v: unknown, prefix = '', out = new Set<string>()): Set<string> {
  if (Array.isArray(v)) { for (const x of v) keyPaths(x, `${prefix}[]`, out); return out; }
  if (v && typeof v === 'object') {
    const last = prefix.split('.').pop()?.replace(/\[\]$/, '') ?? '';
    if (DYNAMIC[last]) { for (const x of Object.values(v)) keyPaths(x, `${prefix}{*}`, out); return out; }
    for (const [k, x] of Object.entries(v)) { const p = prefix ? `${prefix}.${k}` : k; out.add(p); keyPaths(x, p, out); }
  }
  return out;
}

/** Keys the mock sends that the real reply does not (the dangerous direction), and the other way round. */
/** Paths where the real reply holds an empty array, an empty object or null: what lies below them is unknown. */
export function emptyPaths(v: unknown, prefix = '', out = new Set<string>()): Set<string> {
  if (v === null || (Array.isArray(v) && !v.length) || (v && typeof v === 'object' && !Array.isArray(v) && !Object.keys(v).length)) { if (prefix) out.add(prefix); return out; }
  if (Array.isArray(v)) { for (const x of v) emptyPaths(x, `${prefix}[]`, out); return out; }
  if (v && typeof v === 'object') {
    const last = prefix.split('.').pop()?.replace(/\[\]$/, '') ?? '';
    if (DYNAMIC[last]) { for (const x of Object.values(v)) emptyPaths(x, `${prefix}{*}`, out); return out; }
    for (const [k, x] of Object.entries(v)) emptyPaths(x, prefix ? `${prefix}.${k}` : k, out);
  }
  return out;
}

/**
 * Keys the mock sends that the real reply does not (the dangerous direction: a consumer tested on the mock reads
 * them, and the real engine never sends them), keys only the real reply has, and mock keys that cannot be checked
 * because the recording has an empty container there.
 */
export function drift(mock: unknown, real: unknown) {
  const m = keyPaths(mock), r = keyPaths(real), empty = [...emptyPaths(real)];
  const under = (k: string) => empty.some((e) => k.startsWith(`${e}.`) || k.startsWith(`${e}[]`) || k.startsWith(`${e}{*}`));
  const extra = [...m].filter((k) => !r.has(k));
  return { mockOnly: extra.filter((k) => !under(k)).sort(), unverifiable: extra.filter(under).sort(), realOnly: [...r].filter((k) => !m.has(k)).sort() };
}
