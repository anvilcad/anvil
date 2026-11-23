import { useMemo } from 'react';
import * as THREE from 'three';
import { useStore } from '../state/store';

const NONE: THREE.Plane[] = [];
/**
 * The section as three.js clip planes (mm). three keeps fragments where
 * n·p + c >= 0, so the plane normal is the negated section normal: the part
 * on the far side of the section normal is cut away.
 */
export function useClipPlanes(): THREE.Plane[] {
  const sec = useStore((s) => s.section);
  return useMemo(() => {
    if (!sec) return NONE;
    const n = new THREE.Vector3(sec.axis === 'x' ? 1 : 0, sec.axis === 'y' ? 1 : 0, sec.axis === 'z' ? 1 : 0).multiplyScalar(sec.flip ? -1 : 1);
    return [new THREE.Plane(n.clone().negate(), sec.offset * (sec.flip ? -1 : 1))];
  }, [sec]);
}

/** True if a world point (mm) is cut away by the section; raycasts ignore clip planes, so callers must check. */
export function isClipped(planes: THREE.Plane[], p: THREE.Vector3): boolean {
  return planes.some((pl) => pl.distanceToPoint(p) < -1e-6);
}
