import { create } from 'zustand';
import * as THREE from 'three';
import { useStore } from './store';
import type { SectionState } from './store';
import { materialLook, partColor } from '../lib/colors';

/**
 * How parts are looked at while modelling: per-part display, global x-ray,
 * isolate, and a modelling section plane that is independent of results.
 * Purely visual; nothing here reaches the engine.
 */
export type PartMode = 'shown' | 'xray' | 'hidden';
export interface ViewState {
  parts: Record<string, PartMode>;
  xray: boolean;
  isolate: string | null;
  cut: SectionState | null; // mm, same convention as the result section
  colorMode: 'material' | 'part';
  /** per-part colour overrides for the open project; kept in localStorage until the document can hold them */
  colors: Record<string, string>;
  /** Krita-style layers (plan): show, lock, fade a whole source at once */
  layers: { mechanical: { visible: boolean; locked: boolean; opacity: number }; markup: { visible: boolean }; loads: { visible: boolean } };
}
const PREFS = 'anvil.view.v1';
function loadPrefs(): { colorMode?: 'material' | 'part'; colors?: Record<string, Record<string, string>> } {
  try { return JSON.parse(globalThis.localStorage?.getItem(PREFS) ?? '{}'); } catch { return {}; }
}
function savePrefs(patch: { colorMode?: 'material' | 'part'; colors?: Record<string, Record<string, string>> }) {
  try { globalThis.localStorage?.setItem(PREFS, JSON.stringify({ ...loadPrefs(), ...patch })); } catch { /* storage blocked: lasts this session */ }
}
export const useView = create<ViewState>(() => ({ parts: {}, xray: false, isolate: null, cut: null, colorMode: loadPrefs().colorMode ?? 'material', colors: {}, layers: { mechanical: { visible: true, locked: false, opacity: 1 }, markup: { visible: true }, loads: { visible: true } } }));

function projectKey(): string {
  const s = useStore.getState();
  return s.projectPath ?? s.project?.name ?? 'untitled';
}
/** Called when a project is loaded: bring back its colour overrides. */
export function loadProjectColors() { useView.setState({ colors: loadPrefs().colors?.[projectKey()] ?? {} }); }
/**
 * Contract r27: the document holds display colours (part.set_color, undoable).
 * An engine without the method keeps them in this machine's localStorage instead.
 */
let engineColors = true;
export async function setPartColor(part: string, color: string | null) {
  if (engineColors) {
    try {
      await useStore.getState().client!.call('part.set_color', { id: part, color });
      if (useView.getState().colors[part]) setLocalColor(part, null); // the document has it now
      return;
    } catch (e) {
      if ((e as { code?: number }).code !== -32601) throw e;
      engineColors = false;
    }
  }
  setLocalColor(part, color);
}
function setLocalColor(part: string, color: string | null) {
  const colors = { ...useView.getState().colors };
  if (color) colors[part] = color; else delete colors[part];
  useView.setState({ colors });
  const all = loadPrefs().colors ?? {};
  savePrefs({ colors: { ...all, [projectKey()]: colors } });
}
export function setColorMode(m: 'material' | 'part') { useView.setState({ colorMode: m }); savePrefs({ colorMode: m }); }

export type Look = 'solid' | 'xray' | 'ghost' | 'hidden';
/** What one part looks like now. Ghost = drawn faintly and not pickable. */
export function lookOf(v: ViewState, part: string): Look {
  const m = v.parts[part] ?? 'shown';
  if (m === 'hidden' || !v.layers.mechanical.visible) return 'hidden';
  if (v.isolate && v.isolate !== part) return 'ghost';
  if (m === 'xray' || v.xray) return 'xray';
  return 'solid';
}

const NEXT: Record<PartMode, PartMode> = { shown: 'xray', xray: 'hidden', hidden: 'shown' };
export function cyclePartMode(part: string) {
  useView.setState((v) => ({ parts: { ...v.parts, [part]: NEXT[v.parts[part] ?? 'shown'] } }));
}
export function setPartMode(part: string, m: PartMode) {
  useView.setState((v) => ({ parts: { ...v.parts, [part]: m } }));
}
export function toggleXray() { useView.setState((v) => ({ xray: !v.xray })); }
/** Isolate the given part (or the active one); again, or with another part isolated, restores. */
export function toggleIsolate(part?: string | null) {
  const p = part ?? useStore.getState().activePart;
  useView.setState((v) => ({ isolate: v.isolate || !p ? null : p }));
}

/** Bounding box of every visible part, mm. */
export function modelBox(): THREE.Box3 {
  const b = new THREE.Box3();
  const v = useView.getState();
  for (const t of Object.values(useStore.getState().meshes)) {
    if (lookOf(v, t.part) === 'hidden' || !t.bbox) continue;
    const [lo, hi] = t.bbox;
    b.expandByPoint(new THREE.Vector3(lo[0] * 1000, lo[1] * 1000, lo[2] * 1000));
    b.expandByPoint(new THREE.Vector3(hi[0] * 1000, hi[1] * 1000, hi[2] * 1000));
  }
  return b;
}
export function cutRange(axis: 'x' | 'y' | 'z'): [number, number] {
  const b = modelBox();
  if (b.isEmpty()) return [-50, 50];
  return [b.min[axis], b.max[axis]];
}
export function toggleCut() {
  const v = useView.getState();
  if (v.cut) { useView.setState({ cut: null }); return; }
  const [lo, hi] = cutRange('x');
  useView.setState({ cut: { axis: 'x', offset: Number(((lo + hi) / 2).toFixed(2)), flip: false } });
}
export function setCut(p: Partial<SectionState>) {
  const c = useView.getState().cut;
  if (!c) return;
  const next = { ...c, ...p };
  if (p.axis && p.axis !== c.axis) { const [lo, hi] = cutRange(p.axis); next.offset = Number(((lo + hi) / 2).toFixed(2)); }
  useView.setState({ cut: next });
}

/** The colour a part is drawn in: override, else by material or by part order. */
export function colorOf(part: string): string {
  const v = useView.getState();
  const parts = useStore.getState().project?.parts ?? [];
  const doc = (parts.find((p) => p.id === part) as { color?: string } | undefined)?.color;
  if (doc) return doc;
  if (v.colors[part]) return v.colors[part];
  if (v.colorMode === 'part') return partColor(parts.findIndex((p) => p.id === part));
  const p = parts.find((q) => q.id === part);
  return materialLook(p?.material).color;
}
/** Subscribes to everything colorOf reads. */
export function usePartColor(part: string): string {
  useView((v) => v.colors[part] ?? v.colorMode);
  useStore((s) => s.project?.parts.find((p) => p.id === part)?.material ?? '');
  useStore((s) => (s.project?.parts.find((p) => p.id === part) as { color?: string } | undefined)?.color ?? '');
  useStore((s) => s.project?.parts.length ?? 0);
  return colorOf(part);
}

useStore.subscribe((s, prev) => {
  if (s.projectPath !== prev.projectPath || s.project?.name !== prev.project?.name) loadProjectColors();
});

export function setLayer<K extends keyof ViewState['layers']>(k: K, patch: Partial<ViewState['layers'][K]>) {
  useView.setState((v) => ({ layers: { ...v.layers, [k]: { ...v.layers[k], ...patch } } }));
}
