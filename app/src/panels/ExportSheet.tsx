import { useEffect, useState } from 'react';
import { useExportOpen } from '../state/exportOpen';
import { Icon } from './Icon';
import { startRun } from './AskBox';
import { rpc, useStore, toast } from '../state/store';
import { FORMATS, bomCsv, boxText, bytesText, massText, processes, stockBox, partWallText, exportTargetText, type Bom, type ExportFile, type ExportFormat, type ExportTarget, type Purchased } from '../lib/bom';

// Export and bill of materials (contract section 38). One sheet, two tabs.
const useExport = useExportOpen;

export function ExportSheet() {
  const { open, tab } = useExport();
  useEffect(() => {
    if (!open) return;
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape' && !(e.target instanceof HTMLInputElement)) { e.preventDefault(); e.stopPropagation(); useExport.setState({ open: false }); } };
    window.addEventListener('keydown', h, true);
    return () => window.removeEventListener('keydown', h, true);
  }, [open]);
  if (!open) return null;
  return (
    <div className="keysheet-scrim" onPointerDown={(e) => { if (e.target === e.currentTarget) useExport.setState({ open: false }); }}>
      <section className="keysheet export-sheet" role="dialog" aria-label="Export and bill of materials">
        <header className="keysheet-head">
          <span className="seg" role="tablist">
            <button role="tab" aria-selected={tab === 'export'} className={tab === 'export' ? 'is-on' : ''} onClick={() => useExport.setState({ tab: 'export' })}>Export</button>
            <button role="tab" aria-selected={tab === 'bom'} className={tab === 'bom' ? 'is-on' : ''} onClick={() => useExport.setState({ tab: 'bom' })}>Bill of materials</button>
            <button role="tab" aria-selected={tab === 'drawing'} className={tab === 'drawing' ? 'is-on' : ''} onClick={() => useExport.setState({ tab: 'drawing' })}>Drawing (PDF, DXF)</button>
          </span>
          <span className="keysheet-hint" />
          <button className="icon-btn" aria-label="Close" onClick={() => useExport.setState({ open: false })}><Icon name="close" size={15} /></button>
        </header>
        {tab === 'export' ? <ExportTab /> : tab === 'bom' ? <BomTab /> : <DrawingTab />}
      </section>
    </div>
  );
}

