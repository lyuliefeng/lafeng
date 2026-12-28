'use strict';

const { contextBridge, ipcRenderer } = require('electron');

// 让 CSS 知道处于 macOS 玻璃侧栏环境（与 Tauri bridge 保持同一套 class 约定）
window.addEventListener('DOMContentLoaded', () => {
  try {
    if (process.platform === 'darwin') {
      document.documentElement.classList.add('darwin');
      if (process.env && process.env.LAFENG_NO_VIBRANCY !== '1') {
        document.documentElement.classList.add('vibrancy');
      }
    }
  } catch (_) { /* ignore */ }
});

contextBridge.exposeInMainWorld('lafeng', {
  info: () => ipcRenderer.invoke('app:info'),
  api: (method, path, body) => ipcRenderer.invoke('api:request', { method, path, body }),
  saveConfig: (patch) => ipcRenderer.invoke('config:save', patch),
  chooseDir: () => ipcRenderer.invoke('config:chooseDir'),
  openPath: (target) => ipcRenderer.invoke('task:openPath', target),
  reveal: (target) => ipcRenderer.invoke('shell:reveal', target),
  revealExtension: () => ipcRenderer.invoke('extension:reveal'),
  openExternal: (url) => ipcRenderer.invoke('shell:openExternal', url),
  doctor: () => ipcRenderer.invoke('engine:doctor'),
  trayStatus: (text) => ipcRenderer.send('tray:status', text),
  enterMini: () => ipcRenderer.invoke('mini:enter'),
  exitMini: () => ipcRenderer.invoke('mini:exit'),
  quit: () => ipcRenderer.invoke('app:quit'),
});
