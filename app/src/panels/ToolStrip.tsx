import { useState } from 'react';
import { useStore, startSketch, finishSketch, cancelSketch, undoSketchShape, fitAll, NAMED_PLANES, type Tool } from '../state/store';
import { Icon } from './Icon';
import { useView, toggleXray, toggleCut, toggleIsolate } from '../state/view';

export function ToolStrip() {
  const sketch = useStore((s) => s.sketch);
  const tool = useStore((s) => s.tool);
  const selection = useStore((s) => s.selection);
  const [planeMenu, setPlaneMenu] = useState(false);
  const facePlane = selection?.pick?.frame ? selection.pick : null;

  const onSketch = () => {
    if (facePlane) { startSketch(facePlane.ref, facePlane.frame!); return; }
    setPlaneMenu((v) => !v);
  };
  const setTool = (t: Tool) => useStore.setState({ tool: t });
  const xray = useView((v) => v.xray);
  const cut = useView((v) => !!v.cut);
  const isolate = useView((v) => v.isolate);
  const activePart = useStore((s) => s.activePart);

  if (sketch) {
    return (
      <nav className="toolstrip" aria-label="Sketch tools">
        <ToolButton icon="rect" label="Rectangle" hint="R" active={tool === 'rect'} onClick={() => setTool('rect')} />
        <ToolButton icon="circle" label="Circle" hint="C" active={tool === 'circle'} onClick={() => setTool('circle')} />
        <ToolButton icon="line" label="Line" hint="L" active={tool === 'line'} onClick={() => setTool('line')} />
        <div className="toolstrip-sep" />
        <ToolButton icon="undo" label="Undo last shape" hint="Ctrl+Z" disabled={!sketch.shapes.length} onClick={undoSketchShape} />
        <ToolButton icon="check" label="Finish sketch" hint="Enter" primary onClick={() => void finishSketch()} />
        <ToolButton icon="close" label="Cancel sketch" hint="Esc" onClick={cancelSketch} />
      </nav>
    );
  }
  return (
    <nav className="toolstrip" aria-label="Tools">
      <ToolButton icon="select" label="Select and push/pull" hint="drag a flat face" active={tool === 'select'} onClick={() => setTool('select')} />
      <ToolButton icon="move" label="Move or rotate the active part" hint="M" active={tool === 'move'} onClick={() => setTool(tool === 'move' ? 'select' : 'move')} />
      <div className="toolstrip-anchor">
        <ToolButton icon="sketch" label={facePlane ? `Sketch on ${facePlane.ref}` : 'Sketch on a plane'} hint="S" onClick={onSketch} />
        {planeMenu && (
          <div className="popover" role="menu">
            <p className="popover-note">Pick a plane, or select a flat face first to sketch on it.</p>
            {Object.keys(NAMED_PLANES).map((p) => (
              <button key={p} role="menuitem" onClick={() => { setPlaneMenu(false); startSketch(p, NAMED_PLANES[p]); }}>{p} plane</button>
            ))}
          </div>
        )}
      </div>
      <div className="toolstrip-sep" />
      <ToolButton icon="measure" label="Measure" hint="D" active={tool === 'measure'} onClick={() => { useStore.setState({ measure: null }); setTool(tool === 'measure' ? 'select' : 'measure'); }} />
      <ToolButton icon="fit" label="Fit view" hint="F" onClick={fitAll} />
      <div className="toolstrip-sep" />
      <ToolButton icon="xray" label="X-ray: see through every part" hint="X" active={xray} onClick={toggleXray} />
      <ToolButton icon="section" label="Section the model" hint="Shift+X" active={cut} onClick={toggleCut} />
      <ToolButton icon="isolate" label={isolate ? `Show all parts (isolating ${isolate})` : activePart ? `Isolate ${activePart}` : 'Isolate the active part'} hint="I" active={!!isolate} disabled={!isolate && !activePart} onClick={() => toggleIsolate()} />
    </nav>
  );
}

function ToolButton({ icon, label, hint, active, primary, disabled, onClick }: { icon: string; label: string; hint?: string; active?: boolean; primary?: boolean; disabled?: boolean; onClick: () => void }) {
  return (
    <button className={`tool ${active ? 'is-active' : ''} ${primary ? 'is-primary' : ''}`} aria-label={label} aria-pressed={active} disabled={disabled} onClick={onClick}>
      <Icon name={icon} />
      <span className="tool-tip">{label}{hint && <kbd>{hint}</kbd>}</span>
    </button>
  );
}
