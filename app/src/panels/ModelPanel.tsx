import { useEffect, useState } from 'react';
import type { Feature, Value } from '../rpc/types';
import { useStore, updateFeature, deleteFeature, setParam, setScrub, addPart, selectFace, rpc } from '../state/store';
import { Icon } from './Icon';

const NO_ERRORS = {} as Record<string, { kind: string; message: string }>;
const valueText = (v: Value) => (typeof v === 'string' ? v : `${v.value} ${v.unit === '1' ? '' : v.unit}`.trim());

/** Right-hand sheet: parameters on top, then each part's feature history. */
export function ModelPanel() {
  const project = useStore((s) => s.project);
  const activePart = useStore((s) => s.activePart);
  const [newPart, setNewPart] = useState(false);
  if (!project) return <aside className="sheet"><p className="empty">Waiting for the engine…</p></aside>;
  return (
    <aside className="sheet" aria-label="Model">
      <header className="sheet-head">
        <h1>{project.name}</h1>
      </header>
      <section className="sheet-section">
        <h2>Parameters</h2>
        <Params params={project.parameters} />
      </section>
      <section className="sheet-section sheet-grow">
        <div className="section-row">
          <h2>History</h2>
          <button className="ghost-btn" onClick={() => setNewPart(true)}><Icon name="plus" size={14} />Part</button>
        </div>
        {newPart && <NewPart onDone={() => setNewPart(false)} />}
        {project.parts.map((p) => (
          <PartHistory key={p.id} part={p.id} features={p.features} material={p.material} active={p.id === activePart} />
        ))}
        {!project.parts.length && <p className="empty">No parts yet. Add a part, then sketch on a plane.</p>}
      </section>
    </aside>
  );
}

function Params({ params }: { params: Record<string, Value> }) {
  const [adding, setAdding] = useState(false);
  return (
    <div className="params">
      {Object.entries(params).map(([k, v]) => (
        <label key={k} className="param">
          <span className="param-name">{k}</span>
          <InlineEdit value={valueText(v)} onCommit={(nv) => setParam(k, nv)} ariaLabel={`Parameter ${k}`} />
        </label>
      ))}
      {adding ? (
        <form className="param" onSubmit={(e) => { e.preventDefault(); const f = new FormData(e.currentTarget); const n = String(f.get('n')).trim(); const v = String(f.get('v')).trim(); if (n && v) void setParam(n, v).then((ok) => ok && setAdding(false)); }}>
          <input name="n" className="param-name-input" placeholder="name" autoFocus />
          <input name="v" className="inline-input" placeholder="10 mm" onKeyDown={(e) => e.key === 'Escape' && setAdding(false)} />
        </form>
      ) : (
        <button className="ghost-btn" onClick={() => setAdding(true)}><Icon name="plus" size={14} />Parameter</button>
      )}
    </div>
  );
}

function NewPart({ onDone }: { onDone: () => void }) {
  return (
    <form className="param" onSubmit={(e) => { e.preventDefault(); const f = new FormData(e.currentTarget); const id = String(f.get('id')).trim(); if (id) void addPart(id, String(f.get('m')).trim() || undefined).then(onDone); }}>
      <input name="id" className="param-name-input" placeholder="part id" autoFocus onKeyDown={(e) => e.key === 'Escape' && onDone()} />
      <input name="m" className="inline-input" placeholder="material id" />
    </form>
  );
}

// Fields of a feature that are editable inline. Everything else is shown read-only.
const EDITABLE: Record<string, string[]> = { extrude: ['distance'], hole: ['d'], fillet: ['r'], chamfer: ['d'] };

function PartHistory({ part, features, material, active }: { part: string; features: Feature[]; material?: string; active: boolean }) {
  const scrub = useStore((s) => s.scrub[part] ?? null);
  const errors = useStore((s) => s.meshes[part]?.errors) ?? NO_ERRORS;
  const scrubIndex = scrub ? features.findIndex((f) => f.id === scrub) : features.length - 1;
  const [open, setOpen] = useState<string | null>(null);
  return (
    <div className={`part ${active ? 'is-active' : ''}`}>
      <button className="part-head" onClick={() => useStore.setState({ activePart: part })}>
        <Icon name="part" size={16} /><span className="part-id">{part}</span>{material && <span className="part-mat">{material}</span>}
      </button>
      <ol className="history" aria-label={`History of ${part}`}>
        {features.map((f, i) => {
          const rolledBack = i > scrubIndex;
          const err = errors[f.id];
          return (
            <li key={f.id} className={`feat ${rolledBack ? 'is-rolled' : ''} ${err ? 'is-error' : ''} ${open === f.id ? 'is-open' : ''}`}>
              <div className="feat-row">
                <button className="feat-scrub" title={i === scrubIndex ? 'History is shown up to here' : 'Show the model as of this step'} aria-label={`Roll back to ${f.id}`}
                  onClick={() => void setScrub(part, i === features.length - 1 ? null : f.id)}>
                  <span className={`scrub-dot ${i === scrubIndex ? 'is-here' : ''}`} />
                </button>
                <button className="feat-main" onClick={() => setOpen(open === f.id ? null : f.id)}>
                  <Icon name={f.op === 'sketch' ? 'sketchOp' : f.op === 'extrude' ? 'extrude' : 'part'} size={16} />
                  <span className="feat-op">{opLabel(f)}</span>
                  <span className="feat-sum">{summary(f)}</span>
                  <span className="feat-id">{f.id}</span>
                </button>
              </div>
              {err && <p className="feat-err">{err.message}</p>}
              {open === f.id && <FeatureEditor part={part} f={f} />}
            </li>
          );
        })}
      </ol>
      {scrub && <button className="ghost-btn scrub-reset" onClick={() => void setScrub(part, null)}><Icon name="rollback" size={14} />Show the latest step</button>}
    </div>
  );
}

