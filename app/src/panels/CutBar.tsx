import { useView, setCut, cutRange, toggleCut } from '../state/view';
import { Icon } from './Icon';

/** Modelling section: axis, position, side. Independent of the result section. */
export function CutBar() {
  const cut = useView((v) => v.cut);
  if (!cut) return null;
  const [lo, hi] = cutRange(cut.axis);
  const step = Math.max((hi - lo) / 400, 0.01);
  return (
    <div className="cut-bar" role="group" aria-label="Model section">
      <span className="section-label">Section</span>
      <span className="seg" role="group" aria-label="Section axis">
        {(['x', 'y', 'z'] as const).map((a) => <button key={a} className={cut.axis === a ? 'is-on' : ''} onClick={() => setCut({ axis: a })}>{a.toUpperCase()}</button>)}
      </span>
      <input type="range" min={lo} max={hi} step={step} value={Math.min(hi, Math.max(lo, cut.offset))} aria-label="Section position" onChange={(e) => setCut({ offset: Number(e.target.value) })} />
      <label className="cut-num"><input type="number" step={step} value={Number(cut.offset.toFixed(2))} aria-label="Section position in mm" onChange={(e) => { const v = Number(e.target.value); if (Number.isFinite(v)) setCut({ offset: v }); }} /><span>mm</span></label>
      <button className="icon-btn" title="Keep the other side" aria-label="Flip the section" onClick={() => setCut({ flip: !cut.flip })}><Icon name="flip" size={15} /></button>
      <button className="icon-btn" title="Close the section (Shift+X)" aria-label="Close the section" onClick={toggleCut}><Icon name="close" size={15} /></button>
    </div>
  );
}
