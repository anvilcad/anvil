import { create } from 'zustand';
import { toast, wishCamera, rpc } from './store';
import { SUIT_STREAM } from './suit';
import { mrpc, useMotion, latestOnly, onMotionLoaded, startRun, LIVE_END, type Pose } from './motion';

// The wearer (CR-motion-4 5.1): a parametric human body that motion builds from a profile (ANSUR II p5/p50/p95).
// Motion owns the body; the app draws its segment meshes at their poses and pulls on them with `drag`.
// Motion's session state is per connection, so the chosen profile is kept here and put back after every reload.

export interface WearerProfile { id: string; label: string; source: string; mass: number; stature: number; based_on?: string | null }
export interface WearerMesh { vertices: [number, number, number][]; triangles: [number, number, number][] }
/** mesh vertices are in the segment frame (metres): world = pose applied to them */
export interface WearerSegment { id: string; parent: string | null; origin: [number, number, number]; mass: number; com?: [number, number, number]; source?: string; mesh?: WearerMesh }
export interface WearerJoint { id: string; segment: string; kind: string; axis?: [number, number, number]; range?: [number, number]; source?: string; coupled_to?: string }
/** a recorded motion the body can play (wearer.clips, anvil-motion 00aeb0b) */
export interface WearerClip { id: string; task: string; dataset: string; licence: string; subject?: string; duration_s: number; fps?: number; has_grf?: boolean }
/** a suit part from wearer.get {suit} (motion ff3537b): mesh in the part's own frame, the frame suit.<id> poses use */
export interface SuitPart { id: string; carrier?: string; follow?: string; mesh?: WearerMesh }
/** a suit motion knows by name (wearer.suits); preset ones are demos, the project is the real source (manager-18) */
export interface SuitPreset { id: string; label: string; source?: string; note?: string; parts?: unknown; preset?: boolean; active?: boolean;
  /** suit parts motion skipped (a dangling instance, an engine error, no tessellation): the suit is lighter than it says */
  problems?: { part_id: string; message: string }[] }
export interface WearerBody { profile: WearerProfile; mass: number; segments: WearerSegment[]; joints: WearerJoint[]; assumptions?: string[]; suit?: SuitPart[] }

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
  clips: WearerClip[];
  clip: string | null;
  /** the walk moves over the floor at belt speed instead of in place */
  travel: boolean;
  /** a second clip of the same task to blend towards, live (motion 9bcffa0); null = the clip alone */
  blendWith: string | null;
  /** during a run the camera and the floor grid follow the pelvis (a clip walks the body away from the origin) */
  follow: boolean;
  /** what the last pull's angles and limits describe: the session's body ('rest') or a paused run ('run') */
  pulledOn: 'rest' | 'run' | null;
  /** the suit motion puts on the body (wearer.suit): a wearer.suits id or a config, sent with wearer.set so every run
   *  carries it. Its real source is to be the open project (manager-18, 2026-12-08); today motion's presets. */
  suit: string | Record<string, unknown> | null;
  suits: SuitPreset[];
}

const KEY = 'anvil.wearer';
const saved = (): string | null => { try { return globalThis.localStorage?.getItem(KEY) || null; } catch { return null; } };
const save = (id: string | null) => { try { if (id) globalThis.localStorage?.setItem(KEY, id); else globalThis.localStorage?.removeItem(KEY); } catch { /* storage blocked: lasts this session */ } };

export const useWearer = create<WearerState>(() => ({ profiles: [], chosen: saved(), body: null, rest: {}, angles: {}, atLimit: [], grabbed: null, busy: false, timing: {}, clips: [], clip: null, travel: false, blendWith: null, follow: true, pulledOn: null, suit: null, suits: [] }));

export const isWearer = (id: string) => id.startsWith('wearer.') || id.startsWith('suit.');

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
let fetchedKey = '';
export async function chooseWearer(profile: string | null, opts: { fit?: boolean } = {}) {
  useWearer.setState({ busy: true });
  try {
    let t = performance.now();
    const suit = useWearer.getState().suit;
    const r = await mrpc<{ wearer?: { poses?: Record<string, Pose> }; warnings?: string[] }>('wearer.set', { profile, ...(profile && suit ? { suit } : {}) });
    const setMs = performance.now() - t;
    save(profile);
    // the session's live poses of the old body mean nothing for the new one
    useMotion.setState((s) => ({ live: Object.fromEntries(Object.entries(s.live).filter(([k]) => !isWearer(k))) }));
    if (!profile) { useWearer.setState({ chosen: null, body: null, rest: {}, angles: {}, atLimit: [], timing: { set: setMs } }); return; }
    // the project's wearer revision too: a suit edited in the project (wearer.changed) has new meshes under the same id
    const key = JSON.stringify([profile, suit, useMotion.getState().projectWearer?.revision ?? null]);
    const same = fetchedKey === key && !!useWearer.getState().body;
    t = performance.now();
    const body = same ? useWearer.getState().body! : await mrpc<WearerBody>('wearer.get', { profile, ...(suit ? { suit } : {}) });
    fetchedKey = key;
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
  if (!useWearer.getState().clips.length) await loadClips();
  // every reload: the project's suits come and go with its edits (contract 57)
  await loadSuits();
  // the project's active suit is what the body wears unless the user picked something this session
  const active = useMotion.getState().projectWearer?.active_suit;
  if (active && useWearer.getState().suit === null) useWearer.setState({ suit: active });
  // the project's profile wins over this machine's last choice: it is what the project was tested with
  const pp = projectProfileId(useMotion.getState().projectWearer);
  if (pp !== undefined && pp !== useWearer.getState().chosen) useWearer.setState({ chosen: pp });
  const p = useWearer.getState().chosen;
  if (p) await chooseWearer(p, { fit: !useWearer.getState().body });
  else if (useWearer.getState().body) useWearer.setState({ body: null, rest: {} });
});

