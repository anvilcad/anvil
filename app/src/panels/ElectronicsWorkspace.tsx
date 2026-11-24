import { useWorkspace, setStage, setWorkspace, STAGES, type StageId } from '../state/workspace';
import { lazyPart } from '../lib/lazyPart';
import { useStore, toast } from '../state/store';
import { useElapsed, elapsedText } from '../lib/elapsed';
import { LinkBadge } from './Layers';
import type { Link } from '../rpc/types';
import { useEffect, useRef, useState, Suspense } from 'react';
import { parseSupplies, wattText, powerRows, type PowerTable } from '../lib/power';
import { savedSupplies, saveSupplies, linkArgs, linkPlan, linkPush, linkTemperatures, makeLinkStudy, type LinkPlan, type LinkTemps } from '../state/circuits';
import { solveStudy } from '../state/store';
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
        {cstatus === 'open' && cproject.state === 'open' && <BoardLinkSection links={links} />}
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

/** Power per component (circuits power.table): what the heat link to a 3D study will carry. */
function PowerSection() {
  const path = useCircuits((s) => s.project.path ?? '');
  const ran = useCircuits((s) => s.sim.state !== 'stopped');
  const saved = savedSupplies(path);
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
      saveSupplies(text, board, path);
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

/** The board as parts of the 3D model (circuitsd link.plan / link.push / link.temperatures; contract section 40). */
function BoardLinkSection({ links }: { links: Link[] }) {
  const cproj = useCircuits((s) => s.project);
  const ran = useCircuits((s) => s.sim.state !== 'stopped');
  const studies = useStore((s) => s.studies);
  const saved = savedSupplies(cproj.path ?? '');
  const [linkId, setLinkId] = useState(() => links.find((l) => l.service === 'anvil-circuits')?.id ?? (cproj.name ?? 'board').toLowerCase().replace(/[^a-z0-9_-]+/g, '_'));
  const [plan, setPlan] = useState<LinkPlan | null>(null);
  const [temps, setTemps] = useState<LinkTemps | null>(null);
  const [study, setStudy] = useState('');
  const [minMw, setMinMw] = useState('10');
  const [source, setSource] = useState<'run' | 'worst' | 'estimate'>(ran ? 'run' : 'worst');
  const [include, setInclude] = useState<string[]>([]);
  const [sensor, setSensor] = useState('');
  const [heater, setHeater] = useState('');
  const progress = useStore((s) => (study ? s.progress[study] : undefined));
  const wiring = useCircuits((s) => s.wiring);
  const [busy, setBusy] = useState<string | null>(null);
  const [pushed, setPushed] = useState<{ verb: string; parts: number; values: number; at: string } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  // read the supplies when a button is pressed: the Power section above may have changed them since this drew
  const args = () => {
    const sv = savedSupplies(cproj.path ?? '');
    const supplies = parseSupplies(sv.text);
    if (!supplies.ok) throw new Error(`the supplies in Power do not parse ("${supplies.bad}")`);
    const mw = Number(minMw);
    if (source === 'run' && !ran) throw new Error('there is no run yet: press Run above first, or pick Worst case');
    return linkArgs(linkId, supplies.supplies, sv.board, source, Number.isFinite(mw) && mw >= 0 ? mw / 1000 : undefined, include);
  };
  const go = async (what: string, f: () => Promise<void>) => { setBusy(what); setErr(null); try { await f(); } catch (e) { setErr((e as Error).message); } setBusy(null); };
  const existing = links.find((l) => l.id === linkId);
  const partIds = (plan?.parts ?? []).map((p) => (typeof p === 'string' ? p : p.id));
  return (
    <section className="sheet-section board-link">
      <h2>The board in the model</h2>
      <label className="power-in">Link name<input value={linkId} onChange={(e) => setLinkId(e.target.value.replace(/[^A-Za-z0-9_-]/g, '_'))} aria-label="Link name" /></label>
      <span className="seg seg-sm" role="group" aria-label="Power for the model">
        <button className={source === 'run' ? 'is-on' : ''} disabled={!ran} title={ran ? 'The pin duties measured in the run above' : 'Run the firmware above first'} onClick={() => setSource('run')}>Last run</button>
        <button className={source === 'worst' ? 'is-on' : ''} title="Every output pin on: the design case for the enclosure" onClick={() => setSource('worst')}>Worst case</button>
        <button className={source === 'estimate' ? 'is-on' : ''} title="Every pin off" onClick={() => setSource('estimate')}>Idle</button>
      </span>
      <p className="muted">{source === 'run' ? 'Power from the pin duties of the run above.' : source === 'worst' ? 'Every output pin on, the case to design the enclosure for.' : 'Every pin off: parts the firmware switches on (a heater) count as off and are left out.'} Supplies from Power above.</p>
      <label className="power-in">Leave out parts under<span><input value={minMw} onChange={(e) => setMinMw(e.target.value.replace(/[^\d.]/g, ''))} aria-label="Minimum power in milliwatts" style={{ width: 50 }} /> mW</span></label>
      <div className="run-controls">
        <button className="ghost-btn" disabled={!!busy} onClick={() => void go('plan', async () => setPlan(await linkPlan(args())))}>Preview</button>
        <button className="solid-btn" disabled={!!busy || !plan} title={plan ? 'Adds the board and its parts to the model as one step you can undo' : 'Preview first'} onClick={() => void go('push', async () => { const r = await linkPush(args(), cproj.name); setPlan(r); const n = (r.parts as unknown[]).length; setPushed({ verb: existing ? 'Updated' : 'Added', parts: n, values: Object.keys(r.parameters ?? {}).length, at: new Date().toLocaleTimeString() }); toast(`${existing ? 'Updated' : 'Added'} ${linkId}: ${n} parts in the model.`); })}>{existing ? 'Update the model' : 'Add to the model'}</button>
      </div>
      {busy && <p className="muted">{busy === 'plan' ? 'Working out what goes in…' : busy === 'push' ? 'Writing to the model…' : busy === 'study' ? 'Making the heat study…' : busy === 'couple' ? 'Working out the coupling…' : 'Reading the study…'}<BusyFor key={busy} /></p>}
      {/* the board lives in the Model workspace, so say what happened here and offer to go and look (manager: it looked like nothing happened) */}
      {pushed && !busy && (
        <p className="link-done">{pushed.verb} at {pushed.at}: {pushed.parts} parts and {pushed.values} power values are in the model as the layer "{linkId}". <button className="link" onClick={() => setWorkspace('model')}>Show it in the model</button></p>
      )}
      {err && <p className="ws-error">{err}</p>}
      {plan && (
        <div className="link-plan">
          <p><b>{partIds.length}</b> parts, <b>{Object.keys(plan.parameters).length}</b> power values go in:</p>
          <ul>{Object.entries(plan.parameters).map(([k, v]) => <li key={k} title={plan.basis[k]}><code>{k}</code> {v.value}</li>)}</ul>
          {Object.keys(plan.skipped).length > 0 && <details><summary>{Object.keys(plan.skipped).length} left out (tick one to include it anyway, e.g. a sensor you want the temperature of)</summary><ul>{Object.entries(plan.skipped).map(([k, why]) => <li key={k}><label><input type="checkbox" checked={include.includes(k)} onChange={(e) => setInclude(e.target.checked ? [...include, k] : include.filter((x) => x !== k))} /> <code>{k}</code> {why}</label></li>)}</ul></details>}
          {include.length > 0 && <p className="muted">Including {include.join(', ')}: Preview again to see the result.</p>}
        </div>
      )}
      {existing && (
        <div className="link-temps">
          <div className="run-controls">
            <button className="ghost-btn" disabled={!!busy} title="A steady heat study of the linked parts, with the board's power as heat sources" onClick={() => void go('study', async () => { const id = await makeLinkStudy(args()); setStudy(id); toast(`Made the heat study ${id}.`); })}>Make a heat study</button>
            {study && <button className="ghost-btn" disabled={!!busy || !!progress} onClick={() => void solveStudy(study)}>{progress ? `Solving ${Math.round(progress.fraction * 100)}%` : 'Solve it'}</button>}
          </div>
          <label className="power-in">Temperatures from
            <select value={study} onChange={(e) => setStudy(e.target.value)}><option value="">a solved study…</option>{studies.filter((s) => s.has_result).map((s) => <option key={s.id} value={s.id}>{s.id}</option>)}</select>
          </label>
          <button className="ghost-btn" disabled={!study || !!busy} onClick={() => void go('temps', async () => setTemps(await linkTemperatures(linkId, study)))}>Read temperatures</button>
          {temps && (
            <>
              {temps.stale_links?.length ? <p className="ws-error">This study used a board that has changed since ({temps.stale_links.join(', ')}). Update the model and solve again.</p> : null}
              <table className="power-table"><tbody>
                {Object.entries(temps.components).sort((a, b) => hot(b[1]) - hot(a[1])).map(([ref, t]) => <tr key={ref}><td>{ref}</td><td className="num">{t.T_mean_C !== undefined ? `${t.T_mean_C.toFixed(1)} °C avg` : ''}</td><td className="num">{t.T_max_C !== undefined ? `${t.T_max_C.toFixed(1)} °C max` : ''}</td></tr>)}
              </tbody></table>
              {temps.checks?.some((c) => c.status !== 'pass') && <p className="muted">Checks not passed: {temps.checks.filter((c) => c.status !== 'pass').map((c) => `${c.name} (${c.status})`).join(', ')}</p>}
              {wiring?.parts.some((p) => p.type === 'anvil-heater') && (
                <div className="couple">
                  <p className="muted">Make the Run stage's sensor read what the board would: its heater gets the thermal resistance this study implies.</p>
                  <label className="power-in">Sensor<select value={sensor || defaultSensor(temps)} onChange={(e) => setSensor(e.target.value)}>{Object.keys(temps.components).map((k) => <option key={k} value={k}>{k}</option>)}</select></label>
                  <label className="power-in">Heater<select value={heater || defaultHeater(temps)} onChange={(e) => setHeater(e.target.value)}>{Object.keys(temps.components).map((k) => <option key={k} value={k}>{k}</option>)}</select></label>
                  <button className="ghost-btn" disabled={!!busy} onClick={() => void go('couple', async () => {
                    const r = await linkTemperatures(linkId, study, { sensor: sensor || defaultSensor(temps), heater: heater || defaultHeater(temps), power: args() });
                    setTemps(r);
                    if (!r.run_stage) throw new Error('the study gives no coupling for that sensor and heater');
                    const part = wiring!.parts.find((p) => p.type === 'anvil-heater')!;
                    await wiringOp({ op: 'attr.set', id: part.id, key: r.run_stage.part_attr, value: r.run_stage.value });
                    toast(`The Run stage's ${part.id} now uses ${r.run_stage.part_attr} = ${r.run_stage.value} from the study. Run again to see the sensor.`);
                  })}>Use in the Run stage</button>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </section>
  );
}

/** The thermistor if there is one (RTH1, TH1, NTC...), else the first component. */
function defaultSensor(t: LinkTemps): string { const k = Object.keys(t.components); return k.find((x) => /^(RTH|TH|NTC)/i.test(x)) ?? k[0] ?? ''; }
/** The hottest component: the heater element in the showcase. */
function defaultHeater(t: LinkTemps): string { return Object.entries(t.components).sort((a, b) => hot(b[1]) - hot(a[1]))[0]?.[0] ?? ''; }
/** circuitsd gives T_mean_C (and T_max_C when the study has it): sort and pick on whichever is there */
const hot = (c: { T_mean_C?: number; T_max_C?: number }) => c.T_max_C ?? c.T_mean_C ?? -Infinity;

/** Elapsed seconds on a wait that has no total (shown after 5 s). Remounts per wait via its key. */
function BusyFor() { const [t0] = useState(Date.now()); const e = useElapsed(t0, true); return e === null ? null : <> {elapsedText(e)}</>; }
