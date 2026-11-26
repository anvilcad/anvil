import { describe, it, expect } from 'vitest';
import { recorded, hasFixture } from './drift';
import { massText, boxText, stockBox, partWallText, processes } from '../src/lib/bom';
import { fmtQty } from '../src/lib/format';
import { checksOutdated } from '../src/state/store';
import { checkRows, passText } from '../src/panels/ResultsPanel';
import { clearanceMark } from '../src/state/motion';
import { powerRows, wattText } from '../src/lib/power';
import { firmwareNames, type Wiring } from '../src/state/circuits';
import { fromEngineSweep, sortedPoints } from '../src/lib/sweepModel';

// The app's own readers, run on replies recorded from the real engine, motion service and circuitsd
// (agent/dev/record_fixtures.py). Each test asserts real values came out, not merely that nothing crashed.
const has = (n: string) => hasFixture(n);
// the formatters use thin and non-breaking spaces on purpose (no line break inside a value): compare as plain spaces
const sp = (x: string) => x.replace(/\s/g, ' ');

describe('bill of materials on the real geometry.bom', () => {
  it.runIf(has('geometry.bom'))('reads mass, stock size, thinnest wall and process', () => {
    const p = recorded('geometry.bom').parts[0];
    expect(massText(p)).toBe('612 g');
    expect(sp(boxText(stockBox(p)))).toBe('105 × 66.3 × 66.3 mm'); // largest side first, as the column says
    expect(partWallText(p)).toBe('≈ 4.52 mm (sampled every 3.17 mm)'); // an estimate, and it says how coarse
    expect(processes(p)).toContain('turning');
  });
});

describe('measure readout on the real geometry.measure', () => {
  it.runIf(has('geometry.measure'))('formats volume, mass and size in the real unit forms', () => {
    const m = recorded('geometry.measure');
    expect(sp(fmtQty(m.volume))).toBe('68,680 mm³');
    expect(fmtQty(m.mass)).toBe('0.6119 kg');
    expect(m.size.map((x: string) => fmtQty(x))).toHaveLength(3);
  });
});

describe('results on the real study.result', () => {
  it.runIf(has('study.result.fea') && has('engine.hello'))('checks are current against the real engine\'s checks version', () => {
    expect(checksOutdated(recorded('study.result.fea'), recorded('engine.hello').checks_version)).toBe(false);
  });
  it.runIf(has('study.result.fea'))('check rows keep every real check and name them', () => {
    const r = recorded('study.result.fea');
    const rows = checkRows(r.checks);
    expect(rows.length).toBeGreaterThan(0);
    expect(rows.every((c: any) => typeof c.name === 'string' && typeof c.status === 'string')).toBe(true);
    expect(passText(rows.filter((c: any) => c.status === 'pass').map((c: any) => c.name))).not.toBe('');
  });
});

describe('Check clearance on the real seat.clearance', () => {
  it.runIf(has('seat.clearance'))('marks the first contact where the real service found it', () => {
    const r = recorded('seat.clearance');
    expect(clearanceMark(r)).toEqual({ at_mm: r.first_contact.at_mm, touching: true });
    expect(r.summary).toMatch(/touches/);
  });
});

describe('power view on the real circuits power.table', () => {
  it.runIf(has('circuits.power.table'))('a component with no estimate (P_W null) neither breaks the order nor the total', () => {
    const t = recorded('circuits.power.table');
    const { rows, total } = powerRows(t);
    const known = rows.filter(([, r]) => Number.isFinite(r.P_W));
    expect(known.map(([, r]) => r.P_W)).toEqual([...known.map(([, r]) => r.P_W)].sort((a, b) => b - a));
    expect(rows.slice(known.length).every(([, r]) => !Number.isFinite(r.P_W))).toBe(true); // unknowns last
    expect(total).toBeCloseTo(known.reduce((s, [, r]) => s + r.P_W, 0));
    for (const [, r] of rows) expect(wattText(r.P_W as number)).not.toMatch(/NaN|null|undefined/);
  });
});

