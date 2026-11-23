import { create } from 'zustand';
import { useStore, rpc, toast } from './store';

/**
 * Requirements and locks (contract 23.2). Both live in the document
 * (project.requirements, project.locks); this module asks the engine for the
 * live status and edits them. Locks only bind agent connections: the user's
 * own edits still go through.
 */
export interface Requirement { id: string; text: string; expr?: string; kind: 'geometry' | 'performance'; hard: boolean }
export interface ReqStatus { id: string; status: 'pass' | 'fail' | 'warn' | 'not_run' | 'guidance'; value?: number | string; value_si?: number; detail?: string }
interface ReqState { status: Record<string, ReqStatus>; supported: boolean; locksSupported: boolean; evaluating: boolean }
export const useReqs = create<ReqState>(() => ({ status: {}, supported: true, locksSupported: true, evaluating: false }));

const NOT_FOUND = -32601;
const notFound = (e: unknown) => (e as { code?: number }).code === NOT_FOUND;

export function useRequirements(): Requirement[] {
  return useStore((s) => ((s.project as unknown as { requirements?: Requirement[] })?.requirements) ?? NONE_R);
}
export function useLocks(): string[] {
  const l = useStore((s) => ((s.project as unknown as { locks?: { target: string }[] })?.locks) ?? NONE_L);
  return l.map((x) => x.target);
}
const NONE_R: Requirement[] = [];
const NONE_L: { target: string }[] = [];

let timer: ReturnType<typeof setTimeout> | null = null;
export function evalSoon() { if (timer) clearTimeout(timer); timer = setTimeout(() => void evalNow(), 200); }
export async function evalNow() {
  if (!useReqs.getState().supported) return;
  useReqs.setState({ evaluating: true });
  try {
    const r = await rpc<{ status: ReqStatus[] }>('requirements.eval', {});
    useReqs.setState({ status: Object.fromEntries(r.status.map((x) => [x.id, x])) });
  } catch (e) {
    if (notFound(e)) useReqs.setState({ supported: false });
  } finally { useReqs.setState({ evaluating: false }); }
}

let rseq = 0;
export async function putRequirement(r: Omit<Requirement, 'id'> & { id?: string }) {
  const existing = new Set((useStore.getState().project as unknown as { requirements?: Requirement[] })?.requirements?.map((x) => x.id));
  let id = r.id; while (!id || (!r.id && existing.has(id))) id = `req${++rseq}`;
  try { await rpc('requirements.put', { requirement: { ...r, id } }); return true; }
  catch (e) { toast(notFound(e) ? 'This engine does not keep requirements yet.' : `Requirement not added: ${(e as Error).message}`, 'error'); return false; }
}
export async function deleteRequirement(id: string) {
  try { await rpc('requirements.delete', { id }); } catch (e) { toast(`Not removed: ${(e as Error).message}`, 'error'); }
}
export async function setLock(target: string, locked: boolean) {
  try { await rpc('locks.set', { target, locked }); }
  catch (e) {
    if (notFound(e)) { useReqs.setState({ locksSupported: false }); toast('This engine cannot lock things yet.', 'error'); }
    else toast(`Lock not changed: ${(e as Error).message}`, 'error');
  }
}

// status follows the model and the results: every document change and every new result
useStore.subscribe((s, prev) => {
  if (s.project !== prev.project || s.result !== prev.result) evalSoon();
  if (s.status === 'open' && prev.status !== 'open') useReqs.setState({ supported: true, locksSupported: true });
});
