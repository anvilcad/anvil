import { costText, missingSafety, ROUTE_LABEL, sortGaps, type Advice, type Gap } from '../lib/workshop';

const host = (u: string) => { try { return new URL(u).hostname.replace(/^www\./, ''); } catch { return u; } };

/** final.gaps of an Ask answer (section 37): what the design needs that the workshop does not have. */
export function GapsList({ gaps, onAdvise }: { gaps: Gap[]; onAdvise: (need: string) => void }) {
  if (!gaps.length) return null;
  return (
    <section className="gaps" aria-label="What your workshop lacks">
      <h3>What your workshop lacks for this</h3>
      <ul>
        {sortGaps(gaps).map((g, i) => (
          <li key={i} className={`gap sev-${g.severity}`}>
            <span className="gap-sev">{g.severity}</span>
            <div><strong>{g.need}</strong><p>{g.why}</p></div>
            <button className="ghost-btn" onClick={() => onAdvise(g.need)} title="Ask the tool-gap advisor how to buy, borrow or build this">Ask the advisor</button>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** agent.advise final. Safety goes first and stays visible: Bogdan's rule is that it is prominent wherever an option is shown. */
export function AdviceView({ a }: { a: Advice }) {
  return (
    <div className="advice">
      {a.safety.length > 0 && (
        <section className="advice-safety" aria-label="Safety">
          <h3>Safety, before any of these</h3>
          <ul>
            {a.safety.map((h, i) => (
              <li key={i}><strong>{h.hazard}</strong>: {h.mitigation}{h.source && <> <a href={h.source} target="_blank" rel="noreferrer">{host(h.source)}</a></>}</li>
            ))}
          </ul>
        </section>
      )}
      {missingSafety(a) && <p className="advice-flag">An option is rated high risk but the advisor gave no safety notes. Treat it as unreviewed.</p>}
      {a.recommendation && (
        <div className="advice-rec"><span>Recommended</span><p>{a.recommendation}</p>{a.why && <p className="advice-why">{a.why}</p>}</div>
      )}
      <ol className="advice-options">
        {a.options.map((o, i) => (
          <li key={i} className={`advice-opt route-${o.route}`}>
            <header>
              <span className="advice-route">{ROUTE_LABEL[o.route] ?? o.route}</span>
              {o.safety_level && <span className={`advice-risk risk-${o.safety_level}`}>{o.safety_level} risk</span>}
            </header>
            <p className="advice-what">{o.what}</p>
            <dl>
              <dt>Cost</dt><dd>{costText(o.cost)}{o.cost && o.cost !== 'estimate' && <span className="advice-note"> {o.cost.note ?? 'prices change'}</span>}</dd>
              {o.lead_time && <><dt>Lead time</dt><dd>{o.lead_time}</dd></>}
              {o.skills_needed?.length ? <><dt>Skills</dt><dd>{o.skills_needed.join(', ')}</dd></> : null}
            </dl>
            {o.cost && o.cost !== 'estimate' && o.cost.sources?.length ? (
              <p className="advice-src">{o.cost.sources.map((u, k) => <a key={k} href={u} target="_blank" rel="noreferrer">{host(u)}</a>)}</p>
            ) : null}
          </li>
        ))}
      </ol>
    </div>
  );
}
