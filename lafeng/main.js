'use strict';

/**
 * 拉风 · Electron 主进程
 * 职责：拉起/托管 Python 后端（dlkit 守护进程），通过 IPC 代理 API，
 *       原生壳（托盘 / 菜单 / 文件定位 / 设置持久化 / 引擎重启）。
 */

const { app, BrowserWindow, ipcMain, shell, dialog, Tray, Menu, nativeImage, nativeTheme, screen } = require('electron');
const path = require('path');
const fs = require('fs');
const os = require('os');
const http = require('http');
const { spawn, spawnSync } = require('child_process');

app.setName('拉风');
if (process.env.LAFENG_USER_DATA) app.setPath('userData', process.env.LAFENG_USER_DATA); // 仅测试隔离用

const IS_MAC = process.platform === 'darwin';
const DLKIT_HOME = process.env.DLKIT_HOME || path.join(os.homedir(), '.dlkit');
const BACKEND_DIR = app.isPackaged
  ? path.join(process.resourcesPath, 'backend')
  : path.join(__dirname, '..', 'dlkit');
const EXT_DIR = app.isPackaged
  ? path.join(process.resourcesPath, 'extension')
  : path.join(__dirname, 'extension');
const ASSETS = path.join(__dirname, 'assets');
const RENDERER = path.join(__dirname, 'renderer');
const BACKEND_LOG = path.join(DLKIT_HOME, 'logs', 'shell-backend.log');

const DEFAULTS = {
  save_dir: path.join(os.homedir(), 'Downloads', 'dlkit'),
  connections: 16,
  min_split_size: '1M',
  max_concurrent: 3,
  web_host: '127.0.0.1',
  web_port: 18765,
  rpc_port: 16800,
  video_format: 'bv*+ba/b',
  audio_only: false,
  hf_mirror: false,
  hf_transfer: false,
  aria2c_bin: '',
  ytdlp_bin: '',
  ffmpeg_bin: '',
  hf_bin: '',
};

let win = null;
let tray = null;
let backendProc = null;
let miniWin = null;
let backendOwned = false;
let currentPort = DEFAULTS.web_port;
let quitting = false;
let backendLog = { write() {} };

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/* ------------------------------------------------------------------ config */

function configPath() {
  return path.join(DLKIT_HOME, 'config.json');
}

function readConfig() {
  let raw = {};
  try {
    raw = JSON.parse(fs.readFileSync(configPath(), 'utf8'));
  } catch (_) {
    raw = {};
  }
  return Object.assign({}, DEFAULTS, raw && typeof raw === 'object' ? raw : {});
}

function writeConfig(cfg) {
  const merged = Object.assign({}, DEFAULTS, cfg || {});
  fs.mkdirSync(DLKIT_HOME, { recursive: true });
  fs.writeFileSync(configPath(), JSON.stringify(merged, null, 2) + '\n', 'utf8');
  return merged;
}

/* ------------------------------------------------------------------ utils */

function findPython() {
  const explicit = process.env.LAFENG_PYTHON;
  if (explicit && fs.existsSync(explicit)) return explicit;
  const dirs = (process.env.PATH || '').split(path.delimiter).filter(Boolean);
  dirs.push('/opt/homebrew/bin', '/usr/local/bin', '/usr/bin');
  for (const d of dirs) {
    const p = path.join(d, 'python3');
    try {
      fs.accessSync(p, fs.constants.X_OK);
      return p;
    } catch (_) { /* keep looking */ }
  }
  return 'python3';
}

function readTail(file, maxBytes) {
  try {
    const fd = fs.openSync(file, 'r');
    const size = fs.fstatSync(fd).size;
    const start = Math.max(0, size - maxBytes);
    const buf = Buffer.alloc(size - start);
    fs.readSync(fd, buf, 0, buf.length, start);
    fs.closeSync(fd);
    return buf.toString('utf8');
  } catch (_) {
    return '';
  }
}

