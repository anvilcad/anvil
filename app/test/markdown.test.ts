import { describe, it, expect } from 'vitest';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { Markdown } from '../src/lib/markdown';
const md = (text: string) => renderToStaticMarkup(createElement(Markdown, { text }));

describe('Markdown', () => {
  it('terminates on a table-shaped line with no separator (the 4 GB loop)', () => {
    const html = md('+----------+\n|  200 mm  |\n|          |\n+----------+');
    expect(html).toContain('200 mm');
    expect((html.match(/<p>/g) ?? []).length).toBeLessThan(5);
  });
  it('renders fenced blocks as preformatted text', () => {
    const html = md('Here:\n```\n|<-- 200 -->|\n```\ndone');
    expect(html).toContain('<pre class="md-pre">|&lt;-- 200 --&gt;|</pre>');
    expect(html).toContain('done');
  });
  it('still renders real tables', () => {
    expect(md('| a | b |\n|---|---|\n| 1 | 2 |')).toContain('<td>1</td>');
  });
});
