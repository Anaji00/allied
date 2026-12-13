const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('alliedDesktop', {
  getConfig: () => ipcRenderer.invoke('allied:get-config'),
  saveConfig: (payload) => ipcRenderer.invoke('allied:save-config', payload),
  pickFolder: (defaultPath) => ipcRenderer.invoke('allied:pick-folder', defaultPath),
  retry: () => ipcRenderer.invoke('allied:retry'),
  openSettings: () => ipcRenderer.invoke('allied:open-settings'),
});
