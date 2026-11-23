import { useEffect, useMemo } from 'react';
import * as THREE from 'three';
import { Html } from '@react-three/drei';
import { useFrame, type ThreeEvent } from '@react-three/fiber';
import { useStore, addProbe, removeProbe, type LoadedField, type Probe } from '../state/store';
import { stepScalars, type FieldBlob } from '../lib/fieldBlob';
import { viridis } from '../lib/colormap';
import { fmtNum, fmtUnit } from '../lib/format';
import { M2MM } from './meshes';
import { useClipPlanes, isClipped } from './clip';
import { lengthFactor, probeValue, autoDeformScale } from './resultMath';
export { probeValue, autoDeformScale, lengthFactor } from './resultMath';

// Heatmap shader: viridis (same polynomial as lib/colormap.ts) with simple
// lambert shading. A result with failed checks gets red diagonal hatching in
// screen space, so it can never be read as a clean result. Clipping chunks
// are included so the section plane cuts it like the parts.
const vert = /* glsl */ `
  #include <clipping_planes_pars_vertex>
  attribute float aValue;
  varying float vValue;
  varying vec3 vNormal;
  void main() {
    vValue = aValue;
    vNormal = normalize(normalMatrix * normal);
    vec4 mvPosition = modelViewMatrix * vec4(position, 1.0);
    gl_Position = projectionMatrix * mvPosition;
    #include <clipping_planes_vertex>
  }`;
const frag = /* glsl */ `
  #include <clipping_planes_pars_fragment>
  uniform float uMin, uMax, uFailed, uFlat, uCyclic;
  varying float vValue;
  varying vec3 vNormal;
  vec3 viridis(float t) {
    const vec3 c0 = vec3(0.2777273272234177, 0.005407344544966578, 0.3340998053353061);
    const vec3 c1 = vec3(0.1050930431085774, 1.404613529898575, 1.384590162594685);
    const vec3 c2 = vec3(-0.3308618287255563, 0.214847559468213, 0.09509516302823659);
    const vec3 c3 = vec3(-4.634230498983486, -5.799100973351585, -19.33244095627987);
    const vec3 c4 = vec3(6.228269936347081, 14.17993336680509, 56.69055260068105);
    const vec3 c5 = vec3(4.776384997670288, -13.74514537774601, -65.35303263337234);
    const vec3 c6 = vec3(-5.435455855934631, 4.645852612178535, 26.3124352495832);
    return c0+t*(c1+t*(c2+t*(c3+t*(c4+t*(c5+t*c6)))));
  }
  void main() {
    #include <clipping_planes_fragment>
    float t = clamp((vValue - uMin) / max(uMax - uMin, 1e-12), 0.0, 1.0);
    // phase wraps: a cyclic map (lib/colormap.ts cyclic) so -180 and +180 deg share a colour
    vec3 col = uCyclic > 0.5 ? 0.55 + 0.35 * cos(6.2831853 * t - vec3(0.0, 2.094, -2.094)) : viridis(t);
    float l = uFlat > 0.5 ? 1.0 : 0.55 + 0.45 * abs(dot(normalize(vNormal), normalize(vec3(0.3, 0.5, 0.8))));
    col *= l;
    if (uFailed > 0.5) {
      float s = mod(gl_FragCoord.x + gl_FragCoord.y, 18.0);
      if (s < 5.0) col = mix(col, vec3(0.898, 0.282, 0.302), 0.85);
    }
    gl_FragColor = vec4(col, 1.0);
  }`;

function heatMaterial(flat = false) {
  return new THREE.ShaderMaterial({
    vertexShader: vert, fragmentShader: frag, clipping: true, side: flat ? THREE.DoubleSide : THREE.FrontSide,
    uniforms: { uMin: { value: 0 }, uMax: { value: 1 }, uFailed: { value: 0 }, uFlat: { value: flat ? 1 : 0 }, uCyclic: { value: 0 } },
  });
}


/** Positions in mm, optionally deformed by scale * u (components:3). `deform` already includes the unit factor. */
function positionsAt(blob: FieldBlob, step: number, deform: number): Float32Array {
  const pos = new Float32Array(blob.positions.length);
  for (let i = 0; i < pos.length; i++) pos[i] = blob.positions[i] * M2MM;
  if (deform && blob.components === 3) {
    const base = Math.max(0, Math.min(blob.timeSteps - 1, step)) * blob.vertexCount * 3;
    for (let i = 0; i < pos.length; i++) pos[i] += blob.values[base + i] * deform * M2MM;
  }
  return pos;
}