function httpJson(port, method, pathname, body, timeout = 3000) {
  return new Promise((resolve, reject) => {
    const payload = body === undefined || body === null ? null : Buffer.from(JSON.stringify(body), 'utf8');
    const headers = {};
    if (payload) {
      headers['Content-Type'] = 'application/json';
      headers['Content-Length'] = payload.length;
    }
    const req = http.request({ host: '127.0.0.1', port, path: pathname, method: method || 'GET', timeout, headers }, (res) => {
      const chunks = [];
      res.on('data', (c) => chunks.push(c));
      res.on('end', () => {
        const text = Buffer.concat(chunks).toString('utf8');
        let data = text;
        try { data = JSON.parse(text); } catch (_) { /* keep text */ }
        resolve({ status: res.statusCode, data });
      });
    });
    req.on('timeout', () => req.destroy(new Error('timeout')));
    req.on('error', reject);
    if (payload) req.write(payload);
    req.end();
  });
}

async function probe(port, timeout = 600) {
  try {
    const r = await httpJson(port, 'GET', '/api/health', null, timeout);
    return r.status === 200;
  } catch (_) {
    return false;
  }
}

/* ------------------------------------------------------------------ backend */

async function startBackend() {
  currentPort = Number(readConfig().web_port) || DEFAULTS.web_port;
  if (await probe(currentPort)) {
    backendOwned = false;
    return { ok: true, owned: false };
  }
  const py = findPython();
  fs.mkdirSync(path.dirname(BACKEND_LOG), { recursive: true });
  const out = fs.openSync(BACKEND_LOG, 'a');
  backendLog = {
    write(s) {
      try { fs.appendFileSync(BACKEND_LOG, s); } catch (_) { /* ignore */ }
    },
  };
  const env = Object.assign({}, process.env, {
    DLKIT_HOME,
    PYTHONUNBUFFERED: '1',
    PYTHONPATH: BACKEND_DIR + (process.env.PYTHONPATH ? path.delimiter + process.env.PYTHONPATH : ''),
  });
  backendLog.write(`\n[${new Date().toISOString()}] spawn ${py} -m dlkit serve (cwd=${BACKEND_DIR})\n`);
  let exited = false;
  let exitInfo = '';
  try {
    backendProc = spawn(py, ['-m', 'dlkit', 'serve'], { cwd: BACKEND_DIR, env, stdio: ['ignore', out, out] });
  } catch (err) {
    return { ok: false, error: '无法启动 Python 后端：' + err.message, tail: '' };
  }
  backendOwned = true;
  backendProc.on('error', (err) => {
    exited = true;
    exitInfo = err.message;
    backendOwned = false;
  });
  backendProc.on('exit', (code, signal) => {
    exited = true;
    exitInfo = signal ? `signal ${signal}` : `exit ${code}`;
    backendProc = null;
  });
  for (let i = 0; i < 80; i++) {
    await sleep(250);
    if (exited) break;
    if (await probe(currentPort, 500)) {
      return { ok: true, owned: true };
    }
  }
  return {
    ok: false,
    error: exited ? `后端进程提前退出（${exitInfo}）` : '后端启动超时',
    tail: readTail(BACKEND_LOG, 1500),
  };
}

async function stopOwnedBackend() {
  const proc = backendProc;
  if (!proc) return;
  try { await httpJson(currentPort, 'POST', '/api/shutdown', {}, 1200); } catch (_) { /* ignore */ }
  const exited = new Promise((res) => proc.once('exit', res));
  await Promise.race([exited, sleep(5000)]);
  if (proc.exitCode === null) {
    try { proc.kill('SIGTERM'); } catch (_) { /* ignore */ }
    await Promise.race([exited, sleep(2500)]);
  }
  if (proc.exitCode === null) {
    try { proc.kill('SIGKILL'); } catch (_) { /* ignore */ }
  }
  if (backendProc === proc) backendProc = null;
  backendOwned = false;
}

async function stopAnyBackend() {
  if (backendProc) {
    await stopOwnedBackend();
    return;
  }
  if (await probe(currentPort, 400)) {
    try { await httpJson(currentPort, 'POST', '/api/shutdown', {}, 1200); } catch (_) { /* ignore */ }
    for (let i = 0; i < 30; i++) {
      await sleep(200);
      if (!(await probe(currentPort, 300))) break;
    }
  }
}

/* ------------------------------------------------------------------ ipc */

