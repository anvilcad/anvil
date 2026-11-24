import { useEffect, useRef, useState } from 'react';
import { Icon } from './Icon';
import { useWorkshop, toggleWorkshop, patchWorkshop } from '../state/workshop';
import { KINDS, kindInfo, newMachine, pointer, SKILL_LEVELS, type Machine, type MachineKind, type Workshop } from '../lib/workshop';

/** W: what the user has and knows (contract section 37). The agent designs for
 *  it; machines also become soft "fits / thinnest wall" requirements. */
export function WorkshopSheet() {
  const { open, profile, revision, loading, error, unsupported } = useWorkshop();
  useEffect(() => {
    if (!open) return;
    const h = (e: KeyboardEvent) => {
      // Escape inside a field reverts that field (Field handles it); only an unfocused Escape closes
      if (e.key === 'Escape' && !(e.target instanceof HTMLInputElement || e.target instanceof HTMLSelectElement)) { e.preventDefault(); e.stopPropagation(); toggleWorkshop(false); }
    };
    window.addEventListener('keydown', h, true);
    return () => window.removeEventListener('keydown', h, true);
  }, [open]);
  if (!open) return null;
  return (
    <div className="keysheet-scrim" onPointerDown={(e) => { if (e.target === e.currentTarget) toggleWorkshop(false); }}>
      <section className="keysheet workshop" role="dialog" aria-label="Workshop">
        <header className="keysheet-head">
          <h2>Workshop</h2>
          <span className="keysheet-hint">What you have and know. The agent designs for this, and says when a build needs something you don't have.{revision !== null && ` Revision ${revision}.`}</span>
          <button className="icon-btn" aria-label="Close" onClick={() => toggleWorkshop(false)}><Icon name="close" size={15} /></button>
        </header>
        {error && <p className="ws-error" role="alert">The engine refused that change: {error}</p>}
        {unsupported && <p className="ws-error">This engine has no workshop yet (workshop.get is missing; contract r50). Nothing here can be saved until it has.</p>}
        {loading && !profile && <p className="empty">Reading the workshop…</p>}
        {profile && <WorkshopBody w={profile} />}
      </section>
    </div>
  );
}

