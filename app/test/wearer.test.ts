import { describe, it, expect, beforeAll, afterAll } from 'vitest';
import { spawn, type ChildProcess } from 'node:child_process';
import path from 'node:path';
import WebSocket from 'ws';
import { EngineClient } from '../src/rpc/client';
import { canPull } from '../src/viewport/WearerLayer';
import { projectProfileId, clipRunLabel, pullStillShown, floorUnder, restOf, bodyBoxMm, wearerPose, walkStudy, isMomentSeries, blendPartners, SPEED_CONTROL, BLEND_CONTROL, type WearerBody } from '../src/state/wearer';

const seg = (id: string, origin: [number, number, number], half: number) => ({ id, parent: null, origin, mass: 1,
  mesh: { vertices: [[-half, -half, -half], [half, half, half]] as [number, number, number][], triangles: [] } });

describe('the wearer, drawn (CR-motion-4 5.1)', () => {
  it('stands each segment at its origin, unturned, before motion says otherwise', () => {
    const r = restOf({ segments: [seg('wearer.pelvis', [0, 0, 0.929], 0.1)] });
    expect(r['wearer.pelvis']).toEqual({ pos: [0, 0, 0.929], quat: [1, 0, 0, 0] });
  });
  it('boxes the body in mm from its mesh vertices at rest', () => {
    const b = bodyBoxMm({ segments: [seg('wearer.pelvis', [0, 0, 1], 0.1), seg('wearer.shank_r', [0, -0.1, 0.3], 0.05)] })!;
    expect(b[0].map((x) => Math.round(x))).toEqual([-100, -150, 250]);
    expect(b[1].map((x) => Math.round(x))).toEqual([100, 100, 1100]);
    expect(bodyBoxMm({ segments: [] })).toBeNull();
  });
  it('draws a run\'s or a pull\'s pose over the rest pose', () => {
    const rest = { 'wearer.pelvis': { pos: [0, 0, 1] as [number, number, number], quat: [1, 0, 0, 0] as [number, number, number, number] } };
    const live = { 'wearer.pelvis': { pos: [0, 0, 0.9] as [number, number, number], quat: [1, 0, 0, 0] as [number, number, number, number] } };
    expect(wearerPose('wearer.pelvis', live, rest)!.pos[2]).toBe(0.9);
    expect(wearerPose('wearer.pelvis', {}, rest)!.pos[2]).toBe(1);
  });
});

describe('the floor under a walking body', () => {
  it('sits under the pelvis, snapped to the 100 mm lines', () => {
    expect(floorUnder([1.04, -0.36, 0.93])).toEqual([1000, -400]);
    expect(floorUnder(undefined)).toEqual([0, 0]);
  });
});

describe('the last pull\'s limits and angles', () => {
  it('show only while they describe what is on screen', () => {
    expect(pullStillShown('rest', null)).toBe(true);
    expect(pullStillShown('rest', { state: 'running' })).toBe(false);
    expect(pullStillShown('run', { state: 'paused' })).toBe(true);
    expect(pullStillShown('run', { state: 'running' })).toBe(false);
    expect(pullStillShown('run', null)).toBe(false); // after Back to rest
    expect(pullStillShown(null, null)).toBe(false);
  });
});

describe('the Play section during a clip run', () => {
  it('names the clip instead of the scenario menu', () => {
    expect(clipRunLabel(walkStudy('p', 'w08', false, 'w12'))).toBe('w08, blended with w12');
    expect(clipRunLabel('swing')).toBeNull();
    expect(clipRunLabel(undefined)).toBeNull();
  });
});

describe('the project owns the profile when it has a wearer block (manager-18)', () => {
  it('takes a preset id, none for null, and leaves a custom profile to motion', () => {
    expect(projectProfileId({ profile: 'ansur2-male-p95' })).toBe('ansur2-male-p95');
    expect(projectProfileId({ profile: null })).toBeNull();
    expect(projectProfileId({ profile: { id: 'me', mm: {} } })).toBeUndefined();
    expect(projectProfileId(null)).toBeUndefined();
  });
});

describe('when a limb can be pulled', () => {
  it('with no run; on a paused run only when motion ships wearer.grab_paused (0adca61)', () => {
    expect(canPull(null)).toBe(true);
    expect(canPull({ state: 'paused' })).toBe(false);
    expect(canPull({ state: 'paused' }, ['wearer.grab_paused'])).toBe(true);
    expect(canPull({ state: 'running' }, ['wearer.grab_paused'])).toBe(false);
    expect(canPull({ state: 'done' }, ['wearer.grab_paused'])).toBe(false);
  });
});

