/**
 * Every keyboard shortcut in one table: the key handler, the tooltips and
 * the `?` sheet all read it, so they cannot disagree. Remaps are stored in
 * localStorage (per machine, not in the project).
 */
export type KeyContext = 'model' | 'sketch' | 'any';
export interface KeyAction { id: string; label: string; group: string; keys: string[]; when: KeyContext }

export const ACTIONS: KeyAction[] = [
  { id: 'tool.select', label: 'Select and push/pull', group: 'Tools', keys: ['V'], when: 'model' },
  { id: 'tool.move', label: 'Move or rotate the active part', group: 'Tools', keys: ['M'], when: 'model' },
  { id: 'tool.sketch', label: 'Sketch on the selected face, or on XY', group: 'Tools', keys: ['S'], when: 'model' },
  { id: 'tool.measure', label: 'Measure', group: 'Tools', keys: ['D'], when: 'model' },
  { id: 'pick.cycle', label: 'Cycle what a click picks: edge, face, whole part', group: 'Tools', keys: ['Tab'], when: 'model' },
  { id: 'escape', label: 'Clear the selection, leave the tool', group: 'Tools', keys: ['Escape'], when: 'model' },
  { id: 'markup.toggle', label: 'Mark up the model for the agent', group: 'Tools', keys: ['A'], when: 'model' },
  { id: 'ask.focus', label: 'Type a question to the agent', group: 'Tools', keys: ['/'], when: 'model' },

  { id: 'sketch.rect', label: 'Rectangle', group: 'Sketch', keys: ['R'], when: 'sketch' },
  { id: 'sketch.circle', label: 'Circle', group: 'Sketch', keys: ['C'], when: 'sketch' },
  { id: 'sketch.line', label: 'Line', group: 'Sketch', keys: ['L'], when: 'sketch' },
  { id: 'sketch.undo', label: 'Undo the last shape', group: 'Sketch', keys: ['Ctrl+Z'], when: 'sketch' },
  { id: 'sketch.finish', label: 'Finish the sketch', group: 'Sketch', keys: ['Enter'], when: 'sketch' },
  { id: 'sketch.cancel', label: 'Cancel the sketch', group: 'Sketch', keys: ['Escape'], when: 'sketch' },

  { id: 'view.fit', label: 'Fit everything in view', group: 'View', keys: ['F'], when: 'model' },
  { id: 'view.front', label: 'Front view', group: 'View', keys: ['1'], when: 'model' },
  { id: 'view.right', label: 'Right view', group: 'View', keys: ['2'], when: 'model' },
  { id: 'view.top', label: 'Top view', group: 'View', keys: ['3'], when: 'model' },
  { id: 'view.iso', label: 'Isometric view', group: 'View', keys: ['0'], when: 'model' },
  { id: 'view.xray', label: 'X-ray every part', group: 'View', keys: ['X'], when: 'model' },
  { id: 'view.section', label: 'Section the model', group: 'View', keys: ['Shift+X'], when: 'model' },
  { id: 'view.isolate', label: 'Isolate the active part / show all', group: 'View', keys: ['I'], when: 'model' },

  { id: 'edit.undo', label: 'Undo', group: 'Project', keys: ['Ctrl+Z'], when: 'model' },
  { id: 'edit.redo', label: 'Redo', group: 'Project', keys: ['Ctrl+Shift+Z', 'Ctrl+Y'], when: 'model' },
  { id: 'file.new', label: 'New project', group: 'Project', keys: ['Ctrl+N'], when: 'any' },
  { id: 'file.open', label: 'Open project', group: 'Project', keys: ['Ctrl+O'], when: 'any' },
  { id: 'file.save', label: 'Save', group: 'Project', keys: ['Ctrl+S'], when: 'any' },
  { id: 'file.saveAs', label: 'Save as', group: 'Project', keys: ['Ctrl+Shift+S'], when: 'any' },
  { id: 'workspace.next', label: 'Next workspace (Model, Electronics)', group: 'Project', keys: ['Ctrl+Tab'], when: 'any' },
  { id: 'file.export', label: 'Export parts (STL, 3MF, STEP) and the bill of materials', group: 'Project', keys: ['Ctrl+E'], when: 'any' },
  { id: 'workshop.open', label: 'Workshop: your machines, stock, skills and safety rules', group: 'Project', keys: ['W'], when: 'model' },
  { id: 'help.keys', label: 'Show these shortcuts', group: 'Project', keys: ['?'], when: 'any' },
];

