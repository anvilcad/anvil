import { useLocks } from '../state/reqs';
import { lazyPart } from '../lib/lazyPart';
import { touches, isLocked, lockLabel } from '../lib/locks';
import { useMarkup, syncMarks, setMarkTool, toggleMarkup } from '../state/markup';
import { keyHint } from '../lib/keymap';
import { useEffect, useRef, useState, Suspense } from 'react';
import { rpc, useStore, toast, regionFaces, askStart, askAppend, askStep, applyProposal, dismissProposal, type AskEntry, type ProposalCard } from '../state/store';
import { ask, research, advise, agentCall, waitingText, type AskEvent } from '../ask/transport';
import { GapsList, AdviceView } from './Advice';
import { MakeView } from './MakeView';
import { useElapsed, elapsedText } from '../lib/elapsed';
import { useMode } from '../lib/words';
import { Icon } from './Icon';
import { describeStudyOp, describeCall } from '../lib/describe';
const Markdown = lazyPart(() => import('../lib/markdown').then((m) => ({ default: m.Markdown })), 'Markdown');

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

function handler(id: number) {
  return (ev: AskEvent) => {
    if (ev.kind === 'started') askAppend(id, { runId: ev.runId });
    else if (ev.kind === 'unavailable') askAppend(id, { state: 'unavailable', text: ev.text });
    else if (ev.kind === 'done') { askAppend(id, { state: ev.ok ? 'done' : 'error', final: ev.text, proposals: (ev.proposals ?? []).map((p) => ({ p, state: 'open' as const })), gaps: ev.gaps, advice: ev.advice, plain: ev.plain, make: ev.make, namedRegions: ev.namedRegions }); useStore.setState({ askDrawer: true, resultsDrawer: false }); }
    else if (ev.kind === 'step') {
      askStep(id, ev.text);
      askAppend(id, { waiting: undefined });
      // contract 23.2: the engine refuses agent edits to locked items; say so where the user looks
      if (/\blocked\b/i.test(ev.text) && ev.text.startsWith('✗')) toast(`The agent tried to change something you locked, and was refused: ${ev.text.slice(2, 160)}`, 'error');
    }
    else if (ev.kind === 'error') askStep(id, `! ${ev.text}`);
    else if (ev.kind === 'sweep_point' || ev.kind === 'sweep_start') return;
    else if (ev.kind === 'waiting') askAppend(id, { waiting: ev.w });
    else askAppend(id, {}, ev.text ? `${ev.text}\n` : '');
  };
}
export function startRun(kind: AskEntry['kind'], question: string) {
  const id = askStart(question, kind);
  const marks = useMarkup.getState().items;
  if (kind === 'ask' && marks.length) {
    // marks go with the question: annotations.set with the picture, then agent.ask {snapshot: true}
    setMarkTool(null);
    void (async () => {
      await new Promise((r) => requestAnimationFrame(() => r(null))); // let the scene redraw without the cursor/tool state
      const png = await syncMarks({ snapshot: true });
      askAppend(id, { snapshot: png ?? undefined, marks: { n: marks.length, notes: marks.map((m, i) => `${i + 1}: ${m.kind}${m.note ? ` "${m.note}"` : ''}${m.faces.length ? ` on ${m.faces.map((f) => `${f.part} ${f.ref}`).join(', ')}` : ''}`) } });
      const h = await ask(question, handler(id), { snapshot: true });
      askAppend(id, { cancel: h.cancel });
    })();
    return;
  }
  void (kind === 'ask' ? ask : kind === 'advise' ? advise : research)(question, handler(id)).then((h) => askAppend(id, { cancel: h.cancel }));
}
const reject = (runId: string, pid: string) => { void agentCall('agent.reject', { run_id: runId, id: pid }).catch(() => {}); };

