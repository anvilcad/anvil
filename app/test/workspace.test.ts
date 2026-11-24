import { describe, it, expect } from 'vitest';
import { linkText, overrideCount, nextWorkspace, useWorkspace } from '../src/state/workspace';
import { actionFor } from '../src/lib/keymap';

describe('workspaces', () => {
  it('Ctrl+Tab cycles Model and Electronics', () => {
    expect(useWorkspace.getState().active).toBe('model');
    nextWorkspace(); expect(useWorkspace.getState().active).toBe('electronics');
    nextWorkspace(); expect(useWorkspace.getState().active).toBe('model');
  });
  it('model keys do not act in another workspace; project keys do', () => {
    expect(actionFor('V', 'other')).toBeNull();
    expect(actionFor('Ctrl+S', 'other')).toBe('file.save');
    expect(actionFor('Ctrl+Tab', 'model')).toBe('workspace.next');
  });
});

describe('links (contract section 40)', () => {
  it('says what each status means', () => {
    expect(linkText('stale')).toMatch(/Update/);
    expect(linkText('broken', 'blinky.kicad_pcb is missing')).toBe('broken: blinky.kicad_pcb is missing');
  });
  it('counts overridden parts and parameters of this link only', () => {
    const parts = [{ origin: { link: 'blinky', ref: 'U1', override: true } }, { origin: { link: 'blinky', ref: 'D1' } }, { origin: { link: 'other', ref: 'X', override: true } }, {}];
    const params = { P_U1: { value: 0.2, unit: 'W', origin: { link: 'blinky', ref: 'U1', override: true } }, L: '10 mm' };
    expect(overrideCount({ id: 'blinky' }, parts, params)).toBe(2);
  });
});
