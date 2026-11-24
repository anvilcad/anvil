import { useWorkspace, setStage, setWorkspace, STAGES, type StageId } from '../state/workspace';
import { useStore } from '../state/store';
import { LinkBadge } from './Layers';
import type { Link } from '../rpc/types';
const NO_LINKS: Link[] = [];

// The Electronics workspace shell (app/docs/workspaces-plan.md). The
// anvil-circuits service does not exist yet, so each stage says what will be
// here and where it comes from, instead of faking a board.
const PLAN: Record<StageId, { centre: string; sheet: string[]; source: string; action?: string }> = {
  schematic: {
    centre: 'The schematic as KiCad draws it, with symbols, pins and nets you can pick and inspect. Editing happens in KiCad itself; the view follows when the files change.',
    sheet: ['Parts list', 'Selected symbol: pins and nets', 'Electrical rule check results'],
    source: 'KiCad-plotted SVG plus a JSON hit-map (refdes, pins, nets, wires, markers), from anvil-circuits',
    action: 'Open in KiCad',
  },
  board: {
    centre: 'The board, copper and silkscreen layers toggled, footprints and tracks pickable. Editing happens in KiCad.',
    sheet: ['Layer list', 'Design rule check results', 'Stackup and thickness'],
    source: 'KiCad-plotted SVG per layer plus a hit-map (footprints, tracks, nets), from anvil-circuits',
    action: 'Open in KiCad',
  },
  firmware: {
    centre: 'The firmware files in a code editor.',
    sheet: ['Build output, errors as file:line', 'Pin map'],
    source: 'fw.files / fw.read / fw.write / fw.build (streamed log), from anvil-circuits',
  },
  run: {
    centre: 'A dev board wired to LEDs, buttons, pots, a display and sensors, Wokwi-style. You wire it here; it runs live: LEDs light, the display draws, the serial console scrolls.',
    sheet: ['Simulation speed, pause, step, reset', 'Serial console', 'Scope on chosen pins'],
    source: 'diagram ops (part/wire add, move, delete) and pushed sim.frame updates at up to 30 Hz, from anvil-circuits; parts drawn with wokwi-elements',
  },
  case: {
    centre: 'The board in 3D with a case around it, then "Add to model": the board and case become linked parts in the Model workspace.',
    sheet: ['Case parameters: wall, clearance, openings', 'Link status'],
    source: 'board outline, thickness and component bodies in mm (with refdes), from anvil-circuits',
    action: 'Add to model',
  },
};

export function ElectronicsWorkspace() {
  const stage = useWorkspace((s) => s.stage);
  const links = useStore((s) => s.project?.links ?? NO_LINKS);
  const plan = PLAN[stage];
  const label = STAGES.find((s) => s.id === stage)!.label;
  return (
    <div className="elx" aria-label="Electronics workspace">
      <div className="elx-main">
        <ol className="elx-stages" role="tablist" aria-label="Electronics stages">
          {STAGES.map((s) => (
            <li key={s.id}><button role="tab" aria-selected={stage === s.id} className={stage === s.id ? 'is-on' : ''} onClick={() => setStage(s.id)}><span className="elx-n">{s.n}</span>{s.label}</button></li>
          ))}
        </ol>
        <div className="elx-canvas">
          <div className="elx-placeholder">
            <h2>{label}</h2>
            <p>{plan.centre}</p>
            <p className="elx-source">Comes from: {plan.source}.</p>
            {plan.action && <button className="solid-btn" disabled title="Needs the anvil-circuits service, which is not built yet">{plan.action}</button>}
            <p className="elx-not-yet">Not built yet. The anvil-circuits service (KiCad files, simulation, firmware) is in its Phase 1 plan; this stage fills in when it runs.</p>
          </div>
        </div>
      </div>
      <aside className="sheet elx-sheet" aria-label={`${label} details`}>
        <header className="sheet-head"><h1>{label}</h1></header>
        <section className="sheet-section">
          <h2>Will show</h2>
          <ul className="elx-list">{plan.sheet.map((x) => <li key={x}>{x}</li>)}</ul>
        </section>
        <section className="sheet-section">
          <h2>Links to the model</h2>
          <p className="muted">Each link is a record in the project file and goes out of date like a study, until you press Update.</p>
          {links.length ? (
            <ul className="elx-links">
              {links.map((l) => <li key={l.id}><span>{l.source.label ?? l.id}<small>{l.kind}, {l.parts.length} {l.parts.length === 1 ? 'part' : 'parts'}, {l.parameters.length} values</small></span><LinkBadge status={l.status} detail={l.status_detail} /></li>)}
            </ul>
          ) : (
            <ul className="elx-links">
              <li><span>Board shape → parts</span><span className="muted">none yet</span></li>
              <li><span>Component power → study heat sources</span><span className="muted">none yet</span></li>
            </ul>
          )}
        </section>
        <section className="sheet-section">
          <button className="ghost-btn" onClick={() => setWorkspace('model')}>Back to the model</button>
        </section>
      </aside>
    </div>
  );
}