describe('Electronics on the real circuitsd replies', () => {
  it.runIf(has('circuits.project.open') && has('circuits.fw.list'))('the project names no firmware, so the list comes from fw.list', () => {
    const info = recorded('circuits.project.open');
    expect(info.name).toBe('heater');
    expect(info.firmware).toBeUndefined();
    expect(firmwareNames(recorded('circuits.fw.list'))).toEqual(['heater']);
  });
  it.runIf(has('circuits.wiring.get'))('every wire joins two parts the diagram has; a part may carry no attrs', () => {
    const w = recorded('circuits.wiring.get') as Wiring;
    const ids = new Set(w.parts.map((p) => p.id));
    expect(w.parts.length).toBeGreaterThan(1);
    for (const x of w.wires) for (const end of [x.from, x.to]) expect(ids.has(end.split(':')[0])).toBe(true);
    expect(w.parts.some((p) => p.attrs === undefined)).toBe(true); // the board: readers must guard attrs
    expect(w.parts.every((p) => Number.isFinite(p.x) && Number.isFinite(p.y))).toBe(true);
  });
});

describe('engine sweep on the real study.sweep_done (section 56)', () => {
  it.runIf(has('study.sweep_done'))('one axis from the overrides, the baseline first, outputs with units, convergence kept', () => {
    const m = fromEngineSweep(recorded('study.sweep_done'));
    expect(m.source).toBe('engine');
    expect(m.axes.map((a) => a.name)).toEqual(['r_t']);
    const pts = sortedPoints(m);
    expect(pts.map((p) => sp(p.at[0].text))).toEqual(['study value', '20 mm']);
    expect(sp(pts[1].metrics.F!.text)).toBe('3280 N');
    expect(pts[1].metrics.Tc!.value).toBeCloseTo(3449.07, 1);
    expect(pts.every((p) => p.trusted && p.convergence === 'checked')).toBe(true);
    expect(m.boundaries).toEqual([]);
    // a person's mixed units on one axis compare in metres
    const mixed = fromEngineSweep({ points: [{ overrides: { r_t: '2 cm' }, outputs: {} }, { overrides: { r_t: '15 mm' }, outputs: {} }] });
    expect(sortedPoints(mixed).map((p) => sp(p.at[0].text))).toEqual(['15 mm', '20 mm']);
  });
});

import { sweepParams, sweepValues, sweepPoints, sweepEstimate, onEngineSweepProgress, onEngineSweepDone, useEngineSweep } from '../src/state/engineSweep';
describe('Sweep on an engine study (section 56)', () => {
  it.runIf(has('project.get') && has('study.get'))('offers the real project\'s and study\'s plain-number parameters with their units', () => {
    const ps = sweepParams(recorded('project.get').document, recorded('study.get').study);
    expect(ps.length).toBeGreaterThan(0);
    expect(ps.every((p) => Number.isFinite(p.num))).toBe(true);
    const r = ps.find((p) => p.name === 'r_t');
    if (r) expect(r.unit).toBe('mm');
  });
  it('values from a range or a list, each with the unit; the baseline goes first', () => {
    expect(sweepValues({ mode: 'range', from: 5, to: 15, steps: 3 }, 'mm')).toEqual(['5 mm', '10 mm', '15 mm']);
    expect(sweepValues({ mode: 'list', text: '10, 12.5; 15' }, 'mm')).toEqual(['10 mm', '12.5 mm', '15 mm']);
    expect(sweepPoints('r_t', ['10 mm'])).toEqual([{ overrides: {} }, { overrides: { r_t: '10 mm' } }]);
  });
  it('estimates from the last solve, and says nothing without one', () => {
    expect(sweepEstimate(4, 2.5)).toBe(10);
    expect(sweepEstimate(4, undefined)).toBeNull();
  });
  it.runIf(has('study.sweep') && has('study.sweep_done'))('follows the real progress and done messages to a table', () => {
    const started = recorded('study.sweep');
    useEngineSweep.setState({ running: { id: started.sweep_id, done: 0, total: started.points, runningNow: 0, started: Date.now() }, model: null });
    onEngineSweepProgress({ sweep_id: started.sweep_id, done: 1, total: 2, running: 1, point: { overrides: {} } });
    expect(useEngineSweep.getState().running).toMatchObject({ done: 1, total: 2, last: 'the study as it is' });
    onEngineSweepDone(recorded('study.sweep_done'));
    const s = useEngineSweep.getState();
    expect(s.running).toBeNull();
    expect(s.model?.points).toHaveLength(2);
  });
});
