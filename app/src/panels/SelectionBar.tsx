import { useState } from 'react';
import { useStore, clearFaceMulti, nameFaces, freeRegionName, addBoundaryCondition } from '../state/store';
import { fieldOf } from '../lib/bcs';
import { useMode } from '../lib/words';
import { openHole, openPattern } from './HolePanel';

// What to do with the selected faces (design notes 1 and 2): name them, hold them fixed, or load them.
// Loads go in as a total force over the faces' live area, so they stay right when the faces change size.
export const DIRS: { k: string; label: string; v: string | null }[] = [
  { k: 'down', label: 'down', v: '[0, 0, -1]' }, { k: 'up', label: 'up', v: '[0, 0, 1]' },
  { k: '+x', label: '+x', v: '[1, 0, 0]' }, { k: '-x', label: '-x', v: '[-1, 0, 0]' },
  { k: '+y', label: '+y', v: '[0, 1, 0]' }, { k: '-y', label: '-y', v: '[0, -1, 0]' },
  { k: 'in', label: 'into the face', v: null },
];

/** "98 N" -> "98 N"; "10 kg" -> "(10 kg*9.80665 m/s**2)": the weight of that mass. */
export function forceExpr(amount: string): string | null {
  const t = amount.trim();
  if (/^[-+]?\d*\.?\d+\s*(k?N|kN|N)$/.test(t)) return t;
  const m = /^([-+]?\d*\.?\d+)\s*kg$/.exec(t);
  if (m) return `(${m[1]} kg*9.80665 m/s**2)`;
  return null;
}
/** Back from a stored load: the amount as typed ("10 kg" or "98 N") and the direction key, or null when it is not our form. */
export function loadFrom(expr: string): { amount: string; dir: string } | null {
  const kg = /\*\((\S+) kg\*9\.80665 m\/s\*\*2\)\/area\(/.exec(expr);
  const n = /\*\s*([-+]?\d*\.?\d+\s*k?N)\s*\/area\(/.exec(expr);
  const into = /^-(.+?)\/area\([^)]*\)\*n$/.exec(expr.trim());
  const amount = kg ? `${kg[1]} kg` : n ? n[1] : into ? into[1].replace(/^\((\S+) kg\*9\.80665 m\/s\*\*2\)$/, '$1 kg') : null;
  if (!amount) return null;
  if (into) return { amount, dir: 'in' };
  const v = /^\s*(\[[^\]]+\])/.exec(expr)?.[1].replace(/\s+/g, ' ');
  const d = DIRS.find((x) => x.v === v);
  return d ? { amount, dir: d.k } : null;
}
export function loadExpr(amount: string, dir: string, region: string): string | null {
  const f = forceExpr(amount); if (!f) return null;
  const d = DIRS.find((x) => x.k === dir);
  return d?.v ? `${d.v}*${f}/area(${region})` : `-${f}/area(${region})*n`;
}

