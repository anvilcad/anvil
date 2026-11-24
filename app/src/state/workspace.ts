import { create } from 'zustand';

// Workspaces (app/docs/workspaces-plan.md): the 3D model, and electronics from
// the anvil-circuits service. Each keeps its own state while the other is shown.
export type WorkspaceId = 'model' | 'electronics';
export const WORKSPACES: { id: WorkspaceId; label: string }[] = [
  { id: 'model', label: 'Model' },
  { id: 'electronics', label: 'Electronics' },
];
/** Electronics stages, in the order a board gets made; every one stays reachable. */
export const STAGES = [
  { n: 1, id: 'schematic', label: 'Schematic' },
  { n: 2, id: 'board', label: 'Board' },
  { n: 3, id: 'firmware', label: 'Firmware' },
  { n: 4, id: 'run', label: 'Run' },
  { n: 5, id: 'case', label: 'Case' },
] as const;
export type StageId = (typeof STAGES)[number]['id'];

export const useWorkspace = create<{ active: WorkspaceId; stage: StageId }>(() => ({ active: 'model', stage: 'schematic' }));
export function setWorkspace(id: WorkspaceId) { useWorkspace.setState({ active: id }); }
export function nextWorkspace() {
  const i = WORKSPACES.findIndex((w) => w.id === useWorkspace.getState().active);
  setWorkspace(WORKSPACES[(i + 1) % WORKSPACES.length].id);
}
export function setStage(stage: StageId) { useWorkspace.setState({ stage }); }

// Links between workspaces: contract section 40 (r53). Status words are the contract's.
export type LinkStatus = 'fresh' | 'stale' | 'broken';
export function linkText(s: LinkStatus, detail?: string): string {
  return s === 'fresh' ? 'up to date with its source'
    : s === 'stale' ? 'the source changed: press Update to bring it in'
      : `broken${detail ? `: ${detail}` : ': the source is missing or cannot be read'}`;
}
/** Owned items a user edited since; the next Update leaves them alone. */
export function overrideCount(link: { id: string }, parts: { origin?: { link: string; override?: boolean } }[], params: Record<string, unknown> = {}): number {
  // a parameter's origin sits on its value object ({value, unit, source, origin}); a bare string has none
  const o = (v: unknown) => (v && typeof v === 'object' ? (v as { origin?: { link: string; override?: boolean } }).origin : undefined);
  return parts.filter((p) => p.origin?.link === link.id && p.origin.override).length
    + Object.values(params).filter((v) => o(v)?.link === link.id && o(v)?.override).length;
}
