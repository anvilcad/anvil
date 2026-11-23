import { useState } from 'react';
import { useStore, askStart, askAppend, askStep } from '../state/store';
import { ask } from '../ask/transport';
import { Icon } from './Icon';

// The agent's final reply uses fixed section keywords (agent/README): ANSWER,
// STUDY, CHECKS, ASSUMPTIONS, SOURCES, CAVEATS, PROPOSAL. Split on them so the
// answer reads first and proposals are visibly not applied.
const SECTIONS = ['ANSWER', 'STUDY', 'CHECKS', 'ASSUMPTIONS', 'SOURCES', 'CAVEATS', 'PROPOSAL'];
function splitFinal(text: string): { key: string; body: string }[] {
  const re = new RegExp(`^\\s*(${SECTIONS.join('|')})\\s*:?\\s*`, 'm');
  const out: { key: string; body: string }[] = [];
  let cur: { key: string; body: string } | null = null;
  for (const line of text.split('\n')) {
    const m = re.exec(line);
    if (m) { cur = { key: m[1], body: line.slice(m[0].length) }; out.push(cur); }
    else if (cur) cur.body += `\n${line}`;
    else if (line.trim()) { cur = { key: '', body: line }; out.push(cur); }
  }
  return out.map((s) => ({ ...s, body: s.body.trim() })).filter((s) => s.body);
}
const LABEL: Record<string, string> = { STUDY: 'Study', CHECKS: 'Checks', ASSUMPTIONS: 'Assumptions', SOURCES: 'Sources', CAVEATS: 'Caveats', PROPOSAL: 'Proposed change, not applied' };

export function AskBox() {
  const [q, setQ] = useState('');
  const entries = useStore((s) => s.ask);
  const [open, setOpen] = useState(false);
  const [showSteps, setShowSteps] = useState(false);
  const last = entries[entries.length - 1];
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const question = q.trim();
    if (!question) return;
    setQ(''); setOpen(true); setShowSteps(false);
    const id = askStart(question);
    void ask(question, (ev) => {
      if (ev.kind === 'unavailable') askAppend(id, { state: 'unavailable', text: ev.text });
      else if (ev.kind === 'done') askAppend(id, { state: ev.ok ? 'done' : 'error', final: ev.text });
      else if (ev.kind === 'step') askStep(id, ev.text);
      else if (ev.kind === 'error') askStep(id, `! ${ev.text}`);
      else askAppend(id, {}, ev.text ? `${ev.text}\n` : '');
    }).then((h) => askAppend(id, { cancel: h.cancel }));
  };
  const sections = last?.final ? splitFinal(last.final) : [];
  const lastNote = last?.text.trim().split('\n').filter(Boolean).pop();
  return (
    <div className="ask">
      {open && last && (
        <div className="ask-log" role="log">
          <button className="ask-close" aria-label="Close" onClick={() => setOpen(false)}><Icon name="close" size={14} /></button>
          <p className="ask-q">{last.question}</p>
          {last.state === 'running' && (
            <p className="ask-status">
              <span className="ask-spin" aria-hidden />Working{last.steps.length ? `, ${last.steps.length} ${last.steps.length === 1 ? 'step' : 'steps'}` : ''}
              {lastNote && <span className="ask-note"> · {lastNote.slice(0, 140)}</span>}
              {last.cancel && <button className="ghost-btn" onClick={() => last.cancel?.()}>Stop</button>}
            </p>
          )}
          {last.state === 'unavailable' && <p className="ask-a is-unavailable">{last.text}</p>}
          {last.state === 'error' && <p className="ask-a is-error">{last.final || 'The agent run failed.'}</p>}
          {last.state === 'done' && (
            <div className="ask-final">
              {sections.map((s, i) => (
                s.key === 'ANSWER' || s.key === ''
                  ? <p key={i} className="ask-answer">{s.body}</p>
                  : <div key={i} className={`ask-sec ${s.key === 'PROPOSAL' ? 'is-proposal' : ''}`}><span>{LABEL[s.key]}</span><p>{s.body}</p></div>
              ))}
            </div>
          )}
          {last.steps.length > 0 && (
            <>
              <button className="link ask-steps-toggle" onClick={() => setShowSteps(!showSteps)}>{showSteps ? 'Hide steps' : `Show ${last.steps.length} steps`}</button>
              {showSteps && <ol className="ask-steps">{last.steps.map((st, i) => <li key={i}>{st}</li>)}</ol>}
            </>
          )}
        </div>
      )}
      <form onSubmit={submit} className="ask-form">
        <input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask about this model, e.g. how hot does the nozzle tip get after a minute?" aria-label="Ask the agent" />
        <button type="submit" className="icon-btn" aria-label="Ask" disabled={!q.trim() || last?.state === 'running'}><Icon name="send" size={16} /></button>
      </form>
    </div>
  );
}
