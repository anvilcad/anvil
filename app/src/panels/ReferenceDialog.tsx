import { useEffect } from 'react';
import { useReferenceAsk, referenceText } from '../state/references';

/** "<what> is used by ... [Remove them too] [Cancel]": a delete the engine refused for its references (contract 57). */
export function ReferenceDialog() {
  const ask = useReferenceAsk((s) => s.ask);
  useEffect(() => {
    if (!ask) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') ask.resolve(false); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [ask]);
  if (!ask) return null;
  return (
    <section className="keysheet ref-ask" role="dialog" aria-label={`${ask.what} is in use`}>
      <h1>{ask.what} is in use</h1>
      <p>Deleting it would leave these pointing at nothing:</p>
      <ul>{ask.refs.map((r, i) => <li key={i}>{referenceText(r)}</li>)}</ul>
      <p className="muted" title="The engine's own words">{ask.message}</p>
      <div className="run-controls">
        <button className="solid-btn danger" onClick={() => ask.resolve(true)}>Remove them too</button>
        <button className="ghost-btn" autoFocus onClick={() => ask.resolve(false)}>Cancel</button>
      </div>
    </section>
  );
}