function useHeatGeometry(blob: FieldBlob, step: number, deform: number, animating = false) {
  const geom = useMemo(() => {
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(positionsAt(blob, 0, 0), 3));
    g.setIndex(new THREE.BufferAttribute(blob.indices, 1));
    g.setAttribute('aValue', new THREE.BufferAttribute(new Float32Array(blob.vertexCount), 1));
    g.computeVertexNormals();
    return g;
  }, [blob]);
  useMemo(() => {
    const a = geom.getAttribute('aValue') as THREE.BufferAttribute;
    (a.array as Float32Array).set(stepScalars(blob, step));
    a.needsUpdate = true;
    if (blob.components === 3) {
      const p = geom.getAttribute('position') as THREE.BufferAttribute;
      (p.array as Float32Array).set(positionsAt(blob, step, deform));
      p.needsUpdate = true;
      geom.computeVertexNormals();
      geom.computeBoundingSphere();
    }
  }, [geom, blob, step, deform, animating]); // animating: put the resting pose back when the animation stops
  return geom;
}

function onProbeClick(field: string, source: Probe['source'], clip: THREE.Plane[] = []) {
  return (e: ThreeEvent<MouseEvent>) => {
    if (e.delta > 4 || !e.face) return;
    if (isClipped(clip, e.point)) return; // falls through to the section cut behind it
    e.stopPropagation();
    const g = (e.object as THREE.Mesh).geometry;
    const pa = g.getAttribute('position') as THREE.BufferAttribute;
    const tri: [number, number, number] = [e.face.a, e.face.b, e.face.c];
    const [A, B, C] = tri.map((i) => new THREE.Vector3().fromBufferAttribute(pa, i));
    const bc = new THREE.Triangle(A, B, C).getBarycoord(e.point, new THREE.Vector3());
    if (!bc) return;
    addProbe({ field, source, tri, w: [bc.x, bc.y, bc.z], pos: e.point.toArray() as Probe['pos'] });
  };
}

export function ResultView({ field, failed }: { field: LoadedField; failed: boolean }) {
  const timeIndex = useStore((s) => s.timeIndex);
  const vv = useStore((s) => s.vectorView);
  const probes = useStore((s) => s.probes);
  const sectionBlob = useStore((s) => s.sectionBlob);
  const sketching = useStore((s) => !!s.sketch);
  const clip = useClipPlanes();
  const { blob, info } = field;
  const deform = vv.deform ? vv.scale * lengthFactor(info.unit) : 0;
  const animating = !!vv.animate && info.axis === 'modes' && blob.components === 3;
  const geom = useHeatGeometry(blob, timeIndex, deform, animating);
  // a mode shape has no physical amplitude (mass-normalised, r32): oscillate it at a size that reads, 5% of the part unless the user set one
  const amp = useMemo(() => (animating ? (vv.scale || autoDeformScale(blob, info.unit)) * lengthFactor(info.unit) : 0), [animating, vv.scale, blob, info.unit]);
  useFrame(({ clock }) => {
    if (!animating) return;
    const p = geom.getAttribute('position') as THREE.BufferAttribute;
    const arr = p.array as Float32Array;
    const k = amp * Math.sin((clock.getElapsedTime() * 2 * Math.PI) / 1.6) * M2MM;
    const base = Math.max(0, Math.min(blob.timeSteps - 1, timeIndex)) * blob.vertexCount * 3;
    for (let i = 0; i < arr.length; i++) arr[i] = blob.positions[i] * M2MM + blob.values[base + i] * k;
    p.needsUpdate = true;
  });
  const mat = useMemo(() => heatMaterial(), []);
  const secMat = useMemo(() => heatMaterial(true), []);
  for (const m of [mat, secMat]) {
    m.uniforms.uMin.value = info.range[0];
    m.uniforms.uMax.value = info.range[1];
    m.uniforms.uFailed.value = failed ? 1 : 0;
    m.uniforms.uCyclic.value = field.derived ? 1 : 0;
  }
  mat.clippingPlanes = clip;
  useEffect(() => { mat.needsUpdate = true; }, [clip.length, mat]);

  return (
    <group>
      <mesh geometry={geom} material={mat} onClick={sketching ? undefined : onProbeClick(field.name, 'surface', clip)} />
      {sectionBlob && <SectionMesh blob={sectionBlob.blob} step={timeIndex} material={secMat} field={field.name} />}
      {vv.arrows && blob.components === 3 && <Arrows blob={blob} step={timeIndex} deform={deform} range={info.range} />}
      {probes.filter((p) => p.field === field.name).map((p) => {
        const b = p.source === 'section' ? sectionBlob?.blob : blob;
        if (!b) return null;
        const value = probeValue(b, p, timeIndex);
        return (
          <group key={p.id} position={p.pos}>
            <mesh raycast={() => null} renderOrder={5}>
              <sphereGeometry args={[0.6, 12, 12]} />
              <meshBasicMaterial color="#ffffff" depthTest={false} />
            </mesh>
            <Html className="vp-probe" zIndexRange={[3, 0]}>
              <button onClick={() => removeProbe(p.id)} title="Remove probe">
                <b>{fmtNum(value)}</b> {fmtUnit(info.unit)}{blob.components === 3 && p.source === 'surface' ? ' |u|' : ''}
              </button>
            </Html>
          </group>
        );
      })}
    </group>
  );
}