function ExportTab() {
  const project = useStore((s) => s.project);
  const activePart = useStore((s) => s.activePart);
  const parts = project?.parts.map((p) => p.id) ?? [];
  const [picked, setPicked] = useState<string[]>(activePart ? [activePart] : parts);
  const [format, setFormat] = useState<ExportFormat>('3mf');
  const [tol, setTol] = useState('0.05 mm');
  const [split, setSplit] = useState(false);
  const [busy, setBusy] = useState(false);
  const [files, setFiles] = useState<ExportFile[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const target: ExportTarget = picked.length === parts.length ? 'all' : picked.length === 1 ? { part: picked[0] } : { parts: picked };
  const go = async () => {
    setBusy(true); setError(null); setFiles(null);
    try {
      const r = await rpc<{ files?: ExportFile[]; data_b64?: string }>('geometry.export', { target, format, ...(format !== 'step' ? { tolerance: tol } : {}), ...(format === 'step' && split ? { split: true } : {}) });
      if (r.files) setFiles(r.files);
      else if (r.data_b64) {
        // unsaved project: the engine sends the bytes; the user picks where they go
        const name = `${project?.name?.replace(/[^\w.-]+/g, '-') || 'anvil'}-${exportTargetText(target).replace(/\s+/g, '-')}.${format}`;
        const saved = await (window as any).anvil?.saveBytes?.(name, r.data_b64);
        if (saved) setFiles([{ path: saved, parts: picked, format, bytes: Math.floor((r.data_b64.length * 3) / 4) }]);
        else if (!(window as any).anvil?.saveBytes) setError('This window cannot save files (not running in the desktop app).');
      }
    } catch (e) { setError((e as Error).message); }
    setBusy(false);
  };
  const info = FORMATS.find((f) => f.f === format)!;
  return (
    <div className="ex-body">
      <div className="ex-row">
        <span className="ex-label">Parts</span>
        <div className="ex-parts">
          {parts.map((p) => (
            <label key={p} className={`chip-check${picked.includes(p) ? ' is-on' : ''}`}>
              <input type="checkbox" checked={picked.includes(p)} onChange={(e) => setPicked(e.target.checked ? [...picked, p] : picked.filter((x) => x !== p))} />{p}
            </label>
          ))}
          {parts.length > 1 && <button className="link" onClick={() => setPicked(picked.length === parts.length ? [] : parts)}>{picked.length === parts.length ? 'none' : 'all'}</button>}
        </div>
      </div>
      <div className="ex-row">
        <span className="ex-label">Format</span>
        <div>
          <span className="seg" role="group" aria-label="Format">{FORMATS.map((f) => <button key={f.f} className={format === f.f ? 'is-on' : ''} onClick={() => setFormat(f.f)}>{f.label}</button>)}</span>
          <p className="ex-for">{info.for}</p>
        </div>
      </div>
      {format !== 'step' ? (
        <div className="ex-row">
          <span className="ex-label">Tolerance</span>
          <div><input className="ws-field" style={{ width: 90 }} value={tol} onChange={(e) => setTol(e.target.value)} aria-label="Tolerance" />
            <p className="ex-for">How far the triangles may stray from the true surface. Smaller is smoother and bigger: 0.05 mm is finer than a 0.4 mm nozzle prints.</p></div>
        </div>
      ) : (
        <div className="ex-row"><span className="ex-label">Files</span><label className="ex-check"><input type="checkbox" checked={split} onChange={(e) => setSplit(e.target.checked)} /> one file per part</label></div>
      )}
      <div className="ex-actions">
        <button className="solid-btn" disabled={!picked.length || busy} onClick={() => void go()}>{busy ? 'Exporting…' : `Export ${exportTargetText(target)} as ${info.label}`}</button>
        {!picked.length && <span className="muted">Pick at least one part.</span>}
      </div>
      {error && <p className="ws-error" role="alert">Export failed: {error}</p>}
      {files && (
        <ul className="ex-files">
          {files.map((f) => (
            <li key={f.path}>
              <Icon name="check" size={14} />
              <span className="mono">{f.path}</span>
              <span className="muted">{bytesText(f.bytes)}{f.triangles ? `, ${f.triangles.toLocaleString('en-US')} triangles` : ''}{f.tolerance ? `, ${f.tolerance}` : ''}</span>
              {(window as any).anvil?.reveal && <button className="link" onClick={() => void (window as any).anvil.reveal(f.path).then((ok: boolean) => !ok && toast('That file is not on this computer.'))}>Show in folder</button>}
            </li>
          ))}
        </ul>
      )}
      <p className="ex-note">Files go to the project's <code>exports</code> folder and never overwrite an earlier export. An unsaved project asks where to save instead.</p>
    </div>
  );
}

function BomTab() {
  const [bom, setBom] = useState<Bom | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = () => rpc<Bom>('geometry.bom', {}).then((b) => { setBom({ parts: b.parts ?? [], purchased: b.purchased ?? [] }); setError(null); }).catch((e) => setError((e as Error).message));
  useEffect(() => { void load(); }, []);
  if (error) return <p className="ws-error">Could not read the bill of materials: {error}</p>;
  if (!bom) return <p className="empty">Measuring the parts…</p>;
  const copy = async () => { try { await navigator.clipboard.writeText(bomCsv(bom)); toast('Bill of materials copied as CSV.'); } catch { toast('The clipboard refused the copy.', 'error'); } };
  return (
    <div className="ex-body">
      <table className="bom-table">
        <thead><tr><th>Part</th><th>Material</th><th>Mass</th><th title="Smallest box around the part, largest side first: the stock to buy or the print footprint">Stock size</th><th>Takes</th><th title="Approximate: estimated by rays from sampled surface points">Thinnest wall</th></tr></thead>
        <tbody>
          {bom.parts.map((p) => (
            <tr key={p.id}>
              <td>{(p.color ?? p.colour) && <i className="bom-swatch" style={{ background: (p.color ?? p.colour)! }} />}{p.name ?? p.id}</td>
              <td>{p.error ? <span className="muted">{p.error === 'no geometry' ? 'no shape yet' : p.error}</span> : p.material?.name ?? p.material?.id ?? <span className="muted">none set</span>}</td>
              <td>{p.error ? '—' : massText(p)}</td>
              <td>{boxText(stockBox(p))}</td>
              <td>{processes(p).map((x) => <span key={x} className="cap-chip">{x}</span>)}</td>
              <td>{partWallText(p)}</td>
            </tr>
          ))}
          {!bom.parts.length && <tr><td colSpan={6} className="muted">No parts yet.</td></tr>}
        </tbody>
      </table>
      <PurchasedList items={bom.purchased} onChange={load} />
      <div className="ex-actions">
        <button className="ghost-btn" onClick={() => void copy()}>Copy as CSV</button>
        <button className="ghost-btn" title="The agent compares this list with your workshop's stock and parts (have, short by, buy)" onClick={() => {
          useExport.setState({ open: false });
          startRun('ask', 'Match this project\'s bill of materials against my workshop: for each part and bought part, say have, short by how much, or buy.');
        }}>Match against my workshop</button>
      </div>
      <p className="ex-note">Threads are not modelled, so a threaded hole shows as a plain hole. Thinnest wall is an estimate that can miss a feature smaller than its sampling.</p>
    </div>
  );
}

/** Bought parts, kept in the project (section 37). purchased.set replaces the list. */
function PurchasedList({ items, onChange }: { items: Purchased[]; onChange: () => void }) {
  const [draft, setDraft] = useState<Purchased>({ name: '', spec: '', qty: 1 });
  const [err, setErr] = useState<string | null>(null);
  const save = async (next: Purchased[]) => {
    try { await rpc('purchased.set', { items: next }); setErr(null); onChange(); return true; }
    catch (e) { setErr((e as Error).message); return false; }
  };
  return (
    <section className="ws-sec">
      <div className="ws-sec-head"><h3>Bought parts</h3></div>
      {err && <p className="ws-error">{err}</p>}
      <table className="ws-table">
        <thead><tr><th style={{ width: 180 }}>Part</th><th style={{ width: 170 }}>Spec</th><th style={{ width: 50 }}>Qty</th><th style={{ width: 220 }}>Link</th><th /></tr></thead>
        <tbody>
          {items.map((x, i) => (
            <tr key={i}><td>{x.name}</td><td>{x.spec}</td><td>{x.qty}</td><td>{x.url ? <a href={x.url} target="_blank" rel="noreferrer">{(() => { try { return new URL(x.url).hostname; } catch { return x.url; } })()}</a> : ''}</td>
              <td><button className="ghost-btn danger" aria-label={`Remove ${x.name}`} onClick={() => void save(items.filter((_, k) => k !== i))}><Icon name="trash" size={13} /></button></td></tr>
          ))}
          <tr className="ws-new">
            <td><input value={draft.name} placeholder="M3 x 10 screw" aria-label="New part" onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></td>
            <td><input value={draft.spec} placeholder="ISO 7380, A2" aria-label="New spec" onChange={(e) => setDraft({ ...draft, spec: e.target.value })} /></td>
            <td><input value={String(draft.qty)} aria-label="New qty" onChange={(e) => setDraft({ ...draft, qty: Number(e.target.value.replace(/\D/g, '')) || 0 })} /></td>
            <td><input value={draft.url ?? ''} placeholder="https://… (optional)" aria-label="New link" onChange={(e) => setDraft({ ...draft, url: e.target.value || undefined })} /></td>
            <td><button className="ghost-btn" disabled={!draft.name.trim()} onClick={() => void save([...items, draft]).then((ok) => ok && setDraft({ name: '', spec: '', qty: 1 }))}><Icon name="plus" size={13} />Add</button></td>
          </tr>
        </tbody>
      </table>
    </section>
  );
}

/** Printable drawings and flat cutting files need projections from the engine (a CR the manager is coordinating). */
function DrawingTab() {
  return (
    <div className="ex-body">
      <p>A printable drawing with measurements (PDF), and flat outlines for a laser or plasma cutter (DXF), are not available yet: the engine has to project the parts into views first, and that is being added.</p>
      <p className="ex-note">Until then: the Bill of materials tab lists each part's size and stock; STEP files open in most CAD tools, which can print drawings; and you can ask "make me a cut list for this" in the Ask box.</p>
    </div>
  );
}
