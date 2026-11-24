import { useEffect, useState } from 'react';
import { Icon } from './Icon';
import { useView, setLayer, setPartMode } from '../state/view';
import { useStore, rpc, toast } from '../state/store';
import { useMarkup } from '../state/markup';
import { linkText, overrideCount, setWorkspace, type LinkStatus } from '../state/workspace';
import type { Link } from '../rpc/types';
import { useCircuits, savedSupplies, linkArgs, linkPush } from '../state/circuits';
import { parseSupplies } from '../lib/power';

/** One look for every link (contract section 40), so "stale" reads the same everywhere. */
export function LinkBadge({ status, detail, overrides = 0 }: { status: LinkStatus; detail?: string; overrides?: number }) {
  return (
    <span className={`link-badge link-${status}`} title={`${linkText(status, detail)}${overrides ? `; ${overrides} item${overrides === 1 ? '' : 's'} you edited will be left alone` : ''}`}>
      {status}{overrides > 0 && <em>{overrides} edited</em>}
    </span>
  );
}

/** Layers in the Krita sense: whole sources you show, lock or fade, not a draw order. */
export function LayersSection() {
  const mech = useView((v) => v.layers.mechanical);
  const markupOn = useView((v) => v.layers.markup.visible);
  const nParts = useStore((s) => s.project?.parts.length ?? 0);
  const hasResult = useStore((s) => !!s.result);
  const showResult = useStore((s) => s.showResult);
  const nMarks = useMarkup((s) => s.items.length);
  const links = useStore((s) => s.project?.links ?? NO_LINKS);
  const nBcs = useStore((s) => ((s.study as any)?.boundary_conditions ?? []).length as number);
  const loadsOn = useView((v) => v.layers.loads.visible);
  return (
    <section className="sheet-section layers" aria-label="Layers">
      <h2>Layers</h2>
      <div className={`layer${mech.visible ? '' : ' is-off'}`}>
        <Eye on={mech.visible} label="Mechanical" onClick={() => setLayer('mechanical', { visible: !mech.visible })} />
        <span className="layer-name">Mechanical<small>{nParts} {nParts === 1 ? 'part' : 'parts'}</small></span>
        <input className="layer-fade" type="range" min={0.15} max={1} step={0.05} value={mech.opacity} aria-label="Mechanical opacity" title={`Opacity ${Math.round(mech.opacity * 100)}%`}
          onChange={(e) => setLayer('mechanical', { opacity: Number(e.target.value) })} />
        <button className={`icon-btn${mech.locked ? ' is-on' : ''}`} aria-pressed={mech.locked} aria-label={mech.locked ? 'Unlock Mechanical' : 'Lock Mechanical'}
          title={mech.locked ? 'Locked: parts cannot be picked or edited' : 'Lock: stop picks and edits on these parts'} onClick={() => setLayer('mechanical', { locked: !mech.locked })}>
          <Icon name={mech.locked ? 'lock' : 'unlock'} size={13} />
        </button>
      </div>
      {hasResult && (
        <div className={`layer${showResult ? '' : ' is-off'}`}>
          <Eye on={showResult} label="Result overlay" onClick={() => useStore.setState({ showResult: !showResult })} />
          <span className="layer-name">Result overlay<small>the active study's field</small></span>
        </div>
      )}
      {nBcs > 0 && (
        <div className={`layer${loadsOn ? '' : ' is-off'}`}>
          <Eye on={loadsOn} label="Loads and supports" onClick={() => setLayer('loads', { visible: !loadsOn })} />
          <span className="layer-name">Loads and supports<small>{nBcs} in the selected study</small></span>
        </div>
      )}
      {nMarks > 0 && (
        <div className={`layer${markupOn ? '' : ' is-off'}`}>
          <Eye on={markupOn} label="Markup" onClick={() => setLayer('markup', { visible: !markupOn })} />
          <span className="layer-name">Markup<small>{nMarks} {nMarks === 1 ? 'mark' : 'marks'}</small></span>
        </div>
      )}
      {links.map((l) => <LinkLayer key={l.id} link={l} />)}
      {!links.length && <p className="layer-hint">Boards from Electronics show here as their own layers, with a badge that says when the board changed since.</p>}
    </section>
  );
}

