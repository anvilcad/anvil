const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('anvil', {
  config: () => ipcRenderer.invoke('anvil:config'),
  capture: (file) => ipcRenderer.invoke('anvil:capture', file),
});
