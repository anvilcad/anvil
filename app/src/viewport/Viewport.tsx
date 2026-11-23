import { useEffect, useRef } from 'react';
import * as THREE from 'three';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { OrbitControls, GizmoHelper, GizmoViewport } from '@react-three/drei';
import { useStore, reportCamera, selectFace } from '../state/store';
import { PartView } from './PartView';
import { SketchLayer } from './SketchLayer';
import { ResultView } from './ResultView';
import { palette } from '../theme';

THREE.Object3D.DEFAULT_UP.set(0, 0, 1); // CAD convention: Z up

export function Viewport() {
  return (
    <Canvas
      className="viewport"
      camera={{ position: [180, -220, 160], fov: 35, near: 0.5, far: 20000 }}
      gl={{ antialias: true, preserveDrawingBuffer: true }}
      dpr={[1, 2]}
      onPointerMissed={(e) => { if (e.button === 0 && !useStore.getState().sketch) void selectFace(null); }}
    >
      <Scene />
      <OrbitControls makeDefault enableDamping dampingFactor={0.12} zoomToCursor />
      <CameraRig />
      <GizmoHelper alignment="top-left" margin={[72, 92]}>
        <GizmoViewport axisColors={['#e5484d', '#3fb950', '#3c7bff']} labelColor="#dde2e8" axisHeadScale={0.9} hideNegativeAxes />
      </GizmoHelper>
    </Canvas>
  );
}

function Scene() {
  const meshes = useStore((s) => s.meshes);
  const project = useStore((s) => s.project);
  const result = useStore((s) => s.result);
  const fields = useStore((s) => s.fields);
  const activeField = useStore((s) => s.activeField);
  const showResult = useStore((s) => s.showResult);
  const field = showResult && activeField ? fields[activeField] : null;
  // the field's region is a part id or a region name; that part is drawn as the heatmap instead
  const fieldPart = field ? (project?.parts.some((p) => p.id === field.info.region) ? field.info.region : project?.regions[field.info.region]?.part) : null;
  const failed = !!result && (result.status !== 'ok' || result.checks.some((c) => c.status === 'fail'));
  return (
    <>
      <color attach="background" args={[palette.bgBottom]} />
      <hemisphereLight args={['#dfe6f0', '#2a2f37', 0.9]} />
      <directionalLight position={[200, -150, 300]} intensity={1.6} />
      <directionalLight position={[-250, 200, 80]} intensity={0.45} />
      <FloorGrid />
      {Object.values(meshes).map((t) => <PartView key={t.part} tess={t} ghost={!!field && t.part === fieldPart} />)}
      {field && <ResultView field={field} failed={failed} />}
      <SketchLayer />
    </>
  );
}

function FloorGrid() {
  const g = useRef<THREE.GridHelper>(null);
  useEffect(() => { if (g.current) { g.current.rotation.x = Math.PI / 2; (g.current.material as THREE.Material).transparent = true; (g.current.material as THREE.Material).opacity = 0.35; } }, []);
  return <gridHelper ref={g} args={[600, 60, palette.gridMajor, palette.grid]} raycast={() => null} />;
}

