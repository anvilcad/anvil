import { useWorkspace, setWorkspace, WORKSPACES } from '../state/workspace';
import { keyHint } from '../lib/keymap';

/** Workspace tabs, top centre, over whichever workspace is showing. */
export function WorkspaceTabs() {
  const active = useWorkspace((s) => s.active);
  return (
    <nav className="ws-tabs seg" role="tablist" aria-label="Workspaces" title={`Switch workspace (${keyHint('workspace.next')})`}>
      {WORKSPACES.map((w) => (
        <button key={w.id} role="tab" aria-selected={active === w.id} className={active === w.id ? 'is-on' : ''} onClick={() => setWorkspace(w.id)}>{w.label}</button>
      ))}
    </nav>
  );
}