function Eye({ on, label, onClick }: { on: boolean; label: string; onClick: () => void }) {
  return (
    <button className="icon-btn" aria-pressed={on} aria-label={`${on ? 'Hide' : 'Show'} ${label}`} title={on ? `Hide ${label}` : `Show ${label}`} onClick={onClick}>
      <Icon name={on ? 'eye' : 'eyeoff'} size={14} />
    </button>
  );
}

const NO_LINKS: Link[] = [];

/** A linked source as a layer: its parts shown/hidden together, its status, and the section 40 actions. */
function LinkLayer({ link }: { link: Link }) {
  const project = useStore((s) => s.project);
  const shown = useView((v) => link.parts.some((p) => (v.parts[p] ?? 'shown') !== 'hidden'));
  const overrides = overrideCount(link, project?.parts ?? [], project?.parameter_meta ?? {});
  const toggle = () => { for (const p of link.parts) setPartMode(p, shown ? 'hidden' : 'shown'); };
  const cstatus = useCircuits((s) => s.status);
  const cproj = useCircuits((s) => s.project);
  const ran = useCircuits((s) => s.sim.state !== 'stopped');
  const [updating, setUpdating] = useState(false);
  const canUpdate = link.service === 'anvil-circuits' && cstatus === 'open' && cproj.state === 'open';
  const updateWhy = link.service !== 'anvil-circuits' ? `${link.service} is not a service this app talks to` : cstatus !== 'open' ? 'The electronics service is not connected: open the Electronics workspace' : 'Open the board\'s electronics folder in the Electronics workspace first';
  const update = async () => {
    const sup = savedSupplies(cproj.path ?? '');
    const parsed = parseSupplies(sup.text);
    if (!parsed.ok) { toast(`The supplies set in Power do not parse ("${parsed.bad}")`, 'error'); return; }
    setUpdating(true);
    try { const r = await linkPush(linkArgs(link.id, parsed.supplies, sup.board, ran ? 'run' : 'estimate'), link.source.label); toast(`Updated ${link.id}: ${(r.parts as unknown[]).length} parts.`); }
    catch (e) { toast(`Could not update ${link.id}: ${(e as Error).message}`, 'error'); }
    setUpdating(false);
  };
  const del = async (keep: boolean) => {
    try { await rpc('link.delete', { id: link.id, keep_items: keep }); toast(keep ? `Detached ${link.id}: its parts stay, and no longer update.` : `Deleted ${link.id} and the parts it made.`); }
    catch (e) { toast(`Could not ${keep ? 'detach' : 'delete'} ${link.id}: ${(e as Error).message}`, 'error'); }
  };
  return (
    <div className={`layer layer-link${shown ? '' : ' is-off'}`}>
      <Eye on={shown} label={link.source.label ?? link.id} onClick={toggle} />
      <span className="layer-name">{link.source.label ?? link.id}<small>{link.kind} from {link.service}, {link.parts.length} {link.parts.length === 1 ? 'part' : 'parts'}{link.parameters.length ? `, ${link.parameters.length} values` : ''}</small></span>
      <LinkBadge status={link.status} detail={link.status_detail} overrides={overrides} />
      <span className="layer-actions">
        {/* section 40: only the service writes the items (link.update), and only when the user asks: this button */}
        <button className="ghost-btn" disabled={!canUpdate || updating} title={canUpdate ? `Ask ${link.service} to rebuild these parts from ${link.source.file}` : updateWhy} onClick={() => void update()}>{updating ? 'Updating…' : 'Update'}</button>
        <button className="ghost-btn" onClick={() => setWorkspace('electronics')}>Open in Electronics</button>
        <Armed label="Detach" title="Keep the parts as ordinary parts; they will no longer update" onConfirm={() => del(true)} />
        <Armed label="Delete" danger title="Remove the link and the parts it made (parts you edited stay)" onConfirm={() => del(false)} />
      </span>
    </div>
  );
}

/** Two clicks: the first arms for 3 s. */
function Armed({ label, title, danger, onConfirm }: { label: string; title: string; danger?: boolean; onConfirm: () => void }) {
  const [armed, setArmed] = useState(false);
  useEffect(() => { if (!armed) return; const t = setTimeout(() => setArmed(false), 3000); return () => clearTimeout(t); }, [armed]);
  return <button className={`ghost-btn${danger ? ' danger' : ''}${armed ? ' is-armed' : ''}`} title={armed ? 'Click again to confirm' : title} onClick={() => { if (armed) { setArmed(false); onConfirm(); } else setArmed(true); }}>{armed ? `${label}?` : label}</button>;
}
