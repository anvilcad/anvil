import { create } from 'zustand';
import { explain } from '../ask/transport';

// After a solve, in plain mode: agent.explain (anvil-ba 55d3085) gives at most two plain sentences
// about the result. Its numbers come from the result and are screened; unmatched_numbers means a
// number in the text matches nothing in the result, and the line says "unverified".
export interface Explained { state: 'running' | 'done' | 'failed'; text?: string; unverified?: boolean }
export const useExplain = create<Record<string, Explained>>(() => ({}));

export function requestExplain(study: string) {
  useExplain.setState({ [study]: { state: 'running' } });
  void explain(study, (ev) => {
    if (ev.kind === 'done') useExplain.setState({ [study]: ev.ok ? { state: 'done', text: ev.plain ?? ev.text, unverified: !!ev.unmatched?.length } : { state: 'failed', text: ev.text } });
    else if (ev.kind === 'unavailable') useExplain.setState({ [study]: { state: 'failed' } });
  });
}
