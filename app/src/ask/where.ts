import { useStore } from '../state/store';
import { useWorkspace } from '../state/workspace';

// Contract section 41 (r55): where the user is, sent on every agent.ask / agent.advise.
// The field is `where` (agent.advise already has a free-text `context`).
export interface WhereSel { service: 'engine' | 'anvil-circuits'; kind: 'part' | 'face' | 'symbol' | 'footprint' | 'net' | 'pin' | 'diagram_part' | 'wire'; id: string; label?: string }
export interface Where { workspace: 'model' | 'electronics'; stage?: string; selection?: WhereSel[]; link?: string }

/** Electronics selections are set by that workspace (circuits ids); the model's come from the store. */
let circuitsSelection: WhereSel[] = [];
export function setCircuitsSelection(sel: WhereSel[]) { circuitsSelection = sel; }

export function whereNow(): Where {
  const ws = useWorkspace.getState();
  if (ws.active === 'electronics') {
    return { workspace: 'electronics', stage: ws.stage, ...(circuitsSelection.length ? { selection: circuitsSelection } : {}) };
  }
  const s = useStore.getState();
  const sel: WhereSel[] = [];
  if (s.selection?.pick) sel.push({ service: 'engine', kind: 'face', id: `${s.selection.part} ${s.selection.pick.ref}`, label: s.selection.pick.surface });
  else if (s.activePart) sel.push({ service: 'engine', kind: 'part', id: s.activePart });
  // a selected part that a link owns (section 40) names that link
  const owner = s.project?.parts.find((p) => p.id === (s.selection?.part ?? s.activePart))?.origin?.link;
  return { workspace: 'model', ...(sel.length ? { selection: sel } : {}), ...(owner ? { link: owner } : {}) };
}
