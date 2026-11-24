import { word, useMode } from '../lib/words';
import { useState } from 'react';
import { useRequirements, useReqs, putRequirement, deleteRequirement, setLock, useLocks, type Requirement } from '../state/reqs';
import { isLocked, lockLabel } from '../lib/locks';
import { Icon } from './Icon';

const WORD: Record<string, string> = { pass: 'met', fail: 'not met', warn: 'warning', not_run: 'not checked yet', guidance: 'guidance' };

/** Requirements with live status (contract 23.2). Plain text alone is guidance for the agent; an expression is checked. */
export function RequirementsSection() {
  const reqs = useRequirements();
  const status = useReqs((s) => s.status);
  const supported = useReqs((s) => s.supported);
  const [adding, setAdding] = useState(false);
  const failingHard = reqs.filter((r) => r.hard && status[r.id]?.status === 'fail').length;
  return (
    <section className="sheet-section">
      <div className="section-row">
        <h2>{word('requirements')}{failingHard > 0 && <span className="req-flag"> {failingHard} hard not met</span>}</h2>
        <button className="ghost-btn" onClick={() => setAdding(true)} disabled={!supported} title={supported ? 'Add a requirement' : 'This engine does not keep requirements yet'}><Icon name="plus" size={14} />Requirement</button>
      </div>
      {!supported && <p className="muted req-note">This engine does not evaluate requirements yet.</p>}
      {reqs.length === 0 && supported && !adding && <p className="muted req-note">None yet. Write what must stay true, e.g. "body weighs under 100 g", and add an expression to have it checked.</p>}
      <ul className="reqs">
        {reqs.map((r) => <ReqRow key={r.id} r={r} />)}
      </ul>
      {adding && <ReqForm onDone={() => setAdding(false)} />}
    </section>
  );
}

/** The engine's detail ("max(T, nozzle) = 1302.19 (SI) <= ... ; margin +2.69%; max(T, nozzle) at t = 1.2 s (study x)")
 *  in a sentence: met or not, by how much, and when the worst moment was. Null when the detail has no margin. */
export function plainReqDetail(status: string, detail: string | undefined): string | null {
  if (!detail) return null;
  const m = /margin\s*([-+]?\d*\.?\d+)\s*%/.exec(detail);
  if (!m) return null;
  const pct = Math.abs(parseFloat(m[1]));
  const pctText = pct >= 10 ? pct.toFixed(0) : pct.toFixed(1);
  const t = /at t\s*=\s*([^\s(;]+\s*\w*)/.exec(detail)?.[1]?.trim();
  const when = t ? ` (worst moment: ${t})` : '';
  if (status === 'pass') return `Met, with ${pctText}% to spare${when}.`;
  if (status === 'fail') return `Not met: ${pctText}% over the limit${when}.`;
  if (status === 'warn') return `Close to the limit: ${pctText}% margin${when}.`;
  return null;
}

function ReqRow({ r }: { r: Requirement }) {
  const st = useReqs((s) => s.status[r.id]);
  const plain = (useMode((m) => m.mode) ?? 'plain') === 'plain';
  const s = st?.status ?? (r.expr ? 'not_run' : 'guidance');
  return (
    <li className={`req req-${s}`}>
      <span className="req-dot" aria-hidden />
      <div className="req-body">
        <span className="req-text">{r.text}</span>
        {r.expr && !plain && <code className="req-expr">{r.expr}</code>}
        {/* the engine's value is a bare SI number; its detail names the quantity, the limit and the margin */}
        <span className="req-meta">{WORD[s] ?? s}{typeof st?.value === 'string' ? `: ${st.value}` : ''} · {r.kind} · {r.hard ? 'hard' : 'soft'}</span>
        {st?.detail && st.detail !== r.text && (plain && plainReqDetail(s, st.detail)
          ? <span className="req-detail req-plain" title={`${r.expr ?? ''}\n${st.detail}`}>{plainReqDetail(s, st.detail)}</span>
          : <span className="req-detail">{st.detail}</span>)}
      </div>
      <button className="icon-btn req-del" title="Remove this requirement" aria-label={`Remove requirement ${r.text}`} onClick={() => void deleteRequirement(r.id)}><Icon name="trash" size={14} /></button>
    </li>
  );
}

function ReqForm({ onDone }: { onDone: () => void }) {
  const [text, setText] = useState('');
  const [expr, setExpr] = useState('');
  const [kind, setKind] = useState<'geometry' | 'performance'>('geometry');
  const [hard, setHard] = useState(true);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!text.trim()) return;
    if (await putRequirement({ text: text.trim(), ...(expr.trim() ? { expr: expr.trim() } : {}), kind, hard })) onDone();
  };
  return (
    <form className="req-form" onSubmit={submit} onKeyDown={(e) => e.key === 'Escape' && onDone()}>
      <input autoFocus value={text} onChange={(e) => setText(e.target.value)} placeholder="what must stay true, in words" aria-label="Requirement text" />
      <input value={expr} onChange={(e) => setExpr(e.target.value)} placeholder="expression to check (optional), e.g. mass(body) <= 100 g" aria-label="Requirement expression" className="mono" spellCheck={false} />
      <div className="req-form-row">
        <span className="seg seg-sm" role="group" aria-label="Checked when">
          <button type="button" className={kind === 'geometry' ? 'is-on' : ''} onClick={() => setKind('geometry')} title="Checked on every rebuild">Geometry</button>
          <button type="button" className={kind === 'performance' ? 'is-on' : ''} onClick={() => setKind('performance')} title="Checked after every solve that computes it">Performance</button>
        </span>
        <label className="req-hard" title="A hard requirement that is not met fails the result"><input type="checkbox" checked={hard} onChange={(e) => setHard(e.target.checked)} /> hard</label>
      </div>
      <div className="req-form-row">
        <button type="submit" className="solid-btn">Add</button>
        <button type="button" className="ghost-btn" onClick={onDone}>Cancel</button>
      </div>
    </form>
  );
}

/** Lock toggle for a part, feature or parameter: locked items cannot be changed by agents. */
export function LockToggle({ target }: { target: string }) {
  const locks = useLocks();
  const ok = useReqs((s) => s.locksSupported);
  const direct = locks.includes(target);
  const inherited = !direct && isLocked(locks, target);
  if (!ok && !direct) return null;
  return (
    <button className={`icon-btn lock-btn ${direct ? 'is-locked' : inherited ? 'is-inherited' : ''}`}
      title={direct ? `Locked: agents cannot change this ${lockLabel(target).split(' ')[0]}. Click to unlock.` : inherited ? 'Locked with its part' : `Lock this ${lockLabel(target).split(' ')[0]} against agent changes`}
      aria-label={`${direct ? 'Unlock' : 'Lock'} ${lockLabel(target)}`} aria-pressed={direct} disabled={inherited}
      onClick={(e) => { e.preventDefault(); e.stopPropagation(); void setLock(target, !direct); }}>
      <Icon name={direct || inherited ? 'lock' : 'unlock'} size={13} />
    </button>
  );
}
