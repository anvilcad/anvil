import { it, expect } from 'vitest';
import { execFileSync } from 'node:child_process';

it('README shortcut table matches src/lib/keymap.ts', () => {
  // dev/gen-keys.mjs --check exits 1 when the generated table differs
  expect(() => execFileSync('node', ['dev/gen-keys.mjs', '--check'], { stdio: 'pipe' })).not.toThrow();
});
