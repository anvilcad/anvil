import { useEffect } from 'react';
import { Viewport } from './viewport/Viewport';
import { useView, toggleXray, toggleCut, toggleIsolate } from './state/view';
import { CutBar } from './panels/CutBar';
import { ToolStrip } from './panels/ToolStrip';
import { ModelPanel } from './panels/ModelPanel';
import { ResultsPanel, ResultsDrawer } from './panels/ResultsPanel';
import { AskBox, AskDrawer } from './panels/AskBox';
import { fmtQty } from './lib/format';
import { Icon } from './panels/Icon';
import { cyclePick, fmtMeasureQty, newProject, openProject, saveProject, undo, redo, useStore, finishSketch, cancelSketch, undoSketchShape, fitAll, startSketch, NAMED_PLANES } from './state/store';

export function App() {
  useKeys();
  const status = useStore((s) => s.status);
  const client = useStore((s) => s.client);
  const sketch = useStore((s) => s.sketch);
  const selection = useStore((s) => s.selection);
  const toasts = useStore((s) => s.toasts);
  const tool = useStore((s) => s.tool);
  const activePart = useStore((s) => s.activePart);
  const drawer = useStore((s) => s.resultsDrawer && !!s.result);
  const askDrawer = useStore((s) => s.askDrawer && s.ask.length > 0);
  return (
    <div className="app">
      <Viewport />
      <ToolStrip />
      <CutBar />
      {askDrawer ? <AskDrawer /> : drawer ? <ResultsDrawer /> : <ModelPanel />}
      <ResultsPanel />
      <AskBox />
      <HistoryButtons />
      <div className={`conn conn-${status}`} title={client?.url}>
        <span className="conn-dot" />{status === 'open' ? 'Engine connected' : status === 'connecting' ? 'Connecting to engine…' : `Engine offline · retrying ${client?.url ?? ''}`}
      </div>
      {!sketch && (tool === 'select' || tool === 'measure') && <PickHint />}
      {!sketch && tool === 'measure' && <MeasureReadout />}
      {!sketch && tool === 'move' && <div className="mode-pill">Moving {activePart ?? 'nothing'}<span>Drag an arrow to move, a ring to rotate. Shift: fine steps, Alt: no snapping. Double-click an arrow or ring to type a value.</span></div>}
      {sketch && <div className="mode-pill">Sketching on {sketch.plane}<span>Enter to finish, Esc to cancel</span></div>}
      {!sketch && tool !== 'move' && tool !== 'measure' && selection?.pick && (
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

/** What a click takes right now, and what Tab would switch to. */
function PickHint() {
  const cycle = useStore((s) => s.pickCycle);
  const edge = useStore((s) => s.edgeCandidate);
  const face = useStore((s) => s.hover);
  if (!edge && !face) return null;
  const now = cycle === 2 ? 'whole part' : cycle === 0 && edge ? 'edge' : 'face';
  const order: string[] = [...(edge ? ['edge'] : []), 'face', 'whole part'];
  const next = order[(order.indexOf(now) + 1) % order.length];
  if (!edge && now === 'face' && cycle === 0) return <div className="tab-hint">Tab: whole part</div>;
  return <div className="tab-hint">Click takes the {now} · Tab: {next}</div>;
}

function MeasureReadout() {
  const m = useStore((s) => s.measure);
  const info = m?.partInfo as any;
  return (
    <div className="measure-pill" role="status">
      {!m?.picks.length && <span className="pick-hint">Measuring: click a face or an edge; click a second one to compare. D or Esc to stop.</span>}
      {m?.busy && <span className="pick-hint">Measuring…</span>}
      {m?.lines.map((l, i) => <span key={i}>{l}</span>)}
      {info && !m?.busy && (
        <span>{info.part}: volume {fmtMeasureQty(info.volume)}{info.mass ? `, mass ${fmtMeasureQty(info.mass)}` : ', no density (set a material)'}{Array.isArray(info.size) ? `, size ${info.size.map((x: string) => fmtMeasureQty(x).replace(' mm', '')).join(' × ')} mm` : ''}</span>
      )}
    </div>
  );
}

function HistoryButtons() {
  const h = useStore((s) => s.history);
  if (!h) return null;
  const u = h.cursor > 0 ? h.entries[h.cursor - 1] : null;
  const r = h.cursor < h.entries.length ? h.entries[h.cursor] : null;
  const who = (e: { source?: string } | null) => (e?.source && e.source !== 'ui' ? ` (by ${e.source})` : '');
  return (
    <div className="history-btns">
      <button className="icon-btn" disabled={!u} onClick={() => void undo()} aria-label={u ? `Undo ${u.label}` : 'Nothing to undo'} title={u ? `Undo: ${u.label}${who(u)}  (Ctrl+Z)` : 'Nothing to undo'}><Icon name="undo" size={16} /></button>
      <button className="icon-btn" disabled={!r} onClick={() => void redo()} aria-label={r ? `Redo ${r.label}` : 'Nothing to redo'} title={r ? `Redo: ${r.label}${who(r)}  (Ctrl+Shift+Z)` : 'Nothing to redo'}><Icon name="redo" size={16} /></button>
    </div>
  );
}

function useKeys() {
  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && ['s', 'S', 'o', 'n'].includes(e.key)) {
        e.preventDefault();
        if (e.key === 'o') void openProject(); else if (e.key === 'n') void newProject(); else void saveProject(e.shiftKey);
        return;
      }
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
      if (e.key === 'Tab' && (s.hover || s.edgeCandidate) && (s.tool === 'select' || s.tool === 'measure')) { e.preventDefault(); cyclePick(); return; }
      if ((e.ctrlKey || e.metaKey) && (e.key === 'z' || e.key === 'Z')) { e.preventDefault(); void (e.shiftKey ? redo() : undo()); return; }
      if ((e.ctrlKey || e.metaKey) && e.key === 'y') { e.preventDefault(); void redo(); return; }
      if (e.key === 'd') useStore.setState({ tool: s.tool === 'measure' ? 'select' : 'measure', measure: null });
      if (e.key === 'm') useStore.setState({ tool: s.tool === 'move' ? 'select' : 'move' });
      if (e.key === 'x' && !e.ctrlKey && !e.metaKey) { toggleXray(); return; }
      if (e.key === 'X' && !e.ctrlKey && !e.metaKey) { toggleCut(); return; }
      if (e.key === 'i' && !e.ctrlKey && !e.metaKey) { toggleIsolate(); return; }
      if (e.key === 'Escape' && useView.getState().isolate && !s.selection && !s.edgeSel) { toggleIsolate(); return; }
      if (e.key === 'f') fitAll();
      else if (e.key === 'Escape') useStore.setState({ selection: null, highlights: [], edgeSel: null, measure: null, ...(s.tool === 'measure' || s.tool === 'move' ? { tool: 'select' } : {}) });
      else if (e.key === 's') {
        const p = s.selection?.pick;
        if (p?.frame) startSketch(p.ref, p.frame); else startSketch('XY', NAMED_PLANES.XY);
      }
    };
    window.addEventListener('keydown', h);
    return () => window.removeEventListener('keydown', h);
  }, []);
}