export function SelectionBar() {
  const multi = useStore((s) => s.faceMulti);
  const single = useStore((s) => (s.selection?.pick ? s.selection : null));
  const study = useStore((s) => s.study) as any;
  const plain = (useMode((s) => s.mode) ?? 'plain') === 'plain';
  const [mode, setMode] = useState<'idle' | 'name' | 'load'>('idle');
  const [name, setName] = useState('');
  const [amount, setAmount] = useState('10 kg');
  const [dir, setDir] = useState('down');
  const [msg, setMsg] = useState<string | null>(null);
  const part = multi?.part ?? single?.part;
  const refs = multi ? multi.faces.map((f) => f.ref).filter(Boolean) as string[] : single?.pick ? [single.pick.ref] : [];
  const elastic = (study?.equations ?? []).find((e: any) => fieldOf(study, e.id)?.shape === 'vector' || /sym_grad|sigma/.test(e.expr ?? ''));
  // hole tools (sections 44, 48): a flat face takes a new hole; a hole's own face offers edit and repeat
  const feats = useStore.getState().project?.parts.find((p) => p.id === part)?.features ?? [];
  const holeOf = !multi && single?.pick ? feats.find((f) => f.id === single.pick!.feature && f.op === 'hole') : undefined;
  const flat = !multi && !!single?.pick?.frame && !holeOf;
  if (!part || (!multi && !elastic && !flat && !holeOf)) return null;
  const n = multi?.faces.length ?? 1;
  const ready = refs.length === n;
  const region = async (stem: string) => {
    const nm = freeRegionName(part, stem);
    return (await nameFaces(nm, part, refs)) ? nm : null;
  };
  const addBc = async (bc: Record<string, unknown>) => {
    const errs = await addBoundaryCondition(study.id, bc);
    if (errs === null) return;
    setMsg(errs.length ? `Added, but the study does not validate: ${errs.join('; ')}` : null);
    if (!errs.length) { setMode('idle'); clearFaceMulti(); }
  };
  return (
    <div className="sel-bar" role="toolbar" aria-label="Selected faces">
      <span className="sel-count">{n} {n === 1 ? 'face' : 'faces'} on {part}</span>
      {mode === 'idle' && <>
        {flat && <button className="ghost-btn" onClick={() => openHole(part, single!.pick!)}>{plain ? 'Drill a hole here' : 'Hole here'}</button>}
        {holeOf && <button className="ghost-btn" onClick={() => openHole(part, single!.pick!, holeOf)}>{(holeOf as any).at ? 'Edit hole' : 'Edit hole (fix to edges)'}</button>}
        {holeOf && <button className="ghost-btn" onClick={() => openPattern(part, holeOf.id!)}>Repeat or mirror</button>}
        <button className="ghost-btn" disabled={!ready} onClick={() => { setName(freeRegionName(part, 'faces')); setMode('name'); }}>Name them</button>
        {elastic && <button className="ghost-btn" disabled={!ready} onClick={() => void region('fixed').then((r) => { if (r) void addBc({ equation: elastic.id, on: r, type: 'fixed' }); })}>{plain ? 'Hold fixed' : 'Fix (u = 0)'}</button>}
        {elastic && <button className="ghost-btn" disabled={!ready} onClick={() => setMode('load')}>{plain ? 'Push here' : 'Add load'}</button>}
        {multi && <button className="link" onClick={clearFaceMulti}>Clear</button>}
      </>}
      {mode === 'name' && (
        <form onSubmit={(e) => { e.preventDefault(); void nameFaces(name.trim(), part, refs).then((ok) => { if (ok) { setMode('idle'); clearFaceMulti(); } }); }}>
          <input autoFocus value={name} onChange={(e) => setName(e.target.value)} aria-label="Region name" />
          <button className="solid-btn" type="submit">Name</button>
          <button className="link" type="button" onClick={() => setMode('idle')}>Cancel</button>
        </form>
      )}
      {mode === 'load' && (
        <form onSubmit={(e) => { e.preventDefault(); void (async () => {
          if (!forceExpr(amount)) { setMsg('Type a force (98 N) or a mass (10 kg).'); return; }
          const r = await region('load'); if (!r) return;
          await addBc({ equation: elastic.id, on: r, type: 'flux', expr: loadExpr(amount, dir, r) });
        })(); }}>
          <input autoFocus value={amount} onChange={(e) => setAmount(e.target.value)} aria-label="Total force or mass" style={{ width: 80 }} />
          <select value={dir} onChange={(e) => setDir(e.target.value)} aria-label="Direction">{DIRS.map((d) => <option key={d.k} value={d.k}>{d.label}</option>)}</select>
          <button className="solid-btn" type="submit">Add</button>
          <button className="link" type="button" onClick={() => setMode('idle')}>Cancel</button>
        </form>
      )}
      {msg && <span className="sel-msg">{msg}</span>}
    </div>
  );
}
