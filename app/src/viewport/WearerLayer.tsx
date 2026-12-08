import { useMemo, useRef } from 'react';
import * as THREE from 'three';
import { useThree, type ThreeEvent } from '@react-three/fiber';
import { useMotion, type Pose } from '../state/motion';
import { useWearer, wearerPose, pullSegment, endPull, type WearerSegment } from '../state/wearer';
import { useHandleDrag } from './AssemblyLayer';
import { M2MM } from './meshes';
import { palette } from '../theme';

// The wearer's body (CR-motion-4 5.1): each segment's loft at its pose, from a run's frames, a pull, or standing.
// Grab any point of a segment and pull: motion moves the body within its joint limits (`drag` on wearer.<segment>).
const SKIN = '#c9a38a';
const toThreeQuat = (q: Pose['quat']) => new THREE.Quaternion(q[1], q[2], q[3], q[0]);

export function WearerLayer() {
  const body = useWearer((w) => w.body);
  const rest = useWearer((w) => w.rest);
  const live = useMotion((s) => s.live);
  const { camera, gl } = useThree();
  // dev/test handle (live checks): a world point in metres to client pixels, so a harness can grab a limb
  const w = window as any;
  w.__anvil = { ...w.__anvil, wearerToScreen: (p: [number, number, number]) => {
    const v = new THREE.Vector3(...p).multiplyScalar(M2MM).project(camera); const r = gl.domElement.getBoundingClientRect();
    return [r.left + ((v.x + 1) / 2) * r.width, r.top + ((1 - v.y) / 2) * r.height];
  } };
  if (!body) return null;
  return (
    <group>
      {body.segments.map((s) => {
        const pose = wearerPose(s.id, live, rest);
        return s.mesh && pose ? <Segment key={s.id} seg={s} pose={pose} /> : null;
      })}
    </group>
  );
}

/** A pull acts on the session's body with no run, or on a paused run's own state at the frame on screen when motion
 *  ships "wearer.grab_paused" (0adca61). A running or finished run's frames own the poses. */
export const canPull = (run: { state: string } | null, features: string[] = []) => !run || (run.state === 'paused' && features.includes('wearer.grab_paused'));

function Segment({ seg, pose }: { seg: WearerSegment; pose: Pose }) {
  const geom = useMemo(() => {
    const g = new THREE.BufferGeometry();
    const m = seg.mesh!;
    g.setAttribute('position', new THREE.Float32BufferAttribute(m.vertices.flat().map((x) => x * M2MM), 3));
    g.setIndex(m.triangles.flat());
    g.computeVertexNormals();
    return g;
  }, [seg.mesh]);
  const grabbed = useWearer((w) => w.grabbed === seg.id);
  const { camera } = useThree();
  const start = useRef<{ grab: [number, number, number] } | null>(null);
  const begin = useHandleDrag((hit) => {
    if (start.current) pullSegment({ instance: seg.id, runId: useMotion.getState().run?.state === 'paused' ? useMotion.getState().run!.id : undefined, grab: start.current.grab, to: hit.clone().divideScalar(M2MM).toArray() as [number, number, number] });
  }, () => { start.current = null; endPull(); });
  const down = (e: ThreeEvent<PointerEvent>) => {
    const m = useMotion.getState();
    if (e.button !== 0 || !canPull(m.run, m.features)) return;
    // the grab point in the segment frame (metres): where the pointer met the skin, with the pose taken off
    const p = e.point.clone().divideScalar(M2MM).sub(new THREE.Vector3(...pose.pos)).applyQuaternion(toThreeQuat(pose.quat).invert());
    start.current = { grab: p.toArray() as [number, number, number] };
    useWearer.setState({ grabbed: seg.id });
    // pull in the plane facing the camera through the grabbed point
    begin(e, new THREE.Plane().setFromNormalAndCoplanarPoint(camera.getWorldDirection(new THREE.Vector3()), e.point.clone()));
  };
  return (
    <group position={pose.pos.map((x) => x * M2MM) as [number, number, number]} quaternion={toThreeQuat(pose.quat)}>
      <mesh geometry={geom} onPointerDown={down} name={seg.id} userData={{ wearer: seg.id }}>
        <meshStandardMaterial color={SKIN} roughness={0.7} metalness={0} emissive={grabbed ? palette.accent : '#000'} emissiveIntensity={grabbed ? 0.25 : 0} />
      </mesh>
    </group>
  );
}
