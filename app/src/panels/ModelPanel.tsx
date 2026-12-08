import { createPortal } from 'react-dom';
import { lazyPart } from '../lib/lazyPart';
import { useEffect, useMemo, useRef, useState, Suspense } from 'react';
import type { Feature, Value } from '../rpc/types';
import { addFeature as addFeatureFromPanel, toggleSkippedEdges, isDirtyState, projectTitle, freePartId, newProject, openProject, saveProject, useStore, updateFeature, deleteFeature, setParam, setScrub, addPart, selectFace, rpc, toast } from '../state/store';
import { Icon } from './Icon';
const MaterialPicker = lazyPart(() => import('./MaterialPicker').then((m) => ({ default: m.MaterialPicker })), 'MaterialPicker');
import { RequirementsSection, LockToggle } from './Requirements';
import { useView, cyclePartMode, usePartColor, setPartColor, setColorMode } from '../state/view';
import { materialLook, SWATCHES } from '../lib/colors';
import { useWorkshop, toggleWorkshop, loadWorkshop } from '../state/workshop';
import { workshopSummary } from '../lib/workshop';
import { openExport } from '../state/exportOpen';
import { LayersSection } from './Layers';
import { useWord, useMode, paramLabel, setMode, modeNow, planeName } from '../lib/words';

const NO_PARTS: { id: string }[] = [];
const NO_ERRORS = {} as Record<string, { kind: string; message: string }>;
const valueText = (v: Value) => (typeof v === 'string' ? v : `${v.value} ${v.unit === '1' ? '' : v.unit}`.trim());

/** Right-hand sheet: parameters on top, then each part's feature history. */
export function ModelPanel() {
  const menuRef = useRef<HTMLDivElement>(null);
  const w = useWord();
  const project = useStore((s) => s.project);
  const activePart = useStore((s) => s.activePart);
  const [newPart, setNewPart] = useState(false);
  const dirty = useStore(isDirtyState);
  const path = useStore((s) => s.projectPath);
  const [menu, setMenu] = useState(false);
  useEffect(() => {
    if (!menu) return;
    const down = (e: PointerEvent) => { const t = e.target as HTMLElement; if (!menuRef.current?.contains(t) && !t.closest('.proj-name, .file-btn')) setMenu(false); };
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') setMenu(false); };
    window.addEventListener('pointerdown', down, true); window.addEventListener('keydown', key);
    return () => { window.removeEventListener('pointerdown', down, true); window.removeEventListener('keydown', key); };
  }, [menu]);
  const title = useStore(projectTitle);
  useEffect(() => { (window as any).anvil?.setTitle?.(`${dirty ? '● ' : ''}${project ? title : 'anvil'} - anvil`); }, [dirty, title, !!project]);
  if (!project) return <aside className="sheet"><p className="empty">Waiting for the engine…</p></aside>;
  return (
    <aside className="sheet" aria-label="Model">
      <header className="sheet-head">
        <div className="proj-row">
          <button className="proj-name" onClick={() => setMenu(!menu)} aria-haspopup="menu" aria-expanded={menu} title={path ?? 'Not saved yet'}>
            <h1>{title}{dirty && <span className="dirty-dot" title="Unsaved changes" aria-label="Unsaved changes" />}<span className="proj-caret" aria-hidden>▾</span></h1>
          </button>
          {/* Bogdan could not find New/Open/Save behind the title: a File button says where they are */}
          <button className="ghost-btn file-btn" onClick={() => setMenu(!menu)} aria-haspopup="menu" aria-expanded={menu} title="New, open, save, export (Ctrl+N, Ctrl+O, Ctrl+S)">File ▾</button>
          <button className="solid-btn make-btn" onClick={() => openExport('export')} title="Get files and lists to make it: 3D print files, CAD files, bill of materials, drawings (Ctrl+E)">Make</button>
          <WorkshopButton />
          {menu && (
            <div className="popover proj-menu" role="menu" ref={menuRef}>
              <button role="menuitem" onClick={() => { setMenu(false); void newProject(); }}>New<kbd>Ctrl+N</kbd></button>
              <button role="menuitem" onClick={() => { setMenu(false); void openProject(); }}>Open…<kbd>Ctrl+O</kbd></button>
              <button role="menuitem" onClick={() => { setMenu(false); void saveProject(); }}>Save<kbd>Ctrl+S</kbd></button>
              <button role="menuitem" onClick={() => { setMenu(false); void saveProject(true); }}>Save as…<kbd>Ctrl+Shift+S</kbd></button>
              <button role="menuitem" onClick={() => { setMenu(false); openExport('export'); }}>Export…<kbd>Ctrl+E</kbd></button>
              <button role="menuitem" onClick={() => { setMenu(false); openExport('bom'); }}>Bill of materials</button>
              <button role="menuitem" onClick={() => { setMenu(false); setMode(modeNow() === 'plain' ? 'engineer' : 'plain'); }}>{modeNow() === 'plain' ? 'Use engineering words' : 'Use plain words'}</button>
              <p className="popover-note">{path ? path : 'Not saved yet'}</p>
            </div>
          )}
        </div>
      </header>
      <RequirementsSection />
      <section className="sheet-section">
        <h2>{w('parameters')}</h2>
        <Params params={project.parameters} labels={project.parameter_labels} />
      </section>
      <LayersSection />
      <section className="sheet-section sheet-grow">
        <div className="section-row">
          <h2>{w('history')}</h2>
          <ColorModeToggle />
          <button className="ghost-btn" onClick={() => setNewPart(true)}><Icon name="plus" size={14} />Part</button>
        </div>
        <StepProblems />
        {newPart && <NewPart onDone={() => setNewPart(false)} />}
        {project.parts.map((p) => (
          <PartHistory key={p.id} part={p.id} features={p.features} material={p.material} active={p.id === activePart} />
        ))}
        {!project.parts.length && <p className="empty">No parts yet. Add a part, then sketch on a plane.</p>}
      </section>
    </aside>
  );
}