/** The one line above the Ask input: progress while running, a pointer to the answer when done. */
export function AskBox() {
  const inputRef = useRef<HTMLInputElement>(null);
  const [q, setQ] = useState('');
  const markTool = useMarkup((s) => s.tool);
  const nMarks = useMarkup((s) => s.items.length);
  const entries = useStore((s) => s.ask);
  const drawerOpen = useStore((s) => s.askDrawer);
  const last = entries[entries.length - 1];
  const elapsed = useElapsed(last?.started, last?.state === 'running');
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const question = q.trim();
    if (!question) return;
    setQ('');
    startRun('ask', question);
  };
  const lastNote = last?.text.trim().split('\n').filter(Boolean).pop();
  const openDrawer = () => useStore.setState({ askDrawer: true, resultsDrawer: false });
  return (
    <div className="ask">
      {/* the whole bar is the target: a click on its padding or the status line focuses the field (ux review: the
          first click missed the input, and the typed question fired single-letter shortcuts instead) */}
      <form onSubmit={submit} className="ask-form" onPointerDown={(e) => { if (!(e.target as HTMLElement).closest('button, input')) { e.preventDefault(); inputRef.current?.focus(); } }}>
        <button type="button" className={`icon-btn ask-mark ${markTool ? 'is-on' : ''}`} title={`Mark up the model to show the agent (${keyHint('markup.toggle')})`} aria-label="Mark up the model" aria-pressed={!!markTool} onClick={toggleMarkup}><Icon name="markup" size={16} />{nMarks > 0 && <span className="ask-mark-n">{nMarks}</span>}</button>
        <input ref={inputRef} value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask about this model, e.g. how hot does the nozzle tip get after a minute?" aria-label="Ask the agent" />
        {last && !drawerOpen && (
        <div className="ask-line" role="status">
          {last.state === 'running' && <><span className="ask-spin" aria-hidden /><span>{last.kind === 'research' ? 'Researching' : last.kind === 'advise' ? 'Looking for ways to get it' : 'Working'}{last.steps.length ? `, ${last.steps.length} ${last.steps.length === 1 ? 'step' : 'steps'}` : ''}{last.waiting ? `: ${waitingText(last.waiting)}` : elapsed !== null ? `, ${elapsedText(elapsed)}` : ''}</span>{lastNote && <span className="ask-note">{lastNote.slice(0, 120)}</span>}</>}
          {last.state === 'done' && <span>Answer ready{last.proposals.some((c) => c.state === 'open') ? `, ${last.proposals.filter((c) => c.state === 'open').length} proposed ${last.proposals.filter((c) => c.state === 'open').length === 1 ? 'change' : 'changes'}` : ''}</span>}
          {last.state === 'error' && <span className="is-error">The agent run failed</span>}
          {last.state === 'unavailable' && <span className="is-unavailable">{last.text}</span>}
          <span className="ask-line-actions">
            {last.state === 'running' && last.cancel && <button className="ghost-btn" onClick={() => last.cancel?.()}>Stop</button>}
            {last.state !== 'unavailable' && <button className="ghost-btn" onClick={openDrawer}>{last.state === 'running' ? 'Show' : 'Open answer'}</button>}
          </span>
        </div>
      )}
        <button type="submit" className="icon-btn" aria-label="Ask" disabled={!q.trim() || last?.state === 'running'}><Icon name="send" size={16} /></button>
      </form>
    </div>
  );
}

/** The conversation for this project, oldest first, newest at the bottom (ux review: each Ask used to wipe the last answer). */
export function AskDrawer() {
  const entries = useStore((s) => s.ask);
  const last = entries[entries.length - 1];
  const body = useRef<HTMLDivElement>(null);
  const endRef = useRef<HTMLDivElement>(null);
  // a new question, or the latest answer arriving, scrolls to the bottom; reading older entries is not interrupted otherwise
  useEffect(() => { endRef.current?.scrollIntoView({ block: 'end' }); }, [entries.length, last?.state]);
  if (!last) return null;
  return (
    <aside className="sheet drawer" aria-label="Conversation">
      <header className="sheet-head drawer-head">
        <h1>Conversation{entries.length > 1 && <small className="ask-count">{entries.length} questions</small>}</h1>
        <button className="icon-btn" aria-label="Close" title="Back to the model" onClick={() => useStore.setState({ askDrawer: false })}><Icon name="close" size={16} /></button>
      </header>
      <div className="drawer-body ask-body" role="log" ref={body}>
        {entries.map((e, i) => <AskEntryView key={e.id} entry={e} latest={i === entries.length - 1} />)}
        <div ref={endRef} />
      </div>
    </aside>
  );
}

/** The agent's one-line verdict (r58): final.plain, or a leading "PLAIN:" line in the text; returns the rest of the text too. */
export function plainOf(final: string | undefined, plain?: string): { plain: string | null; rest: string } {
  const text = final ?? '';
  const m = /^\s*PLAIN:\s*(.+)$/m.exec(text);
  return { plain: plain ?? m?.[1]?.trim() ?? null, rest: m ? text.replace(m[0], '').trim() : text };
}