const STORE = 'anvil.keymap.v1';
type Overrides = Record<string, string[]>;
let overrides: Overrides = load();
const listeners = new Set<() => void>();

function load(): Overrides {
  try { return JSON.parse(globalThis.localStorage?.getItem(STORE) ?? '{}') as Overrides; } catch { return {}; }
}
function save() {
  try { globalThis.localStorage?.setItem(STORE, JSON.stringify(overrides)); } catch { /* storage blocked: remaps last for this session */ }
  listeners.forEach((f) => f());
}
export function onKeymapChange(f: () => void) { listeners.add(f); return () => { listeners.delete(f); }; }
export function setOverridesForTest(o: Overrides) { overrides = o; }

export function keysOf(id: string): string[] {
  return overrides[id] ?? ACTIONS.find((a) => a.id === id)?.keys ?? [];
}
/** First key of an action, for tooltips ("" if unbound). */
export function keyHint(id: string): string { return keysOf(id)[0] ?? ''; }
export function isRemapped(id: string) { return id in overrides; }

/**
 * A KeyboardEvent as a combo string: "Ctrl+Shift+Z", "X", "Shift+X", "?",
 * "Escape". Letters are upper case and carry Shift explicitly; other printable
 * characters are taken as typed ("?" not "Shift+/"), since their shift state
 * depends on the keyboard layout.
 */
export function comboOf(e: Pick<KeyboardEvent, 'key' | 'ctrlKey' | 'metaKey' | 'shiftKey' | 'altKey'>): string {
  let k = e.key;
  if (k === ' ') k = 'Space';
  const letter = /^[a-z]$/i.test(k);
  const printable = k.length === 1 && !letter;
  const mods: string[] = [];
  if (e.ctrlKey || e.metaKey) mods.push('Ctrl');
  if (e.altKey) mods.push('Alt');
  if (e.shiftKey && !printable) mods.push('Shift');
  return [...mods, letter ? k.toUpperCase() : k].join('+');
}

/** 'other': a workspace without model keys (Electronics); only 'any' actions apply there. */
export function contextApplies(when: KeyContext, ctx: 'model' | 'sketch' | 'other') { return when === 'any' || when === ctx; }

/** The action bound to this combo in this context, if any. */
export function actionFor(combo: string, ctx: 'model' | 'sketch' | 'other'): string | null {
  for (const a of ACTIONS) if (contextApplies(a.when, ctx) && keysOf(a.id).includes(combo)) return a.id;
  return null;
}

/** Actions that would collide with `combo` if it were given to `id` (same context overlap). */
export function conflicts(id: string, combo: string): KeyAction[] {
  const me = ACTIONS.find((a) => a.id === id)!;
  return ACTIONS.filter((a) => a.id !== id && keysOf(a.id).includes(combo) &&
    (a.when === 'any' || me.when === 'any' || a.when === me.when));
}

/** Bind `combo` to `id` (replacing its keys); colliding actions lose that combo. */
export function rebind(id: string, combo: string) {
  for (const c of conflicts(id, combo)) overrides[c.id] = keysOf(c.id).filter((k) => k !== combo);
  overrides[id] = [combo];
  save();
}
export function resetKey(id: string) { delete overrides[id]; save(); }
export function resetAll() { overrides = {}; save(); }
