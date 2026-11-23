import { useMarkup, setMarkTool, undoMark, clearMarks, type MarkKind } from '../state/markup';
import { keyHint } from '../lib/keymap';
import { Icon } from './Icon';

const TOOLS: [MarkKind, string, string][] = [['circle', 'circle', 'Circle something'], ['arrow', 'arrow', 'Point at something'], ['stroke', 'stroke', 'Draw freely'], ['pin', 'pin', 'Pin a note to a spot']];

/** Mark-up tools, shown above the Ask box while marking or while marks exist. */
export function MarkupBar() {
  const tool = useMarkup((s) => s.tool);
  const n = useMarkup((s) => s.items.length);
  const engine = useMarkup((s) => s.engine);
  if (!tool && !n) return null;
  return (
    <div className="markup-bar" role="toolbar" aria-label="Mark up for the agent">
      <span className="markup-title">Show the agent</span>
      {TOOLS.map(([k, icon, label]) => (
        <button key={k} className={`icon-btn ${tool === k ? 'is-on' : ''}`} title={label} aria-label={label} aria-pressed={tool === k} onClick={() => setMarkTool(tool === k ? null : k)}><Icon name={icon} size={16} /></button>
      ))}
      <span className="markup-sep" />
      <button className="icon-btn" title="Remove the last mark" aria-label="Remove the last mark" disabled={!n} onClick={undoMark}><Icon name="undo" size={15} /></button>
      <button className="icon-btn" title="Remove all marks" aria-label="Remove all marks" disabled={!n} onClick={clearMarks}><Icon name="trash" size={15} /></button>
      <span className="markup-count">{n ? `${n} ${n === 1 ? 'mark' : 'marks'}, sent with your next question` : 'Drag on the model'}{!engine && n ? ' (on screen only: engine has no annotations yet)' : ''}</span>
      {tool && <button className="ghost-btn" onClick={() => setMarkTool(null)} title={`Back to the model (${keyHint('markup.toggle')})`}>Done</button>}
    </div>
  );
}
