#!/usr/bin/env node
// Writes the README's shortcut table from src/lib/keymap.ts (the table the app
// itself uses), between <!-- keys:start --> and <!-- keys:end -->.
//   node dev/gen-keys.mjs          rewrite README.md
//   node dev/gen-keys.mjs --check  exit 1 if README.md is out of date
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { ACTIONS } from '../src/lib/keymap.ts';

const here = path.dirname(fileURLToPath(import.meta.url));
const readme = path.join(here, '..', 'README.md');
export function keysTable() {
  const groups = [...new Set(ACTIONS.map((a) => a.group))];
  const rows = ['| Group | Action | Keys | When |', '|---|---|---|---|'];
  for (const g of groups) for (const a of ACTIONS.filter((x) => x.group === g)) {
    const when = a.when === 'sketch' ? 'while sketching' : a.when === 'model' ? 'modelling' : 'always';
    rows.push(`| ${g} | ${a.label} | ${a.keys.map((k) => `\`${k}\``).join(' or ')} | ${when} |`);
  }
  return rows.join('\n');
}
const START = '<!-- keys:start -->', END = '<!-- keys:end -->';
const text = fs.readFileSync(readme, 'utf8');
const a = text.indexOf(START), b = text.indexOf(END);
if (a < 0 || b < a) { console.error(`README.md has no ${START} ... ${END} block`); process.exit(2); }
const next = `${text.slice(0, a + START.length)}\n${keysTable()}\n${text.slice(b)}`;
if (process.argv.includes('--check')) {
  if (next !== text) { console.error('README.md shortcut table is out of date: run node dev/gen-keys.mjs'); process.exit(1); }
} else fs.writeFileSync(readme, next);