function WorkshopBody({ w }: { w: Workshop }) {
  const set = (path: string, value: unknown, had: boolean) => patchWorkshop({ op: had ? 'replace' : 'add', path, value });
  return (
    <div className="ws-body">
      <div className="ws-money">
        <label>Budget<Field value={w.budget ?? ''} placeholder="e.g. 300 EUR" onCommit={(v) => (v ? set('/budget', v, w.budget !== undefined) : w.budget !== undefined && patchWorkshop({ op: 'remove', path: '/budget' }))} /></label>
        <label>Currency<Field value={w.currency ?? ''} placeholder="EUR" width={70} onCommit={(v) => v && set('/currency', v.toUpperCase(), w.currency !== undefined)} /></label>
      </div>

      <section className="ws-sec">
        <div className="ws-sec-head"><h3>Machines</h3><AddMachine taken={w.machines.map((m) => m.id)} /></div>
        {!w.machines.length && <p className="ws-empty">None yet. Add the printer, cutter or tools you can use; the agent keeps parts inside their limits.</p>}
        <div className="ws-machines">{w.machines.map((m, i) => <MachineCard key={`${m.id}-${i}`} m={m} i={i} />)}</div>
      </section>

      <section className="ws-sec">
        <div className="ws-sec-head"><h3>Stock on hand</h3></div>
        <p className="ws-hint">Material the agent should use before suggesting you buy any.</p>
        <Table
          cols={[{ k: 'material_id', label: 'Material', ph: 'al-6061-t6', w: 130, mono: true }, { k: 'form', label: 'Form', ph: 'bar, sheet, rod', w: 90 }, { k: 'size', label: 'Size', ph: '20 mm x 20 mm x 1 m', w: 170 }, { k: 'qty', label: 'Qty', ph: '1', w: 50, num: true }, { k: 'unit', label: 'Unit', ph: 'pcs', w: 60 }]}
          rows={w.stock as any[]} base="stock" blank={{ material_id: '', form: '', size: '', qty: 1, unit: 'pcs' }} required={['material_id', 'size']} />
      </section>

      <section className="ws-sec">
        <div className="ws-sec-head"><h3>Parts in the drawer</h3></div>
        <Table cols={[{ k: 'name', label: 'Part', ph: '608 bearing', w: 160 }, { k: 'spec', label: 'Spec', ph: '8x22x7 mm', w: 160 }, { k: 'qty', label: 'Qty', ph: '1', w: 50, num: true }]}
          rows={w.parts as any[]} base="parts" blank={{ name: '', spec: '', qty: 1 }} required={['name']} />
      </section>

      <div className="ws-two">
        <section className="ws-sec">
          <div className="ws-sec-head"><h3>Skills</h3></div>
          {w.skills.map((s, i) => (
            <div key={`${s.skill}-${i}`} className="ws-skill">
              <span>{s.skill.replace(/_/g, ' ')}</span>
              <span className="seg seg-sm" role="group" aria-label={`${s.skill} level`}>
                {SKILL_LEVELS.map((l) => <button key={l} className={s.level === l ? 'is-on' : ''} onClick={() => s.level !== l && void patchWorkshop({ op: 'replace', path: pointer('skills', i, 'level'), value: l })}>{l}</button>)}
              </span>
              <Remove label={`Remove ${s.skill}`} onRemove={() => patchWorkshop({ op: 'remove', path: pointer('skills', i) })} />
            </div>
          ))}
          <AddLine placeholder="a skill, e.g. welding_mig, soldering_smd" onAdd={(v) => patchWorkshop({ op: 'add', path: '/skills/-', value: { skill: v.trim().toLowerCase().replace(/\s+/g, '_'), level: 'basic' } })} />
        </section>

        <section className="ws-sec ws-safety">
          <div className="ws-sec-head"><h3>Safety rules</h3></div>
          <p className="ws-hint">The agent never proposes a process one of these excludes, and the advisor drops options that break them.</p>
          {w.safety.map((r, i) => (
            <div key={`${r.rule}-${i}`} className="ws-rule">
              <code>{r.rule}</code>
              <Field value={r.text} onCommit={(v) => v && v !== r.text && void patchWorkshop({ op: 'replace', path: pointer('safety', i, 'text'), value: v })} />
              <Remove label={`Remove ${r.rule}`} onRemove={() => patchWorkshop({ op: 'remove', path: pointer('safety', i) })} />
            </div>
          ))}
          <AddLine placeholder="a rule in words, e.g. no work on mains voltage" onAdd={(v) => patchWorkshop({ op: 'add', path: '/safety/-', value: { rule: ruleId(v, w.safety.map((r) => r.rule)), text: v.trim() } })} />
        </section>
      </div>
    </div>
  );
}

/** "no work on mains voltage" -> "no_work_on_mains_voltage" (unique). */
export function ruleId(text: string, taken: string[]): string {
  const base = text.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_|_$/g, '').slice(0, 32) || 'rule';
  let id = base, n = 1;
  while (taken.includes(id)) id = `${base}_${++n}`;
  return id;
}