function Params({ params, labels }: { params: Record<string, Value>; labels?: Record<string, { label?: string; group?: string }> }) {
  const [adding, setAdding] = useState(false);
  const plain = (useMode((s) => s.mode) ?? 'plain') === 'plain';
  return (
    <div className="params">
      {Object.entries(params).map(([k, v]) => (
        <label key={k} className="param">
          {/* plain mode: "Arm length", the name in the tooltip; engineering: the name, the label beside it */}
          <span className="param-name" title={labels?.[k]?.label ? `${k}: ${labels[k].label}` : k}>{plain ? paramLabel(k, labels) : k}{!plain && labels?.[k]?.label && <small className="param-label"> {labels[k].label}</small>}</span>
          <LockToggle target={`param:${k}`} />
          <InlineEdit value={valueText(v)} onCommit={(nv) => setParam(k, nv)} ariaLabel={`Parameter ${k}`} />
        </label>
      ))}
      {adding ? (
        <form className="param" onSubmit={(e) => { e.preventDefault(); const f = new FormData(e.currentTarget); const n = String(f.get('n')).trim(); const v = String(f.get('v')).trim(); if (n && v) void setParam(n, v).then((ok) => ok && setAdding(false)); }}>
          <input name="n" className="param-name-input" placeholder="name" autoFocus />
          <input name="v" className="inline-input" placeholder="10 mm" onKeyDown={(e) => e.key === 'Escape' && setAdding(false)} />
          <button type="submit" hidden aria-hidden />
        </form>
      ) : (
        <button className="ghost-btn" onClick={() => setAdding(true)}><Icon name="plus" size={14} />Parameter</button>
      )}
    </div>
  );
}

