import { describe, it, expect } from 'vitest';
import { applyFrame, useCircuits } from '../src/state/circuits';

const base = () => ({ ...useCircuits.getState(), runId: 'run-2', sim: { state: 'running' as const, t: 0, rtf: 1, lastFrame: 5 }, leds: { led1: 1, led2: 0.5 }, serial: 'a\n' });
const f = (o: object) => ({ run_id: 'run-2', frame: 6, state: 'running' as const, t_sim: 0.2, realtime_factor: 1, ...o });

describe('sim.frame handling (circuits Run stage)', () => {
  it('drops frames from an older run and out-of-order frames', () => {
    expect(applyFrame(base(), f({ run_id: 'run-1' }))).toBeNull();
    expect(applyFrame(base(), f({ frame: 5 }))).toBeNull();
  });
  it('merges diffs and appends serial', () => {
    const p = applyFrame(base(), f({ leds: { led1: 0 }, serial: 'b\n' }))!;
    expect(p.leds).toEqual({ led1: 0, led2: 0.5 });
    expect(p.serial).toBe('a\nb\n');
    expect(p.sim).toMatchObject({ lastFrame: 6, t: 0.2 });
  });
  it('carries a crash reason', () => {
    expect(applyFrame(base(), f({ state: 'crashed', reason: 'emulator exited 1' }))!.sim).toMatchObject({ state: 'crashed', reason: 'emulator exited 1' });
  });
});
