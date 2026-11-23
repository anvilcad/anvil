import { useStore } from '../state/store';
import type { LoadedField } from '../state/store';
import type { Result, ScalarValue, CouplingReport } from '../rpc/types';
import { fieldGroups, isComplexScalar, stepsOf } from '../lib/results';
import { fmtNum, fmtUnit } from '../lib/format';
import { Icon } from './Icon';

/** Field picker: complex X.re/.im/.abs (+ derived .phase) appear once, with a part toggle. */
export function FieldPicker({ fields, active }: { fields: Record<string, LoadedField>; active: string }) {
  const groups = fieldGroups(Object.keys(fields));
  const cur = groups.find((g) => (g.members ? Object.values(g.members).includes(active) : g.name === active));
  const pick = (name: string) => useStore.setState({ activeField: name });
  return (
    <>
      {groups.length > 1 && (
        <select aria-label="Field shown" value={cur?.label ?? active} onChange={(e) => { const g = groups.find((x) => x.label === e.target.value)!; pick(g.members ? (g.members.abs ?? g.members.re) : g.name!); }}>
          {groups.map((g) => <option key={g.label} value={g.label}>{g.label}</option>)}
        </select>
      )}
      {cur?.members && (
        <span className="seg seg-sm" role="group" aria-label="Part of the complex field">
          {(['abs', 're', 'im', 'phase'] as const).filter((k) => cur.members![k]).map((k) => (
            <button key={k} className={cur.members![k] === active ? 'is-on' : ''} onClick={() => pick(cur.members![k])}
              title={k === 'phase' ? 'Phase in degrees, computed here from re and im' : k === 'abs' ? 'Magnitude' : k === 're' ? 'Real part' : 'Imaginary part'}>{k === 'abs' ? '|x|' : k}</button>
          ))}
        </span>
      )}
    </>
  );
}

/** Per-mode scalars (r32: {value, unit, modes: [...]}). */
export function modeScalars(result: Result | null): [string, Extract<ScalarValue, { value: number }>][] {
  const out: [string, Extract<ScalarValue, { value: number }>][] = [];
  for (const [k, v] of Object.entries(result?.scalars ?? {}) as [string, ScalarValue][]) {
    if (!isComplexScalar(v) && Array.isArray(v.modes)) out.push([k, v]);
  }
  return out;
}
/** The scalar that reads as a frequency (Hz or 1/s), else the eigenvalue. */
function freqOf(result: Result | null): [string, Extract<ScalarValue, { value: number }>] | null {
  const ms = modeScalars(result);
  return ms.find(([, v]) => /^(hz|1\/s|s\*\*-1)$/i.test(v.unit.trim())) ?? ms[0] ?? null;
}

/** Replaces the time scrubber for a mode field: one button per mode, the mode's frequency, animate. */
export function ModePicker({ field }: { field: LoadedField }) {
  const idx = useStore((s) => s.timeIndex);
  const result = useStore((s) => s.result);
  const animate = useStore((s) => s.vectorView.animate);
  const modes = stepsOf(field.info);
  const f = freqOf(result);
  const fv = f?.[1].modes?.[idx];
  return (
    <div className="mode-picker">
      {field.blob.components === 3 && (
        <button className="icon-btn" aria-label={animate ? 'Stop the animation' : 'Animate the mode shape'} title={animate ? 'Stop' : 'Animate the mode shape (relative amplitude)'}
          onClick={() => useStore.setState((s) => ({ vectorView: { ...s.vectorView, animate: !animate, deform: true } }))}><Icon name={animate ? 'pause' : 'play'} size={16} /></button>
      )}
      <span className="seg seg-sm" role="group" aria-label="Mode">
        {modes.map((m, i) => <button key={m} className={i === idx ? 'is-on' : ''} onClick={() => useStore.setState({ timeIndex: i })}>{m}</button>)}
      </span>
      <output className="scrub-time">mode {modes[idx]}{fv !== undefined ? `, ${f![0]} = ${fmtNum(fv)} ${fmtUnit(f![1].unit)}` : ''}</output>
    </div>
  );
}

/**
 * Modes whose frequencies agree to 1e-4 are degenerate (e.g. the two bending
 * directions of a square beam): the solver returns an arbitrary rotation
 * within the group, so only the group's summed participation is physical.
 */
export function degenerateGroups(values: number[], rel = 1e-4): number[][] {
  const groups: number[][] = [];
  values.forEach((v, i) => {
    const g = groups[groups.length - 1];
    const prev = g ? values[g[g.length - 1]] : undefined;
    if (g && prev !== undefined && Math.abs(v - prev) <= rel * Math.max(Math.abs(v), Math.abs(prev))) g.push(i);
    else groups.push([i]);
  });
  return groups;
}

/** "x 47% y 14%": directions with at least 1% of the mass, else "<1%". */
export function massText(parts: [string, number][]): string {
  const shown = parts.filter(([, v]) => v >= 0.005).map(([d, v]) => `${d} ${Math.round(v * 100)}%`);
  return shown.length ? shown.join(' ') : '<1%';
}

