import { describe, it, expect } from 'vitest';
import { appendSerial, batchOf, flattenInputs } from '../src/state/live';
import { deadzone, axisToRange, bindingText, isTypingTarget } from '../src/lib/bindings';

// shapes captured from the live motion service (button-servo, 77ee7b9) and circuits 44e0b81
const board = [{ part: 'btn', type: 'wokwi-pushbutton', label: 'Button on D2', board_pins: ['D2'], controls: [{ control: 'pressed', kind: 'bool' as const }] },
  { part: 'joy', type: 'wokwi-analog-joystick', controls: [{ control: 'x', kind: 'range' as const, range: [-1, 1] as [number, number] }, { control: 'y', kind: 'range' as const, range: [-1, 1] as [number, number] }, { control: 'pressed', kind: 'bool' as const }] }];
const controls = [{ name: 'target', unit: 'deg', range: [-90, 90] as [number, number], default: 0, label: 'Target angle' }];

describe('live inputs (CONTRACT 55)', () => {
  it('flattens board inputs and study controls with labels and defaults', () => {
    const f = flattenInputs(board, controls);
    expect(f.map((i) => i.key)).toEqual(['board:btn.pressed', 'board:joy.x', 'board:joy.y', 'board:joy.pressed', 'study:target']);
    expect(f[0].label).toBe('Button on D2');
    expect(f[1].label).toBe('analog joystick joy: x');
    expect(f[1].def).toBe(0);
    expect(f[4]).toMatchObject({ label: 'Target angle', def: 0, unit: 'deg' });
  });
  it('batches the latest value per input as one run.input list', () => {
    const f = flattenInputs(board, controls);
    expect(batchOf({ 'board:joy.x': 0.5, 'board:joy.y': -0.2, 'study:target': 45, 'board:gone.x': 1 }, f)).toEqual([
      { part: 'joy', control: 'x', value: 0.5 }, { part: 'joy', control: 'y', value: -0.2 }, { control: 'target', value: 45 }]);
  });
  it('splits serial text into lines, keeps the unfinished one, caps the log', () => {
    let s = appendSerial([], '', 'pressed\r\nrel');
    expect(s).toEqual({ lines: ['pressed'], partial: 'rel' });
    s = appendSerial(s.lines, s.partial, 'eased\r\n');
    expect(s).toEqual({ lines: ['pressed', 'released'], partial: '' });
    const many = appendSerial([], '', Array.from({ length: 2005 }, (_, k) => `l${k}`).join('\n') + '\n');
    expect(many.lines).toHaveLength(2000);
    expect(many.lines[0]).toBe('l5');
  });
});

describe('bindings', () => {
  it('applies a deadzone and maps a stick onto a range', () => {
    expect(deadzone(0.1)).toBe(0);
    expect(deadzone(1)).toBe(1);
    expect(deadzone(-0.56)).toBeCloseTo(-0.5);
    expect(axisToRange(0, [-90, 90])).toBe(0);
    expect(axisToRange(1, [0, 1])).toBe(1);
  });
  it('names a binding the way a person would', () => {
    expect(bindingText({ type: 'key', code: 'KeyA' })).toBe('A');
    expect(bindingText({ type: 'pad', pad: 0, axis: 1 })).toBe('pad 1 stick 2');
    expect(bindingText({ type: 'pad', pad: 0, button: 0 })).toBe('pad 1 button 1');
  });
  it('never takes keys from text fields or buttons', () => {
    expect(isTypingTarget({ tagName: 'INPUT' } as any)).toBe(true);
    expect(isTypingTarget({ tagName: 'BUTTON' } as any)).toBe(true);
    expect(isTypingTarget({ tagName: 'CANVAS' } as any)).toBe(false);
  });
});

import { enqueue } from '../src/state/live';
describe('input queue', () => {
  it('a tap within one frame keeps both the press and the release, in order', () => {
    let q = enqueue([], 'board:btn.pressed', true);
    q = enqueue(q, 'board:btn.pressed', false);
    expect(q).toEqual([{ 'board:btn.pressed': true }, { 'board:btn.pressed': false }]);
  });
  it('a slider keeps only its latest value, alongside other inputs in the same batch', () => {
    let q = enqueue([], 'board:joy.x', 0.1);
    q = enqueue(q, 'board:joy.y', 0.2);
    q = enqueue(q, 'board:joy.x', 0.3);
    expect(q).toEqual([{ 'board:joy.x': 0.3, 'board:joy.y': 0.2 }]);
  });
});
