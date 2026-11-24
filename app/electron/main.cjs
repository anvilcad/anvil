const T0 = Date.now(); // launch reference for [timing] marks
// Electron main process. Kept as plain CommonJS so it needs no build step.
const { app, BrowserWindow, ipcMain, shell, dialog } = require('electron');
const path = require('node:path');
const fs = require('node:fs');
const crypto = require('node:crypto');

const DEV_URL = process.env.ANVIL_DEV_URL; // e.g. http://127.0.0.1:5173 while developing

// The window loads the app from its own copy of the build, never from app/dist itself.
// Reason (ux review, 2026-11-24): a rebuild of app/dist deletes the hash-named lazy chunks a
// running window still needs, so dev rebuilds killed a reviewer's window four times. Each build
// is copied once to <userData>/builds/<hash of index.html>/; the newest few are kept.
function servedDist() {
  // ANVIL_APP_DIST: serve a build from elsewhere (dev tests build into a scratch dir, never the shared dist)
  const src = process.env.ANVIL_APP_DIST || path.join(__dirname, '..', 'dist');
  const root = path.join(app.getPath('userData'), 'builds');
  for (let attempt = 0; attempt < 20; attempt++) {
    try {
      const index = fs.readFileSync(path.join(src, 'index.html'));
      // a build in progress: index.html may name chunks that are not written yet; wait for them
      const refs = [...String(index).matchAll(/(?:src|href)="\.?\/?(assets\/[^"]+)"/g)].map((m) => m[1]);
      if (!refs.every((r) => fs.existsSync(path.join(src, r)))) throw new Error('build incomplete');
      const id = crypto.createHash('sha256').update(index).digest('hex').slice(0, 12);
      const dst = path.join(root, id);
      if (!fs.existsSync(path.join(dst, 'index.html'))) {
        const tmp = `${dst}.tmp-${process.pid}`;
        fs.rmSync(tmp, { recursive: true, force: true });
        fs.cpSync(src, tmp, { recursive: true });
        try { fs.renameSync(tmp, dst); } catch { fs.rmSync(tmp, { recursive: true, force: true }); } // another launch won the race
      }
      const now = new Date(); fs.utimesSync(dst, now, now);
      // keep the 5 most recently used builds; an older one may still serve a long-running window,
      // which already holds its chunks in memory or keeps them on disk until the next prune
      const dirs = fs.readdirSync(root).filter((d) => !d.includes('.tmp-')).map((d) => ({ d, t: fs.statSync(path.join(root, d)).mtimeMs })).sort((a, b) => b.t - a.t);
      for (const { d } of dirs.slice(5)) fs.rmSync(path.join(root, d), { recursive: true, force: true });
      return dst;
    } catch (e) {
      if (attempt === 19) { console.log(`[builds] could not copy the build (${e.message}); serving app/dist directly`); return src; }
      Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, 250);
    }
  }
  return src;
}

let DIST = null;
function load(win, query = {}) {
  if (DEV_URL) { const u = new URL(DEV_URL); for (const [k, v] of Object.entries(query)) u.searchParams.set(k, v); return win.loadURL(u.toString()); }
  DIST ??= servedDist();
  return win.loadFile(path.join(DIST, 'index.html'), { query });
}

