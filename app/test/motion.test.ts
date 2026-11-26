import { describe, it, expect } from 'vitest';
import { applyMotionFrame, useMotion } from '../src/state/motion';

const base = () => ({ ...useMotion.getState(), live: {}, run: { id: 'r1', state: 'running' as const, t: 0, duration: null, frames: 0, lastFrame: 2, series: [{ name: 'angle', unit: 'rad' }], values: { angle: { t: [0, 0.033], v: [1.2, 1.1] } }, checks: [] } });
const pose = { pos: [0, 0, 0] as [number, number, number], quat: [1, 0, 0, 0] as [number, number, number, number] };

describe('motion.frame handling (CR-motion-1 section 5)', () => {
  it('drops frames from another run and old frames', () => {
    expect(applyMotionFrame(base(), { run_id: 'r0', frame: 9, t_sim: 0.3 })).toBeNull();
    expect(applyMotionFrame(base(), { run_id: 'r1', frame: 2, t_sim: 0.033 })).toBeNull();
  });
  it('merges poses and appends values', () => {
    const p = applyMotionFrame(base(), { run_id: 'r1', frame: 3, t_sim: 0.067, poses: { arm: pose }, values: { angle: 0.9 } })!;
    expect(p.live).toEqual({ arm: pose });
    expect(p.run!.values.angle).toEqual({ t: [0, 0.033, 0.067], v: [1.2, 1.1, 0.9] });
  });
  it('a seek in a finished run moves the cursor and keeps the whole curve', () => {
    const done = { ...base(), run: { ...base().run, state: 'done' as const, lastFrame: 90 } };
    const p = applyMotionFrame(done, { run_id: 'r1', frame: 1, t_sim: 0, poses: { arm: pose }, values: { angle: 1.2 } })!;
    expect(p.run!.t).toBe(0);
    expect(p.run!.values.angle.t).toEqual([0, 0.033]);
    expect(p.live).toEqual({ arm: pose });
  });
});

import { remedyParams } from '../src/state/motion';
describe('remedies (51.10)', () => {
  it('merges the remedy into the previous run parameters, one level deep', () => {
    const prev = { study: 'swing', realtime: true, time: { end: '2 s', dt: '1 ms' } };
    expect(remedyParams(prev, { time: { dt: '0.025 ms' } })).toEqual({ study: 'swing', realtime: true, time: { end: '2 s', dt: '0.025 ms' } });
    expect(remedyParams(prev, { couple: { exchange: '1 ms' } })).toEqual({ ...prev, couple: { exchange: '1 ms' } });
  });
});

describe('playback of a run computed ahead (51.10)', () => {
  it('replayed frames restart their numbering and still move the parts of a finished run', () => {
    const s = { ...base(), run: { ...base().run, state: 'done' as const, lastFrame: 90, t: 3 } } as any;
    const p = applyMotionFrame(s, { run_id: s.run.id, frame: 1, t_sim: 0.033, poses: { arm: { pos: [0, 0, 0], quat: [1, 0, 0, 0] } } } as any);
    expect(p?.run?.t).toBe(0.033);
    expect(p?.live?.arm).toBeDefined();
    expect(p?.run?.values).toEqual(s.run.values); // the recorded curves stay whole
  });
});

import { playSpeed } from '../src/state/motion';
describe('playback speed', () => {
  it('auto stretches a short run to about 4 s, leaves long runs at true speed, keeps a chosen speed', () => {
    expect(playSpeed(0, 0.02)).toBeCloseTo(0.005);
    expect(playSpeed(0, 10)).toBe(1);
    expect(playSpeed(0.1, 0.02)).toBe(0.1);
  });
});

import { clearanceParams, clearanceMark, seatUnit } from '../src/state/motion';
describe('seat clearance (44f5614)', () => {
  it('types a bare number in the seat unit, keeps units given, leaves empty to the seat limits', () => {
    expect(clearanceParams('shin~thigh', 'deg', '0', '120')).toEqual({ seat: 'shin~thigh', from: '0 deg', to: '120 deg' });
    expect(clearanceParams('shin~thigh', 'deg', '', '')).toEqual({ seat: 'shin~thigh' });
    expect(clearanceParams('slide', 'mm', '-5', '2 cm')).toEqual({ seat: 'slide', from: '-5 mm', to: '2 cm' });
    expect(clearanceParams('s', 'deg', '90°', '')).toEqual({ seat: 's', from: '90 deg' });
  });
  it('marks the first contact, else the closest approach', () => {
    const hit = { seat: 's', from: 0, to: 1, steps: 3, first_contact: { value: 0.1, pair: ['arm', 'roof'] as [string, string], at_mm: [1, 2, 3] as [number, number, number] }, min: { mm: 0, value: 0.1, pair: ['arm', 'roof'] as [string, string], at_mm: [9, 9, 9] as [number, number, number] } };
    expect(clearanceMark(hit)).toEqual({ at_mm: [1, 2, 3], touching: true });
    expect(clearanceMark({ ...hit, first_contact: null })).toEqual({ at_mm: [9, 9, 9], touching: false });
  });
  it('a hinge is swept in degrees, a slide in mm', () => {
    expect(seatUnit({ kind: 'hinge', freedoms: [{ kind: 'rot' } as any] })).toBe('deg');
    expect(seatUnit({ kind: 'slider', freedoms: [{ kind: 'trans' } as any] })).toBe('mm');
  });
});

import { renderParams, onRenderProgress, useVideo } from '../src/state/motion';
describe('video export (3743b6c)', () => {
  it('renders at the replay speed: a short run stretched to about 4 s, a chosen speed kept', () => {
    expect(renderParams('r1', 0, 0.02, 'iso')).toEqual({ run_id: 'r1', speed: 0.005, camera: 'iso' });
    expect(renderParams('r1', 0.5, 3, 'top')).toEqual({ run_id: 'r1', speed: 0.5, camera: 'top' });
  });
  it('takes render progress for the shown run only', () => {
    useMotion.setState({ run: { ...base().run, id: 'r1', state: 'done' as const } });
    onRenderProgress({ op: 'render', phase: 'progress', run_id: 'other', frame: 3, of: 9 });
    expect(useVideo.getState().of).toBeUndefined();
    onRenderProgress({ op: 'render', phase: 'progress', run_id: 'r1', frame: 3, of: 9 });
    expect(useVideo.getState()).toMatchObject({ frame: 3, of: 9 });
  });
});
