const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('anvil', {
  config: () => ipcRenderer.invoke('anvil:config'),
  capture: (file) => ipcRenderer.invoke('anvil:capture', file),
  openDialog: () => ipcRenderer.invoke('anvil:open-dialog'),
  saveDialog: (suggested) => ipcRenderer.invoke('anvil:save-dialog', suggested),
  confirmDiscard: (name) => ipcRenderer.invoke('anvil:confirm-discard', name),
  example: (name) => ipcRenderer.invoke('anvil:example', name),
  hasExample: (name) => ipcRenderer.invoke('anvil:has-example', name),
  setTitle: (t) => ipcRenderer.invoke('anvil:set-title', t),
  onRefresh: (fn) => { const h = () => fn(); ipcRenderer.on('anvil:refresh', h); return () => ipcRenderer.off('anvil:refresh', h); },
  reveal: (file) => ipcRenderer.invoke('anvil:reveal', file),
  openDir: (title) => ipcRenderer.invoke('anvil:open-dir', title),
  saveBytes: (suggested, b64) => ipcRenderer.invoke('anvil:save-bytes', suggested, b64),
  timing: (name, t) => ipcRenderer.send('anvil:timing', name, t ?? Date.now()),
});