function registerIpc() {
  ipcMain.handle('api:request', async (_e, arg) => {
    const method = String((arg && arg.method) || 'GET').toUpperCase();
    const p = String((arg && arg.path) || '/');
    if (!p.startsWith('/')) return { status: 0, data: { error: '非法接口路径' } };
    if (!['GET', 'POST', 'DELETE'].includes(method)) return { status: 0, data: { error: '非法方法' } };
    try {
      return await httpJson(currentPort, method, p, arg ? arg.body : undefined, 5000);
    } catch (err) {
      return { status: 0, data: { error: '后端未连接（' + err.message + '）' } };
    }
  });

  ipcMain.handle('app:info', () => ({
    version: app.getVersion(),
    platform: process.platform,
    port: currentPort,
    config: readConfig(),
    extDir: EXT_DIR,
    saveDir: readConfig().save_dir,
    isPackaged: app.isPackaged,
    backendLog: BACKEND_LOG,
    dlkitHome: DLKIT_HOME,
  }));

  ipcMain.handle('config:save', async (_e, patch) => {
    const current = readConfig();
    const next = Object.assign({}, current, patch || {});
    writeConfig(next);
    await stopAnyBackend();
    const res = await startBackend();
    if (!res.ok) {
      return { ok: false, error: res.error || '引擎重启失败', tail: res.tail || '', port: currentPort, config: next };
    }
    return { ok: true, port: currentPort, config: readConfig() };
  });

  ipcMain.handle('config:chooseDir', async () => {
    const r = await dialog.showOpenDialog(win, {
      title: '选择保存目录',
      defaultPath: readConfig().save_dir,
      properties: ['openDirectory', 'createDirectory'],
    });
    return r.canceled || !r.filePaths.length ? null : r.filePaths[0];
  });

  ipcMain.handle('task:openPath', async (_e, target) => {
    const base = readConfig().save_dir;
    if (target) {
      try {
        const st = fs.statSync(target);
        if (st.isDirectory()) { await shell.openPath(target); return true; }
        shell.showItemInFolder(target);
        return true;
      } catch (_) { /* fallthrough to folder */ }
    }
    fs.mkdirSync(base, { recursive: true });
    await shell.openPath(base);
    return true;
  });

  ipcMain.handle('shell:reveal', async (_e, target) => {
    const p = String(target || '');
    if (!p) return false;
    try {
      const st = fs.statSync(p);
      if (st.isDirectory()) await shell.openPath(p);
      else shell.showItemInFolder(p);
      return true;
    } catch (_) {
      return false;
    }
  });

  ipcMain.handle('extension:reveal', async () => {
    if (!fs.existsSync(EXT_DIR)) return false;
    await shell.openPath(EXT_DIR);
    return true;
  });

  ipcMain.handle('shell:openExternal', async (_e, url) => {
    try {
      const u = new URL(String(url));
      if (u.protocol === 'http:' || u.protocol === 'https:') {
        await shell.openExternal(u.toString());
        return true;
      }
    } catch (_) { /* ignore */ }
    return false;
  });

  ipcMain.handle('engine:doctor', () => {
    try {
      const py = findPython();
      const env = Object.assign({}, process.env, {
        DLKIT_HOME,
        PYTHONPATH: BACKEND_DIR + (process.env.PYTHONPATH ? path.delimiter + process.env.PYTHONPATH : ''),
      });
      const r = spawnSync(py, ['-m', 'dlkit', 'doctor'], { cwd: BACKEND_DIR, env, timeout: 20000, encoding: 'utf8' });
      return (r.stdout || '') + (r.stderr ? '\n' + r.stderr : '');
    } catch (err) {
      return '体检失败：' + err.message;
    }
  });

  ipcMain.on('tray:status', (_e, text) => {
    if (tray) {
      try { tray.setToolTip('拉风 · ' + String(text || '')); } catch (_) { /* ignore */ }
    }
  });

  ipcMain.handle('app:quit', () => {
    quitting = true;
    app.quit();
    return true;
  });

  ipcMain.handle('mini:enter', () => enterMini());
  ipcMain.handle('mini:exit', () => exitMini());
}

/* ------------------------------------------------------------------ tray & menu */

function createTray() {
  try {
    const iconPath = path.join(ASSETS, 'trayTemplate@2x.png');
    let img = nativeImage.createFromPath(iconPath);
    if (IS_MAC) img.setTemplateImage(true);
    tray = new Tray(img);
    tray.setToolTip('拉风 · 下载台');
    const menu = Menu.buildFromTemplate([
      { label: '显示主窗口', click: () => showWindow() },
      { label: '打开保存目录', click: () => { const d = readConfig().save_dir; fs.mkdirSync(d, { recursive: true }); shell.openPath(d); } },
      { type: 'separator' },
      { label: '退出拉风', click: () => { quitting = true; app.quit(); } },
    ]);
    tray.setContextMenu(menu);
    tray.on('click', () => showWindow());
  } catch (err) {
    console.error('tray init failed:', err && err.message);
  }
}

