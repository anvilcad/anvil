import { useEffect } from 'react';
import { Viewport } from './viewport/Viewport';
import { ToolStrip } from './panels/ToolStrip';
import { ModelPanel } from './panels/ModelPanel';
import { ResultsPanel, ResultsDrawer } from './panels/ResultsPanel';
import { AskBox, AskDrawer } from './panels/AskBox';
import { fmtQty } from './lib/format';
import { useStore, finishSketch, cancelSketch, undoSketchShape, fitAll, startSketch, NAMED_PLANES } from './state/store';

export function App() {
  useKeys();
  const status = useStore((s) => s.status);
  const client = useStore((s) => s.client);
  const sketch = useStore((s) => s.sketch);
  const selection = useStore((s) => s.selection);
  const toasts = useStore((s) => s.toasts);
  const drawer = useStore((s) => s.resultsDrawer && !!s.result);
  const askDrawer = useStore((s) => s.askDrawer && s.ask.length > 0);
  return (
    <div className="app">
      <Viewport />
      <ToolStrip />
      {askDrawer ? <AskDrawer /> : drawer ? <ResultsDrawer /> : <ModelPanel />}
      <ResultsPanel />
      <AskBox />
      <div className={`conn conn-${status}`} title={client?.url}>
        <span className="conn-dot" />{status === 'open' ? 'Engine connected' : status === 'connecting' ? 'Connecting to engine…' : `Engine offline · retrying ${client?.url ?? ''}`}
      </div>
      {sketch && <div className="mode-pill">Sketching on {sketch.plane}<span>Enter to finish, Esc to cancel</span></div>}
      {!sketch && selection?.pick && (
        <div className="pick-info">
          <span className="pick-ref">{selection.pick.ref}</span>
          <span>{selection.pick.surface}</span>
          <span>{fmtQty(selection.pick.area)}</span>
          {selection.pick.regions.map((r) => <span key={r} className="pick-region">{r}</span>)}
          {selection.pick.frame ? <span className="pick-hint">Drag the face or type a distance to push/pull</span> : <span className="pick-hint">Curved face: push/pull needs a flat face</span>}
        </div>
      )}
      <div className="toasts" aria-live="polite">
        {toasts.map((t) => <div key={t.id} className={`toast toast-${t.tone}`}>{t.text}</div>)}
      </div>
    </div>
  );
}

function useKeys() {
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;
      const s = useStore.getState();
      if (s.sketch) {
        if (e.key === 'Enter') void finishSketch();
        else if (e.key === 'Escape') cancelSketch();
        else if ((e.ctrlKey || e.metaKey) && e.key === 'z') undoSketchShape();
        else if (e.key === 'r') useStore.setState({ tool: 'rect' });
        else if (e.key === 'c') useStore.setState({ tool: 'circle' });
        else if (e.key === 'l') useStore.setState({ tool: 'line' });
        return;
      }
      if (e.key === 'f') fitAll();
      else if (e.key === 'Escape') useStore.setState({ selection: null, highlights: [] });
      else if (e.key === 's') {
        const p = s.selection?.pick;
        if (p?.frame) startSketch(p.ref, p.frame); else startSketch('XY', NAMED_PLANES.XY);
      }
    };
    window.addEventListener('keydown', h);
    return () => window.removeEventListener('keydown', h);
  }, []);
}
