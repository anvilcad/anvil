import { useMemo } from 'react';
import * as THREE from 'three';
import { modelBox } from '../state/view';

let hatch: THREE.CanvasTexture | null = null;
function hatchTexture(): THREE.CanvasTexture {
  if (hatch) return hatch;
  const c = document.createElement('canvas'); c.width = c.height = 32;
  const g = c.getContext('2d')!;
  g.fillStyle = '#ffffff'; g.fillRect(0, 0, 32, 32);
  g.strokeStyle = '#6d7580'; g.lineWidth = 4;
  for (const o of [-32, 0, 32]) { g.beginPath(); g.moveTo(o, 32); g.lineTo(o + 32, 0); g.stroke(); }
  hatch = new THREE.CanvasTexture(c);
  hatch.wrapS = hatch.wrapT = THREE.RepeatWrapping;
  hatch.colorSpace = THREE.SRGBColorSpace;
  return hatch;
}

/**
 * Closes a clipped solid with a hatched face on the cut plane (stencil method):
 * back faces add 1 and front faces subtract 1 wherever they survive the clip,
 * so the stencil is non-zero exactly where the plane passes through material.
 * Needs a stencil buffer (Canvas gl.stencil) and a closed mesh: sketch
 * profiles are excluded by the caller's draw range.
 */
export function SectionCap({ geometry, cut, others, color, order }: { geometry: THREE.BufferGeometry; cut: THREE.Plane; others: THREE.Plane[]; color: string; order: number }) {
  const all = useMemo(() => [cut, ...others], [cut, others]);
  const stencilMat = (side: THREE.Side, op: THREE.StencilOp) => new THREE.MeshBasicMaterial({
    side, clippingPlanes: all, colorWrite: false, depthWrite: false, depthTest: false,
    stencilWrite: true, stencilFunc: THREE.AlwaysStencilFunc, stencilFail: op, stencilZFail: op, stencilZPass: op,
  });
  const back = useMemo(() => stencilMat(THREE.BackSide, THREE.IncrementWrapStencilOp), [all]);
  const front = useMemo(() => stencilMat(THREE.FrontSide, THREE.DecrementWrapStencilOp), [all]);
  const { quat, pos, size } = useMemo(() => {
    const b = modelBox();
    const size = Math.max(10, b.isEmpty() ? 200 : b.getSize(new THREE.Vector3()).length() * 1.5);
    const n = cut.normal.clone().negate(); // section normal
    const quat = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 0, 1), n);
    const ctr = b.isEmpty() ? new THREE.Vector3() : b.getCenter(new THREE.Vector3());
    const pos = cut.projectPoint(ctr, new THREE.Vector3());
    return { quat, pos, size };
  }, [cut, geometry]);
  const capMat = useMemo(() => {
    const t = hatchTexture().clone();
    t.needsUpdate = true;
    t.repeat.set(36, 36); // stripe spacing follows the model size, so it reads as hatching at any zoom-to-fit
    return new THREE.MeshBasicMaterial({
      color, map: t, side: THREE.DoubleSide, clippingPlanes: others,
      stencilWrite: true, stencilRef: 0, stencilFunc: THREE.NotEqualStencilFunc,
      stencilFail: THREE.ReplaceStencilOp, stencilZFail: THREE.ReplaceStencilOp, stencilZPass: THREE.ReplaceStencilOp,
    });
  }, [color, size, others]);
  return (
    <>
      <mesh geometry={geometry} material={back} renderOrder={order} raycast={() => null} />
      <mesh geometry={geometry} material={front} renderOrder={order} raycast={() => null} />
      {/* ReplaceStencilOp with ref 0 resets the stencil it passes over, so the next part starts clean */}
      <mesh position={pos} quaternion={quat} material={capMat} renderOrder={order + 0.5} raycast={() => null}
        onAfterRender={(gl) => gl.clearStencil()}>
        <planeGeometry args={[size, size]} />
      </mesh>
    </>
  );
}