function buildMenu() {
  const template = [];
  if (IS_MAC) {
    template.push({
      label: '拉风',
      submenu: [
        { role: 'about', label: '关于拉风' },
        { type: 'separator' },
        { role: 'hide', label: '隐藏拉风' },
        { role: 'hideOthers', label: '隐藏其他' },
        { role: 'unhide', label: '显示全部' },
        { type: 'separator' },
        { label: '退出拉风', accelerator: 'Command+Q', click: () => { quitting = true; app.quit(); } },
      ],
    });
  }
  template.push({
    label: '编辑',
    submenu: [
      { role: 'undo', label: '撤销' }, { role: 'redo', label: '重做' }, { type: 'separator' },
      { role: 'cut', label: '剪切' }, { role: 'copy', label: '复制' }, { role: 'paste', label: '粘贴' },
      { role: 'selectAll', label: '全选' },
    ],
  });
  template.push({
    label: '窗口',
    submenu: [
      { role: 'minimize', label: '最小化' },
      ...(IS_MAC ? [{ role: 'zoom', label: '缩放' }] : []),
      { type: 'separator' },
      ...(IS_MAC ? [{ role: 'front', label: '前置全部窗口' }] : [{ role: 'close', label: '关闭' }]),
    ],
  });
  if (!app.isPackaged) {
    template.push({
      label: '开发',
      submenu: [
        { role: 'reload', label: '重新载入界面' },
        { role: 'toggleDevTools', label: '开发者工具' },
      ],
    });
  }
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

/* ------------------------------------------------------------------ window */

function showWindow() {
  if (miniWin && !miniWin.isDestroyed()) miniWin.hide();
  if (!win || win.isDestroyed()) {
    createWindow();
    return;
  }
  if (win.isMinimized()) win.restore();
  if (!win.isVisible()) win.show();
  win.focus();
}

function miniBounds() {
  const area = screen.getPrimaryDisplay().workArea;
  const w = 300, h = 64;
  return { x: Math.round(area.x + area.width - w - 14), y: Math.round(area.y + 10), width: w, height: h };
}

function createMiniWindow() {
  if (miniWin && !miniWin.isDestroyed()) return miniWin;
  miniWin = new BrowserWindow({
    ...miniBounds(),
    frame: false,
    transparent: true,
    resizable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    skipTaskbar: true,
    alwaysOnTop: true,
    hasShadow: false,
    acceptFirstMouse: true,
    show: false,
    backgroundColor: '#00000000',
    title: '拉风迷你',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });
  miniWin.setAlwaysOnTop(true, 'floating');
  miniWin.loadFile(path.join(RENDERER, 'mini.html'));
  miniWin.on('close', (e) => {
    if (!quitting) {
      e.preventDefault();
      miniWin.hide();
    }
  });
  return miniWin;
}

function enterMini() {
  if (!win || win.isDestroyed()) return false;
  const m = createMiniWindow();
  m.setBounds(miniBounds());
  m.showInactive();
  win.hide();
  return true;
}

function exitMini() {
  if (miniWin && !miniWin.isDestroyed()) miniWin.hide();
  showWindow();
  return true;
}

function createWindow() {
  win = new BrowserWindow({
    width: 1140,
    height: 760,
    minWidth: 900,
    minHeight: 600,
    show: false,
    title: '拉风',
    icon: path.join(ASSETS, 'icon-512.png'),
    ...(IS_MAC
      ? {
          titleBarStyle: 'hiddenInset',
          trafficLightPosition: { x: 16, y: 17 },
          vibrancy: 'sidebar',
          visualEffectState: 'active',
          backgroundColor: '#00000000',
        }
      : { backgroundColor: '#f5f4f1' }),
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
    },
  });

  win.once('ready-to-show', () => {
    win.show();
    if (process.env.LAFENG_SHOT || process.env.LAFENG_TEST_URL) devHooks(win);
    if (process.env.LAFENG_TEST_MINI) devMini();
  });

  win.on('close', (e) => {
    if (!quitting) {
      e.preventDefault();
      if (!enterMini()) win.hide();
    }
  });

  win.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });

  win.loadFile(path.join(RENDERER, 'index.html'));
}

