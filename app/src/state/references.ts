import { create } from 'zustand';

// Contract 57 (r99, approved 2026-12-08): part.delete and assembly.instance_delete refuse when something still uses
// the target (a suit part, a surface condition) and name what; the same call with remove_references: true removes
// those too. The app asks first, and never fails silently: with no references in the error, its text is shown.

export interface Reference { kind?: string; id?: string; label?: string; text?: string }
interface Ask { what: string; message: string; refs: Reference[]; resolve: (yes: boolean) => void }
export const useReferenceAsk = create<{ ask: Ask | null }>(() => ({ ask: null }));

/** The references a refused delete names (error.data.references), or null when the error is about something else. */
export function referencesOf(e: unknown): Reference[] | null {
  const refs = (e as { data?: { references?: unknown } } | null)?.data?.references;
  if (!Array.isArray(refs) || !refs.length) return null;
  return refs.map((r) => (typeof r === 'string' ? { text: r } : (r as Reference)));
}
export const referenceText = (r: Reference) => r.label ?? r.text ?? [r.kind?.replace(/_/g, ' '), r.id].filter(Boolean).join(' ');

function askRemove(what: string, message: string, refs: Reference[]): Promise<boolean> {
  return new Promise((resolve) => {
    useReferenceAsk.getState().ask?.resolve(false);
    useReferenceAsk.setState({ ask: { what, message, refs, resolve: (yes) => { useReferenceAsk.setState({ ask: null }); resolve(yes); } } });
  });
}

/** A delete that may be refused for its references: ask, then retry with remove_references. null = the user cancelled.
 *  Any other error is rethrown for the caller to show. */
export async function deleteWithReferences<T>(call: (method: string, params: Record<string, unknown>) => Promise<T>, method: string, params: Record<string, unknown>, what: string): Promise<T | null> {
  try { return await call(method, params); }
  catch (e) {
    const refs = referencesOf(e);
    if (!refs) throw e;
    if (!(await askRemove(what, (e as Error).message, refs))) return null;
    return await call(method, { ...params, remove_references: true });
  }
}

/** Calls that can be refused this way (contract 57): a proposal's step of these kinds goes through the question too. */
export const REFUSING_DELETES = new Set(['part.delete', 'assembly.instance_delete']);