function AskEntryView({ entry: last, latest }: { entry: AskEntry; latest: boolean }) {
  const [showSteps, setShowSteps] = useState(false);
  const plainMode = (useMode((s) => s.mode) ?? 'plain') === 'plain';
  const { plain, rest } = plainOf(last.final, last.plain);
  const sections = rest ? splitFinal(rest).filter((x) => !(x.key === 'PROPOSAL' && last.proposals.length)) : [];
  const engineering = (
    <div className="ask-final">
      {sections.map((s, i) => (
        s.key === 'ANSWER' || s.key === ''
          ? <div key={i} className="ask-answer"><Suspense fallback={<p>{s.body}</p>}><Markdown text={s.body} /></Suspense></div>
          : <div key={i} className="ask-sec"><span>{LABEL[s.key]}</span><Suspense fallback={<p>{s.body}</p>}><Markdown text={s.body} /></Suspense></div>
      ))}
    </div>
  );
  return (
    <article className={`ask-entry${latest ? ' is-latest' : ''}`}>
        <p className="ask-q"><span className="ask-kind">{last.kind === 'research' ? 'Research' : last.kind === 'advise' ? 'Tool advice' : 'You asked'}</span>{last.question}</p>
        {last.marks && (
          <figure className="ask-marks">
            {last.snapshot && <img src={last.snapshot} alt={`The view sent with the question, with ${last.marks.n} marks`} />}
            <figcaption>{last.marks.n} {last.marks.n === 1 ? 'mark' : 'marks'} sent with the question{last.snapshot ? ', with this picture' : ''}
              <ul>{last.marks.notes.map((t) => <li key={t}>{t}</li>)}</ul>
            </figcaption>
          </figure>
        )}
        {last.state === 'running' && (
          <p className="ask-status"><span className="ask-spin" aria-hidden />Working{last.steps.length ? `, ${last.steps.length} steps` : ''}{last.waiting ? `: ${waitingText(last.waiting)}` : <Elapsed since={last.started} />}{last.cancel && <button className="ghost-btn" onClick={() => last.cancel?.()}>Stop</button>}</p>
        )}
        {last.state === 'unavailable' && <p className="ask-a is-unavailable">{last.text}</p>}
        {last.state === 'error' && <p className="ask-a is-error">{last.final || 'The agent run failed.'}</p>}
        {last.state === 'done' && plain && <p className="ask-plain">{plain}</p>}
        {last.state === 'done' && last.make && <MakeView make={last.make} />}
        {last.state === 'done' && (plainMode && plain ? <details className="ask-details"><summary>The engineering behind it</summary>{engineering}</details> : engineering)}
        {last.state === 'done' && last.namedRegions?.length ? (
          <p className="ask-named">Faces the agent named:{' '}
            {last.namedRegions.map((r) => <button key={r.name} className="chip-btn" title="Show it on the model; Ctrl+Z undoes the naming" onClick={() => { const faces = regionFaces(r.name); useStore.setState({ highlights: faces.length ? [{ faces, color: '#f0c674', label: r.name }] : [] }); if (!faces.length) toast(`${r.name} has no faces on the model now`); }}>{r.name}</button>)}
          </p>
        ) : null}
        {last.state === 'done' && last.advice && <AdviceView a={last.advice} />}
        {last.state === 'done' && last.gaps && <GapsList gaps={last.gaps} onAdvise={(need) => startRun('advise', need)} />}
        {last.state === 'done' && last.proposals.length > 0 && (
          <div className="proposals">
            {last.proposals.map((c) => <ProposalCardView key={c.p.id} entry={last} card={c} />)}
          </div>
        )}
        {last.steps.length > 0 && (
          <>
            <button className="link ask-steps-toggle" onClick={() => setShowSteps(!showSteps)}>{showSteps ? 'Hide steps' : `Show ${last.steps.length} ${last.steps.length === 1 ? 'step' : 'steps'}`}</button>
            {showSteps && <ol className="ask-steps">{last.steps.map((st, i) => <li key={i}>{st}</li>)}</ol>}
          </>
        )}
    </article>
  );
}