function SectionMesh({ blob, step, material, field }: { blob: FieldBlob; step: number; material: THREE.ShaderMaterial; field: string }) {
  const geom = useHeatGeometry(blob, step, 0);
  return <mesh geometry={geom} material={material} onClick={onProbeClick(field, 'section')} renderOrder={1} />;
}

/**
 * Sample points for arrows: area-weighted over the surface, deterministic
 * (seeded), so arrow density follows area, not vertex density.
 */
function arrowSamples(blob: FieldBlob, n: number): { tri: [number, number, number]; w: [number, number, number] }[] {
  const p = blob.positions, idx = blob.indices, T = idx.length / 3;
  const cum = new Float64Array(T); let total = 0;
  for (let t = 0; t < T; t++) {
    const [a, b, c] = [idx[3 * t], idx[3 * t + 1], idx[3 * t + 2]];
    const ux = p[3 * b] - p[3 * a], uy = p[3 * b + 1] - p[3 * a + 1], uz = p[3 * b + 2] - p[3 * a + 2];
    const vx = p[3 * c] - p[3 * a], vy = p[3 * c + 1] - p[3 * a + 1], vz = p[3 * c + 2] - p[3 * a + 2];
    total += Math.hypot(uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx) / 2;
    cum[t] = total;
  }
  let seed = 12345;
  const rnd = () => ((seed = (seed * 1664525 + 1013904223) >>> 0) / 4294967296);
  const out: { tri: [number, number, number]; w: [number, number, number] }[] = [];
  for (let k = 0; k < n && total > 0; k++) {
    const r = rnd() * total;
    let lo = 0, hi = T - 1;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (cum[mid] < r) lo = mid + 1; else hi = mid; }
    let u = rnd(), v = rnd(); if (u + v > 1) { u = 1 - u; v = 1 - v; }
    out.push({ tri: [idx[3 * lo], idx[3 * lo + 1], idx[3 * lo + 2]], w: [1 - u - v, u, v] });
  }
  return out;
}

/** Arrows for components:3 at ~300 area-weighted points, coloured and sized by magnitude. */
function Arrows({ blob, step, deform, range }: { blob: FieldBlob; step: number; deform: number; range: [number, number] }) {
  const samples = useMemo(() => arrowSamples(blob, 300), [blob]);
  const size = useMemo(() => new THREE.Box3().setFromArray(blob.positions).getSize(new THREE.Vector3()).length() * M2MM, [blob]);
  const mesh = useMemo(() => {
    const g = new THREE.ConeGeometry(0.5, 1, 8);
    g.translate(0, 0.5, 0);
    const m = new THREE.InstancedMesh(g, new THREE.MeshBasicMaterial(), samples.length);
    m.raycast = () => null;
    return m;
  }, [samples.length]);
  useEffect(() => {
    const pos = positionsAt(blob, step, deform);
    const base = Math.max(0, Math.min(blob.timeSteps - 1, step)) * blob.vertexCount * 3;
    const maxLen = size * 0.035;
    const up = new THREE.Vector3(0, 1, 0), dir = new THREE.Vector3(), at = new THREE.Vector3(), q = new THREE.Quaternion(), m = new THREE.Matrix4(), c = new THREE.Color();
    samples.forEach((sp, k) => {
      dir.set(0, 0, 0); at.set(0, 0, 0);
      for (let j = 0; j < 3; j++) {
        const i = sp.tri[j], w = sp.w[j];
        dir.x += w * blob.values[base + 3 * i]; dir.y += w * blob.values[base + 3 * i + 1]; dir.z += w * blob.values[base + 3 * i + 2];
        at.x += w * pos[3 * i]; at.y += w * pos[3 * i + 1]; at.z += w * pos[3 * i + 2];
      }
      const mag = dir.length();
      const t = (mag - range[0]) / Math.max(range[1] - range[0], 1e-30);
      const len = mag > 0 ? Math.max(0.2, Math.min(1, t)) * maxLen : 0;
      q.setFromUnitVectors(up, mag > 0 ? dir.normalize() : up);
      m.compose(at, q, new THREE.Vector3(len * 0.22, len, len * 0.22));
      mesh.setMatrixAt(k, m);
      const [r, g, b] = viridis(t);
      mesh.setColorAt(k, c.setRGB(r * 1.15, g * 1.15, b * 1.15));
    });
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
  }, [mesh, blob, step, deform, samples, size, range]);
  return <primitive object={mesh} />;
}