// Applies camera wishes (fit, ui.camera from agents, sketch alignment) with a
// short ease, and reports the camera back for ui.report.
function CameraRig() {
  const wish = useStore((s) => s.cameraWish);
  const sketching = useStore((s) => !!s.sketch);
  const { camera, controls, size } = useThree() as any;
  const anim = useRef<{ fromP: THREE.Vector3; toP: THREE.Vector3; fromT: THREE.Vector3; toT: THREE.Vector3; fromU: THREE.Vector3; toU: THREE.Vector3; t: number } | null>(null);

  useEffect(() => {
    if (!controls) return;
    controls.enableRotate = !sketching;
    controls.mouseButtons = sketching
      ? { LEFT: -1, MIDDLE: THREE.MOUSE.PAN, RIGHT: THREE.MOUSE.PAN }
      : { LEFT: THREE.MOUSE.ROTATE, MIDDLE: THREE.MOUSE.DOLLY, RIGHT: THREE.MOUSE.PAN };
    if (!sketching) anim.current = { fromP: camera.position.clone(), toP: camera.position.clone(), fromT: controls.target.clone(), toT: controls.target.clone(), fromU: camera.up.clone(), toU: new THREE.Vector3(0, 0, 1), t: 0 };
  }, [sketching, controls, camera]);

  useEffect(() => {
    if (!wish || !controls) return;
    const fromP = camera.position.clone(), fromT = controls.target.clone();
    let toT = wish.target ? new THREE.Vector3(...wish.target) : fromT.clone();
    let toP = wish.position ? new THREE.Vector3(...wish.position) : fromP.clone();
    if (wish.fitBox) {
      const box = new THREE.Box3(new THREE.Vector3(...wish.fitBox[0]), new THREE.Vector3(...wish.fitBox[1]));
      const sphere = box.getBoundingSphere(new THREE.Sphere());
      const dir = fromP.clone().sub(fromT).normalize();
      const r = Math.max(sphere.radius, 5);
      // the free area is smaller than the canvas; back off by the tighter ratio
      const { ox, oy } = panelInsets(size.width, size.height), W = size.width, H = size.height;
      const shrink = Math.max(W / Math.max(W - 2 * ox, 200), H / Math.max(H - 2 * oy, 200));
      const dist = r / Math.sin(THREE.MathUtils.degToRad(camera.fov / 2)) * 1.15 * shrink;
      toT = sphere.center.clone();
      toP = toT.clone().addScaledVector(dir, dist);
    }
    const toU = wish.up ? new THREE.Vector3(...wish.up) : camera.up.clone();
    anim.current = { fromP, toP, fromT, toT, fromU: camera.up.clone(), toU, t: 0 };
  }, [wish?.seq, !!controls]);

  const lastReport = useRef('');
  const frameNo = useRef(0);
  useFrame((_, dt) => {
    // Frame the model into the area the floating panels leave free: shift the
    // projection centre left by half the sheet width and up by half the
    // bottom stack, so "fit" and orbit pivot sit in the visible middle.
    if (frameNo.current++ % 20 === 0) {
      const { ox, oy } = panelInsets(size.width, size.height);
      const v = camera.view;
      if (!v || v.offsetX !== ox || v.offsetY !== oy || v.fullWidth !== size.width || v.fullHeight !== size.height) {
        camera.setViewOffset(size.width, size.height, ox, oy, size.width, size.height);
      }
    }
    const a = anim.current;
    if (a && controls) {
      a.t = Math.min(1, a.t + dt / 0.45);
      const k = 1 - Math.pow(1 - a.t, 3); // ease-out
      camera.position.lerpVectors(a.fromP, a.toP, k);
      controls.target.lerpVectors(a.fromT, a.toT, k);
      camera.up.lerpVectors(a.fromU, a.toU, k).normalize();
      camera.lookAt(controls.target);
      controls.update();
      if (a.t >= 1) anim.current = null;
    }
    if (controls) {
      const key = `${camera.position.toArray().map((x: number) => x.toFixed(1))}|${controls.target.toArray().map((x: number) => x.toFixed(1))}`;
      if (key !== lastReport.current) { lastReport.current = key; reportCamera(camera.position.toArray(), controls.target.toArray()); }
    }
  });
  return null;
}

/** Half the space the floating panels take on the right and bottom, in CSS px. */
function panelInsets(W: number, H: number) {
  const sheet = document.querySelector('.sheet')?.getBoundingClientRect();
  const bottom = document.querySelector('.results')?.getBoundingClientRect() ?? document.querySelector('.ask')?.getBoundingClientRect();
  const right = sheet ? W - sheet.left : 0;
  const below = bottom ? H - bottom.top : 0;
  return { ox: Math.round(right / 2), oy: Math.round(below / 2) };
}
