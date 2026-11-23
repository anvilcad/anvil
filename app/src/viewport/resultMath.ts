// Result maths the panels need without loading the result renderer (it is a lazy chunk).
import * as THREE from 'three';
import type { Probe } from '../state/store';
import { stepScalars, type FieldBlob } from '../lib/fieldBlob';

/** Metres per unit for length units a displacement may be reported in; 1 for anything else. */
const LENGTH_TO_M: Record<string, number> = { m: 1, mm: 1e-3, cm: 1e-2, um: 1e-6, µm: 1e-6, in: 0.0254 };
export const lengthFactor = (unit: string) => LENGTH_TO_M[unit?.trim()] ?? 1;

/** Scalar value of a probe at a step: barycentric blend of its triangle's vertex values. */
export function probeValue(blob: FieldBlob, p: Probe, step: number): number {
  const v = stepScalars(blob, step);
  return p.w[0] * v[p.tri[0]] + p.w[1] * v[p.tri[1]] + p.w[2] * v[p.tri[2]];
}

/** Deform scale giving a max displacement of 5% of the part's size. */
export function autoDeformScale(blob: FieldBlob, unit = 'm'): number {
  if (blob.components !== 3) return 0;
  const f = lengthFactor(unit);
  const box = new THREE.Box3().setFromArray(blob.positions);
  const diag = box.getSize(new THREE.Vector3()).length();
  let maxU = 0;
  for (let i = 0; i < blob.values.length; i += 3) maxU = Math.max(maxU, Math.hypot(blob.values[i], blob.values[i + 1], blob.values[i + 2]));
  return maxU > 0 ? (0.05 * diag) / (maxU * f) : 1;
}

