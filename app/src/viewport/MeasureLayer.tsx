import * as THREE from 'three';
import { Line } from '@react-three/drei';
import { useStore } from '../state/store';
import { palette } from '../theme';

/** Markers on the picked points and a dashed line between them. Readout is in the App overlay. */
export function MeasureLayer() {
  const m = useStore((s) => s.measure);
  const tool = useStore((s) => s.tool);
  if (tool !== 'measure' || !m?.picks.length) return null;
  const pts = m.picks.map((p) => new THREE.Vector3(...p.point));
  return (
    <group>
      {pts.map((p, i) => (
        <mesh key={i} position={p} raycast={() => null} renderOrder={9}>
          <sphereGeometry args={[0.8, 12, 12]} />
          <meshBasicMaterial color={palette.warn} depthTest={false} />
        </mesh>
      ))}
      {pts.length === 2 && <Line points={pts} color={palette.warn} lineWidth={2} dashed dashSize={2} gapSize={1.5} depthTest={false} renderOrder={9} />}
    </group>
  );
}
