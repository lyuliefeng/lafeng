/* Tauri 桥接：把 window.__TAURI__ 包装成与 Electron preload 相同的 window.lafeng。
 * Electron 下 preload 已注入 window.lafeng，这里直接跳过。 */
(() => {
  'use strict';
  if (window.lafeng) return;
  const T = window.__TAURI__;
  if (!T || !T.core) return;

  const root = document.documentElement;
  root.classList.add('vibrancy');
  if (/Mac/i.test(navigator.platform)) root.classList.add('darwin');

  const invoke = (cmd, args) => T.core.invoke(cmd, args || {});

  window.lafeng = {
    info: () => invoke('app_info'),
    api: (method, path, body) => invoke('api_request', { method, path, body: body === undefined ? null : body }),
    saveConfig: (patch) => invoke('config_save', { patch }),
    chooseDir: () => invoke('choose_dir'),
    openPath: (target) => invoke('open_path', { target: target || '' }),
    reveal: (target) => invoke('reveal_path', { target: target || '' }),
    revealExtension: () => invoke('extension_reveal'),
    openExternal: (url) => invoke('open_external', { url: String(url || '') }),
    doctor: () => invoke('engine_doctor'),
    trayStatus: (text) => { invoke('tray_status', { text: String(text || '') }).catch(() => {}); },
    enterMini: () => invoke('enter_mini'),
    exitMini: () => invoke('exit_mini'),
    quit: () => invoke('app_quit'),
  };
})();
