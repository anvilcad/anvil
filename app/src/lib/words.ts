import { create } from 'zustand';

// Plain mode (contract r58 section 43, app/docs/plain-mode.md). It changes words and what is shown
// first, never capability or numbers: every plain word maps to one engineering control, so a
// project looks the same in both modes underneath.
export type Mode = 'plain' | 'engineer';
const KEY = 'anvil.mode.v1';
function load(): Mode | null { try { const m = globalThis.localStorage?.getItem(KEY); return m === 'plain' || m === 'engineer' ? m : null; } catch { return null; } }
/** null = never asked (the first-run question shows); the app behaves as plain until answered */
export const useMode = create<{ mode: Mode | null }>(() => ({ mode: load() }));
export function setMode(mode: Mode) { useMode.setState({ mode }); try { globalThis.localStorage?.setItem(KEY, mode); } catch { /* storage blocked: this session only */ } }
export const modeNow = (): Mode => useMode.getState().mode ?? 'plain';

/** [plain, engineer] */
const W = {
  select: ['Pick and pull', 'Select and push/pull'],
  move: ['Move or turn this part', 'Move or rotate the active part'],
  sketchOn: ['Draw on', 'Sketch on'],
  sketchPlane: ['Draw on the floor', 'Sketch on a plane'],
  sketching: ['Drawing on', 'Sketching on'],
  finishSketch: ['Done drawing', 'Finish sketch'],
  cancelSketch: ['Cancel drawing', 'Cancel sketch'],
  undoShape: ['Undo the last shape', 'Undo last shape'],
  measure: ['Measure', 'Measure'],
  xray: ['See through every part', 'X-ray: see through every part'],
  section: ['Cut the view open', 'Section the model'],
  requirements: ['Must stay true', 'Requirements'],
  parameters: ['Sizes', 'Parameters'],
  history: ['Parts and steps', 'History'],
  solve: ['Run the check', 'Solve'],
  solveAgain: ['Run the check again', 'Solve again'],
  notSolved: ['Not checked yet', 'Not solved yet'],
  details: ['Details', 'Details'],
} as const;
export type WordKey = keyof typeof W;
export function word(k: WordKey, mode: Mode = modeNow()): string { return W[k][mode === 'plain' ? 0 : 1]; }
export function useWord(): (k: WordKey) => string { const m = useMode((s) => s.mode) ?? 'plain'; return (k) => word(k, m); }

/** XY, XZ, YZ in shop words; a face ref stays as it is in both modes ("this face" needs the selection). */
const PLANES: Record<string, string> = { XY: 'the floor', XZ: 'the front wall', YZ: 'the side wall' };
export function planeName(p: string, mode: Mode = modeNow()): string { return mode === 'plain' ? PLANES[p] ?? 'a face' : p; }

/** A parameter as a person reads it: its label when it has one ("Arm length"), else the name with spaces. */
export function paramLabel(name: string, labels: Record<string, { label?: string }> | undefined): string {
  return labels?.[name]?.label || name.replace(/_/g, ' ');
}
