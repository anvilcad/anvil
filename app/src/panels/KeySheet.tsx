import { useEffect, useState, useSyncExternalStore } from 'react';
import { create } from 'zustand';
import { ACTIONS, keysOf, comboOf, conflicts, rebind, resetKey, resetAll, isRemapped, onKeymapChange } from '../lib/keymap';
import { Icon } from './Icon';

const useSheet = create<{ open: boolean; capturing: string | null }>(() => ({ open: false, capturing: null }));
export function toggleKeySheet() { useSheet.setState((s) => ({ open: !s.open, capturing: null })); }
/** True while the sheet waits for a new key; the global handler stays out of the way. */
export function keySheetCapturing() { return !!useSheet.getState().capturing; }

let version = 0;
onKeymapChange(() => { version++; });
const useKeymapVersion = () => useSyncExternalStore(onKeymapChange, () => version);

const GROUPS = [...new Set(ACTIONS.map((a) => a.group))];
const MODIFIER_ONLY = new Set(['Control', 'Shift', 'Alt', 'Meta']);

/** `?` overlay: every shortcut, grouped; click a key to remap it. */
export function KeySheet() {
  const { open, capturing } = useSheet();
  useKeymapVersion();
  const [note, setNote] = useState<string | null>(null);
  useEffect(() => { if (open) setNote(null); }, [open]); // a note belongs to the remap that made it, not to the next visit

  useEffect(() => {
    if (!capturing) return;
    const h = (e: KeyboardEvent) => {
      if (MODIFIER_ONLY.has(e.key)) return;
      e.preventDefault(); e.stopPropagation();
      if (e.key === 'Escape' && !e.shiftKey && !e.ctrlKey) { useSheet.setState({ capturing: null }); setNote(null); return; }
      const combo = comboOf(e);
      const lost = conflicts(capturing, combo);
      rebind(capturing, combo);
      setNote(lost.length ? `${combo} was "${lost.map((l) => l.label).join('", "')}"; that action no longer has it.` : null);
      useSheet.setState({ capturing: null });
    };
    window.addEventListener('keydown', h, true);
    return () => window.removeEventListener('keydown', h, true);
  }, [capturing]);

  useEffect(() => {
    if (!open || capturing) return;
    const h = (e: KeyboardEvent) => { if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); useSheet.setState({ open: false }); } };
    window.addEventListener('keydown', h, true);
    return () => window.removeEventListener('keydown', h, true);
  }, [open, capturing]);

  if (!open) return null;
  return (
    <div className="keysheet-scrim" onPointerDown={(e) => { if (e.target === e.currentTarget) useSheet.setState({ open: false, capturing: null }); }}>
      <section className="keysheet" role="dialog" aria-label="Keyboard shortcuts">
        <header className="keysheet-head">
          <h2>Keyboard shortcuts</h2>
          <span className="keysheet-hint">Click a key to change it. Stored on this computer.</span>
          <button className="ghost-btn" onClick={() => { resetAll(); setNote('All shortcuts are back to their defaults.'); }}>Reset all</button>
          <button className="icon-btn" aria-label="Close" onClick={() => useSheet.setState({ open: false, capturing: null })}><Icon name="close" size={15} /></button>
        </header>
        {note && <p className="keysheet-note">{note}</p>}
        <div className="keysheet-cols">
          {GROUPS.map((g) => (
            <div key={g} className="keysheet-group">
              <h3>{g}</h3>
              <dl>
                {ACTIONS.filter((a) => a.group === g).map((a) => (
                  <div key={a.id} className="keysheet-row">
                    <dt>{a.label}</dt>
                    <dd>
                      {capturing === a.id
                        ? <span className="kbd is-capturing">press a key…</span>
                        : keysOf(a.id).length
                          ? keysOf(a.id).map((k) => <button key={k} className="kbd" title="Change this shortcut" onClick={() => { setNote(null); useSheet.setState({ capturing: a.id }); }}>{k}</button>)
                          : <button className="kbd is-empty" onClick={() => useSheet.setState({ capturing: a.id })}>none</button>}
                      {isRemapped(a.id) && <button className="keysheet-reset" title="Back to the default" onClick={() => resetKey(a.id)}>default</button>}
                    </dd>
                  </div>
                ))}
              </dl>
            </div>
          ))}
        </div>
      </section>
    </div>
  );
}
