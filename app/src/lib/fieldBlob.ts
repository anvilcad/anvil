// Field mesh blob, contract section 9: uint32 LE json_len, padded JSON header,
// float32 positions, uint32 indices, float32 values [step][vertex][component].
export interface FieldBlob {
  vertexCount: number; triangleCount: number; timeSteps: number; components: 1 | 3;
  positions: Float32Array; indices: Uint32Array; values: Float32Array;
}

export function parseFieldBlob(buf: ArrayBuffer): FieldBlob {
  const dv = new DataView(buf);
  const jsonLen = dv.getUint32(0, true);
  const header = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, jsonLen)));
  const vc = header.vertex_count, tc = header.triangle_count, ts = header.time_steps;
  const comps = (header.components ?? 1) as 1 | 3;
  let o = 4 + jsonLen;
  if (o % 4 !== 0) throw new Error(`field blob header not 4-byte aligned (json_len ${jsonLen})`);
  const need = o + vc * 12 + tc * 12 + ts * vc * comps * 4;
  if (buf.byteLength < need) throw new Error(`field blob truncated: ${buf.byteLength} bytes, header implies ${need}`);
  // Copies, not views: the source buffer may be shared and little-endian is assumed by TypedArrays on every platform we run
  const positions = new Float32Array(buf.slice(o, o + vc * 12)); o += vc * 12;
  const indices = new Uint32Array(buf.slice(o, o + tc * 12)); o += tc * 12;
  const values = new Float32Array(buf.slice(o, o + ts * vc * comps * 4));
  return { vertexCount: vc, triangleCount: tc, timeSteps: ts, components: comps, positions, indices, values };
}

export function base64ToArrayBuffer(b64: string): ArrayBuffer {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out.buffer;
}

/** Scalar per vertex at one time step: the value, or the vector magnitude. */
export function stepScalars(f: FieldBlob, step: number): Float32Array {
  const s = Math.max(0, Math.min(f.timeSteps - 1, step));
  const out = new Float32Array(f.vertexCount);
  const base = s * f.vertexCount * f.components;
  if (f.components === 1) out.set(f.values.subarray(base, base + f.vertexCount));
  else for (let i = 0; i < f.vertexCount; i++) {
    const k = base + 3 * i;
    out[i] = Math.hypot(f.values[k], f.values[k + 1], f.values[k + 2]);
  }
  return out;
}
