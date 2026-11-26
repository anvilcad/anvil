import { describe, it, expect } from 'vitest';
import { recorded, hasFixture } from './drift';
import { massText, boxText, stockBox, partWallText, processes } from '../src/lib/bom';
import { fmtQty } from '../src/lib/format';
import { checksOutdated } from '../src/state/store';
import { checkRows, passText } from '../src/panels/ResultsPanel';
import { clearanceMark } from '../src/state/motion';
import { powerRows, wattText } from '../src/lib/power';
import { firmwareNames, type Wiring } from '../src/state/circuits';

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
