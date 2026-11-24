import { useWorkspace, setStage, setWorkspace, STAGES, type StageId } from '../state/workspace';
import { lazyPart } from '../lib/lazyPart';
import { useStore } from '../state/store';
import { LinkBadge } from './Layers';
import type { Link } from '../rpc/types';
import { useEffect, useRef, useState, Suspense } from 'react';
import { parseSupplies, wattText, powerRows, type PowerTable } from '../lib/power';
import { useCircuits, crpc, connectCircuits, circuitsUrl, simStart, simPause, simReset, simSpeed, serialWrite, wiringOp, select, openSession, rememberCircuitsDir } from '../state/circuits';
const RunCanvas = lazyPart(() => import('./RunStage').then((m) => ({ default: m.RunCanvas })), 'RunCanvas');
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
  const cstatus = useCircuits((s) => s.status);
  useEffect(() => { connectCircuits(); }, []);
  const cproject = useCircuits((s) => s.project);
  const live = stage === 'run' && cstatus === 'open' && cproject.state === 'open';
  const needsProject = stage === 'run' && cstatus === 'open' && cproject.state !== 'open';
  return (
    <div className="elx" aria-label="Electronics workspace">
      <div className="elx-main">
        <ol className="elx-stages" role="tablist" aria-label="Electronics stages">
          {STAGES.map((s) => (
            <li key={s.id}><button role="tab" aria-selected={stage === s.id} className={stage === s.id ? 'is-on' : ''} onClick={() => setStage(s.id)}><span className="elx-n">{s.n}</span>{s.label}</button></li>
          ))}
        </ol>
        <span className={`conn conn-${cstatus} elx-conn`} title={circuitsUrl()}><span className="conn-dot" />{cstatus === 'open' ? 'Electronics ready' : cstatus === 'connecting' ? 'Starting electronics…' : 'Electronics is not available yet'}</span>
        {needsProject ? <div className="elx-canvas"><div className="elx-placeholder">
            <h2>No electronics open</h2>
            {cproject.state === 'opening' ? <p>Opening {cproject.path}…</p> : <>
              <p>{cproject.state === 'failed' ? `Could not open the electronics folder ${cproject.path}: ${cproject.error}` : 'This project has no electronics folder yet (save the project, then put the KiCad files, wiring and firmware in an "electronics" folder next to it), or open one from anywhere.'}</p>
              <button className="solid-btn" onClick={() => void (async () => { const d = await (window as any).anvil?.openDir?.('Open an electronics folder (KiCad project, wiring, firmware)'); if (d) { rememberCircuitsDir(d); await openSession(d); } })()}>Open an electronics folder…</button>
            </>}
          </div></div> : live ? <div className="elx-canvas is-live"><Suspense fallback={<p className="empty">Loading the parts…</p>}><RunCanvas /></Suspense></div> : <div className="elx-canvas">
          <div className="elx-placeholder">
            <h2>{label}</h2>
            <p>{plan.centre}</p>
            {plan.action && <button className="solid-btn" disabled title="Not available yet">{plan.action}</button>}
            <p className="elx-not-yet">{stage === 'run' ? 'The electronics part of anvil is not running on this computer, so the breadboard cannot start.' : cstatus === 'open' ? 'Coming soon. Today you can wire and run a breadboard in step 4, Run.' : 'Coming soon: the electronics part of anvil is not running on this computer yet.'}</p>
            <details className="elx-tech"><summary>Technical details</summary><p>Comes from: {plan.source}. Service address: {circuitsUrl()}.</p></details>
          </div>
        </div>}
      </div>
      <aside className="sheet elx-sheet" aria-label={`${label} details`}>
        <header className="sheet-head"><h1>{label}</h1></header>
        {live ? <RunSheet /> : (
          <section className="sheet-section">
            <h2>Will show</h2>
            <ul className="elx-list">{plan.sheet.map((x) => <li key={x}>{x}</li>)}</ul>
          </section>
        )}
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

const PALETTE: { type: string; label: string; attrs?: Record<string, unknown> }[] = [
  { type: 'wokwi-led', label: 'LED', attrs: { color: 'red' } },
  { type: 'wokwi-pushbutton', label: 'Button', attrs: { color: 'green' } },
  { type: 'wokwi-potentiometer', label: 'Pot' },
  { type: 'wokwi-servo', label: 'Servo' },
];

/** Run controls, the parts palette, the selection and the serial console. */
function RunSheet() {
  const sim = useCircuits((s) => s.sim);
  const wiring = useCircuits((s) => s.wiring);
  const selection = useCircuits((s) => s.selection);
  const serial = useCircuits((s) => s.serial);
  const [line, setLine] = useState('');
  const log = useRef<HTMLPreElement>(null);
  useEffect(() => { if (log.current) log.current.scrollTop = log.current.scrollHeight; }, [serial]);
  const running = sim.state === 'running';
  const selPart = selection?.kind === 'diagram_part' ? wiring?.parts.find((p) => p.id === selection.id) : null;
  const selWire = selection?.kind === 'wire' ? wiring?.wires.find((w) => w.id === selection.id) : null;
  const add = (t: (typeof PALETTE)[number]) => {
    const n = wiring?.parts.length ?? 0;
    void wiringOp({ op: 'part.add', part: { type: t.type, x: 560 + (n % 4) * 40, y: 60 + (n % 6) * 50, attrs: t.attrs ?? {} } }).then((r) => r?.id && select({ kind: 'diagram_part', id: r.id }));
  };
  return (
    <>
      <section className="sheet-section">
        <h2>Simulation</h2>
        <div className="run-controls">
          {running ? <button className="solid-btn" onClick={() => void simPause()}>Pause</button> : <button className="solid-btn" onClick={() => void simStart()}>{sim.state === 'paused' ? 'Start over' : 'Run'}</button>}
          <button className="ghost-btn" onClick={() => void simReset()}>Reset</button>
          <select aria-label="Speed" defaultValue="1" onChange={(e) => void simSpeed(Number(e.target.value))}>{[0.25, 0.5, 1, 2, 4].map((x) => <option key={x} value={x}>{x}×</option>)}</select>
        </div>
        <p className={`run-state state-${sim.state}`}>
          {sim.state === 'stopped' ? 'Not running. Wire the parts, then Run.' : `${sim.state}, t = ${sim.t.toFixed(2)} s${running ? `, ${sim.rtf.toFixed(2)}× real time` : ''}`}
          {sim.reason && <><br />{sim.reason}</>}
        </p>
        {running && <p className="muted">Click buttons and turn pots on the board; editing waits until you pause.</p>}
      </section>
      <section className="sheet-section">
        <h2>Add a part</h2>
        <div className="run-palette">{PALETTE.map((t) => <button key={t.type} className="ghost-btn" disabled={running} onClick={() => add(t)}>{t.label}</button>)}</div>
        <p className="muted">Click a pin, then another, to wire them. Delete removes the selection, Ctrl+Z undoes.</p>
        {selPart && <p className="run-sel"><b>{selPart.id}</b> {selPart.type.replace(/^wokwi-/, '')}{wiring?.board === selPart.id ? ' (runs the firmware)' : ''}</p>}
        {selWire && <p className="run-sel"><b>wire</b> {selWire.from} → {selWire.to}</p>}
      </section>
      <PowerSection />
      <section className="sheet-section sheet-grow run-serial">
        <h2>Serial</h2>
        <pre ref={log} aria-live="polite">{serial || (running ? '' : 'Output from the board shows here.')}</pre>
        <form onSubmit={(e) => { e.preventDefault(); if (line) { void serialWrite(line); setLine(''); } }}>
          <input value={line} onChange={(e) => setLine(e.target.value)} placeholder={running ? 'send to the board' : 'run first'} disabled={!running} aria-label="Send to the board's serial input" />
        </form>
      </section>
    </>
  );
}

const SUPPLIES_KEY = 'anvil.circuits.supplies.v1';
/** Power per component (circuits power.table): what the heat link to a 3D study will carry. */
function PowerSection() {
  const path = useCircuits((s) => s.project.path ?? '');
  const ran = useCircuits((s) => s.sim.state !== 'stopped');
  const saved = (() => { try { return JSON.parse(globalThis.localStorage?.getItem(SUPPLIES_KEY) ?? '{}')[path] ?? {}; } catch { return {}; } })();
  const [text, setText] = useState<string>(saved.text ?? '');
  const [board, setBoard] = useState<string>(saved.board ?? '');
  const [table, setTable] = useState<PowerTable | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const parsed = parseSupplies(text);
  const run = async (source: 'run' | 'estimate') => {
    if (!parsed.ok) { setErr(`"${parsed.bad}" is not "name = volts"`); return; }
    setBusy(true); setErr(null);
    try {
      const all = (() => { try { return JSON.parse(globalThis.localStorage?.getItem(SUPPLIES_KEY) ?? '{}'); } catch { return {}; } })();
      all[path] = { text, board };
      try { globalThis.localStorage?.setItem(SUPPLIES_KEY, JSON.stringify(all)); } catch { /* this session only */ }
      setTable(await crpc<PowerTable>('power.table', { source, supplies: parsed.supplies, ...(board ? { board_supply_net: board } : {}) }));
    } catch (e) { setErr((e as Error).message); setTable(null); }
    setBusy(false);
  };
  const { rows, total } = table ? powerRows(table) : { rows: [], total: 0 };
  return (
    <section className="sheet-section power">
      <h2>Power</h2>
      <label className="power-in">Supplies<input value={text} onChange={(e) => setText(e.target.value)} placeholder="+12V = 12" aria-label="External supplies, name = volts" spellCheck={false} /></label>
      <label className="power-in">Board fed from
        <select value={board} onChange={(e) => setBoard(e.target.value)}>
          <option value="">USB (5 V)</option>
          {parsed.ok && Object.keys(parsed.supplies).map((n) => <option key={n} value={n}>{n}</option>)}
        </select>
      </label>
      <div className="run-controls">
        <button className="ghost-btn" disabled={busy || !ran} title={ran ? 'From the pin duties of the last run' : 'Run the firmware first'} onClick={() => void run('run')}>From the last run</button>
        <button className="ghost-btn" disabled={busy} title="Every MCU pin low; no run needed" onClick={() => void run('estimate')}>Estimate (pins low)</button>
      </div>
      {err && <p className="ws-error">{err}</p>}
      {table && (
        <table className="power-table">
          <tbody>
            {rows.map(([ref, r]) => (
              <tr key={ref} title={[r.notes, ...(Array.isArray(r.source) ? r.source : r.source ? [r.source] : [])].filter(Boolean).join('\n')}>
                <td>{ref}</td><td className="num">{wattText(r.P_W)}</td><td><span className={`basis basis-${r.basis}`}>{r.basis}</span></td>
              </tr>
            ))}
            <tr className="power-total"><td>Total</td><td className="num">{wattText(total)}</td><td /></tr>
          </tbody>
        </table>
      )}
      {table && <p className="muted">This is what a link to a 3D study will carry as heat. Hover a row for its notes and sources.</p>}
    </section>
  );
}
