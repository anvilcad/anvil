import { useEffect, useRef, Suspense } from 'react';
import { lazyPart } from '../lib/lazyPart';
import * as THREE from 'three';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { OrbitControls, GizmoHelper, GizmoViewport } from '@react-three/drei';
import { useStore, reportCamera, selectFace } from '../state/store';
import type { Vec3 } from '../rpc/types';
import { PartView } from './PartView';
import { SketchLayer } from './SketchLayer';
const ResultView = lazyPart(() => import('./ResultView').then((m) => ({ default: m.ResultView })), 'ResultView');
import { TransformGizmo } from './TransformGizmo';
import { EdgeLayer } from './EdgeLayer';
import { MeasureLayer } from './MeasureLayer';
import { PreviewGhost } from './PreviewGhost';
import { MarkupLayer } from './MarkupLayer';
import { useView } from '../state/view';
import { useMarkup } from '../state/markup';
import { useWorkspace } from '../state/workspace';
import { BcGlyphs } from './BcGlyphs';
import { AssemblyLayer } from './AssemblyLayer';
import { WearerLayer } from './WearerLayer';
import { useWearer } from '../state/wearer';
import { palette } from '../theme';
import { mark } from '../lib/timing';

THREE.Object3D.DEFAULT_UP.set(0, 0, 1); // CAD convention: Z up