/** Drawer table: every per-mode scalar, and participation per direction when the field has it. */
export function ModesSection({ result, field }: { result: Result; field: LoadedField | null }) {
  const ms = modeScalars(result);
  const part = field?.info.participation;
  const n = Math.max(0, ...ms.map(([, v]) => v.modes!.length), part?.length ?? 0);
  const idx = useStore((s) => s.timeIndex);
  if (!n) return null;
  const f = freqOf(result);
  const groups = f ? degenerateGroups(f[1].modes!) : Array.from({ length: n }, (_, i) => [i]);
  const groupOf = (i: number) => groups.find((g) => g.includes(i))!;
  const sum = (g: number[], d: 'x' | 'y' | 'z') => g.reduce((a, i) => a + (part?.[i]?.[d] ?? 0), 0);
  const anyPair = groups.some((g) => g.length > 1);
  return (
    <section className="sheet-section flush">
      <h2>Modes</h2>
      <table className="res-eq modes-table">
        <thead><tr><th>Mode</th>{ms.map(([k, v]) => <th key={k}>{k} <small>{fmtUnit(v.unit)}</small></th>)}{part && <th title="Effective modal mass fraction per direction">mass x / y / z</th>}</tr></thead>
        <tbody>
          {Array.from({ length: n }, (_, i) => (
            <tr key={i} className={i === idx ? 'is-on' : ''} onClick={() => useStore.setState({ timeIndex: i })}>
              <td>{i + 1}</td>
              {ms.map(([k, v]) => <td key={k}>{v.modes![i] !== undefined ? fmtNum(v.modes![i]) : ''}</td>)}
              {part && groupOf(i)[0] === i && (
                <td rowSpan={groupOf(i).length} className={groupOf(i).length > 1 ? 'mode-pair' : ''}
                  title={groupOf(i).length > 1 ? `Modes ${groupOf(i).map((k) => k + 1).join(' and ')} share a frequency; the split between them is arbitrary, this is their sum` : undefined}>
                  <span className="mass-bars">{(['x', 'y', 'z'] as const).map((d) => <i key={d} title={`${d}: ${fmtNum(sum(groupOf(i), d) * 100, 3)}%`} style={{ height: `${Math.max(1, sum(groupOf(i), d) * 100)}%` }} />)}</span>
                  <span className="mass-pct">{massText((['x', 'y', 'z'] as const).map((d) => [d, sum(groupOf(i), d)] as [string, number]))}</span>
                  {groupOf(i).length > 1 && <small className="mass-pair"> pair, summed</small>}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="results-line muted">Mode shapes are mass-normalised: their size on screen is relative, not a displacement.{anyPair ? ' Modes with the same frequency are grouped: the solver may return any mix of them, so only their summed mass fraction means something.' : ''}</p>
    </section>
  );
}

/** Picard loops (r32, transient r43): iterations, the residual history on a log scale, per-step iterations for transients. */
export function CouplingSection({ coupling }: { coupling: CouplingReport[] }) {
  if (!coupling.length) return null;
  return (
    <section className="sheet-section flush">
      <h2>Two-way coupling</h2>
      {coupling.map((c, i) => <CouplingEntry key={i} c={c} />)}
    </section>
  );
}

function ResidualPlot({ residuals, label }: { residuals: number[]; label: string }) {
  const r = residuals.filter((x) => x > 0);
  if (r.length < 2) return null;
  const lo = Math.log10(Math.min(...r)), hi = Math.log10(Math.max(...r));
  const W = 240, H = 48;
  const pts = r.map((x, k) => `${(k / (r.length - 1)) * W},${H - ((Math.log10(x) - lo) / Math.max(1e-9, hi - lo)) * H}`).join(' ');
  return <svg width={W} height={H} role="img" aria-label={label}><polyline points={pts} fill="none" stroke="var(--accent)" strokeWidth={1.5} /></svg>;
}

export function couplingSummary(c: CouplingReport): string {
  const loop = c.loop.join(' ↔ ');
  const last = c.residuals[c.residuals.length - 1];
  if (c.transient) {
    const worst = c.worst_step !== undefined ? ` at step ${c.worst_step}` : '';
    return `${loop}: ${c.steps ?? c.iterations_per_step?.length ?? '?'} steps, ${fmtNum(c.mean_iterations ?? NaN, 2)} iterations per step on average, at most ${c.max_iterations ?? '?'}${worst}; step 0 took ${c.step0_iterations ?? '?'}. Relaxation ${String(c.relax)}.`;
  }
  return `${loop}: ${c.iterations ?? '?'} ${c.iterations === 1 ? 'iteration' : 'iterations'}, last change ${fmtNum(last ?? NaN, 2)}, relaxation ${String(c.relax)}`;
}

function CouplingEntry({ c }: { c: CouplingReport }) {
  const per = c.iterations_per_step ?? [];
  const max = Math.max(1, ...per);
  return (
    <div className="coupling">
      <p className="results-line">{couplingSummary(c)}</p>
      {c.transient && per.length > 0 && (
        <div className="iter-bars" role="img" aria-label="Picard iterations per time step">
          {per.map((n, k) => <i key={k} className={k === c.worst_step ? 'is-worst' : ''} title={`step ${k}: ${n} iterations`} style={{ height: `${(n / max) * 100}%` }} />)}
        </div>
      )}
      <ResidualPlot residuals={c.residuals} label={c.transient ? `Change per iteration at step ${c.worst_step ?? '?'}, log scale` : 'Change per iteration, log scale'} />
      {c.transient && <p className="results-line muted">The curve is the slowest step ({c.worst_step ?? '?'}); tolerance {c.tol !== undefined ? fmtNum(c.tol, 2) : 'not stated'}.</p>}
    </div>
  );
}
