import { useState } from 'react';
import { useStore, askStart, askAppend } from '../state/store';
import { ask } from '../ask/transport';
import { Icon } from './Icon';

export function AskBox() {
  const [q, setQ] = useState('');
  const entries = useStore((s) => s.ask);
  const [open, setOpen] = useState(false);
  const last = entries[entries.length - 1];
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const question = q.trim();
    if (!question) return;
    setQ(''); setOpen(true);
    const id = askStart(question);
    void ask(question, (ev) => {
      if (ev.kind === 'unavailable') askAppend(id, { state: 'unavailable', text: ev.text });
      else if (ev.kind === 'done') askAppend(id, { state: ev.ok ? 'done' : 'error' }, ev.text ? `\n\n${ev.text}` : '');
      else if (ev.kind === 'step') askAppend(id, {}, `\n${ev.text}`);
      else if (ev.kind === 'error') askAppend(id, {}, `\n! ${ev.text}`);
      else askAppend(id, {}, `\n${ev.text}`);
    });
  };
  return (
    <div className="ask">
      {open && last && (
        <div className="ask-log" role="log">
          <button className="ask-close" aria-label="Close" onClick={() => setOpen(false)}><Icon name="close" size={14} /></button>
          <p className="ask-q">{last.question}</p>
          <pre className={`ask-a is-${last.state}`}>{last.text || (last.state === 'running' ? 'Working…' : '')}</pre>
        </div>
      )}
      <form onSubmit={submit} className="ask-form">
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask about this model, e.g. how hot does the nozzle tip get after a minute?" aria-label="Ask the agent" />
        <button type="submit" className="icon-btn" aria-label="Ask" disabled={!q.trim()}><Icon name="send" size={16} /></button>
      </form>
    </div>
  );
}
