// Minimal markdown for agent answers: paragraphs, "- " bullets, pipe tables,
// ``` fenced blocks, **bold** and `code`. No HTML passthrough: text is rendered as text.
// Every branch of the block loop consumes at least one line. It once did not: a table-shaped
// line ("|  200 mm  |" in an ASCII drawing) with no separator under it matched no branch and
// the paragraph loop refused it, so the loop pushed empty paragraphs until the renderer ran
// out of its 4 GB heap (ux review, 2026-11-24).
import { Fragment, type ReactNode } from 'react';

function inline(s: string): ReactNode[] {
  const out: ReactNode[] = [];
  const re = /(\*\*[^*]+\*\*|`[^`]+`)/g;
  let last = 0, m: RegExpExecArray | null, k = 0;
  while ((m = re.exec(s))) {
    if (m.index > last) out.push(s.slice(last, m.index));
    const t = m[0];
    out.push(t.startsWith('**') ? <strong key={k++}>{t.slice(2, -2)}</strong> : <code key={k++}>{t.slice(1, -1)}</code>);
    last = m.index + t.length;
  }
  if (last < s.length) out.push(s.slice(last));
  return out;
}
const cells = (line: string) => line.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());

export function Markdown({ text }: { text: string }) {
  const lines = text.split('\n');
  const blocks: ReactNode[] = [];
  let i = 0, k = 0;
  while (i < lines.length) {
    const l = lines[i];
    if (/^\s*\|.*\|\s*$/.test(l) && i + 1 < lines.length && /^\s*\|?\s*:?-{2,}/.test(lines[i + 1])) {
      const head = cells(l); i += 2;
      const rows: string[][] = [];
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) rows.push(cells(lines[i++]));
      blocks.push(<div key={k++} className="md-table"><table><thead><tr>{head.map((h, j) => <th key={j}>{inline(h)}</th>)}</tr></thead><tbody>{rows.map((r, ri) => <tr key={ri}>{r.map((c, j) => <td key={j}>{inline(c)}</td>)}</tr>)}</tbody></table></div>);
      continue;
    }
    if (/^\s*```/.test(l)) {
      const code: string[] = []; i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) code.push(lines[i++]);
      i++; // the closing fence, or past the end
      blocks.push(<pre key={k++} className="md-pre">{code.join('\n')}</pre>);
      continue;
    }
    if (/^\s*[-*] /.test(l)) {
      const items: string[] = [];
      while (i < lines.length && /^\s*[-*] /.test(lines[i])) items.push(lines[i++].replace(/^\s*[-*] /, ''));
      blocks.push(<ul key={k++} className="md-ul">{items.map((it, j) => <li key={j}>{inline(it)}</li>)}</ul>);
      continue;
    }
    if (!l.trim()) { i++; continue; }
    const para: string[] = [lines[i++]]; // always take this line, whatever it looks like
    while (i < lines.length && lines[i].trim() && !/^\s*[-*] /.test(lines[i]) && !/^\s*\|.*\|\s*$/.test(lines[i]) && !/^\s*```/.test(lines[i])) para.push(lines[i++]);
    blocks.push(<p key={k++}>{para.map((x, j) => <Fragment key={j}>{j ? <br /> : null}{inline(x)}</Fragment>)}</p>);
  }
  return <div className="md">{blocks}</div>;
}
