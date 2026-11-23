import { useMemo } from 'react';
import * as THREE from 'three';
import { useStore, type LoadedField } from '../state/store';
import { stepScalars } from '../lib/fieldBlob';
import { M2MM } from './meshes';

// Heatmap shader: viridis (same polynomial as lib/colormap.ts) with simple
// lambert shading. A result with failed checks gets red diagonal hatching in
// screen space, so it can never be read as a clean result.
const vert = /* glsl */ `
  attribute float aValue;
  varying float vValue;
  varying vec3 vNormal;
  void main() {
    vValue = aValue;
    vNormal = normalize(normalMatrix * normal);
    gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0);
  }`;
const frag = /* glsl */ `
  uniform float uMin, uMax, uFailed;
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
    float t = clamp((vValue - uMin) / max(uMax - uMin, 1e-12), 0.0, 1.0);
    vec3 col = viridis(t);
    float l = 0.55 + 0.45 * abs(dot(normalize(vNormal), normalize(vec3(0.3, 0.5, 0.8))));
    col *= l;
    if (uFailed > 0.5) {
      float s = mod(gl_FragCoord.x + gl_FragCoord.y, 18.0);
      if (s < 5.0) col = mix(col, vec3(0.898, 0.282, 0.302), 0.85);
    }
    gl_FragColor = vec4(col, 1.0);
  }`;

export function ResultView({ field, failed }: { field: LoadedField; failed: boolean }) {
  const timeIndex = useStore((s) => s.timeIndex);
  const { blob, info } = field;
  const geom = useMemo(() => {
    const g = new THREE.BufferGeometry();
    const pos = new Float32Array(blob.positions.length);
    for (let i = 0; i < pos.length; i++) pos[i] = blob.positions[i] * M2MM;
    g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
    g.setIndex(new THREE.BufferAttribute(blob.indices, 1));
    g.setAttribute('aValue', new THREE.BufferAttribute(new Float32Array(blob.vertexCount), 1));
    g.computeVertexNormals();
    return g;
  }, [blob]);
  useMemo(() => {
    const a = geom.getAttribute('aValue') as THREE.BufferAttribute;
    (a.array as Float32Array).set(stepScalars(blob, timeIndex));
    a.needsUpdate = true;
  }, [geom, blob, timeIndex]);
  const mat = useMemo(() => new THREE.ShaderMaterial({ vertexShader: vert, fragmentShader: frag, uniforms: { uMin: { value: 0 }, uMax: { value: 1 }, uFailed: { value: 0 } } }), []);
  mat.uniforms.uMin.value = info.range[0];
  mat.uniforms.uMax.value = info.range[1];
  mat.uniforms.uFailed.value = failed ? 1 : 0;
  return <mesh geometry={geom} material={mat} raycast={() => null} />;
}