/** Pull a point of a segment (grab, in the segment frame, metres) towards a world point; the body follows within its
 *  joint limits. Position only: a quat would also turn the segment, which a hand pulling on a shin does not. */
export const pullSegment = latestOnly(
  // runId: a paused run's id (motion 0adca61): the pull acts on that run's state, and Resume carries on from it
  (a: { instance: string; grab: [number, number, number]; to: [number, number, number]; runId?: string }) => {
    const t = performance.now();
    return mrpc<{ poses: Record<string, Pose>; joint_angles?: Record<string, number>; at_limit?: string[]; stale?: boolean }>('drag', { instance: a.instance, grab: a.grab, target_pose: { pos: a.to }, revision: useMotion.getState().assembly?.revision, ...(a.runId ? { run_id: a.runId } : {}) })
      .then((r) => ({ ...r, ms: performance.now() - t }));
  },
  (r) => {
    if (r.stale) return;
    useMotion.setState((s) => ({ live: { ...s.live, ...r.poses } }));
    useWearer.setState((w) => ({ angles: r.joint_angles ?? w.angles, atLimit: r.at_limit ?? [], pulledOn: useMotion.getState().run ? 'run' : 'rest', timing: { ...w.timing, drag: r.ms } }));
  },
);

/** End of a pull: the body stays where it was left (motion keeps it there too), so it becomes the rest pose. */
export function endPull() {
  const { live, run } = useMotion.getState();
  // a pull on a paused run moved that run, not the session's body: the rest pose stays as it was
  if (run) { useWearer.setState({ grabbed: null }); return; }
  useWearer.setState((w) => ({ grabbed: null, rest: { ...w.rest, ...Object.fromEntries(Object.entries(live).filter(([k]) => isWearer(k))) } }));
}

/** Standing again: motion rebuilds the body from the profile. */
export async function standUp() { const p = useWearer.getState().chosen; if (p) await chooseWearer(p, { fit: false }); }

export async function loadSuits() {
  try { useWearer.setState({ suits: await mrpc<SuitPreset[]>('wearer.suits', {}) }); } catch { useWearer.setState({ suits: [] }); /* before ff3537b */ }
}
/** Put a suit on the current body (null takes it off): wearer.set again with it, and its meshes. */
export async function chooseSuit(suit: string | null) {
  // a project suit (wearer.suits source "project", contract 57) is chosen in the project: one undoable edit that
  // motion follows through wearer.changed. "No suit" clears the project's active suit too. Presets stay session-only.
  const proj = useMotion.getState().projectWearer;
  const isProject = (id: string | null) => !!id && (useWearer.getState().suits.find((x) => x.id === id)?.preset === false || !!proj?.suits?.some((x) => x.id === id));
  if (isProject(suit) || (!suit && proj?.active_suit)) {
    try { await rpc('wearer.set_active', { id: suit }); } catch (e) { toast(`Could not choose the suit in the project: ${(e as Error).message}`, 'error'); return; }
  }
  useWearer.setState({ suit });
  const p = useWearer.getState().chosen;
  if (p) await chooseWearer(p, { fit: false });
}

export async function loadClips() {
  try { const clips = await mrpc<WearerClip[]>('wearer.clips', {}); useWearer.setState((w) => ({ clips, clip: w.clip && clips.some((c) => c.id === w.clip) ? w.clip : (clips.find((c) => c.task === 'walk') ?? clips[0])?.id ?? null })); }
  catch { useWearer.setState({ clips: [] }); /* a motion before 00aeb0b: no clips */ }
}

/** The study control that sets the clip's speed (1 = as recorded): a slider in Live, bindable to a stick (55.4). */
export const SPEED_CONTROL = { name: 'speed', label: 'Walking speed (1 = as recorded)', unit: '1', range: [0, 2] as [number, number], default: 1 };

/** How far towards the second clip (0 = the first): a live control, eased by motion over about 0.3 s. */
export const BLEND_CONTROL = { name: 'blend', label: 'Blend towards the second clip (0 = first)', unit: '1', range: [0, 1] as [number, number], default: 0.5 };

/** Clips that can blend with `clip`: the same task, not itself. Motion refuses a pair without heel-strike events
 *  (stairs, sit-stand, CMU), with a message: that stays motion's call, not a list kept here. */