function FeatureEditor({ part, f }: { part: string; f: Feature }) {
  const fields = EDITABLE[f.op] ?? [];
  const shapes = (f.shapes as any[]) ?? [];
  return (
    <div className="feat-edit">
      {fields.map((k) => (
        <label key={k} className="param"><span className="param-name">{k}</span>
          <InlineEdit value={String(f[k] ?? '')} onCommit={(v) => updateFeature(part, f.id, { [k]: v })} ariaLabel={`${f.id} ${k}`} />
        </label>
      ))}
      {f.op === 'extrude' && typeof f.on === 'string' && <p className="feat-meta">on face <button className="link" onClick={() => highlightRef(part, f.on as string)}>{f.on}</button></p>}
      {f.op === 'sketch' && <p className="feat-meta">plane {String(f.plane)}</p>}
      {f.op === 'sketch' && shapes.map((s, i) => (
        <div key={i} className="shape-edit">
          <span className="shape-type">{s.type}</span>
          {shapeKeys(s).map(([k, label]) => (
            <label key={k} className="shape-field"><span>{label}</span>
              <InlineEdit value={getPath(s, k)} ariaLabel={`${f.id} shape ${i} ${label}`} onCommit={(v) => updateFeature(part, f.id, { shapes: shapes.map((q, j) => (j === i ? setPath(q, k, v) : q)) })} />
            </label>
          ))}
        </div>
      ))}
      <button className="ghost-btn danger" onClick={() => void deleteFeature(part, f.id)}><Icon name="trash" size={14} />Delete {f.id}</button>
    </div>
  );
}

async function highlightRef(part: string, ref: string) {
  // find the face that currently carries this ref; the engine is the authority, so ask it
  const t = useStore.getState().meshes[part];
  if (!t) return;
  const n = Math.max(...t.face_ids) + 1;
  for (let i = 0; i < n; i++) {
    const p = await rpc<{ ref: string }>('geometry.pick', { part, face_index: i }).catch(() => null);
    if (p?.ref === ref) { void selectFace({ part, face_index: i }); return; }
  }
}

function shapeKeys(s: any): [string, string][] {
  if (s.type === 'rect') return [['c.0', 'x'], ['c.1', 'y'], ['w', 'w'], ['h', 'h']];
  if (s.type === 'circle') return [['c.0', 'x'], ['c.1', 'y'], ['r', 'r']];
  if (s.type === 'line') return [['a.0', 'x₁'], ['a.1', 'y₁'], ['b.0', 'x₂'], ['b.1', 'y₂']];
  return [];
}
function getPath(o: any, k: string): string { const [a, b] = k.split('.'); const v = b === undefined ? o[a] : o[a]?.[Number(b)]; return v === undefined ? (b !== undefined ? '0 mm' : '') : String(v); }
function setPath(o: any, k: string, v: string) {
  const [a, b] = k.split('.');
  if (b === undefined) return { ...o, [a]: v };
  const arr = [...(o[a] ?? ['0 mm', '0 mm'])]; arr[Number(b)] = v; return { ...o, [a]: arr };
}
function opLabel(f: Feature) {
  if (f.op === 'extrude' && f.on) return String(f.distance ?? '').trim().startsWith('-') ? 'Push' : 'Pull';
  return f.op[0].toUpperCase() + f.op.slice(1);
}
function summary(f: Feature): string {
  if (f.op === 'sketch') { const s = (f.shapes as any[]) ?? []; return `${s.length} ${s.length === 1 ? 'shape' : 'shapes'} on ${f.plane}`; }
  if (f.op === 'extrude') return String(f.distance ?? '');
  return '';
}

export function InlineEdit({ value, onCommit, ariaLabel }: { value: string; onCommit: (v: string) => Promise<boolean> | void; ariaLabel: string }) {
  const [v, setV] = useState(value);
  const [bad, setBad] = useState(false);
  useEffect(() => { setV(value); setBad(false); }, [value]);
  const commit = async () => {
    if (v === value) return;
    const ok = await onCommit(v);
    if (ok === false) setBad(true);
  };
  return (
    <input className={`inline-input ${bad ? 'is-bad' : ''}`} aria-label={ariaLabel} value={v} spellCheck={false}
      onChange={(e) => { setV(e.target.value); setBad(false); }}
      onBlur={() => void commit()}
      onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); if (e.key === 'Escape') { setV(value); (e.target as HTMLInputElement).blur(); } }} />
  );
}