/** A name (a free one is suggested), then the material picker for the new part (ux review: raw part and material ids). */
export function NewPart({ onDone }: { onDone: () => void }) {
  // select the stored array and derive here: a selector returning a fresh array loops forever under zustand 5
  // (useSyncExternalStore), which crashed "+ Part" with React error 185 (Bogdan)
  const parts = useStore((s) => s.project?.parts ?? NO_PARTS);
  const taken = parts.map((p) => p.id);
  const [made, setMade] = useState<string | null>(null);
  if (made) return <Suspense fallback={null}><MaterialPicker part={made} onClose={onDone} /></Suspense>;
  return (
    <form className="param new-part" onSubmit={(e) => { e.preventDefault(); const id = String(new FormData(e.currentTarget).get('id')).trim().replace(/\s+/g, '_'); if (id) void addPart(id).then(() => setMade(id)); }}>
      <input name="id" className="param-name-input" defaultValue={freePartId(taken)} aria-label="New part name" autoFocus onFocus={(e) => e.currentTarget.select()} onKeyDown={(e) => e.key === 'Escape' && onDone()} />
      <button type="submit" className="ghost-btn">Next: material</button>
    </form>
  );
}

// The editor knows no feature op: every scalar field is an inline edit, arrays
// of scalars edit per component, booleans toggle. References to other
// geometry (on, sketch, plane) are shown, not edited.
const REF_KEYS = new Set(['on', 'sketch', 'plane', 'target', 'tool']);
const SKIP_KEYS = new Set(['op', 'id', 'shapes', 'suppressed']);
const SUMMARY_ORDER = ['distance', 'thickness', 'd', 'r', 'radius', 'angle', 'translate', 'rotate'];

