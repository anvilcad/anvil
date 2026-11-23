import { create } from 'zustand';
import type { Vec3, Pick } from '../rpc/types';
import { useStore, rpc, toast } from './store';

/**
 * Marks drawn on the model to show the agent something (contract 23.3).
 * Points are metres on the model's surfaces; `faces` names what they touch.
 * Session state, not document state: nothing here is undoable or saved.
 */
export type MarkKind = 'stroke' | 'circle' | 'arrow' | 'pin';
export interface Mark { id: string; kind: MarkKind; points: Vec3[]; faces: { part: string; ref: string }[]; note?: string }
interface MarkupState {
  tool: MarkKind | null;
  items: Mark[];
  /** the mark being drawn, in mm (scene units) */
  draft: { kind: MarkKind; points: [number, number, number][] } | null;
  /** false once the engine answered "method not found": marks stay local */
  engine: boolean;
  editing: string | null;
}
export const useMarkup = create<MarkupState>(() => ({ tool: null, items: [], draft: null, engine: true, editing: null }));

let seq = 0;
export function setMarkTool(tool: MarkKind | null) { useMarkup.setState({ tool, draft: null }); }
export function toggleMarkup() { setMarkTool(useMarkup.getState().tool ? null : 'circle'); }

/** Finish a drawn mark: points in mm, the faces it crossed by index; refs come from geometry.pick. */
export async function addMark(kind: MarkKind, pointsMm: [number, number, number][], faceIdx: { part: string; face_index: number }[]) {
  const id = `m${++seq}`;
  const uniq = [...new Map(faceIdx.map((f) => [`${f.part}#${f.face_index}`, f])).values()].slice(0, 12);
  const picks = await Promise.all(uniq.map((f) => rpc<Pick>('geometry.pick', f).catch(() => null)));
  const faces = [...new Map(picks.filter(Boolean).map((p) => [`${p!.part}#${p!.ref}`, { part: p!.part, ref: p!.ref }])).values()];
  const points = pointsMm.map((p) => p.map((x) => Number((x / 1000).toPrecision(7))) as Vec3);
  useMarkup.setState((s) => ({ items: [...s.items, { id, kind, points, faces }], editing: kind === 'pin' ? id : s.editing }));
  void syncMarks();
}
export function removeMark(id: string) { useMarkup.setState((s) => ({ items: s.items.filter((m) => m.id !== id) })); void syncMarks(); }
export function undoMark() { const it = useMarkup.getState().items; if (it.length) removeMark(it[it.length - 1].id); }
export function clearMarks() { useMarkup.setState({ items: [], editing: null }); void syncMarks(); }
export function setMarkNote(id: string, note: string) {
  useMarkup.setState((s) => ({ items: s.items.map((m) => (m.id === id ? { ...m, note: note || undefined } : m)), editing: null }));
  void syncMarks();
}

/** The contract shape, without client-only fields. */
export function wireMarks() { return useMarkup.getState().items.map(({ id, kind, points, faces, note }) => ({ id, kind, points, faces, ...(note ? { note } : {}) })); }

/**
 * Send the marks to the engine (annotations.set). With `snapshot`, also the
 * viewport as a PNG with the marks drawn: the marks are part of the 3D scene,
 * so the picture is the canvas itself and cannot drift from what was drawn.
 */
export async function syncMarks(opts: { snapshot?: boolean } = {}): Promise<string | null> {
  const st = useMarkup.getState();
  const items = wireMarks();
  const png = opts.snapshot ? captureViewport() : null;
  if (!st.engine) return png;
  try {
    await rpc('annotations.set', { items, ...(png ? { snapshot: png.replace(/^data:image\/png;base64,/, '') } : {}) });
  } catch (e) {
    if ((e as { code?: number }).code === -32601) { useMarkup.setState({ engine: false }); toast('This engine does not take annotations yet; the marks stay on screen only.'); }
  }
  return png;
}

/**
 * The viewport as a PNG, cropped to what is not covered: the side sheet on
 * the right and the result/Ask bars at the bottom overlay the canvas, and the
 * agent should get the model, not empty canvas behind a panel.
 */
export function captureViewport(): string | null {
  const c = document.querySelector('.viewport canvas') as HTMLCanvasElement | null;
  if (!c) return null;
  try {
    const r = c.getBoundingClientRect();
    const sx = c.width / r.width, sy = c.height / r.height;
    const sheet = document.querySelector('aside.sheet')?.getBoundingClientRect();
    const bottom = [...document.querySelectorAll('.results, .ask')].map((e) => e.getBoundingClientRect().top).filter((t) => t > r.top + r.height / 2);
    const right = sheet && sheet.left > r.left + r.width / 2 ? sheet.left - r.left - 8 : r.width;
    const low = bottom.length ? Math.min(...bottom) - r.top - 8 : r.height;
    const w = Math.round(right * sx), h = Math.round(low * sy);
    // contract r28 caps the PNG at 2 MB (base64 is 4/3 of that); shrink until it fits
    for (let scale = 1; scale > 0.2; scale *= 0.75) {
      const out = document.createElement('canvas');
      out.width = Math.round(w * scale); out.height = Math.round(h * scale);
      out.getContext('2d')!.drawImage(c, 0, 0, w, h, 0, 0, out.width, out.height);
      const url = out.toDataURL('image/png');
      if ((url.length - 22) * 0.75 <= 2 * 1024 * 1024) return url;
    }
    return null;
  } catch { return null; }
}

// a new project starts with no marks
useStore.subscribe((s, prev) => { if (s.projectPath !== prev.projectPath || s.project?.name !== prev.project?.name) useMarkup.setState({ items: [], draft: null, editing: null }); });