export function blendPartners(clips: WearerClip[], clip: string | null): WearerClip[] {
  const a = clips.find((c) => c.id === clip);
  // the same subject first: e2's best pair is one person at two speeds (AB01 0.8 and 1.2 m/s)
  return a ? clips.filter((c) => c.id !== a.id && c.task === a.task).sort((x, y) => Number(y.subject === a.subject) - Number(x.subject === a.subject)) : [];
}

/** The study a walk runs: the chosen body plays the clip looping, its speed (and the blend) on live controls. */
/** Walking loops; a one-shot clip (stairs, sit-stand, squat, kneel) plays once: looped, the stairs dropped 0.55 m in
 *  0.3 s at the wrap (e2, fafa9e1). */
export const loops = (task: string | undefined) => task === undefined || task === 'walk';
export function walkStudy(profile: string, clip: string, travel: boolean, blendWith: string | null = null, task?: string): Record<string, unknown> {
  return { id: `walk-${clip}`, kind: 'motion', time: { end: LIVE_END }, controls: blendWith ? [SPEED_CONTROL, BLEND_CONTROL] : [SPEED_CONTROL],
    wearer: { profile, motion: { clip, speed: `control:${SPEED_CONTROL.name}`, loop: loops(task), travel, ...(blendWith ? { blend_with: blendWith, blend: `control:${BLEND_CONTROL.name}` } : {}) } } };
}

/** Walk: an interactive run (Stop ends it, up to a minute) so the speed control is live from the first frame. */
export async function startWalk() {
  const { chosen, clip, travel, blendWith, clips } = useWearer.getState();
  if (!chosen || !clip) return;
  const partner = blendPartners(clips, clip).some((c) => c.id === blendWith) ? blendWith : null;
  // the last pull's angles and limits describe a pose the run is about to leave
  useWearer.setState({ angles: {}, atLimit: [] });
  // a suit's series too when motion has suits (7acabe3); with no suit on, the patterns match nothing
  const stream = useMotion.getState().features.includes('wearer.suit') ? [...WALK_STREAM, ...SUIT_STREAM] : WALK_STREAM;
  await startRun(walkStudy(chosen, clip, travel, partner, clips.find((c) => c.id === clip)?.task), 60, { interactive: true, stream });
}

/** Moments streamed live during a walk (motion cce2c87 streams clip_t and support force by default, the 37 moments
 *  only on request): the sagittal ones of both legs. run.result keeps every series. */
export const WALK_STREAM = ['wearer.moment:hip_flex_*', 'wearer.moment:knee_flex_*', 'wearer.moment:ankle_*'];

/** Series a run with a playing wearer adds: one drive moment per hinge, folded away from the main plots. */
export const isMomentSeries = (name: string) => name.startsWith('wearer.moment:');

/** Where the floor grid sits under a body: the pelvis's x, y snapped to the 100 mm grid lines (mm), so the lines stay
 *  put under the feet as it walks instead of sliding with it. */
export function floorUnder(pelvis: [number, number, number] | undefined): [number, number] {
  if (!pelvis) return [0, 0];
  return [Math.round(pelvis[0] * 10) * 100, Math.round(pelvis[1] * 10) * 100];
}

/** Show the last pull's angles and limits only while they still describe what is on screen: a pull on the standing
 *  body with no run, or a pull on the run that is paused now (the live check saw a paused run's "knee at its limit"
 *  linger after Back to rest). */
export function pullStillShown(pulledOn: 'rest' | 'run' | null, run: { state: string } | null): boolean {
  return pulledOn === 'rest' ? !run : pulledOn === 'run' ? run?.state === 'paused' : false;
}

/** "Walking reznick-AB01-walk-0x8, blended with ..." for a run whose study plays a wearer clip; null otherwise. */
export function clipRunLabel(study: unknown): string | null {
  const m = (study as { wearer?: { motion?: { clip?: string; blend_with?: string } } } | null)?.wearer?.motion;
  if (!m?.clip) return null;
  const task = useWearer.getState().clips.find((c) => c.id === m.clip)?.task;
  return `${task ? `${task.replace(/_/g, ' ')}: ` : ''}${m.clip}${m.blend_with ? `, blended with ${m.blend_with}` : ''}`;
}

/** The p5/p50/p95 picker (manager-18, 2026-12-08): with a project open (an engine with the wearer block) the profile is
 *  part of what was tested, so it is written to the project (wearer.set_profile, one undoable edit; motion follows
 *  through wearer.changed). With no project it stays this session's choice. */
export async function pickProfile(profile: string | null) {
  if (useMotion.getState().projectWearer) {
    try { await rpc('wearer.set_profile', { profile }); }
    catch (e) { toast(`Could not set the project's wearer: ${(e as Error).message}`, 'error'); return; }
  }
  await chooseWearer(profile);
}

/** The project's profile when it names a preset id; a custom profile (an object) keeps the picker on none of them. */
export function projectProfileId(w: { profile?: unknown } | null): string | null | undefined {
  if (!w || !('profile' in w)) return undefined;
  return typeof w.profile === 'string' ? w.profile : w.profile == null ? null : undefined;
}
