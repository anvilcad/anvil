import { useEffect, useState, Suspense } from 'react';
import { useEngineSweep } from './state/engineSweep';
import { lazyPart } from './lib/lazyPart';
import { mark } from './lib/timing';
import { Viewport } from './viewport/Viewport';
import { useView, toggleXray, toggleCut, toggleIsolate } from './state/view';
import { CutBar } from './panels/CutBar';
import { Boundary } from './panels/Boundary';
import { EmptyStart } from './panels/EmptyStart';
import { MarkupBar } from './panels/MarkupBar';
import { useMarkup, toggleMarkup, setMarkTool } from './state/markup';
import { ToolStrip } from './panels/ToolStrip';
import { ModelPanel } from './panels/ModelPanel';
import { ResultsPanel, ResultsDrawer } from './panels/ResultsPanel';
import { AskBox, AskDrawer } from './panels/AskBox';
import { fmtQty } from './lib/format';
import { Icon } from './panels/Icon';
import { ACTIONS, actionFor, comboOf, keyHint } from './lib/keymap';
import { ReferenceDialog } from './panels/ReferenceDialog';
import { toggleKeySheet, keySheetCapturing, useSheet } from './panels/keySheetState';
// loaded on first use: none of these is needed for the first frame
const KeySheet = lazyPart(() => import('./panels/KeySheet').then((m) => ({ default: m.KeySheet })), 'KeySheet');
const WorkshopSheet = lazyPart(() => import('./panels/WorkshopSheet').then((m) => ({ default: m.WorkshopSheet })), 'WorkshopSheet');
import { useWorkshop, toggleWorkshop } from './state/workshop';
const ExportSheet = lazyPart(() => import('./panels/ExportSheet').then((m) => ({ default: m.ExportSheet })), 'ExportSheet');
const EngineSweepSheet = lazyPart(() => import('./panels/EngineSweepSheet').then((m) => ({ default: m.EngineSweepSheet })), 'EngineSweepSheet');
import { useExportOpen, openExport } from './state/exportOpen';
import { useWorkspace, nextWorkspace } from './state/workspace';
import { word, planeName, useMode, setMode } from './lib/words';
import { WorkspaceTabs } from './panels/Workspaces';
import { SelectionBar } from './panels/SelectionBar';
import { HolePanel } from './panels/HolePanel';
const AssemblySheet = lazyPart(() => import('./panels/AssemblyWorkspace').then((m) => ({ default: m.AssemblySheet })), 'AssemblySheet');
const ElectronicsWorkspace = lazyPart(() => import('./panels/ElectronicsWorkspace').then((m) => ({ default: m.ElectronicsWorkspace })), 'ElectronicsWorkspace');
import { viewFrom, cyclePick, fmtMeasureQty, newProject, openProject, saveProject, undo, redo, useStore, finishSketch, cancelSketch, undoSketchShape, fitAll, startSketch, NAMED_PLANES, engineWaitText } from './state/store';

