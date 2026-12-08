import { useMemo, useRef } from 'react';
import * as THREE from 'three';
import { useThree, type ThreeEvent } from '@react-three/fiber';
import { useStore } from '../state/store';
import { colorOf } from '../state/view';
import { useMotion, useClearance, movingOf, previewPlace, dragTo, commitLive, type Pose, type Freedom, type Instance } from '../state/motion';
import { partGeometry, edgeGeometry, M2MM } from './meshes';
import { palette } from '../theme';

// The Assembly workspace's 3D content: every instance at its pose, the snap ghost, and the handles of the selected
// instance. Handles come from the motion service: "it moves like this" (seat freedoms), or free arrows that preview a
// placement when the instance sits on nothing. Nothing here decides physics.
const toThreeQuat = (q: Pose['quat']) => new THREE.Quaternion(q[1], q[2], q[3], q[0]);
const fromThreeQuat = (q: THREE.Quaternion): Pose['quat'] => [q.w, q.x, q.y, q.z];

export function AssemblyLayer() {
  const asm = useMotion((s) => s.assembly);
  const live = useMotion((s) => s.live);
  const ghost = useMotion((s) => s.ghost);
  const selected = useMotion((s) => s.selected);
  const seats = useMotion((s) => s.seats);
  const meshes = useStore((s) => s.meshes);
  if (!asm) return null;
  const poseOf = (i: Instance) => live[i.id] ?? i.pose;
  const sel = asm.instances.find((i) => i.id === selected);
  // a seat's b is the moving part, a the one nearer ground (CONTRACT 51)
  const freedoms = sel ? seats.filter((s) => movingOf(s) === sel.id).flatMap((s) => s.freedoms) : [];
  return (
    <group>
      {asm.instances.map((i) => meshes[i.part] && <InstanceMesh key={i.id} inst={i} pose={poseOf(i)} selected={i.id === selected} />)}
      {ghost && meshes[asm.instances.find((i) => i.id === ghost.instance)?.part ?? ''] && (
        <InstanceMesh inst={asm.instances.find((i) => i.id === ghost.instance)!} pose={ghost.pose} ghost />
      )}
      <ClearanceMarker />
      {sel && !sel.grounded && (freedoms.length
        ? freedoms.map((f, k) => <FreedomHandle key={k} inst={sel} pose={poseOf(sel)} f={f} />)
        : <FreeMove inst={sel} pose={poseOf(sel)} />)}
    </group>
  );
}

function InstanceMesh({ inst, pose, selected, ghost }: { inst: Instance; pose: Pose; selected?: boolean; ghost?: boolean }) {
  const tess = useStore((s) => s.meshes[inst.part]);
  const geom = useMemo(() => partGeometry(tess), [tess]);
  const edges = useMemo(() => edgeGeometry(tess), [tess]);
  const color = colorOf(inst.part);
  return (
    <group position={pose.pos.map((x) => x * M2MM) as [number, number, number]} quaternion={toThreeQuat(pose.quat)}>
      <mesh geometry={geom} raycast={ghost ? () => null : undefined}
        onClick={(e) => { if (ghost || e.delta > 4) return; e.stopPropagation(); useMotion.setState({ selected: inst.id }); }}>
        <meshStandardMaterial color={ghost ? palette.accent : color} transparent={!!ghost} opacity={ghost ? 0.35 : 1} depthWrite={!ghost} roughness={0.55} metalness={0.1} emissive={selected ? palette.accent : '#000'} emissiveIntensity={selected ? 0.18 : 0} />
      </mesh>
      {!ghost && <lineSegments geometry={edges} raycast={() => null}><lineBasicMaterial color={palette.edge} transparent opacity={0.7} /></lineSegments>}
    </group>
  );
}

/** Pointer drag on a handle: projects the pointer onto `plane` and reports the hit each move; restores orbit controls. */
export function useHandleDrag(onMove: (hit: THREE.Vector3, start: THREE.Vector3) => void, onEnd: () => void) {
  const { camera, gl, controls } = useThree() as any;
  const ray = useRef(new THREE.Raycaster());
  return (e: ThreeEvent<PointerEvent>, plane: THREE.Plane) => {
    e.stopPropagation();
    const start = new THREE.Vector3();
    if (!e.ray.intersectPlane(plane, start)) return;
    if (controls) controls.enabled = false;
    const rect = gl.domElement.getBoundingClientRect();
    const move = (ev: PointerEvent) => {
      const ndc = new THREE.Vector2(((ev.clientX - rect.left) / rect.width) * 2 - 1, -((ev.clientY - rect.top) / rect.height) * 2 + 1);
      ray.current.setFromCamera(ndc, camera);
      const hit = new THREE.Vector3();
      if (ray.current.ray.intersectPlane(plane, hit)) onMove(hit, start);
    };
    const up = () => { window.removeEventListener('pointermove', move); window.removeEventListener('pointerup', up); if (controls) controls.enabled = true; onEnd(); };
    window.addEventListener('pointermove', move); window.addEventListener('pointerup', up);
  };
}

