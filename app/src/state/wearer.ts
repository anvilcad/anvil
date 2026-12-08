import { create } from 'zustand';
import { toast, wishCamera } from './store';
import { mrpc, useMotion, latestOnly, onMotionLoaded, type Pose } from './motion';

// The wearer (CR-motion-4 5.1): a parametric human body that motion builds from a profile (ANSUR II p5/p50/p95).
// Motion owns the body; the app draws its segment meshes at their poses and pulls on them with `drag`.
// Motion's session state is per connection, so the chosen profile is kept here and put back after every reload.

export interface WearerProfile { id: string; label: string; source: string; mass: number; stature: number; based_on?: string | null }
export interface WearerMesh { vertices: [number, number, number][]; triangles: [number, number, number][] }
/** mesh vertices are in the segment frame (metres): world = pose applied to them */
export interface WearerSegment { id: string; parent: string | null; origin: [number, number, number]; mass: number; com?: [number, number, number]; source?: string; mesh?: WearerMesh }
export interface WearerJoint { id: string; segment: string; kind: string; axis?: [number, number, number]; range?: [number, number]; source?: string; coupled_to?: string }
export interface WearerBody { profile: WearerProfile; mass: number; segments: WearerSegment[]; joints: WearerJoint[]; assumptions?: string[] }

interface WearerState {
  profiles: WearerProfile[];
  /** the profile id put into the motion session; null = no wearer */
  chosen: string | null;
  body: WearerBody | null;
  /** where each segment stands when nothing is playing: motion's own poses after wearer.set or the last drag */
  rest: Record<string, Pose>;
  angles: Record<string, number>;
  atLimit: string[];
  /** the segment being pulled, for highlighting */
  grabbed: string | null;
  busy: boolean;
  /** ms of the last wearer.set and wearer.get, and of the last drag reply (live checks report these) */
  timing: { set?: number; get?: number; drag?: number };
}

const KEY = 'anvil.wearer';
const saved = (): string | null => { try { return globalThis.localStorage?.getItem(KEY) || null; } catch { return null; } };
const save = (id: string | null) => { try { if (id) globalThis.localStorage?.setItem(KEY, id); else globalThis.localStorage?.removeItem(KEY); } catch { /* storage blocked: lasts this session */ } };

export const useWearer = create<WearerState>(() => ({ profiles: [], chosen: saved(), body: null, rest: {}, angles: {}, atLimit: [], grabbed: null, busy: false, timing: {} }));

export const isWearer = (id: string) => id.startsWith('wearer.');

/** Rest poses from a body: segment frames are world-aligned at standing, so each sits at its origin, unturned. */
export function restOf(body: Pick<WearerBody, 'segments'>): Record<string, Pose> {
  return Object.fromEntries(body.segments.map((s) => [s.id, { pos: s.origin, quat: [1, 0, 0, 0] as Pose['quat'] }]));
}

/** The body's box in mm, for fitting the camera: every mesh vertex at its rest pose (frames are unturned there). */
export function bodyBoxMm(body: Pick<WearerBody, 'segments'>): [[number, number, number], [number, number, number]] | null {
  const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
  for (const s of body.segments) for (const v of s.mesh?.vertices ?? []) for (let j = 0; j < 3; j++) {
    const w = (v[j] + s.origin[j]) * 1000; if (w < lo[j]) lo[j] = w; if (w > hi[j]) hi[j] = w;
  }
  return lo[0] === Infinity ? null : [lo as [number, number, number], hi as [number, number, number]];
}

/** The wearer's poses without the run's or the drag's: drawn when nothing newer is in useMotion.live. */
export function wearerPose(id: string, live: Record<string, Pose>, rest: Record<string, Pose>): Pose | undefined {
  return live[id] ?? rest[id];
}

export async function loadProfiles() {
  try { useWearer.setState({ profiles: await mrpc<WearerProfile[]>('wearer.profiles', {}) }); }
  catch (e) { /* an older motion has no wearer: the picker says so */ useWearer.setState({ profiles: [] }); void e; }
}

/** Put a wearer into the motion session (or take it out with null), then fetch its meshes. */
export async function chooseWearer(profile: string | null, opts: { fit?: boolean } = {}) {
  useWearer.setState({ busy: true });
  try {
    let t = performance.now();
    const r = await mrpc<{ wearer?: { poses?: Record<string, Pose> }; warnings?: string[] }>('wearer.set', { profile });
    const setMs = performance.now() - t;
    save(profile);
    // the session's live poses of the old body mean nothing for the new one
    useMotion.setState((s) => ({ live: Object.fromEntries(Object.entries(s.live).filter(([k]) => !isWearer(k))) }));
    if (!profile) { useWearer.setState({ chosen: null, body: null, rest: {}, angles: {}, atLimit: [], timing: { set: setMs } }); return; }
    const same = useWearer.getState().body?.profile.id === profile;
    t = performance.now();
    const body = same ? useWearer.getState().body! : await mrpc<WearerBody>('wearer.get', { profile });
    const getMs = same ? undefined : performance.now() - t;
    useWearer.setState({ chosen: profile, body, rest: { ...restOf(body), ...(r.wearer?.poses ?? {}) }, angles: {}, atLimit: [], timing: { set: setMs, get: getMs } });
    const box = bodyBoxMm(body);
    if (opts.fit !== false && box) wishCamera({ fitBox: box });
  } catch (e) { toast(`Could not put the wearer in: ${(e as Error).message}`, 'error'); }
  finally { useWearer.setState({ busy: false }); }
}

// motion forgets the wearer with its session (a reconnect) and rebuilds the body standing on every assembly.load:
// put the chosen one back and take its standing poses. The camera stays where the user left it.
onMotionLoaded(async () => {
  if (!useWearer.getState().profiles.length) await loadProfiles();
  const p = useWearer.getState().chosen;
  if (p) await chooseWearer(p, { fit: !useWearer.getState().body });
});

/** Pull a point of a segment (grab, in the segment frame, metres) towards a world point; the body follows within its
 *  joint limits. Position only: a quat would also turn the segment, which a hand pulling on a shin does not. */
export const pullSegment = latestOnly(
  (a: { instance: string; grab: [number, number, number]; to: [number, number, number] }) => {
    const t = performance.now();
    return mrpc<{ poses: Record<string, Pose>; joint_angles?: Record<string, number>; at_limit?: string[]; stale?: boolean }>('drag', { instance: a.instance, grab: a.grab, target_pose: { pos: a.to }, revision: useMotion.getState().assembly?.revision })
      .then((r) => ({ ...r, ms: performance.now() - t }));
  },
  (r) => {
    if (r.stale) return;
    useMotion.setState((s) => ({ live: { ...s.live, ...r.poses } }));
    useWearer.setState((w) => ({ angles: r.joint_angles ?? w.angles, atLimit: r.at_limit ?? [], timing: { ...w.timing, drag: r.ms } }));
  },
);

/** End of a pull: the body stays where it was left (motion keeps it there too), so it becomes the rest pose. */
export function endPull() {
  const live = useMotion.getState().live;
  useWearer.setState((w) => ({ grabbed: null, rest: { ...w.rest, ...Object.fromEntries(Object.entries(live).filter(([k]) => isWearer(k))) } }));
}

/** Standing again: motion rebuilds the body from the profile. */
export async function standUp() { const p = useWearer.getState().chosen; if (p) await chooseWearer(p, { fit: false }); }