function createWindow() {
  const win = new BrowserWindow({
    width: 1440, height: 900, minWidth: 900, minHeight: 600,
    backgroundColor: '#15181d', title: 'anvil',
    // X11 and the window switcher use this; GNOME on Wayland takes the icon from anvil.desktop,
    // matched through package.json desktopName.
    icon: path.join(__dirname, '..', 'build', 'icon.png'),
    autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, 'preload.cjs'), contextIsolation: true, sandbox: false },
  });
  // renderer console and crashes go to stdout, so a headless run is debuggable
  win.webContents.on('console-message', (e) => console.log(`[renderer:${e.level}] ${e.message}`));
  // A dead renderer leaves a black window. Reopen it (the project lives in the engine, so nothing
  // is lost) and say why; give up after 3 crashes in 10 minutes rather than loop.
  const crashes = [];
  win.webContents.on('render-process-gone', (_e, d) => {
    console.log(`[renderer gone] ${d.reason}`);
    if (d.reason === 'clean-exit' || win.isDestroyed()) return;
    const now = Date.now(); crashes.push(now);
    while (crashes.length && now - crashes[0] > 600000) crashes.shift();
    if (crashes.length > 3) { console.log('[renderer gone] 3 crashes in 10 minutes; not reopening'); return; }
    setTimeout(() => { if (!win.isDestroyed()) load(win, { recovered: d.reason }); }, 500);
  });
  // Ctrl+R / F5 would reload the page; that closed the app and its engine in the ux review. Here
  // they mean "refresh from the engine": the renderer re-reads the project, nothing is torn down.
  win.webContents.on('before-input-event', (e, input) => {
    if (input.type !== 'keyDown') return;
    const k = input.key.toLowerCase();
    if (k === 'f5' || ((input.control || input.meta) && k === 'r')) { e.preventDefault(); win.webContents.send('anvil:refresh'); }
  });
  win.webContents.on('did-fail-load', (_e, code, desc, url) => console.log(`[load failed] ${code} ${desc} ${url}`));
  // links (proposal sources) open in the system browser, never inside the app
  win.webContents.setWindowOpenHandler(({ url }) => { if (/^https?:/.test(url)) void shell.openExternal(url); return { action: 'deny' }; });
  win.webContents.on('will-navigate', (e, url) => { if (url !== win.webContents.getURL()) { e.preventDefault(); if (/^https?:/.test(url)) void shell.openExternal(url); } });
  if (!process.env.ANVIL_NO_MAXIMIZE) win.maximize();
  // A window that opens without focus spends the first click on activation (seen on the
  // GNOME virtual desktop: the first click after every launch did nothing). Take focus
  // as soon as there is something to click.
  win.webContents.once('did-finish-load', () => { win.show(); win.focus(); win.webContents.focus(); });
  load(win);
  // ANVIL_CAPTURE=path.png: write a screenshot of the window after load, for reports and tests
  if (process.env.ANVIL_CAPTURE) {
    win.webContents.once('did-finish-load', () => setTimeout(async () => {
      const img = await win.webContents.capturePage();
      fs.writeFileSync(process.env.ANVIL_CAPTURE, img.toPNG());
      if (process.env.ANVIL_CAPTURE_QUIT) app.quit();
    }, Number(process.env.ANVIL_CAPTURE_DELAY || 4000)));
  }
}

// [timing] marks from the renderer, ms since this process started. ANVIL_TIMING_QUIT=1
// quits after the first frame that shows the model, for scripted launch measurements.
ipcMain.on('anvil:timing', (_e, name, t) => {
  console.log(`[timing] ${name} +${t - T0}ms`);
  if (name === 'model-frame' && process.env.ANVIL_TIMING_QUIT) setTimeout(() => app.quit(), 50);
});
// Example projects are opened as a copy in the temp dir: the engine saves to the path it
// opened, and Ctrl+S must never overwrite the repo's example. Results (out/) are not copied.
const EXAMPLES = process.env.ANVIL_EXAMPLES || path.join(__dirname, '..', '..', 'engine', 'examples');
ipcMain.handle('anvil:example', (_e, name) => {
  const src = path.join(EXAMPLES, name);
  const file = path.join(src, `${name}.anvil.json`);
  if (!/^[\w-]+$/.test(name) || !fs.existsSync(file)) return null;
  const dst = fs.mkdtempSync(path.join(require('node:os').tmpdir(), `anvil-${name}-`));
  fs.copyFileSync(file, path.join(dst, `${name}.anvil.json`));
  if (fs.existsSync(path.join(src, 'studies'))) fs.cpSync(path.join(src, 'studies'), path.join(dst, 'studies'), { recursive: true });
  return path.join(dst, `${name}.anvil.json`);
});
ipcMain.handle('anvil:has-example', (_e, name) => /^[\w-]+$/.test(name) && fs.existsSync(path.join(EXAMPLES, name, `${name}.anvil.json`)));
ipcMain.handle('anvil:config', () => ({
  engineUrl: process.env.ANVIL_ENGINE_URL || 'ws://127.0.0.1:7878',
  agentUrl: process.env.ANVIL_AGENT_URL || 'ws://127.0.0.1:7879',
  circuitsUrl: process.env.ANVIL_CIRCUITS_URL || 'ws://127.0.0.1:7880',
  motionUrl: process.env.ANVIL_MOTION_URL || 'ws://127.0.0.1:7881',
  // ANVIL_MODE=plain|engineer presets the words (tests, screenshots) and skips the first-run question
  mode: process.env.ANVIL_MODE || null,
  // ANVIL_CIRCUITS_DIR: the electronics folder to open when the project names none (tests, demos)
  circuitsDir: process.env.ANVIL_CIRCUITS_DIR || null,
  // DEV ONLY: ANVIL_INJECT_ASK=file.json loads a recorded agent answer into the Ask drawer (tests of proposal cards)
  injectAsk: process.env.ANVIL_INJECT_ASK ? JSON.parse(fs.readFileSync(process.env.ANVIL_INJECT_ASK, 'utf8')) : null,
  injectSweep: process.env.ANVIL_INJECT_SWEEP ? JSON.parse(fs.readFileSync(process.env.ANVIL_INJECT_SWEEP, 'utf8')) : null,
}));

