import { describe, it, expect } from 'vitest';
import { renderToStaticMarkup } from 'react-dom/server';
import { createElement } from 'react';
import { Markdown } from '../src/lib/markdown';
const html = (t: string) => renderToStaticMarkup(createElement(Markdown, { text: t }));
describe('markdown', () => {
  it('tables', () => expect(html('| a | b |\n|---|---|\n| 1 | **2** |')).toContain('<td><strong>2</strong></td>'));
  it('bullets and paragraphs', () => expect(html('x\ny\n\n- one\n- two')).toBe('<div class="md"><p>x<br/>y</p><ul class="md-ul"><li>one</li><li>two</li></ul></div>'));
  it('no HTML passthrough', () => expect(html('<img src=x onerror=1>')).toContain('&lt;img'));
});