function ColorPop({ part, current, override, at, onClose }: { part: string; current: string; override: boolean; at: DOMRect; onClose: () => void }) {
  const [hex, setHex] = useState(current);
  // fixed to the window: the history list scrolls in its own box and would clip it; opens upward near the bottom
  const H = 190, W = 216;
  const top = at.bottom + 4 + H > window.innerHeight ? Math.max(8, at.top - 4 - H) : at.bottom + 4;
  const left = Math.min(window.innerWidth - W - 8, Math.max(8, at.right - W));
  const pick = (c: string | null) => { void setPartColor(part, c).catch((e) => toast(`Could not set the colour: ${(e as Error).message ?? e}`, 'error')); onClose(); };
  // portalled: the sheet's backdrop-filter makes it the containing block for position:fixed, and it clips
  return createPortal(
    <div className="popover color-pop" role="dialog" aria-label={`Colour of ${part}`} style={{ position: 'fixed', top, left, right: 'auto' }}>
      <div className="color-grid">
        {SWATCHES.map((s) => <button key={s.color + s.label} className={`color-cell ${s.color === current ? 'is-on' : ''}`} style={{ background: s.color }} title={s.label} aria-label={s.label} onClick={() => pick(s.color)} />)}
      </div>
      <form className="color-hex" onSubmit={(e) => { e.preventDefault(); if (/^#[0-9a-f]{6}$/i.test(hex)) pick(hex); }}>
        <input value={hex} onChange={(e) => setHex(e.target.value)} aria-label="Hex colour" spellCheck={false} />
        <button type="submit" className="ghost-btn">Use</button>
      </form>
      <div className="color-foot">
        <button className="ghost-btn" disabled={!override} onClick={() => pick(null)}>Automatic</button>
        <button className="ghost-btn" onClick={onClose}>Cancel</button>
      </div>
    </div>,
    document.body,
  );
}

function ColorModeToggle() {
  const mode = useView((v) => v.colorMode);
  return (
    <span className="seg seg-sm" role="group" aria-label="Colour parts by" title="Colour parts by material or by part">
      <button className={mode === 'material' ? 'is-on' : ''} onClick={() => setColorMode('material')}>Material</button>
      <button className={mode === 'part' ? 'is-on' : ''} onClick={() => setColorMode('part')}>Part</button>
    </span>
  );
}

function PartHistory({ part, features, material, active }: { part: string; features: Feature[]; material?: string; active: boolean }) {
  const scrub = useStore((s) => s.scrub[part] ?? null);
  const errors = useStore((s) => s.meshes[part]?.errors) ?? NO_ERRORS;
  // a step that built but not entirely (a fillet that skipped edges): never silent (contract r94)
  const partial = useStore((s) => s.meshes[part]?.warnings) ?? NO_ERRORS;
  const scrubIndex = scrub ? features.findIndex((f) => f.id === scrub) : features.length - 1;
  const [open, setOpen] = useState<string | null>(null);
  const [picking, setPicking] = useState(false);
  const [combining, setCombining] = useState(false);
  const [coloring, setColoring] = useState<DOMRect | null>(null);
  const consumed = useStore((s) => s.meshes[part]?.consumed_by);
  const mode = useView((v) => v.parts[part] ?? 'shown');
  const isolated = useView((v) => v.isolate === part);
  const color = usePartColor(part);
  const localOverride = useView((v) => !!v.colors[part]);
  const docColor = useStore((s) => !!(s.project?.parts.find((p) => p.id === part) as { color?: string } | undefined)?.color);
  const override = localOverride || docColor;
  const fam = materialLook(material).family;
  return (
    <div id={partAnchor(part)} className={`part ${active ? 'is-active' : ''}`}>
      <div className="part-head-row">
        <button className="part-head" onClick={() => useStore.setState({ activePart: part })}>
          <Icon name="part" size={16} /><span className="part-id">{part}</span>
        </button>
        <LockToggle target={`part:${part}`} />
        <button className={`icon-btn part-act part-eye is-${mode}`} title={`${mode === 'shown' ? 'Shown' : mode === 'xray' ? 'X-ray' : 'Hidden'}${isolated ? ', isolated' : ''}. Click: ${mode === 'shown' ? 'x-ray' : mode === 'xray' ? 'hide' : 'show'}`} aria-label={`Display of ${part}: ${mode}`} onClick={() => cyclePartMode(part)}><Icon name={mode === 'hidden' ? 'eyeoff' : mode === 'xray' ? 'xray' : 'eye'} size={15} /></button>
        <button className="icon-btn part-act" title="Combine with another part (union, cut, intersect)" aria-label={`Combine ${part} with another part`} onClick={() => setCombining(!combining)}><Icon name="combine" size={15} /></button>
        <span className="toolstrip-anchor">
          <button className={`part-swatch ${override ? 'is-override' : ''}`} style={{ background: color }} aria-label={`Colour of ${part}`}
            title={override ? 'Own colour; click to change' : `Colour ${fam ? `of ${fam}` : '(material not recognised)'}; click to pick your own`}
            onClick={(e) => setColoring(coloring ? null : (e.currentTarget as HTMLElement).getBoundingClientRect())} />
          {coloring && <ColorPop part={part} current={color} override={override} at={coloring} onClose={() => setColoring(null)} />}
        </span>
        <button className={`part-mat ${material ? '' : 'is-missing'}`} title={material ? `Material: ${material} (click to change)` : 'Material: click to change'} onClick={() => setPicking(!picking)}>{material ?? 'Set material'}</button>
      </div>
      {Object.entries(partial).filter(([k]) => isPartWarning(k)).map(([k, w]) => <p key={k} className="part-note part-warn">{w.message}</p>)}
      {consumed && <p className="part-note">Used as a tool by {consumed.split('#')[0]} ({consumed.split('#')[1]}); shown as a ghost, still editable.</p>}
      {combining && <CombineMenu part={part} onClose={() => setCombining(false)} />}
      {picking && <Suspense fallback={null}><MaterialPicker part={part} current={material} onClose={() => setPicking(false)} /></Suspense>}
      <ol className="history" aria-label={`History of ${part}`}>
        {features.map((f, i) => {
          const rolledBack = i > scrubIndex;
          const err = errors[f.id];
          const warn = !err ? partial[f.id] : undefined;
          return (
            <li key={f.id} id={stepAnchor(part, f.id)} className={`feat ${rolledBack ? 'is-rolled' : ''} ${err ? 'is-error' : warn ? 'is-partial' : ''} ${open === f.id ? 'is-open' : ''}`}>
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
                <LockToggle target={`feature:${part}#${f.id}`} />
              </div>
              {err && <p className="feat-err">{err.message}</p>}
              {warn && <p className="feat-warn" title={(warn as any).skipped_edges?.join(', ')}>{warn.message}</p>}
              {warn && ((warn as any).skipped_edges?.length ?? 0) > 0 && <SkippedEdges part={part} feature={f.id} names={(warn as any).skipped_edges} />}
              {open === f.id && <FeatureEditor part={part} f={f} />}
            </li>
          );
        })}
      </ol>
      {scrub && <button className="ghost-btn scrub-reset" onClick={() => void setScrub(part, null)}><Icon name="rollback" size={14} />Show the latest step</button>}
    </div>
  );
}

/** Boolean with another part: adds {op:"boolean", tool, mode} to THIS part (the engine builds in dependency order, r21). */
function CombineMenu({ part, onClose }: { part: string; onClose: () => void }) {
  const parts = useStore((s) => s.project?.parts ?? NO_PARTS);
  const run = async (tool: string, mode: 'union' | 'cut' | 'intersect') => {
    const id = await addFeatureFromPanel(part, { op: 'boolean', tool, mode });
    if (id) onClose();
  };
  return (
    <div className="combine">
      <p className="popover-note">Combine {part} with:</p>
      {parts.filter((p) => p.id !== part).map((p) => (
        <div key={p.id} className="combine-row">
          <span className="combine-name">{p.id}</span>
          {(['union', 'cut', 'intersect'] as const).map((m) => <button key={m} className="ghost-btn" onClick={() => void run(p.id, m)}>{m === 'union' ? 'Union' : m === 'cut' ? 'Cut away' : 'Intersect'}</button>)}
        </div>
      ))}
      <button className="ghost-btn" onClick={onClose}>Cancel</button>
    </div>
  );
}

function FeatureEditor({ part, f }: { part: string; f: Feature }) {
  const shapes = (f.shapes as any[]) ?? [];
  const keys = Object.keys(f).filter((k) => !SKIP_KEYS.has(k) && !REF_KEYS.has(k));
  return (
    <div className="feat-edit">
      {keys.map((k) => {
        const v = f[k];
        if (typeof v === 'string' || typeof v === 'number') return (
          <label key={k} className="param"><span className="param-name">{k}</span>
            <InlineEdit value={String(v)} onCommit={(nv) => updateFeature(part, f.id, { [k]: typeof v === 'number' && Number.isFinite(Number(nv)) ? Number(nv) : nv })} ariaLabel={`${f.id} ${k}`} />
          </label>
        );
        if (typeof v === 'boolean') return (
          <label key={k} className="param"><span className="param-name">{k}</span>
            <input type="checkbox" className="feat-check" checked={v} onChange={(e) => void updateFeature(part, f.id, { [k]: e.target.checked })} />
          </label>
        );
        if (Array.isArray(v) && v.length && v.every((x) => typeof x === 'string' || typeof x === 'number')) return (
          <div key={k} className="shape-edit"><span className="shape-type">{k}</span>
            {v.map((x, i) => (
              <label key={i} className="shape-field"><span>{v.length === 3 ? 'xyz'[i] : i}</span>
                <InlineEdit value={String(x)} ariaLabel={`${f.id} ${k} ${i}`} onCommit={(nv) => updateFeature(part, f.id, { [k]: v.map((y, j) => (j === i ? nv : y)) })} />
              </label>
            ))}
          </div>
        );
        if (Array.isArray(v) && !v.length) return <p key={k} className="feat-meta">{k}: none</p>;
        return <p key={k} className="feat-meta">{k}: {JSON.stringify(v)}</p>;
      })}
      {[...REF_KEYS].filter((k) => typeof f[k] === 'string').map((k) => (
        <p key={k} className="feat-meta">{k} {k === 'on' ? <button className="link" onClick={() => highlightRef(part, f.on as string)}>{f.on as string}</button> : String(f[k])}</p>
      ))}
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
// plain mode (r58): shop words for the same operations; the op itself is unchanged
const PLAIN_OPS: Record<string, string> = { sketch: 'Drawing', extrude: 'Pull up', revolve: 'Spin around', fillet: 'Round the edges', chamfer: 'Bevel the edges', shell: 'Hollow out', boolean: 'Combine', sweep: 'Sweep along a path', loft: 'Blend between shapes', hole: 'Hole', mesh_solid: 'Shape' };
function opLabel(f: Feature) {
  const plain = modeNow() === 'plain';
  if (f.op === 'extrude' && f.mode === 'cut') return plain ? 'Cut away' : 'Cut';
  if (f.op === 'extrude' && f.mode === 'new_part') return 'New part';
  if (f.op === 'extrude' && f.on) return String(f.distance ?? '').trim().startsWith('-') ? 'Push' : 'Pull';
  if (plain && PLAIN_OPS[f.op]) return PLAIN_OPS[f.op];
  return f.op[0].toUpperCase() + f.op.slice(1);
}
function summary(f: Feature): string {
  if (f.op === 'sketch') { const s = (f.shapes as any[]) ?? []; return `${s.length} ${s.length === 1 ? 'shape' : 'shapes'} on ${planeName(String(f.plane))}`; }
  if (f.op === 'revolve') return `${f.angle ?? '360 deg'} about ${typeof f.axis === 'string' ? f.axis : 'axis'}`;
  if (f.op === 'boolean' && typeof f.tool === 'string') return `${f.mode ?? 'union'} with ${f.tool}`;
  if (f.op === 'extrude' && (f.direction || f.until || f.through_all || f.draft)) {
    // contract 23.4 options, in the order a machinist would say them
    const ext = f.through_all ? 'through all' : f.until ? `up to ${f.until}` : String(f.distance ?? '');
    const dir = f.direction === 'symmetric' ? 'symmetric' : f.direction === 'both' ? `+ ${f.distance2 ?? '0 mm'} back` : '';
    return [ext, dir, f.draft ? `draft ${f.draft}` : ''].filter(Boolean).join(', ');
  }
  if (Array.isArray(f.edges)) return `${f.r ?? f.d ?? ''} on ${f.edges.length} ${f.edges.length === 1 ? 'edge' : 'edges'}`.trim();
  const k = SUMMARY_ORDER.find((x) => f[x] !== undefined);
  if (!k) return '';
  const v = f[k] as any;
  if (Array.isArray(v)) return `${k} ${v.join(', ')}`;
  if (v && typeof v === 'object') {
    // rotate {axis, origin, angle}: name the axis when it is a principal one
    const ax = Array.isArray(v.axis) ? (['x', 'y', 'z'][v.axis.findIndex((c: number) => Math.abs(c) === 1)] ?? v.axis.join(',')) : '';
    return `${k} ${v.angle ?? ''}${ax ? ` about ${ax}` : ''}`.trim();
  }
  return f.op === 'extrude' ? String(v) : `${k} ${v}`;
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

/** The workshop is user-level, not part of the project: a button beside the project name, its summary as the tooltip. */
function WorkshopButton() {
  const profile = useWorkshop((s) => s.profile);
  const unsupported = useWorkshop((s) => s.unsupported);
  const status = useStore((s) => s.status);
  useEffect(() => { if (status === 'open') void loadWorkshop(); }, [status]);
  if (unsupported) return null;
  return (
    <button className="ghost-btn ws-open" onClick={() => toggleWorkshop()} title={`Workshop (W): ${workshopSummary(profile)}`}>
      <Icon name="wrench" size={14} />Workshop{profile && profile.machines.length > 0 && <span className="ws-count">{profile.machines.length}</span>}
    </button>
  );
}

/** Steps that failed or built only partly, across every part (engine "errors" / "warnings" per feature). */
export function stepProblems(meshes: Record<string, { errors?: Record<string, { message: string }>; warnings?: Record<string, { message: string; kind?: string }> } | undefined>) {
  const out: { part: string; feature: string; kind: 'failed' | 'partial' | 'step' | 'part'; message: string }[] = [];
  for (const [part, m] of Object.entries(meshes)) {
    for (const [feature, e] of Object.entries(m?.errors ?? {})) out.push({ part, feature, kind: 'failed', message: e.message });
    for (const [feature, w] of Object.entries(m?.warnings ?? {})) if (!m?.errors?.[feature]) out.push({ part, feature, kind: isPartWarning(feature) ? 'part' : isPartialBuild(w) ? 'partial' : 'step', message: w.message });
  }
  const rank = { failed: 0, partial: 1, step: 2, part: 3 };
  return out.sort((a, b) => rank[a.kind] - rank[b.kind]);
}
const stepAnchor = (part: string, feature: string) => `step-${part}-${feature}`;
const partAnchor = (part: string) => `part-${part}`;
/** A warning on the whole part, not on one step: keyed "_name" (contract r95: "_slivers", faces under 0.001 mm2). */
const isPartWarning = (key: string) => key.startsWith('_');
/** A fillet that skipped edges built only partly. Other kinds (r95's mesh_bodies, "2 separate bodies in one file")
 *  describe a step that built whole: plain step warnings. No kind at all: an engine from before kinds, whose only
 *  step warning was the skipped fillet. */
const isPartialBuild = (w: { kind?: string }) => w.kind === undefined || w.kind === 'fillet_skipped';

/**
 * A summary beside the heading, always in view: in a 48-part project a failed or partial step far down the list was
 * silent in practice (live check, 2026-11-26), against r94's "never silent". Clicking scrolls to the first one.
 */
function StepProblems() {
  const meshes = useStore((s) => s.meshes); // the stored object itself: a selector returning a new array loops (React #185)
  const problems = useMemo(() => stepProblems(meshes as any), [meshes]);
  if (!problems.length) return null;
  const n = (k: string) => problems.filter((p) => p.kind === k).length;
  const failed = n('failed'), partial = n('partial'), step = n('step'), part = n('part');
  const text = [failed && `${failed} ${failed === 1 ? 'step failed' : 'steps failed'}`, partial && `${partial} built only partly`,
    step && `${step} ${step === 1 ? 'step warning' : 'step warnings'}`,
    part && `${part} ${part === 1 ? 'part warning' : 'part warnings'}`].filter(Boolean).join(', ');
  const go = () => {
    const first = problems[0];
    useStore.setState({ activePart: first.part });
    const id = first.kind === 'part' ? partAnchor(first.part) : stepAnchor(first.part, first.feature);
    requestAnimationFrame(() => document.getElementById(id)?.scrollIntoView({ block: 'center', behavior: 'smooth' }));
  };
  return (
    <button className={`step-problems ${failed ? 'is-failed' : 'is-partial'}`} onClick={go}
      title={problems.map((p) => `${p.part} ${p.feature}: ${p.message}`).join('\n')}>{text}</button>
  );
}

/** A partial fillet's skipped edges: show them in amber in the 3D view, to fillet by hand. */
function SkippedEdges({ part, feature, names }: { part: string; feature: string; names: string[] }) {
  const marks = useStore((s) => (s.skippedMarks?.part === part && s.skippedMarks.feature === feature ? s.skippedMarks : null));
  const [busy, setBusy] = useState(false);
  const n = names.length;
  const go = async () => { setBusy(true); try { await toggleSkippedEdges(part, feature); } finally { setBusy(false); } };
  return (
    <p className="feat-skipped">
      <button className="ghost-btn" disabled={busy} aria-pressed={!!marks} onClick={() => void go()}>
        {busy ? 'Finding the edges...' : marks ? `Hide the ${n} skipped edges` : `Show the ${n} skipped edges`}
      </button>
      {marks && <span className="results-hint">{marks.unmatched.length
        ? `${marks.edges.length} of ${n} shown in amber; ${marks.unmatched.length} not found on the built part: ${marks.unmatched.slice(0, 6).join(', ')}${marks.unmatched.length > 6 ? ' ...' : ''}`
        : `${n} shown in amber`}</span>}
    </p>
  );
}