export function App() {
  useKeys();
  useEffect(() => mark('react-mounted'), []);
  const sheetOpen = useSheet((s) => s.open);
  const workshopOpen = useWorkshop((s) => s.open);
  const exportOpen = useExportOpen((s) => s.open);
  const sweepOpen = useEngineSweep((s) => s.open);
  const workspace = useWorkspace((s) => s.active);
  const model = workspace === 'model';
  const mode = useMode((s) => s.mode); // re-render labels when the mode changes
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
    <div className={`app ws-${workspace}`}>
      {/* the 3D view stays mounted in every workspace, so its camera and state survive a switch */}
      <Viewport />
      <WorkspaceTabs />
      {model && <ToolStrip />}
      {model && <CutBar />}
      {model && <EmptyStart />}
      {sheetOpen && <Suspense fallback={null}><KeySheet /></Suspense>}
      <ReferenceDialog />
      {workshopOpen && <Suspense fallback={null}><WorkshopSheet /></Suspense>}
      {exportOpen && <Suspense fallback={null}><ExportSheet /></Suspense>}
      {sweepOpen && <Suspense fallback={null}><EngineSweepSheet /></Suspense>}
      {model && <MarkupBar />}
      {model && !sketch && <SelectionBar />}
      {model && <HolePanel />}
      {workspace === 'electronics' && <Boundary name="electronics"><Suspense fallback={null}><ElectronicsWorkspace /></Suspense></Boundary>}
      {workspace === 'assembly' && !askDrawer && <Boundary name="assembly"><Suspense fallback={null}><AssemblySheet /></Suspense></Boundary>}
      {(model || askDrawer) && <Boundary name={askDrawer ? 'answer' : drawer ? 'result details' : 'model panel'}>{askDrawer ? <AskDrawer /> : drawer ? <ResultsDrawer /> : <ModelPanel />}</Boundary>}
      {model && <Boundary name="results bar"><ResultsPanel /></Boundary>}
      <AskBox />
      {mode === null && <FirstRun />}
      {model && <HistoryButtons />}
      <EngineWaits />
      <div className={`conn conn-${status}`} title={client?.url}>
        <span className="conn-dot" />{status === 'open' ? 'Engine connected' : status === 'connecting' ? 'Connecting to engine…' : `Engine offline · retrying ${client?.url ?? ''}`}
      </div>
      {model && !sketch && (tool === 'select' || tool === 'measure') && <PickHint />}
      {model && !sketch && tool === 'measure' && <MeasureReadout />}
      {model && !sketch && tool === 'move' && <div className="mode-pill">Moving {activePart ?? 'nothing'}<span>Drag an arrow to move, a ring to rotate. Shift: fine steps, Alt: no snapping. Double-click an arrow or ring to type a value.</span></div>}
      {model && sketch && <div className="mode-pill">{word('sketching')} {planeName(sketch.plane)}<span>Enter to finish, Esc to cancel</span></div>}
      {model && !sketch && tool !== 'move' && tool !== 'measure' && selection?.pick && (
        <div className="pick-info">
          <span className="pick-ref">{selection.pick.ref}</span>
          <span>{selection.pick.surface}</span>
          <span>{fmtQty(selection.pick.area)}</span>
          {selection.pick.regions.map((r) => <span key={r} className="pick-region">{r}</span>)}
          {selection.pick.frame ? <span className="pick-hint">Drag the face or type a distance to push/pull</span> : <span className="pick-hint">Curved face: push/pull needs a flat face</span>}
        </div>
      )}
      <div className="toasts" aria-live="polite">
        <Boundary name="messages">{toasts.map((t) => <div key={t.id} className={`toast toast-${t.tone}`}>{t.text}</div>)}</Boundary>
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
      <button className="icon-btn" disabled={!u} onClick={() => void undo()} aria-label={u ? `Undo ${u.label}` : 'Nothing to undo'} title={u ? `Undo: ${u.label}${who(u)}  (${keyHint('edit.undo')})` : 'Nothing to undo'}><Icon name="undo" size={16} /></button>
      <button className="icon-btn" disabled={!r} onClick={() => void redo()} aria-label={r ? `Redo ${r.label}` : 'Nothing to redo'} title={r ? `Redo: ${r.label}${who(r)}  (${keyHint('edit.redo')})` : 'Nothing to redo'}><Icon name="redo" size={16} /></button>
    </div>
  );
}