function MachineCard({ m, i }: { m: Machine; i: number }) {
  const info = kindInfo(m.kind);
  const at = (...p: (string | number)[]) => pointer('machines', i, ...p);
  const known = info.params.map((p) => p.key);
  const extra = Object.keys(m.params ?? {}).filter((k) => !known.includes(k));
  const setParam = (k: string, raw: string) => {
    const v: string | number = /^-?\d+(\.\d+)?$/.test(raw.trim()) ? Number(raw) : raw.trim();
    if (!raw.trim()) return m.params && k in m.params ? patchWorkshop({ op: 'remove', path: at('params', k) }) : undefined;
    if (!m.params) return patchWorkshop({ op: 'add', path: at('params'), value: { [k]: v } });
    return patchWorkshop({ op: k in m.params ? 'replace' : 'add', path: at('params', k), value: v });
  };
  return (
    <article className="ws-machine">
      <header>
        <Field value={m.name} className="ws-mname" onCommit={(v) => v && v !== m.name && void patchWorkshop({ op: 'replace', path: at('name'), value: v })} />
        <Remove label={`Remove ${m.name}`} onRemove={() => patchWorkshop({ op: 'remove', path: at() })} />
      </header>
      <p className="ws-kind">{info.label} <code title="Requirement names use this id: workshop:<id>:fits">{m.id}</code></p>
      {(info.envelope || m.envelope) && (
        <div className="ws-env">
          <span>Build volume</span>
          {[0, 1, 2].map((k) => (
            <Field key={k} width={78} value={m.envelope?.[k] ?? ''} placeholder={['x', 'y', 'z'][k]} aria={`Build volume ${'xyz'[k]}`}
              onCommit={(v) => {
                if (!v || v === m.envelope?.[k]) return;
                const env = [...(m.envelope ?? ['', '', ''])]; env[k] = /^\d+(\.\d+)?$/.test(v) ? `${v} mm` : v;
                void patchWorkshop({ op: m.envelope ? 'replace' : 'add', path: at('envelope'), value: env });
              }} />
          ))}
        </div>
      )}
      {info.params.map((p) => (
        <label key={p.key} className="ws-param">{p.label}
          <Field width={90} value={m.params?.[p.key] !== undefined ? String(m.params[p.key]) : ''} placeholder={p.example} onCommit={(v) => void setParam(p.key, v)} />
        </label>
      ))}
      {extra.map((k) => (
        <label key={k} className="ws-param"><code>{k}</code><Field width={90} value={String(m.params![k])} onCommit={(v) => void setParam(k, v)} /></label>
      ))}
      <label className="ws-param ws-mats">Materials
        <Field value={(m.materials ?? []).join(', ')} placeholder={info.mats ?? 'what it works with'} onCommit={(v) => {
          const list = v.split(',').map((x) => x.trim()).filter(Boolean);
          if (list.join(',') === (m.materials ?? []).join(',')) return;
          void patchWorkshop({ op: m.materials ? 'replace' : 'add', path: at('materials'), value: list });
        }} />
      </label>
    </article>
  );
}

function AddMachine({ taken }: { taken: string[] }) {
  const [open, setOpen] = useState(false);
  return (
    <span className="ws-add">
      <button className="ghost-btn" onClick={() => setOpen(!open)} aria-expanded={open}><Icon name="plus" size={14} />Machine</button>
      {open && (
        <div className="popover ws-kinds" role="menu" onMouseLeave={() => setOpen(false)}>
          {KINDS.map((k) => <button key={k.kind} role="menuitem" onClick={() => { setOpen(false); void patchWorkshop({ op: 'add', path: '/machines/-', value: newMachine(k.kind as MachineKind, taken) }); }}>{k.label}</button>)}
        </div>
      )}
    </span>
  );
}