/** 仅开发/验收用：进入迷你窗并截取迷你窗内容。 */
async function devMini() {
  try {
    await sleep(Number(process.env.LAFENG_TEST_MINI) || 1500);
    const ok = enterMini();
    console.log('[dev] enterMini ->', ok);
    await sleep(1300);
    if (miniWin && miniWin.webContents && process.env.LAFENG_MINI_SHOT) {
      const img = await miniWin.webContents.capturePage();
      fs.writeFileSync(process.env.LAFENG_MINI_SHOT, img.toPNG());
      console.log('[dev] mini shot ->', process.env.LAFENG_MINI_SHOT, '| mainVisible:', win ? win.isVisible() : false);
    }
  } catch (err) {
    console.error('[dev] mini hook error', err && err.message);
  }
  quitting = true;
  await stopOwnedBackend().catch(() => {});
  app.exit(0);
}

/** 仅开发/验收用：截图与自动提交（由环境变量触发，正常运行不生效）。 */
async function devHooks(w) {
  try {
    await sleep(Number(process.env.LAFENG_SHOT_DELAY || 1500));
    const view = process.env.LAFENG_SHOT_VIEW;
    if (view) {
      const sel = { settings: '#settingsBtn', doctor: '#doctorBtn', multi: '#multiBtn' }[view];
      if (sel) {
        await w.webContents.executeJavaScript(`document.querySelector(${JSON.stringify(sel)}).click(); true`);
        await sleep(view === 'doctor' ? 2600 : 500);
      }
    }
    const testUrl = process.env.LAFENG_TEST_URL;
    if (testUrl) {
      await w.webContents.executeJavaScript(`(() => {
        const i = document.getElementById('urlInput');
        i.value = ${JSON.stringify(testUrl)};
        document.getElementById('addForm').dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
        return true;
      })()`);
      await sleep(Number(process.env.LAFENG_TEST_WAIT || 8000));
    }
    if (process.env.LAFENG_SHOT) {
      const img = await w.webContents.capturePage();
      fs.writeFileSync(process.env.LAFENG_SHOT, img.toPNG());
      console.log('[dev] shot ->', process.env.LAFENG_SHOT);
    }
    if (testUrl) {
      const summary = await w.webContents.executeJavaScript(
        `JSON.stringify((window.__qn && window.__qn.tasks || []).map(t => ({ id: t.id, title: t.title, kind: t.kind, status: t.status, progress: t.progress, error: t.error, file_path: t.file_path })))`
      );
      console.log('[dev] tasks', summary);
    }
  } catch (err) {
    console.error('[dev] hook error', err && err.message);
  }
  if (process.env.LAFENG_HOLD_OPEN !== '1') {
    quitting = true;
    await stopOwnedBackend().catch(() => {});
    app.exit(0);
  }
}

/* ------------------------------------------------------------------ lifecycle */

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on('second-instance', () => showWindow());

  app.whenReady().then(async () => {
    const theme = process.env.LAFENG_THEME;
    if (theme === 'dark' || theme === 'light' || theme === 'system') nativeTheme.themeSource = theme;
    registerIpc();
    buildMenu();
    const res = await startBackend();
    if (!res.ok) {
      const detail = `${res.error || '后端启动失败'}\n\n日志：${BACKEND_LOG}\n\n${res.tail || ''}`.slice(0, 1800);
      dialog.showErrorBox('拉风 · 后端未能启动', detail);
    }
    createWindow();
    createTray();
  });

  app.on('activate', () => showWindow());
  app.on('window-all-closed', () => {
    if (!IS_MAC) {
      // Windows/Linux：窗口关掉即退出（先隐藏托盘是另一回事；这里正常退出）
      quitting = true;
      app.quit();
    }
  });

  app.on('before-quit', (e) => {
    if (quitting && app.__exiting) return;
    e.preventDefault();
    if (app.__exiting) return;
    app.__exiting = true;
    quitting = true;
    stopOwnedBackend()
      .catch(() => {})
      .finally(() => app.exit(0));
  });
}