function useKeys() {
  useEffect(() => {
    const run: Record<string, () => void> = {
      'tool.select': () => useStore.setState({ tool: 'select' }),
      'tool.move': () => { const s = useStore.getState(); useStore.setState({ tool: s.tool === 'move' ? 'select' : 'move' }); },
      'tool.sketch': () => { const p = useStore.getState().selection?.pick; if (p?.frame) startSketch(p.ref, p.frame); else startSketch('XY', NAMED_PLANES.XY); },
      'tool.measure': () => { const s = useStore.getState(); useStore.setState({ tool: s.tool === 'measure' ? 'select' : 'measure', measure: null }); },
      'pick.cycle': () => cyclePick(),
      'markup.toggle': () => toggleMarkup(),
      'escape': () => {
        if (useMarkup.getState().tool) { setMarkTool(null); return; }
        const s = useStore.getState();
        if (useView.getState().isolate && !s.selection && !s.edgeSel && s.tool === 'select') { toggleIsolate(); return; }
        useStore.setState({ selection: null, highlights: [], edgeSel: null, measure: null, ...(s.tool === 'measure' || s.tool === 'move' ? { tool: 'select' } : {}) });
      },
      'ask.focus': () => (document.querySelector('input[aria-label="Ask the agent"]') as HTMLElement | null)?.focus(),
      'sketch.rect': () => useStore.setState({ tool: 'rect' }),
      'sketch.circle': () => useStore.setState({ tool: 'circle' }),
      'sketch.line': () => useStore.setState({ tool: 'line' }),
      'sketch.undo': () => undoSketchShape(),
      'sketch.finish': () => void finishSketch(),
      'sketch.cancel': () => cancelSketch(),
      'view.fit': () => fitAll(),
      'view.front': () => viewFrom([0, 1, 0]),
      'view.right': () => viewFrom([-1, 0, 0]),
      'view.top': () => viewFrom([0, 0, -1], [0, 1, 0]),
      'view.iso': () => viewFrom([-1, 1, -0.8]),
      'view.xray': () => toggleXray(),
      'view.section': () => toggleCut(),
      'view.isolate': () => toggleIsolate(),
      'edit.undo': () => void undo(),
      'edit.redo': () => void redo(),
      'file.new': () => void newProject(),
      'file.open': () => void openProject(),
      'file.save': () => void saveProject(false),
      'file.saveAs': () => void saveProject(true),
      'help.keys': () => toggleKeySheet(),
      'workshop.open': () => toggleWorkshop(),
      'file.export': () => openExport(),
      'workspace.next': () => nextWorkspace(),
    };
    // Where the last click went. If it was a text field and focus slipped away before a plain key
    // (a re-render, a click on the field's padding), the key belongs to that field, not to a shortcut.
    let textTarget: HTMLElement | null = null;
    const down = (e: PointerEvent) => {
      const t = e.target as HTMLElement | null;
      textTarget = t?.closest?.('input:not([type=checkbox]):not([type=range]):not([type=radio]), textarea, [contenteditable="true"], .ask-form') as HTMLElement | null;
    };
    window.addEventListener('pointerdown', down, true);
    const h = (e: KeyboardEvent) => {
      if (e.defaultPrevented || keySheetCapturing()) return;
      if (textTarget && textTarget.isConnected && !e.ctrlKey && !e.metaKey && !e.altKey && e.key.length === 1) {
        const field = (textTarget.matches('input, textarea, [contenteditable="true"]') ? textTarget : textTarget.querySelector('input, textarea')) as HTMLInputElement | null;
        if (field && document.activeElement !== field && !field.disabled) {
          e.preventDefault();
          field.focus();
          document.execCommand('insertText', false, e.key); // goes through the field's own input event, so React sees it
          return;
        }
      }
      const combo = comboOf(e);
      const s = useStore.getState();
      const ctx = useWorkspace.getState().active !== 'model' ? 'other' : s.sketch ? 'sketch' : 'model';
      const tag = (e.target as HTMLElement)?.tagName;
      const typing = tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA';
      const id = actionFor(combo, ctx);
      if (!id) return;
      // while typing, only project-level chords (Ctrl+S...) act; everything else is text
      if (typing && !(combo.startsWith('Ctrl+') && ACTIONS.find((a) => a.id === id)?.when === 'any')) return;
      // Tab only cycles when something is under the pointer; otherwise it keeps moving focus
      if (id === 'pick.cycle' && !((s.hover || s.edgeCandidate) && (s.tool === 'select' || s.tool === 'measure'))) return;
      e.preventDefault();
      run[id]?.();
    };
    window.addEventListener('keydown', h);
    return () => { window.removeEventListener('keydown', h); window.removeEventListener('pointerdown', down, true); };
  }, []);
}

/** Asked once (r58): the answer picks plain or engineering words; the project menu switches later. */
function FirstRun() {
  return (
    <div className="keysheet-scrim">
      <section className="keysheet first-run" role="dialog" aria-label="Welcome">
        <h2>Have you used CAD before?</h2>
        <p>anvil can talk like a workshop or like an engineering tool. It is the same app underneath: the numbers and checks do not change, only the words. You can switch any time in the project menu.</p>
        <div className="first-run-choices">
          <button className="solid-btn" autoFocus onClick={() => setMode('plain')}>No: keep it simple<small>Draw, pull up, "will it hold?"</small></button>
          <button className="ghost-btn" onClick={() => setMode('engineer')}>Yes: engineering words<small>Sketch, extrude, studies, parameters</small></button>
        </div>
      </section>
    </div>
  );
}

/** Long engine operations other than solves (CONTRACT 53): shown from the start, elapsed against the measured typical. */
function EngineWaits() {
  const waits = useStore((s) => s.engineWaits);
  const list = Object.values(waits);
  const [now, setNow] = useState(Date.now());
  useEffect(() => { if (!list.length) return; const t = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(t); }, [list.length]);
  const shown = list.filter((w) => !w.quiet_ms || now - w.started >= w.quiet_ms);
  if (!shown.length) return null;
  return <div className="engine-waits" role="status">{shown.map((w) => <p key={`${w.op}${w.started}`}><span className="ask-spin" aria-hidden />{engineWaitText(w, now)}</p>)}</div>;
}
