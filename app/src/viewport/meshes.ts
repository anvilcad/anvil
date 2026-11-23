// Geometry helpers. The wire is SI metres; the viewport works in millimetres
// so every number a person reads or types is in the unit CAD people use.
import * as THREE from 'three';
import type { Tessellation } from '../rpc/types';

export const M2MM = 1000;

export function partGeometry(t: Tessellation): THREE.BufferGeometry {
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(t.positions.map((x) => x * M2MM), 3));
  if (t.normals?.length === t.positions.length) g.setAttribute('normal', new THREE.Float32BufferAttribute(t.normals, 3));
  g.setIndex(t.indices);
  if (!g.getAttribute('normal')) g.computeVertexNormals();
  g.computeBoundingSphere();
  return g;
}

export function edgeGeometry(t: Tessellation): THREE.BufferGeometry {
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(t.edges.map((x) => x * M2MM), 3));
  return g;
}

/** Triangles of the given faces, unindexed, in mm. */
export function faceTriangles(t: Tessellation, faces: Set<number>): Float32Array {
  const out: number[] = [];
  for (let tri = 0; tri < t.face_ids.length; tri++) {
    if (!faces.has(t.face_ids[tri])) continue;
    for (let k = 0; k < 3; k++) {
      const vi = t.indices[tri * 3 + k];
      out.push(t.positions[vi * 3] * M2MM, t.positions[vi * 3 + 1] * M2MM, t.positions[vi * 3 + 2] * M2MM);
    }
  }
  return new Float32Array(out);
}

export function geometryFromTriangles(tris: Float32Array): THREE.BufferGeometry {
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(tris, 3));
  g.computeVertexNormals();
  return g;
}

export function centroid(tris: Float32Array): THREE.Vector3 {
  // area-weighted, so a fan-triangulated disc centres on its middle
  const c = new THREE.Vector3(); let area = 0;
  const a = new THREE.Vector3(), b = new THREE.Vector3(), d = new THREE.Vector3();
  for (let i = 0; i < tris.length; i += 9) {
    a.fromArray(tris, i); b.fromArray(tris, i + 3); d.fromArray(tris, i + 6);
    const ar = new THREE.Vector3().subVectors(b, a).cross(new THREE.Vector3().subVectors(d, a)).length() / 2;
    c.addScaledVector(a.clone().add(b).add(d).divideScalar(3), ar); area += ar;
  }
  return area > 0 ? c.divideScalar(area) : c;
}

/** Boundary edges of a triangle soup (edges used by exactly one triangle). */
export function boundaryEdges(tris: Float32Array): [THREE.Vector3, THREE.Vector3][] {
  const key = (i: number) => `${tris[i].toFixed(4)},${tris[i + 1].toFixed(4)},${tris[i + 2].toFixed(4)}`;
  const count = new Map<string, { n: number; a: number; b: number }>();
  for (let i = 0; i < tris.length; i += 9) {
    for (let k = 0; k < 3; k++) {
      const p = i + k * 3, q = i + ((k + 1) % 3) * 3;
      const kp = key(p), kq = key(q);
      const ek = kp < kq ? `${kp}|${kq}` : `${kq}|${kp}`;
      const e = count.get(ek);
      if (e) e.n++; else count.set(ek, { n: 1, a: p, b: q });
    }
  }
  const out: [THREE.Vector3, THREE.Vector3][] = [];
  for (const e of count.values()) if (e.n === 1) out.push([new THREE.Vector3().fromArray(tris, e.a), new THREE.Vector3().fromArray(tris, e.b)]);
  return out;
}

/** The solid a push/pull of `d` mm along `n` would add (or remove): caps plus walls. */
export function extrudePreview(tris: Float32Array, n: THREE.Vector3, d: number): THREE.BufferGeometry {
  const off = n.clone().multiplyScalar(d);
  const out: number[] = [];
  for (let i = 0; i < tris.length; i += 3) out.push(tris[i] + off.x, tris[i + 1] + off.y, tris[i + 2] + off.z);
  for (const [a, b] of boundaryEdges(tris)) {
    const a2 = a.clone().add(off), b2 = b.clone().add(off);
    out.push(...a.toArray(), ...b.toArray(), ...b2.toArray(), ...a.toArray(), ...b2.toArray(), ...a2.toArray());
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(out, 3));
  g.computeVertexNormals();
  return g;
}

/** Matrix taking the sketch plane's local 2D frame (mm) to world. */
export function frameMatrix(origin: number[], xDir: number[], normal: number[]): THREE.Matrix4 {
  const x = new THREE.Vector3(...xDir).normalize();
  const z = new THREE.Vector3(...normal).normalize();
  const y = new THREE.Vector3().crossVectors(z, x);
  const m = new THREE.Matrix4().makeBasis(x, y, z);
  m.setPosition(new THREE.Vector3(...origin).multiplyScalar(M2MM));
  return m;
}