/** A seat freedom: a ring to turn about the axis, or an arrow to slide along it. Moves go through `drag`. */
function FreedomHandle({ inst, pose, f }: { inst: Instance; pose: Pose; f: Freedom }) {
  const { camera } = useThree();
  const axis = new THREE.Vector3(...f.axis).normalize();
  const origin = new THREE.Vector3(...f.origin).multiplyScalar(M2MM);
  const tess = useStore((s) => s.meshes[inst.part]);
  const r = tess?.bbox ? Math.max(...[0, 1, 2].map((j) => (tess.bbox![1][j] - tess.bbox![0][j]) * M2MM)) * 0.7 : 30;
  const start = useRef(pose);
  const begin = useHandleDrag((hit, s0) => {
    const p0 = start.current;
    // the grab point: where the user pressed, in the instance frame (metres)
    const inv = toThreeQuat(p0.quat).invert();
    const grab = s0.clone().divideScalar(M2MM).sub(new THREE.Vector3(...p0.pos)).applyQuaternion(inv).toArray() as [number, number, number];
    if (f.kind === 'rot') {
      const a = s0.clone().sub(origin).projectOnPlane(axis), b = hit.clone().sub(origin).projectOnPlane(axis);
      const ang = Math.atan2(a.clone().cross(b).dot(axis), a.dot(b));
      const q = new THREE.Quaternion().setFromAxisAngle(axis, ang);
      const to = s0.clone().sub(origin).applyQuaternion(q).add(origin).divideScalar(M2MM);
      dragTo({ instance: inst.id, grab, target_pose: { pos: to.toArray() as Pose['pos'], quat: fromThreeQuat(q.multiply(toThreeQuat(p0.quat))) } });
    } else {
      const d = hit.clone().sub(s0).dot(axis);
      const to = s0.clone().addScaledVector(axis, d).divideScalar(M2MM);
      dragTo({ instance: inst.id, grab, target_pose: { pos: to.toArray() as Pose['pos'], quat: p0.quat } });
    }
  }, () => void commitLive());
  const down = (e: ThreeEvent<PointerEvent>) => {
    start.current = pose;
    const plane = f.kind === 'rot'
      ? new THREE.Plane().setFromNormalAndCoplanarPoint(axis, origin)
      : new THREE.Plane().setFromNormalAndCoplanarPoint(axis.clone().cross(axis.clone().cross(camera.getWorldDirection(new THREE.Vector3()))).normalize(), origin);
    begin(e, plane);
  };
  const q = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 0, 1), axis);
  if (f.kind === 'rot') {
    return (
      <mesh position={origin} quaternion={q} onPointerDown={down} renderOrder={8}>
        <torusGeometry args={[r, r * 0.04, 8, 64]} />
        <meshBasicMaterial color={palette.accent} transparent opacity={0.8} depthTest={false} />
      </mesh>
    );
  }
  const qy = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), axis);
  return (
    <group position={origin}>
      {[1, -1].map((sgn) => (
        <mesh key={sgn} position={axis.clone().multiplyScalar(sgn * r).toArray()} quaternion={sgn > 0 ? qy : qy.clone().multiply(new THREE.Quaternion().setFromAxisAngle(new THREE.Vector3(1, 0, 0), Math.PI))} onPointerDown={down} renderOrder={8}>
          <coneGeometry args={[r * 0.08, r * 0.22, 12]} />
          <meshBasicMaterial color={palette.accent} depthTest={false} />
        </mesh>
      ))}
    </group>
  );
}

/** An instance that sits on nothing: three arrows move it freely; each move asks motion where it would snap. */
function FreeMove({ inst, pose }: { inst: Instance; pose: Pose }) {
  const { camera } = useThree();
  const tess = useStore((s) => s.meshes[inst.part]);
  const r = tess?.bbox ? Math.max(...[0, 1, 2].map((j) => (tess.bbox![1][j] - tess.bbox![0][j]) * M2MM)) * 0.6 : 30;
  const at = new THREE.Vector3(...pose.pos).multiplyScalar(M2MM);
  const start = useRef(pose);
  const axisRef = useRef(new THREE.Vector3(1, 0, 0));
  const begin = useHandleDrag((hit, s0) => {
    const d = hit.clone().sub(s0).dot(axisRef.current) / M2MM;
    const pos = new THREE.Vector3(...start.current.pos).addScaledVector(axisRef.current, d);
    previewPlace({ instance: inst.id, pose: { pos: pos.toArray() as Pose['pos'], quat: start.current.quat } });
  }, () => void commitLive());
  return (
    <group position={at}>
      {([[1, 0, 0, '#e5484d'], [0, 1, 0, '#3fb950'], [0, 0, 1, '#3c7bff']] as [number, number, number, string][]).map(([x, y, z, c]) => {
        const ax = new THREE.Vector3(x, y, z);
        const q = new THREE.Quaternion().setFromUnitVectors(new THREE.Vector3(0, 1, 0), ax);
        const down = (e: ThreeEvent<PointerEvent>) => {
          start.current = pose; axisRef.current = ax;
          const n = ax.clone().cross(ax.clone().cross(camera.getWorldDirection(new THREE.Vector3()))).normalize();
          begin(e, new THREE.Plane().setFromNormalAndCoplanarPoint(n, at));
        };
        return (
          <group key={c} quaternion={q}>
            <mesh position={[0, r / 2, 0]} onPointerDown={down} renderOrder={8}><cylinderGeometry args={[r * 0.02, r * 0.02, r, 8]} /><meshBasicMaterial color={c} depthTest={false} /></mesh>
            <mesh position={[0, r, 0]} onPointerDown={down} renderOrder={8}><coneGeometry args={[r * 0.07, r * 0.18, 12]} /><meshBasicMaterial color={c} depthTest={false} /></mesh>
          </group>
        );
      })}
    </group>
  );
}

/** The first contact (red) or the closest approach (amber) from the last clearance check. */
function ClearanceMarker() {
  const mark = useClearance((c) => c.mark);
  if (!mark) return null;
  return (
    <mesh position={mark.at_mm} renderOrder={9} raycast={() => null}>
      <sphereGeometry args={[2.5, 16, 12]} />
      <meshBasicMaterial color={mark.touching ? '#e5484d' : '#ffc850'} depthTest={false} transparent opacity={0.9} />
    </mesh>
  );
}
