import { useMemo } from 'react';
import * as THREE from 'three';
import { useStore } from '../state/store';
import { partGeometry, edgeGeometry } from './meshes';
import { palette } from '../theme';

/** The engine's preview of a part with a pending feature (contract r23), drawn as a translucent accent solid. */
export function PreviewGhost() {
  const pv = useStore((s) => s.preview);
  const geom = useMemo(() => (pv.tess ? partGeometry(pv.tess) : null), [pv.tess]);
  const edges = useMemo(() => (pv.tess ? edgeGeometry(pv.tess) : null), [pv.tess]);
  if (!geom || !edges) return null;
  return (
    <group>
      <mesh geometry={geom} raycast={() => null} renderOrder={4}>
        <meshStandardMaterial color={palette.accent} transparent opacity={0.35} depthWrite={false} side={THREE.DoubleSide} />
      </mesh>
      <lineSegments geometry={edges} raycast={() => null} renderOrder={5}>
        <lineBasicMaterial color={palette.hover} transparent opacity={0.9} />
      </lineSegments>
    </group>
  );
}
