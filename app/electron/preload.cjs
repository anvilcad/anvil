const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('anvil', {
  config: () => ipcRenderer.invoke('anvil:config'),
  capture: (file) => ipcRenderer.invoke('anvil:capture', file),
  openDialog: () => ipcRenderer.invoke('anvil:open-dialog'),
  saveDialog: (suggested) => ipcRenderer.invoke('anvil:save-dialog', suggested),
  confirmDiscard: (name) => ipcRenderer.invoke('anvil:confirm-discard', name),
  setTitle: (t) => ipcRenderer.invoke('anvil:set-title', t),
});
