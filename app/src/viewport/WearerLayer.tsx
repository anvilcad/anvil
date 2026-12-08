import { useMemo, useRef } from 'react';
import * as THREE from 'three';
import { useThree, useFrame, type ThreeEvent } from '@react-three/fiber';
import { useMotion, type Pose } from '../state/motion';
import { useWearer, wearerPose, pullSegment, endPull, floorUnder, bodyBoxMm, type WearerSegment, type SuitPart } from '../state/wearer';
import { at, clearanceBand, CLEARANCE, type Band } from '../state/suit';
import { useHeatmap, heatShown, heatColors, currentScale } from '../state/heatmap';
import { wishCamera } from '../state/store';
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
      <FollowPelvis />
      <WearerFloor />
      {body.segments.map((s) => {
        const pose = wearerPose(s.id, live, rest);
        return s.mesh && pose ? <Segment key={s.id} seg={s} pose={pose} /> : null;
      })}
      {(body.suit ?? []).map((p) => { const pose = wearerPose(p.id, live, rest); return p.mesh && pose ? <SuitMesh key={p.id} part={p} pose={pose} /> : null; })}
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
  const heat = useHeat(seg.id, geom);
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
        <meshStandardMaterial key={heat ? 'heat' : 'skin'} vertexColors={heat} color={heat ? '#fff' : SKIN} roughness={0.7} metalness={0} emissive={grabbed ? palette.accent : '#000'} emissiveIntensity={grabbed ? 0.25 : 0} />
      </mesh>
    </group>
  );
}

/** During a run, move the camera (and its orbit target) by however far the pelvis moved in x, y: the user's view
 *  angle and distance stay theirs, the body stays in frame. Off with the panel's "Follow the body". */
function FollowPelvis() {
  const { camera, controls } = useThree() as any;
  const last = useRef<THREE.Vector3 | null>(null);
  useFrame(() => {
    const { run, live } = useMotion.getState();
    const p = live['wearer.pelvis'];
    if (!run || !p || !useWearer.getState().follow || !controls) {
      // the run is over and the body is back standing at the origin: bring the view back to it
      if (last.current && !run) { const b = useWearer.getState().body; const box = b && bodyBoxMm(b); if (box) wishCamera({ fitBox: box }); }
      last.current = null; return;
    }
    const now = new THREE.Vector3(p.pos[0] * M2MM, p.pos[1] * M2MM, 0);
    if (last.current) {
      const d = now.clone().sub(last.current);
      if (d.lengthSq() > 0) { camera.position.add(d); controls.target.add(d); controls.update?.(); }
    }
    last.current = now;
  });
  return null;
}

/** A body-sized floor (3 m, 100 mm squares) on z = 0 under the pelvis, snapped to its own lines. */
function WearerFloor() {
  const live = useMotion((s) => s.live['wearer.pelvis']);
  const rest = useWearer((w) => w.rest['wearer.pelvis']);
  const [x, y] = floorUnder((live ?? rest)?.pos);
  return (
    <gridHelper args={[3000, 30, palette.gridMajor, palette.grid]} position={[x, y, 0]} rotation={[Math.PI / 2, 0, 0]} raycast={() => null}
      onUpdate={(g) => { const m = g.material as THREE.Material; m.transparent = true; m.opacity = 0.35; }} />
  );
}

const SUIT = '#8fa3b8';
const BAND_COLOR: Record<Band, string> = { interference: '#e5484d', touching: '#f0c36a', clear: '#4fbf72' };
/** A suit part (motion ff3537b) at its pose, coloured by its clearance band at the cursor while a run streams it.
 *  Not pullable: motion's drag moves the body; the suit follows through its carriers. */
function SuitMesh({ part, pose }: { part: SuitPart; pose: Pose }) {
  const geom = useMemo(() => {
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.Float32BufferAttribute(part.mesh!.vertices.flat().map((x) => x * M2MM), 3));
    g.setIndex(part.mesh!.triangles.flat());
    g.computeVertexNormals();
    return g;
  }, [part.mesh]);
  const heat = useHeat(part.id, geom);
  const band = useMotion((s) => { const v = s.run && at(s.run.values[CLEARANCE + part.id.replace(/^suit\./, '')], s.run.t); return v === undefined || v === null ? null : clearanceBand(v); });
  return (
    <group position={pose.pos.map((x) => x * M2MM) as [number, number, number]} quaternion={toThreeQuat(pose.quat)}>
      <mesh geometry={geom} name={part.id} raycast={() => null}>
        <meshStandardMaterial key={heat ? 'heat' : 'band'} vertexColors={heat} color={heat ? '#fff' : band ? BAND_COLOR[band] : SUIT} roughness={0.45} metalness={0.2} side={THREE.DoubleSide} />
      </mesh>
    </group>
  );
}

/** This part's heat map colours while the map still describes the frame on screen; null otherwise (or if the vertex
 *  count does not match: a stale mesh from before motion's denser lofts). */
function useHeat(id: string, geom: THREE.BufferGeometry): boolean {
  const part = useHeatmap((h) => h.parts[id]);
  const h = useHeatmap((x) => x);
  const run = useMotion((s) => s.run);
  const on = !!part && heatShown(h, run) && part.values.length === geom.getAttribute('position').count;
  useMemo(() => {
    if (on) geom.setAttribute('color', new THREE.Float32BufferAttribute(heatColors(part!, currentScale(h)), 3));
    else if (geom.getAttribute('color')) geom.deleteAttribute('color');
  }, [on, part, geom, h.fit, h.parts]); // eslint-disable-line react-hooks/exhaustive-deps
  return on;
}
