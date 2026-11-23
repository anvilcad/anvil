// Electron main process. Kept as plain CommonJS so it needs no build step.
const { app, BrowserWindow, ipcMain, shell } = require('electron');
const path = require('node:path');
const fs = require('node:fs');

const DEV_URL = process.env.ANVIL_DEV_URL; // e.g. http://127.0.0.1:5173 while developing

function createWindow() {
  const win = new BrowserWindow({
    width: 1440, height: 900, minWidth: 900, minHeight: 600,
    backgroundColor: '#15181d', title: 'anvil',
    autoHideMenuBar: true,
    webPreferences: { preload: path.join(__dirname, 'preload.cjs'), contextIsolation: true, sandbox: false },
  });
  // renderer console and crashes go to stdout, so a headless run is debuggable
  win.webContents.on('console-message', (e) => console.log(`[renderer:${e.level}] ${e.message}`));
  win.webContents.on('render-process-gone', (_e, d) => console.log(`[renderer gone] ${d.reason}`));
  win.webContents.on('did-fail-load', (_e, code, desc, url) => console.log(`[load failed] ${code} ${desc} ${url}`));
  // links (proposal sources) open in the system browser, never inside the app
  win.webContents.setWindowOpenHandler(({ url }) => { if (/^https?:/.test(url)) void shell.openExternal(url); return { action: 'deny' }; });
  win.webContents.on('will-navigate', (e, url) => { if (url !== win.webContents.getURL()) { e.preventDefault(); if (/^https?:/.test(url)) void shell.openExternal(url); } });
  if (!process.env.ANVIL_NO_MAXIMIZE) win.maximize();
  if (DEV_URL) win.loadURL(DEV_URL);
  else win.loadFile(path.join(__dirname, '..', 'dist', 'index.html'));
  // ANVIL_CAPTURE=path.png: write a screenshot of the window after load, for reports and tests
  if (process.env.ANVIL_CAPTURE) {
    win.webContents.once('did-finish-load', () => setTimeout(async () => {
      const img = await win.webContents.capturePage();
      fs.writeFileSync(process.env.ANVIL_CAPTURE, img.toPNG());
      if (process.env.ANVIL_CAPTURE_QUIT) app.quit();
    }, Number(process.env.ANVIL_CAPTURE_DELAY || 4000)));
  }
}

ipcMain.handle('anvil:config', () => ({
  engineUrl: process.env.ANVIL_ENGINE_URL || 'ws://127.0.0.1:7878',
  agentUrl: process.env.ANVIL_AGENT_URL || 'ws://127.0.0.1:7879',
  // DEV ONLY: ANVIL_INJECT_ASK=file.json loads a recorded agent answer into the Ask drawer (tests of proposal cards)
  injectAsk: process.env.ANVIL_INJECT_ASK ? JSON.parse(fs.readFileSync(process.env.ANVIL_INJECT_ASK, 'utf8')) : null,
}));

ipcMain.handle('anvil:capture', async (e, file) => {
  const win = BrowserWindow.fromWebContents(e.sender);
  const img = await win.webContents.capturePage();
  fs.writeFileSync(file, img.toPNG());
  return file;
});

app.whenReady().then(createWindow);
app.on('window-all-closed', () => app.quit());
