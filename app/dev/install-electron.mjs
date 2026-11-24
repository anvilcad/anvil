#!/usr/bin/env node
// Electron's download with progress from the first second (Bogdan: "everywhere where there is a wait").
// node_modules/electron/install.js uses @electron/get, which shows its own bar only after 30 s of silence
// (PROGRESS_BAR_DELAY_IN_SECONDS in FetchDownloader.js), so a normal ~100 MB download sat silent. This fetches the
// same artifact into the same cache with a progress callback, then runs Electron's installer, which finds it in the
// cache and only unpacks (reported with elapsed time).
import { createRequire } from 'node:module';
import { spawn } from 'node:child_process';
import path from 'node:path';
import fs from 'node:fs';

const require = createRequire(import.meta.url);
const here = path.dirname(new URL(import.meta.url).pathname);
const eDir = path.join(here, '..', 'node_modules', 'electron');
const { version } = require(path.join(eDir, 'package.json'));
const { downloadArtifact } = require('@electron/get');

const mb = (b) => (b / 1048576).toFixed(1);
function bar(p) { const n = Math.round(p * 24); return `[${'#'.repeat(n)}${'.'.repeat(24 - n)}]`; }

const installed = () => {
  try { return fs.readFileSync(path.join(eDir, 'dist', 'version'), 'utf8').replace(/^v/, '') === version && fs.existsSync(path.join(eDir, 'path.txt')); } catch { return false; }
};

async function main() {
  if (installed()) { console.log(`electron ${version}: already installed`); return; }
  const t0 = Date.now();
  let last = 0;
  console.log(`electron ${version}: downloading`);
  await downloadArtifact({
    version, artifactName: 'electron',
    cacheRoot: process.env.electron_config_cache,
    checksums: require(path.join(eDir, 'checksums.json')),
    platform: process.env.npm_config_platform || process.platform,
    arch: process.env.npm_config_arch || process.arch,
    downloadOptions: {
      quiet: true, // our line replaces the library's late bar
      getProgressCallback: async ({ transferred, total, percent }) => {
        const now = Date.now();
        if (now - last < 500 && percent < 1) return;
        last = now;
        const s = (now - t0) / 1000, rate = transferred / Math.max(s, 0.001);
        // no ETA in the first second: the rate is noise then (the first line read 'ETA 67817 s')
        const eta = total && rate > 0 && s >= 1 ? Math.max(0, (total - transferred) / rate) : null;
        process.stdout.write(`\r  ${bar(percent)} ${(percent * 100).toFixed(0).padStart(3)}%  ${mb(transferred)}/${total ? mb(total) : '?'} MB  ${mb(rate)} MB/s  ETA ${eta === null ? '?' : `${eta.toFixed(0)} s`}   `);
      },
    },
  });
  process.stdout.write(`\n  downloaded in ${((Date.now() - t0) / 1000).toFixed(1)} s (or found in the cache)\n`);
  // unpack through Electron's own installer: it reads the artifact from the cache just filled
  const t1 = Date.now();
  const tick = setInterval(() => process.stdout.write(`\r  unpacking... ${((Date.now() - t1) / 1000).toFixed(0)} s (measured 1.7-1.8 s on archserver)   `), 1000);
  const code = await new Promise((res) => spawn(process.execPath, [path.join(eDir, 'install.js')], { stdio: 'inherit' }).on('exit', res));
  clearInterval(tick);
  if (code !== 0) { console.error(`\nelectron install.js exited with ${code}`); process.exit(code ?? 1); }
  process.stdout.write(`\r  unpacked in ${((Date.now() - t1) / 1000).toFixed(1)} s${' '.repeat(20)}\n`);
}
main().catch((e) => { console.error(e?.stack ?? e); process.exit(1); });