type Col = { k: string; label: string; ph: string; w: number; num?: boolean; mono?: boolean };
function Table({ cols, rows, base, blank, required }: { cols: Col[]; rows: Record<string, any>[]; base: string; blank: Record<string, any>; required: string[] }) {
  const [draft, setDraft] = useState<Record<string, any>>(blank);
  const ready = required.every((k) => String(draft[k] ?? '').trim());
  const add = async () => { if (ready && (await patchWorkshop({ op: 'add', path: `/${base}/-`, value: draft }))) setDraft(blank); };
  const parse = (c: Col, v: string) => (c.num ? Number(v) || 0 : v);
  return (
    <table className="ws-table">
      <thead><tr>{cols.map((c) => <th key={c.k} style={{ width: c.w }}>{c.label}</th>)}<th aria-label="Remove" /></tr></thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i}>
            {cols.map((c) => <td key={c.k}><Field mono={c.mono} value={String(r[c.k] ?? '')} aria={`${c.label}, row ${i + 1}`} onCommit={(v) => { const nv = parse(c, v); if (nv !== r[c.k] && (v || !required.includes(c.k))) void patchWorkshop({ op: c.k in r ? 'replace' : 'add', path: pointer(base, i, c.k), value: nv }); }} /></td>)}
            <td><Remove label={`Remove row ${i + 1}`} onRemove={() => patchWorkshop({ op: 'remove', path: pointer(base, i) })} /></td>
          </tr>
        ))}
        <tr className="ws-new">
          {cols.map((c) => <td key={c.k}><input className={c.mono ? 'mono' : ''} value={String(draft[c.k] ?? '')} placeholder={c.ph} aria-label={`New ${c.label}`}
            onChange={(e) => setDraft({ ...draft, [c.k]: c.num ? e.target.value.replace(/[^\d.]/g, '') : e.target.value })}
            onKeyDown={(e) => { if (e.key === 'Enter') void add(); }} /></td>)}
          <td><button className="ghost-btn" disabled={!ready} onClick={() => void add()} title={ready ? 'Add this row' : `Fill in ${required.join(' and ')}`}><Icon name="plus" size={13} />Add</button></td>
        </tr>
      </tbody>
    </table>
  );
}

function AddLine({ placeholder, onAdd }: { placeholder: string; onAdd: (v: string) => Promise<boolean> }) {
  const [v, setV] = useState('');
  const go = async () => { if (v.trim() && (await onAdd(v))) setV(''); };
  return (
    <div className="ws-addline">
      <input value={v} placeholder={placeholder} onChange={(e) => setV(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') void go(); }} aria-label={placeholder} />
      <button className="ghost-btn" disabled={!v.trim()} onClick={() => void go()}><Icon name="plus" size={13} />Add</button>
    </div>
  );
}

/** Two clicks to remove: the first arms it for 3 s. */
function Remove({ label, onRemove }: { label: string; onRemove: () => Promise<unknown> }) {
  const [armed, setArmed] = useState(false);
  useEffect(() => { if (!armed) return; const t = setTimeout(() => setArmed(false), 3000); return () => clearTimeout(t); }, [armed]);
  return (
    <button className={`ghost-btn danger ws-remove${armed ? ' is-armed' : ''}`} aria-label={label} title={armed ? 'Click again to remove' : label}
      onClick={() => { if (armed) { setArmed(false); void onRemove(); } else setArmed(true); }}>
      {armed ? 'Remove?' : <Icon name="trash" size={13} />}
    </button>
  );
}

/** A text field that sends on Enter or when it loses focus, and reverts on Escape. */
function Field({ value, onCommit, placeholder, width, className, mono, aria }: { value: string; onCommit: (v: string) => unknown; placeholder?: string; width?: number; className?: string; mono?: boolean; aria?: string }) {
  const [v, setV] = useState(value);
  const reverting = useRef(false); // Escape blurs too; that blur must not send the abandoned text
  const epoch = useWorkshop((s) => s.epoch);
  useEffect(() => setV(value), [value, epoch]);
  const commit = () => { if (reverting.current) { reverting.current = false; return; } const t = v.trim(); if (t !== value) onCommit(t); };
  return (
    <input className={`ws-field${mono ? ' mono' : ''}${className ? ` ${className}` : ''}`} style={width ? { width } : undefined} value={v} placeholder={placeholder} aria-label={aria ?? placeholder}
      onChange={(e) => setV(e.target.value)} onBlur={commit}
      onKeyDown={(e) => { if (e.key === 'Enter') (e.target as HTMLInputElement).blur(); else if (e.key === 'Escape') { e.stopPropagation(); reverting.current = true; setV(value); (e.target as HTMLInputElement).blur(); } }} />
  );
}
