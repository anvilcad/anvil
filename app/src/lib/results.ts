import type { FieldInfo, ScalarValue } from '../rpc/types';
import type { FieldBlob } from './fieldBlob';
import { stepScalars } from './fieldBlob';
import { fmtNum, fmtUnit } from './format';

export const isModes = (info: FieldInfo) => info.axis === 'modes';
export const isComplexScalar = (v: ScalarValue): v is Extract<ScalarValue, { re: number }> => typeof (v as { re?: unknown }).re === 'number';

/** The step labels of a field: times in seconds, or mode numbers. */
export function stepsOf(info: FieldInfo): number[] {
  if (isModes(info)) return info.modes?.length ? info.modes : (info.times ?? []).map((_, i) => i + 1);
  return info.times ?? [];
}

/** One line for a scalar: real, complex as |x| ∠ phase, per-mode as mode 1's value. */
export function scalarText(v: ScalarValue, polar = true): string {
  if (isComplexScalar(v)) {
    return polar
      ? `${fmtNum(v.abs)} ${fmtUnit(v.unit)} ∠ ${fmtNum((v.phase * 180) / Math.PI, 3)}°`
      : `${fmtNum(v.re)} ${v.im < 0 ? '−' : '+'} j${fmtNum(Math.abs(v.im))} ${fmtUnit(v.unit)}`;
  }
  return `${fmtNum(v.value)} ${fmtUnit(v.unit)}`;
}

/** Complex fields arrive as X.re, X.im, X.abs (r32); group them under X. */
export function fieldGroups(names: string[]): { label: string; members: Record<string, string> | null; name?: string }[] {
  const out: { label: string; members: Record<string, string> | null; name?: string }[] = [];
  const seen = new Set<string>();
  for (const n of names) {
    const m = /^(.*)\.(re|im|abs|phase)$/.exec(n);
    if (m && names.includes(`${m[1]}.re`) && names.includes(`${m[1]}.im`)) {
      if (seen.has(m[1])) continue;
      seen.add(m[1]);
      const members: Record<string, string> = {};
      for (const k of ['abs', 're', 'im', 'phase']) if (names.includes(`${m[1]}.${k}`)) members[k] = `${m[1]}.${k}`;
      out.push({ label: m[1], members });
    } else out.push({ label: n, members: null, name: n });
  }
  return out;
}

/**
 * Phase of a complex scalar field from its re and im blobs, in degrees, same
 * mesh and steps. The engine sends re, im and abs only (r32); phase is derived.
 */
export function phaseBlob(re: FieldBlob, im: FieldBlob): FieldBlob | null {
  if (re.components !== 1 || im.components !== 1 || re.values.length !== im.values.length) return null;
  const values = new Float32Array(re.values.length);
  for (let i = 0; i < values.length; i++) values[i] = (Math.atan2(im.values[i], re.values[i]) * 180) / Math.PI;
  return { ...re, values };
}
export { stepScalars };

/** "box_w = 140 mm, wall = 2 mm" for a what-if result's overrides (contract r37). */
export function whatIfText(overrides: Record<string, string | number> | undefined): string {
  return Object.entries(overrides ?? {}).map(([k, v]) => `${k} = ${typeof v === 'number' ? fmtNum(v) : v}`).join(', ');
}
