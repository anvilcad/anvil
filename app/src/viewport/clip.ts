import { useMemo } from 'react';
import * as THREE from 'three';
import { useStore, type SectionState } from '../state/store';
import { useView } from '../state/view';

const NONE: THREE.Plane[] = [];
/**
 * The section as three.js clip planes (mm). three keeps fragments where
 * n·p + c >= 0, so the plane normal is the negated section normal: the part
 * on the far side of the section normal is cut away.
 */
export function useClipPlanes(): THREE.Plane[] {
  const sec = useStore((s) => s.section);
  const cut = useView((v) => v.cut);
  return useMemo(() => {
    const out = [sec, cut].filter(Boolean).map((x) => planeOf(x!));
    return out.length ? out : NONE;
  }, [sec, cut]);
}

/** The modelling cut alone (it gets a cap; the result section draws its own interior). */
export function useCutPlane(): THREE.Plane | null {
  const cut = useView((v) => v.cut);
  return useMemo(() => (cut ? planeOf(cut) : null), [cut]);
}

export function planeOf(sec: SectionState): THREE.Plane {
  const n = new THREE.Vector3(sec.axis === 'x' ? 1 : 0, sec.axis === 'y' ? 1 : 0, sec.axis === 'z' ? 1 : 0).multiplyScalar(sec.flip ? -1 : 1);
  return new THREE.Plane(n.clone().negate(), sec.offset * (sec.flip ? -1 : 1));
}

/** True if a world point (mm) is cut away by the section; raycasts ignore clip planes, so callers must check. */
export function isClipped(planes: THREE.Plane[], p: THREE.Vector3): boolean {
  return planes.some((pl) => pl.distanceToPoint(p) < -1e-6);
}