export function Viewport() {
  return (
    <Canvas
      className="viewport"
      camera={{ position: [180, -220, 160], fov: 35, near: 0.5, far: 20000 }}
      gl={{ antialias: true, preserveDrawingBuffer: true }}
      dpr={[1, 2]}
      onCreated={({ gl }) => { gl.localClippingEnabled = true; mark('canvas-created'); }}
      onPointerMissed={(e) => { const st = useStore.getState(); if (e.button === 0 && !st.sketch && !st.hoverEdge) { void selectFace(null); useStore.setState({ edgeSel: null }); } }}
    >
      <Scene />
      <OrbitControls makeDefault enableDamping dampingFactor={0.12} zoomToCursor />
      <CameraRig />
      <GizmoHelper alignment="top-left" margin={[60, 132]}>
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
  const tool = useStore((s) => s.tool);
  const activePart = useStore((s) => s.activePart);
  const field = showResult && activeField ? fields[activeField] : null;
  // the Markup layer's eye hides the marks, except while marking (then you need to see them)
  const markupVisible = useView((v) => v.layers.markup.visible);
  const markTool = useMarkup((s) => !!s.tool);
  const inModel = useWorkspace((s) => s.active === 'model');
  const inAssembly = useWorkspace((s) => s.active === 'assembly');
  const hasWearer = useWearer((w) => !!w.body);
  const loadsVisible = useView((v) => v.layers.loads.visible);
  // the field's region is a part id or a region name; that part is drawn as the heatmap instead
  // a field's region is a part, a named region, or a list of either (multi-part domains, contract r15)
  const fieldParts = new Set<string>();
  if (field) {
    for (const r of Array.isArray(field.info.region) ? field.info.region : [field.info.region]) {
      if (project?.parts.some((p) => p.id === r)) fieldParts.add(r);
      else if (project?.regions[r]?.part) fieldParts.add(project.regions[r].part);
    }
  }
  const failed = !!result && (result.status !== 'ok' || result.checks.some((c) => c.status === 'fail'));
  return (
    <>
      <color attach="background" args={[palette.bgBottom]} />
      <hemisphereLight args={['#dfe6f0', '#2a2f37', 0.9]} />
      <directionalLight position={[200, -150, 300]} intensity={1.6} />
      <directionalLight position={[-250, 200, 80]} intensity={0.45} />
      {/* with a wearer the floor is body-sized and follows it (WearerLayer) */}
      {!(inAssembly && hasWearer) && <FloorGrid />}
      <FrameMarks />
      {/* Assembly draws placed instances instead of the model's parts (and no result overlay) */}
      {inAssembly && <WearerLayer />}
      {inAssembly ? <AssemblyLayer /> : Object.values(meshes).map((t) => <PartView key={t.part} tess={t} ghost={!!field && fieldParts.has(t.part)} />)}
      {field && !inAssembly && <Suspense fallback={null}><ResultView field={field} failed={failed} /></Suspense>}
      <SketchLayer />
      <EdgeLayer />
      <MeasureLayer />
      <PreviewGhost />
      {/* its pin labels are HTML over everything: off outside the Model workspace */}
      {inModel && (markupVisible || markTool) && <MarkupLayer />}
      {inModel && loadsVisible && <BcGlyphs />}
      {tool === 'move' && activePart && meshes[activePart] && !field && <TransformGizmo part={activePart} />}
    </>
  );
}

/** first-frame: the canvas drew once; model-frame: it drew with at least one part in it */
function FrameMarks() {
  const n = useStore((s) => Object.keys(s.meshes).length);
  useFrame(() => { mark('first-frame'); if (n > 0) mark('model-frame'); });
  return null;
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
  // The last fit stays live until the user moves the camera: if the panels
  // change size afterwards (results row appears), the fit is redone.
  const lastFit = useRef<{ box: [Vec3, Vec3]; insets: string } | null>(null);
  useEffect(() => {
    if (!controls) return;
    const h = () => { lastFit.current = null; };
    controls.addEventListener('start', h);
    return () => controls.removeEventListener('start', h);
  }, [controls]);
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
      const f = fitPose(wish.fitBox, wish.dir ? new THREE.Vector3(...wish.dir) : fromP.clone().sub(fromT), camera, size.width, size.height);
      toT = f.target; toP = f.position;
      lastFit.current = { box: wish.fitBox, insets: insetsKey(size.width, size.height) };
    } else lastFit.current = null;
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
      const lf = lastFit.current;
      if (lf && !anim.current && controls && lf.insets !== insetsKey(size.width, size.height)) {
        const f = fitPose(lf.box, camera.position.clone().sub(controls.target), camera, size.width, size.height);
        anim.current = { fromP: camera.position.clone(), toP: f.position, fromT: controls.target.clone(), toT: f.target, fromU: camera.up.clone(), toU: camera.up.clone(), t: 0 };
        lf.insets = insetsKey(size.width, size.height);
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

function insetsKey(W: number, H: number) { const { ox, oy } = panelInsets(W, H); return `${W}x${H}:${ox},${oy}`; }

/**
 * Camera pose that shows the whole box inside the area the panels leave free,
 * with a 12% margin, looking from the current direction. The bounding sphere
 * must fit both the free height and the free width (the narrower one wins).
 */
function fitPose(fitBox: [Vec3, Vec3], viewDir: THREE.Vector3, camera: THREE.PerspectiveCamera, W: number, H: number) {
  const box = new THREE.Box3(new THREE.Vector3(...fitBox[0]), new THREE.Vector3(...fitBox[1]));
  const sphere = box.getBoundingSphere(new THREE.Sphere());
  const r = Math.max(sphere.radius, 2);
  const { ox, oy } = panelInsets(W, H);
  const fy = Math.max(H - 2 * oy, 120) / H, fx = Math.max(W - 2 * ox, 160) / W;
  const tanV = Math.tan(THREE.MathUtils.degToRad(camera.fov / 2));
  const tanFree = Math.min(tanV * fy, tanV * (W / H) * fx);
  const dist = (r * 1.12) / Math.sin(Math.atan(tanFree));
  const dir = viewDir.lengthSq() > 0 ? viewDir.clone().normalize() : new THREE.Vector3(1, -1.2, 0.9).normalize();
  return { target: sphere.center.clone(), position: sphere.center.clone().addScaledVector(dir, dist) };
}

/** Half the space the floating panels take on the right and bottom, in CSS px. */
function panelInsets(W: number, H: number) {
  const sheet = document.querySelector('.sheet')?.getBoundingClientRect();
  const bottom = document.querySelector('.results')?.getBoundingClientRect() ?? document.querySelector('.ask')?.getBoundingClientRect();
  const right = sheet ? W - sheet.left : 0;
  const below = bottom ? H - bottom.top : 0;
  return { ox: Math.round(right / 2), oy: Math.round(below / 2) };
}