function ProposalCardView({ entry, card }: { entry: AskEntry; card: ProposalCard }) {
  const p = card.p;
  const done = card.state === 'applied' || card.state === 'dismissed';
  const verb = p.kind === 'research' ? 'Research it' : p.kind === 'advise' ? 'Ask the advisor' : 'Apply';
  const [raw, setRaw] = useState(false);
  // contract 23.2: say before Apply that this would change something the user locked
  const locks = useLocks();
  const hitLocks = p.kind === 'calls' ? [...new Set(p.calls.flatMap((c) => touches(c.method, (c.params ?? {}) as Record<string, unknown>)).filter((t) => isLocked(locks, t)))] : [];
  // the study as it is now, so a patch can read "from -> to"; null if it cannot be read
  const [before, setBefore] = useState<any>(p.kind === 'study_patch' ? undefined : null);
  const studyId = p.kind === 'study_patch' ? p.study : null;
  useEffect(() => {
    if (!studyId || card.state !== 'open') return;
    let live = true;
    rpc<any>('study.get', { id: studyId }).then((r) => live && setBefore(r?.study ?? r)).catch(() => live && setBefore(null));
    return () => { live = false; };
  }, [studyId, card.state]);
  return (
    <article className={`proposal is-${card.state}`}>
      <header><span className="proposal-tag">Proposed, not applied yet</span><h3>{p.title}</h3></header>
      {p.why && <p className="proposal-why">{p.why}</p>}
      <ul className="proposal-ops">
        {p.kind === 'calls' && p.calls.map((c, i) => <li key={i}>{describeCall(c as any)}</li>)}
        {p.kind === 'circuits_calls' && p.calls.map((c, i) => <li key={i}>Electronics: {describeCircuitsCall(c)}</li>)}
        {p.kind === 'study_patch' && (before === undefined ? <li className="muted">Reading {p.study}…</li> : p.patch.map((o, i) => { const t = describeStudyOp(o, before); return t ? <li key={i}>{t}</li> : null; }))}
        {p.kind === 'research' && <li>Research: {p.question}</li>}
        {p.kind === 'advise' && <li>Ask the tool-gap advisor how to get: {p.need}</li>}
      </ul>
      {(p.kind === 'calls' || p.kind === 'study_patch' || p.kind === 'circuits_calls') && (
        <>
          <button className="link proposal-details-toggle" onClick={() => setRaw(!raw)}>{raw ? 'Hide details' : 'Details'}</button>
          {raw && <pre className="proposal-raw">{p.kind === 'calls' || p.kind === 'circuits_calls' ? p.calls.map((c) => `${c.method} ${JSON.stringify(c.params)}`).join('\n') : p.patch.map((o) => JSON.stringify(o)).join('\n')}</pre>}
        </>
      )}
      {'sources' in p && p.sources?.length ? (
        <p className="proposal-sources">Sources: {p.sources.map((u, i) => <a key={i} href={u} target="_blank" rel="noreferrer">{new URL(u, 'https://x').hostname || u}</a>)}</p>
      ) : null}
      {hitLocks.length > 0 && !done && <p className="proposal-locked"><Icon name="lock" size={13} /> Changes {hitLocks.map(lockLabel).join(', ')}, which you locked. Applying it is your own edit; unlock first if you want agents to keep changing it.</p>}
      {card.message && <p className={`proposal-msg is-${card.state}`}>{card.message}</p>}
      {!done && (
        <div className="proposal-actions">
          <button className="solid-btn" disabled={card.state === 'applying'} onClick={() => void applyProposal(entry.id, p.id, (k, q) => startRun(k, q))}>
            {card.state === 'applying' ? 'Applying…' : card.state === 'failed' ? `${verb} again` : verb}
          </button>
          <button className="ghost-btn" disabled={card.state === 'applying'} onClick={() => dismissProposal(entry.id, p.id, reject)}>Dismiss</button>
        </div>
      )}
      {card.state === 'applied' && <p className="proposal-done">{p.kind === 'research' ? 'Research started' : p.kind === 'advise' ? 'Advisor started' : 'Applied'}</p>}
      {card.state === 'dismissed' && <p className="proposal-done">Dismissed</p>}
    </article>
  );
}

/** One line per circuits call, in words (the raw call is under Details). */
export function describeCircuitsCall(c: { method: string; params: unknown }): string {
  const p = (c.params ?? {}) as Record<string, any>;
  switch (c.method) {
    case 'fw.write': return `rewrite ${p.file ?? 'a file'} in the ${p.name ?? ''} firmware`;
    case 'fw.build': return `build the ${p.name ?? ''} firmware`;
    case 'wiring.op': return p.op === 'part.add' ? `add a ${String(p.part?.type ?? 'part').replace(/^wokwi-/, '')}` : p.op === 'wire.add' ? `wire ${p.from} to ${p.to}` : p.op === 'attr.set' ? `set ${p.key} of ${p.id} to ${JSON.stringify(p.value)}` : `${p.op} ${p.id ?? ''}`.trim();
    case 'wiring.undo': return 'undo the last wiring change';
    case 'wiring.redo': return 'redo a wiring change';
    case 'link.push': return `update the board "${p.link_id ?? ''}" in the model`;
    default: return c.method;
  }
}

function Elapsed({ since }: { since?: number }) { const e = useElapsed(since, true); return e === null ? null : <>, {elapsedText(e)}</>; }