// Native file dialogs for project new/open/save. Paths go to the engine, which
// runs on the same machine under `anvil desktop`.
const FILTERS = [{ name: 'anvil project', extensions: ['anvil.json', 'json'] }];
ipcMain.handle('anvil:open-dialog', async (e) => {
  const r = await dialog.showOpenDialog(BrowserWindow.fromWebContents(e.sender), { title: 'Open project', filters: FILTERS, properties: ['openFile'] });
  return r.canceled ? null : r.filePaths[0];
});
ipcMain.handle('anvil:save-dialog', async (e, suggested) => {
  const r = await dialog.showSaveDialog(BrowserWindow.fromWebContents(e.sender), { title: 'Save project', filters: FILTERS, defaultPath: suggested || 'untitled.anvil.json' });
  if (r.canceled || !r.filePath) return null;
  return /\.anvil\.json$/.test(r.filePath) ? r.filePath : r.filePath.replace(/(\.json)?$/, '.anvil.json');
});
ipcMain.handle('anvil:confirm-discard', async (e, name) => {
  const r = await dialog.showMessageBox(BrowserWindow.fromWebContents(e.sender), {
    type: 'warning', buttons: ['Save', "Don't save", 'Cancel'], defaultId: 0, cancelId: 2,
    message: `Save changes to ${name}?`, detail: 'Your changes will be lost if you do not save them.',
  });
  return ['save', 'discard', 'cancel'][r.response];
});
// exports (contract section 38): show a written file, or save bytes the engine returned inline
ipcMain.handle('anvil:open-dir', async (e, title) => {
  const r = await dialog.showOpenDialog(BrowserWindow.fromWebContents(e.sender), { title: title || 'Open a folder', properties: ['openDirectory'] });
  return r.canceled ? null : r.filePaths[0];
});
ipcMain.handle('anvil:reveal', (_e, file) => { if (typeof file === 'string' && path.isAbsolute(file) && fs.existsSync(file)) { shell.showItemInFolder(file); return true; } return false; });
ipcMain.handle('anvil:save-bytes', async (e, suggested, b64) => {
  const ext = path.extname(String(suggested)).slice(1) || 'bin';
  const r = await dialog.showSaveDialog(BrowserWindow.fromWebContents(e.sender), { title: 'Save export', defaultPath: suggested, filters: [{ name: ext.toUpperCase(), extensions: [ext] }] });
  if (r.canceled || !r.filePath) return null;
  fs.writeFileSync(r.filePath, Buffer.from(String(b64), 'base64'));
  return r.filePath;
});
ipcMain.handle('anvil:set-title', (e, title) => { BrowserWindow.fromWebContents(e.sender)?.setTitle(title); });

ipcMain.handle('anvil:capture', async (e, file) => {
  const win = BrowserWindow.fromWebContents(e.sender);
  const img = await win.webContents.capturePage();
  fs.writeFileSync(file, img.toPNG());
  return file;
});

app.whenReady().then(createWindow);
app.on('window-all-closed', () => app.quit());
