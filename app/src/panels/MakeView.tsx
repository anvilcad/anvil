import type { MakeList } from '../ask/transport';

/** final.make (r58): what to buy, what to cut, in what order. Print shows only this list (print CSS). */
export function MakeView({ make }: { make: MakeList }) {
  const print = (e: React.MouseEvent) => {
    const el = (e.currentTarget as HTMLElement).closest('.make');
    if (!el) return;
    el.setAttribute('data-print', '');
    document.body.classList.add('printing-make');
    window.print();
    document.body.classList.remove('printing-make');
    el.removeAttribute('data-print');
  };
  return (
    <section className="make" aria-label="What you need to make it">
      <header><h3>To make it</h3><button className="ghost-btn" onClick={print}>Print</button></header>
      {make.buy?.length ? (<><h4>Buy</h4><ul>{make.buy.map((b, i) => <li key={i}><b>{b.qty !== undefined ? `${b.qty} × ` : ''}{b.item}</b>{b.spec ? `, ${b.spec}` : ''}{b.stock_standard === false ? <em> (not a standard stock size)</em> : null}{b.why ? <span className="make-why"> {b.why}</span> : null}{b.source ? <> <a href={b.source} target="_blank" rel="noreferrer">source</a></> : null}</li>)}</ul></>) : null}
      {make.cut?.length ? (<><h4>Cut</h4><ul>{make.cut.map((c, i) => <li key={i}><b>{c.part}</b>{c.length ? `: ${c.length}` : ''}{c.from ? ` from ${c.from}` : ''}{c.qty !== undefined ? `, ${c.qty} off` : ''}</li>)}</ul></>) : null}
      {make.steps?.length ? (<><h4>Steps</h4><ol>{make.steps.map((s, i) => <li key={i}>{s}</li>)}</ol></>) : null}
      {make.notes?.length ? <ul className="make-notes">{make.notes.map((n, i) => <li key={i}>{n}</li>)}</ul> : null}
    </section>
  );
}
