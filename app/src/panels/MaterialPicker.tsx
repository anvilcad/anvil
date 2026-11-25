import { useEffect, useRef, useState } from 'react';
import { rpc, toast } from '../state/store';
import { fmtNum, fmtUnit } from '../lib/format';
import { startRun } from './AskBox';
import { Icon } from './Icon';
import { propertyRows, rowRef, conditionText, type MatDoc } from '../lib/materials';

interface Hit { id: string; kind?: string; name?: string; properties?: number | Record<string, unknown>; source?: string }
type Material = MatDoc;

/**
 * Inline material picker for one part: search the materials DB, see each
 * candidate's properties with their sources, assign it (part.set_material),
 * or start a research run for what is missing.
 */
export function MaterialPicker({ part, current, onClose }: { part: string; current?: string; onClose: () => void }) {
  const [q, setQ] = useState('');
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [open, setOpen] = useState<string | null>(current ?? null);
  const [mat, setMat] = useState<Material | null>(null);
  const [busy, setBusy] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => { root.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }, []);
  const detailRef = useRef<HTMLDivElement>(null);
  useEffect(() => { if (mat) detailRef.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }); }, [mat]);

  useEffect(() => {
    let live = true;
    const t = setTimeout(() => {
      rpc<any>('materials.search', { q }).then((r) => { if (live) setHits(Array.isArray(r) ? r : r?.results ?? []); }).catch(() => live && setHits([]));
    }, 180);
    return () => { live = false; clearTimeout(t); };
  }, [q]);
  useEffect(() => {
    if (!open) { setMat(null); return; }
    let live = true;
    rpc<Material>('materials.get', { id: open, all_rows: true }).then((m) => live && setMat(m)).catch(() => live && setMat({ id: open }));
    return () => { live = false; };
  }, [open]);

  const assign = async (id: string) => {
    setBusy(true);
    try { await rpc('part.set_material', { id: part, material: id }); toast(`${part} is now ${id}`); onClose(); }
    catch (e) { toast(`Could not assign ${id}: ${(e as Error).message}`, 'error'); }
    finally { setBusy(false); }
  };
  const research = (question: string) => startRun('research', question);
  /** Ask for what this material lacks compared with others of its kind in the DB; else ask to check what it has. */
  const researchMaterial = async (h: Hit) => {
    // compare against the whole DB, not the filtered search list
    const all = await rpc<any>('materials.search', { q: '' }).then((r) => (Array.isArray(r) ? r : r?.results ?? []) as Hit[]).catch(() => [] as Hit[]);
    const peers = all.filter((x) => x.kind === h.kind && x.id !== h.id);
    const have = new Set(Object.keys((await rpc<Material>('materials.get', { id: h.id }).catch(() => null))?.properties ?? {}));
    const others = await Promise.all(peers.map((x) => rpc<Material>('materials.get', { id: x.id }).catch(() => null)));
    const missing = [...new Set(others.flatMap((m) => Object.keys(m?.properties ?? {})))].filter((k) => !have.has(k)).sort();
    const name = `${h.name ?? h.id} (${h.id})`;
    research(missing.length
      ? `Find cited values for ${missing.join(', ')} of ${name}; it already has ${[...have].sort().join(', ') || 'nothing'}. State the conditions (temperature, surface finish) each value applies to.`
      : `Check the cited properties of ${name} (${[...have].sort().join(', ')}) against primary sources and report any that disagree.`);
  };

  return (
    <div ref={root} className="matpick" role="dialog" aria-label={`Material for ${part}`}>
      <div className="matpick-search">
        <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search materials, e.g. brass, 6061, copper" aria-label="Search materials"
          onKeyDown={(e) => e.key === 'Escape' && onClose()} />
        <button className="icon-btn" aria-label="Close" onClick={onClose}><Icon name="close" size={14} /></button>
      </div>
      <ul className="matpick-list">
        {/* surface records (friction between two materials, anvil-lang 3197c2d) are not something a part is made of */}
        {hits?.filter((h) => h.kind !== 'surface').map((h) => (
          <li key={h.id} className={`${h.id === open ? 'is-open' : ''} ${h.id === current ? 'is-current' : ''}`}>
            <button className="matpick-row" onClick={() => setOpen(open === h.id ? null : h.id)}>
              <span className="matpick-name">{h.name ?? h.id}</span>
              <span className="matpick-meta">{h.id}{h.kind ? ` · ${h.kind}` : ''}{typeof h.properties === 'number' ? ` · ${h.properties} props` : ''}</span>
              {h.id === current && <span className="matpick-cur">in use</span>}
            </button>
            {h.id === open && (
              <div className="matpick-detail" ref={detailRef}>
                <div className="proposal-actions">
                  {h.id !== current && <button className="solid-btn" disabled={busy} onClick={() => void assign(h.id)}>Use for {part}</button>}
                  <button className="ghost-btn" onClick={() => void researchMaterial(h)}>Research this material</button>
                </div>
                {!mat || mat.id !== h.id ? <p className="muted">Loading…</p> : (
                  <>
                    <dl className="value-list">
                      {propertyRows(mat).map(([k, rows]) => rows.length === 1 ? (
                        <div key={k} className="value-row prop-row" title={rows[0].source ?? 'no source recorded'}>
                          <dt>{k}{rows[0].conditions && <small> {conditionText(rows[0].conditions)}</small>}</dt>
                          <dd>{typeof rows[0].value === 'number' ? fmtNum(rows[0].value) : rows[0].value}<small>{fmtUnit(rows[0].unit ?? '')}</small></dd>
                          <p className={`prop-src ${rows[0].source ? '' : 'is-missing'}`}>{rows[0].source ? sourceText(rows[0].source) : 'No source recorded'}{rows[0].added_by ? ` (${rows[0].added_by})` : ''}</p>
                        </div>
                      ) : (
                        <div key={k} className="prop-group">
                          <div className="value-row"><dt>{k}</dt><dd className="prop-count">{rows.length} values, depends on conditions</dd></div>
                          <p className="prop-hint">A study uses the row that best matches its conditions and warns; pin one by copying its reference.</p>
                          {rows.map((r, i) => (
                            <div key={i} className="value-row prop-row prop-sub">
                              <dt>{conditionText(r.conditions) || 'no conditions stated'}</dt>
                              <dd>{typeof r.value === 'number' ? fmtNum(r.value) : r.value}<small>{fmtUnit(r.unit ?? '')}</small></dd>
                              <p className={`prop-src ${r.source ? '' : 'is-missing'}`}>{r.source ? sourceText(r.source) : 'No source recorded'}{r.added_by ? ` (${r.added_by})` : ''}
                                {r.row_id !== undefined && <button className="link prop-ref" title="Copy the reference that pins this row in a study" onClick={() => { void navigator.clipboard?.writeText(rowRef(mat.id, k, r)); toast(`Copied ${rowRef(mat.id, k, r)}`); }}>copy reference</button>}
                              </p>
                            </div>
                          ))}
                        </div>
                      ))}
                    </dl>
                    {!Object.keys(mat.properties ?? {}).length && <p className="muted">No properties recorded for this material.</p>}
                  </>
                )}
              </div>
            )}
          </li>
        ))}
        {hits && !hits.length && (
          <li className="matpick-empty">
            <p className="muted">{q ? `Nothing in the database matches "${q}".` : 'The materials database is empty.'}</p>
            {q && <button className="ghost-btn" onClick={() => research(`Find cited material properties for "${q}" and add them to the materials database.`)}>Research "{q}"</button>}
          </li>
        )}
      </ul>
    </div>
  );
}

/** Sources are free text that often ends in a URL; show the text and make the URL a link. */
function sourceText(src: string) {
  const m = /(https?:\/\/\S+)/.exec(src);
  if (!m) return src;
  const before = src.slice(0, m.index).replace(/[,;\s]+$/, '');
  let host = m[1];
  try { host = new URL(m[1]).hostname; } catch { /* keep raw */ }
  return <>{before}{before ? ', ' : ''}<a href={m[1]} target="_blank" rel="noreferrer">{host}</a>{src.slice(m.index + m[1].length)}</>;
}
