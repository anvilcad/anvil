import { describe, it, expect, beforeEach } from 'vitest';
import { comboOf, actionFor, rebind, keysOf, resetAll, conflicts, setOverridesForTest } from '../src/lib/keymap';

const ev = (key: string, m: Partial<{ ctrlKey: boolean; shiftKey: boolean; altKey: boolean; metaKey: boolean }> = {}) =>
  ({ key, ctrlKey: false, shiftKey: false, altKey: false, metaKey: false, ...m });

describe('keymap', () => {
  beforeEach(() => setOverridesForTest({}));
  it('normalises combos', () => {
    expect(comboOf(ev('x'))).toBe('X');
    expect(comboOf(ev('X', { shiftKey: true }))).toBe('Shift+X');
    expect(comboOf(ev('z', { ctrlKey: true, shiftKey: true }))).toBe('Ctrl+Shift+Z');
    expect(comboOf(ev('?', { shiftKey: true }))).toBe('?');
    expect(comboOf(ev('Escape'))).toBe('Escape');
  });
  it('resolves by context', () => {
    expect(actionFor('C', 'sketch')).toBe('sketch.circle');
    expect(actionFor('C', 'model')).toBe(null);
    expect(actionFor('Ctrl+Z', 'sketch')).toBe('sketch.undo');
    expect(actionFor('Ctrl+Z', 'model')).toBe('edit.undo');
    expect(actionFor('Ctrl+S', 'sketch')).toBe('file.save');
  });
  it('every default key is unique within a context', () => {
    for (const ctx of ['model', 'sketch'] as const) {
      const seen = new Map<string, string>();
      for (const id of ['tool.select', 'tool.move', 'tool.sketch', 'tool.measure', 'view.fit', 'view.xray', 'view.section', 'view.isolate', 'sketch.rect', 'sketch.circle', 'sketch.line', 'edit.undo', 'sketch.undo', 'file.save', 'help.keys']) {
        const a = actionFor(keysOf(id)[0], ctx);
        if (a) { const k = keysOf(a)[0]; expect(seen.get(k) ?? a).toBe(a); seen.set(k, a); }
      }
    }
  });
  it('rebinding takes the key from a colliding action in the same context only', () => {
    expect(conflicts('view.xray', 'M').map((a) => a.id)).toEqual(['tool.move']);
    expect(conflicts('view.xray', 'C')).toEqual([]); // C is a sketch-only key
    rebind('view.xray', 'M');
    expect(actionFor('M', 'model')).toBe('view.xray');
    expect(keysOf('tool.move')).toEqual([]);
    resetAll();
    expect(keysOf('tool.move')).toEqual(['M']);
  });
});