describe('a walk (CR-motion-4 M2, 00aeb0b)', () => {
  it('is a study whose body plays the clip looping, speed on a live control', () => {
    const st = walkStudy('ansur2-male-p95', 'reznick-AB01-walk-1x2', false) as any;
    expect(st.wearer).toEqual({ profile: 'ansur2-male-p95', motion: { clip: 'reznick-AB01-walk-1x2', speed: 'control:speed', loop: true, travel: false } });
    expect(st.controls).toEqual([SPEED_CONTROL]);
    expect(st.kind).toBe('motion');
    // a one-shot clip plays once (e2 fafa9e1: looped stairs dropped 0.55 m at the wrap)
    expect((walkStudy('p', 'reznick-AB01-stairs25-up-1', false, null, 'stairs_up') as any).wearer.motion.loop).toBe(false);
  });
  it('blends with a second clip of the same task on a second live control (9bcffa0)', () => {
    const st = walkStudy('ansur2-male-p50', 'reznick-AB01-walk-0x8', true, 'reznick-AB01-walk-1x2') as any;
    expect(st.wearer.motion).toEqual({ clip: 'reznick-AB01-walk-0x8', speed: 'control:speed', loop: true, travel: true, blend_with: 'reznick-AB01-walk-1x2', blend: 'control:blend' });
    expect(st.controls).toEqual([SPEED_CONTROL, BLEND_CONTROL]);
    const clips = [{ id: 'w08', task: 'walk' }, { id: 'w12', task: 'walk' }, { id: 'up', task: 'stairs_up' }] as any;
    expect(blendPartners(clips, 'w08').map((c) => c.id)).toEqual(['w12']);
    expect(blendPartners(clips, 'up')).toEqual([]);
    expect(blendPartners(clips, null)).toEqual([]);
  });
  it('folds the per-joint moments', () => {
    expect(['wearer.moment:knee_flex_r', 'wearer.support_force_z', 'wearer.clip_t'].filter(isMomentSeries)).toEqual(['wearer.moment:knee_flex_r']);
  });
});

// the client calls against the mock motion service (shapes of b440e39); says nothing about the body itself
const MP = 17921; // anvil-d6 inherits anvil-19's range 17920-17929
let motion: ChildProcess, mot: EngineClient;
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
beforeAll(async () => {
  motion = spawn(process.execPath, [path.join(__dirname, '../dev/mock-motion/server.mjs'), '--port', String(MP)], { stdio: 'ignore' });
  await wait(500);
  mot = new EngineClient(`ws://127.0.0.1:${MP}`, WebSocket as any); mot.connect(); await wait(200);
}, 10000);
afterAll(() => { mot?.close(); motion?.kill(); });

describe('wearer RPCs on the mock motion service', () => {
  it('lists p5/p50/p95, puts one in, and pulls a segment', async () => {
    const profiles = await mot.call<any[]>('wearer.profiles', {});
    expect(profiles.map((p) => p.id)).toEqual(['ansur2-male-p5', 'ansur2-male-p50', 'ansur2-male-p95']);
    const set = await mot.call<any>('wearer.set', { profile: 'ansur2-male-p95' });
    expect(set.wearer.segments).toContain('wearer.shank_r');
    const body = await mot.call<WearerBody>('wearer.get', { profile: 'ansur2-male-p95' });
    expect(body.segments.every((s) => s.id.startsWith('wearer.'))).toBe(true);
    const d = await mot.call<any>('drag', { instance: 'wearer.shank_r', grab: [0, 0, 0], target_pose: { pos: [0.2, -0.09, 0.6] } });
    expect(d.poses['wearer.shank_r'].pos).toEqual([0.2, -0.09, 0.6]);
    await expect(mot.call('wearer.set', { profile: 'nobody' })).rejects.toThrow(/no profile/);
    const clips = await mot.call<any[]>('wearer.clips', {});
    const r = await mot.call<any>('run.start', { study: walkStudy('ansur2-male-p50', clips[0].id, false), interactive: true });
    expect(r.controls.map((c: any) => c.name)).toEqual(['speed']);
    expect(r.series.map((x: any) => x.name)).toContain('wearer.support_force_z');
    await mot.call('run.stop', { run_id: r.run_id });
  });
});
