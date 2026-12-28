/* 拉风 · 渲染进程逻辑（Electron 与 Tauri 共用；后端接口统一走 window.lafeng） */
(() => {
  'use strict';

  const $ = (s) => document.querySelector(s);
  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const ic = (name, cls = '') => `<svg class="ic ${cls}"><use href="#i-${name}"/></svg>`;

  const STATUS = { queued: '排队中', running: '下载中', paused: '已暂停', done: '已完成', failed: '失败', canceled: '已取消' };
  const KIND = {
    direct: { label: '直链', icon: 'file', cls: 'direct' },
    video: { label: '视频', icon: 'play', cls: 'video' },
    stream: { label: '流媒体', icon: 'stream', cls: 'stream' },
    hf: { label: 'HuggingFace', icon: 'cube', cls: 'hf' },
  };
  const VIEW_TITLE = { all: '全部任务', active: '下载中', done: '已完成', failed: '失败 · 取消' };
  const EMPTY = {
    all: {
      icon: 'download', title: '还没有任务',
      sub: '把链接交给上面的输入框，回车即开工。<br>视频页、直链、m3u8、<code>hf://owner/repo</code> 都认。',
      suggests: ['hf://sshleifer/tiny-gpt2', 'https://www.bilibili.com/video/BV1GJ411x7h7', 'https://example.com/file.zip'],
    },
    active: { icon: 'download', title: '队列里没有在下的任务', sub: '干净利落。粘贴一条新链接，我马上开工。', suggests: [] },
    done: { icon: 'check', title: '还没有完成的任务', sub: '下完的会在这里报到，点「打开」直达文件。', suggests: [] },
    failed: { icon: 'alert', title: '没有翻车的任务', sub: '一切顺利。', suggests: [] },
  };
  const QUALITY = { best: '最高画质', '1080': '1080p', audio: '仅音频' };

  const S = { info: null, port: 18765, tasks: [], view: 'all', ok: false, config: {}, draft: null };
  let pollTimer = null;
  let lastSig = '';
  let lastTray = '';
  let toastTimer = null;
  let freshIds = new Set();
  let knownIds = new Set();

  /* ------------------------------------------------ format */
  function fmtSize(n) {
    if (!n || n < 0) return '';
    const u = ['B', 'KB', 'MB', 'GB', 'TB'];
    let x = Number(n), i = 0;
    while (x >= 1024 && i < u.length - 1) { x /= 1024; i++; }
    return (i === 0 ? x.toFixed(0) : x.toFixed(x >= 100 ? 0 : 1)) + ' ' + u[i];
  }
  function fmtSpeed(n) { return n > 0 ? fmtSize(n) + '/s' : ''; }
  function fmtEta(s) {
    if (!s || s < 0) return '';
    s = Math.round(s);
    const m = Math.floor(s / 60), h = Math.floor(m / 60);
    return h > 0 ? `${h}:${String(m % 60).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`
                 : `${m}:${String(s % 60).padStart(2, '0')}`;
  }

  /* ------------------------------------------------ shell api */
  async function api(method, path, body) {
    const res = await window.lafeng.api(method, path, body);
    if (!res || res.status === 0) {
      const err = new Error((res && res.data && res.data.error) || '引擎未连接');
      err.offline = true;
      throw err;
    }
    if (res.status >= 400) throw new Error((res.data && res.data.error) || `请求失败（${res.status}）`);
    return res.data;
  }

  function toast(msg, isError = false, ms = 2400) {
    const el = $('#toast');
    el.innerHTML = `${ic(isError ? 'alert' : 'check')}<span>${esc(msg)}</span>`;
    el.classList.toggle('error', !!isError);
    el.classList.remove('hidden');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add('hidden'), ms);
  }

  /* ------------------------------------------------ views */
  function viewTasks() {
    switch (S.view) {
      case 'active': return S.tasks.filter((t) => ['queued', 'running', 'paused'].includes(t.status));
      case 'done': return S.tasks.filter((t) => t.status === 'done');
      case 'failed': return S.tasks.filter((t) => ['failed', 'canceled'].includes(t.status));
      default: return S.tasks;
    }
  }

  function isIndet(t) {
    return t.status === 'running' && !t.total && ['video', 'stream', 'hf'].includes(t.kind) && !(t.progress > 0);
  }

  function btnPill(id, act, icon, label, cls = '') {
    return `<button class="btn-pill ${cls}" data-id="${id}" data-act="${act}" type="button">${ic(icon)}<span>${label}</span></button>`;
  }
  function iconAct(id, act, icon, tip, cls = '') {
    return `<button class="icon-act ${cls}" data-id="${id}" data-act="${act}" type="button" title="${tip}" aria-label="${tip}">${ic(icon)}</button>`;
  }

  function actionsOf(t) {
    const id = t.id;
    if (t.status === 'queued') return iconAct(id, 'cancel', 'x', '取消任务', 'danger');
    if (t.status === 'running') {
      return (t.kind === 'direct' ? iconAct(id, 'pause', 'pause', '暂停') : '') + iconAct(id, 'cancel', 'x', '取消任务', 'danger');
    }
    if (t.status === 'paused') return btnPill(id, 'resume', 'play', '继续', 'primary') + iconAct(id, 'cancel', 'x', '取消任务', 'danger');
    if (t.status === 'done') {
      if (S.mobile) return iconAct(id, 'delete', 'trash', '删除记录', 'danger');
      return btnPill(id, 'open', 'folder', '打开', 'primary') + iconAct(id, 'delete', 'trash', '删除记录', 'danger');
    }
    return btnPill(id, 'retry', 'retry', '重试', 'primary') + iconAct(id, 'delete', 'trash', '删除记录', 'danger');
  }

  function card(t) {
    const k = KIND[t.kind] || { label: t.kind, icon: 'file', cls: 'direct' };
    const pct = Math.min(100, Math.max(0, Math.round((t.progress || 0) * 100)));
    const indet = isIndet(t);
    const meta = [];
    const m = (html, cls = '') => `<span class="m ${cls}">${html}</span>`;

    if (t.status === 'running' && !indet) meta.push(m(`${pct}%`));
    if ((t.status === 'running' || t.status === 'paused') && t.total > 0) {
      meta.push(m(`${fmtSize(t.downloaded || 0)} <span class="sep">/</span> ${fmtSize(t.total)}`));
    } else if (t.status === 'done' && t.total > 0) {
      meta.push(m(fmtSize(t.total)));
    }
    if (t.status === 'running' && t.speed > 0) meta.push(m(`${ic('bolt')}${fmtSpeed(t.speed)}`, 'speed'));
    if (t.status === 'running' && t.eta > 0) meta.push(m(`${ic('clock')}剩 ${fmtEta(t.eta)}`));
    if (t.status === 'running' && !t.total && t.downloaded > 0) meta.push(m(`${fmtSize(t.downloaded)} 已下载`));
    if (t.status === 'running' && indet && !(t.downloaded > 0)) meta.push(m('解析中…'));
    if (t.status === 'running' && !meta.length) meta.push(m('准备中…'));
    if (t.status === 'queued') meta.push(m('等待派发'));
    if (t.status === 'paused') meta.push(m('进度已保留'));
    if (t.status === 'canceled') meta.push(m('已取消'));
    if (t.status === 'done' && t.file_path) {
      meta.push(`<span class="m path" data-id="${t.id}" data-act="open" title="点击打开 · ${esc(t.file_path)}">${ic('folder')}${esc(t.file_path)}</span>`);
    }

    const err = t.status === 'failed' && t.error
      ? `<div class="t-err">${ic('alert')}<span>${esc(t.error)}</span></div>` : '';
    const pctText = t.status === 'done' ? '100%' : (indet ? '···' : pct + '%');
    const barStyle = indet ? '' : ` style="width:${pct}%"`;
    const cls = `task ${t.status}${freshIds.has(t.id) ? ' enter' : ''}`;

    return `<article class="${cls}" data-id="${t.id}" data-status="${t.status}" data-title="${esc(t.title || '')}" data-progress="${pct}">
      <div class="t-ico ${k.cls}" title="${esc(k.label)}">${ic(k.icon)}</div>
      <div class="t-body">
        <div class="t-top"><div class="t-title">${esc(t.title || t.url)}</div><span class="chip ${t.status}">${STATUS[t.status] || t.status}</span></div>
        <div class="t-url" title="${esc(t.url)}">${esc(t.url)}</div>
        <div class="t-prog"><div class="bar ${indet ? 'indet' : ''}"><i${barStyle}></i></div><span class="pct">${pctText}</span></div>
        <div class="t-meta">${meta.join('')}</div>
        ${err}
      </div>
      <div class="t-act">${actionsOf(t)}</div>
    </article>`;
  }

  function renderList(force = false) {
    const tasks = viewTasks();
    const listEl = $('#list');
    const emptyEl = $('#empty');

    if (tasks.length) {
      freshIds.forEach((id) => knownIds.delete(id));
      freshIds = new Set();
      for (const t of tasks) {
        if (!knownIds.has(t.id)) { freshIds.add(t.id); knownIds.add(t.id); }
      }
      const html = tasks.map(card).join('');
      freshIds = new Set();
      const sig = S.view + '|' + html;
      if (!force && sig === lastSig) return;
      lastSig = sig;
      emptyEl.classList.add('hidden');
      listEl.innerHTML = html;
      return;
    }

    for (const id of knownIds) if (!tasks.some((t) => t.id === id)) knownIds.delete(id);
    const e = EMPTY[S.view] || EMPTY.all;
    const sig = S.view + '|empty';
    if (!force && sig === lastSig) return;
    lastSig = sig;
    listEl.innerHTML = '';
    const chips = (e.suggests || []).length
      ? `<div class="suggests">${e.suggests.map((u) => `<button class="suggest" type="button" data-fill="${esc(u)}" title="填入输入框">${esc(u)}</button>`).join('')}</div>`
      : '';
    emptyEl.innerHTML = `<div class="empty-art">${ic(e.icon)}</div><div class="empty-title">${e.title}</div><div class="empty-sub">${e.sub}</div>${chips}`;
    emptyEl.classList.remove('hidden');
  }

  function updateChrome() {
    const c = {
      all: S.tasks.length,
      active: S.tasks.filter((t) => ['queued', 'running', 'paused'].includes(t.status)).length,
      done: S.tasks.filter((t) => t.status === 'done').length,
      failed: S.tasks.filter((t) => ['failed', 'canceled'].includes(t.status)).length,
    };
    document.querySelectorAll('[data-count]').forEach((el) => { el.textContent = c[el.dataset.count] ?? 0; });

    $('#viewTitle').textContent = VIEW_TITLE[S.view] || VIEW_TITLE.all;
    const vt = viewTasks();
    const parts = [];
    if (vt.length) parts.push(`${vt.length} 项`);
    const run = vt.filter((t) => t.status === 'running').length;
    const que = vt.filter((t) => t.status === 'queued').length;
    const paused = vt.filter((t) => t.status === 'paused').length;
    if (run) parts.push(`${run} 个在跑`);
    if (paused) parts.push(`${paused} 个暂停`);
    if (que) parts.push(`${que} 个排队`);
    if (S.view === 'done' || S.view === 'all') {
      const bytes = vt.filter((t) => t.status === 'done').reduce((s, t) => s + (t.total || t.downloaded || 0), 0);
      if (bytes > 0) parts.push(fmtSize(bytes));
    }
    $('#viewMeta').textContent = parts.join(' · ');

    const cfg = S.config || {};
    $('#sbLeft').textContent = `本地引擎 · dlkit ${S.info ? S.info.version : ''} · 端口 ${S.port}`;
    $('#sbSave').textContent = cfg.save_dir || '';
    $('#sbQueue').textContent = `队列 ${S.tasks.length} · 并行 ${cfg.max_concurrent ?? '-'}`;

    const tray = `下载中 ${run + paused} · 排队 ${que}`;
    if (tray !== lastTray) {
      lastTray = tray;
      try { window.lafeng.trayStatus(tray); } catch (_) { /* ignore */ }
    }
  }

  function setEngine(ok) {
    S.ok = ok;
    $('#engineDot').className = 'dot ' + (ok ? 'ok' : 'bad');
    $('#sbDot').className = 'dot ' + (ok ? 'ok' : 'bad');
    $('#engineText').textContent = ok ? '本地引擎在线' : '引擎离线 · 重连中…';
  }

  function renderAll(force = false) {
    updateChrome();
    renderList(force);
    window.__qn = { tasks: S.tasks, view: S.view, ok: S.ok, port: S.port };
  }

  /* ------------------------------------------------ polling */
  async function tick() {
    clearTimeout(pollTimer);
    try {
      const data = await api('GET', '/api/tasks');
      S.tasks = data.tasks || [];
      if (data.config) {
        S.config = Object.assign({}, S.config, {
          save_dir: data.config.save_dir || S.config.save_dir,
          max_concurrent: data.config.max_concurrent ?? S.config.max_concurrent,
          connections: data.config.connections ?? S.config.connections,
        });
      }
      setEngine(true);
    } catch (_) {
      setEngine(false);
    }
    renderAll();
    pollTimer = setTimeout(tick, S.ok ? 650 : 1400);
  }
  function refreshNow() { clearTimeout(pollTimer); tick(); }

  /* ------------------------------------------------ submit */
  async function submitUrls(text) {
    const clean = String(text || '').trim();
    if (!clean) return false;
    try {
      const res = await api('POST', '/api/tasks', { text: clean });
      toast(`已收下 ${(res.ids || []).length} 个任务，自动分流中`);
      refreshNow();
      return true;
    } catch (err) {
      toast(err.message, true, 3200);
      return false;
    }
  }

  /* ------------------------------------------------ settings */
  function buildSeg(el, values, current, fmt) {
    el.innerHTML = values.map((v) => `<button type="button" data-val="${v}" class="${v === current ? 'on' : ''}">${fmt ? fmt(v) : v}</button>`).join('');
  }

  function openSettings() {
    const cfg = S.config || {};
    let quality = 'best';
    if (cfg.audio_only) quality = 'audio';
    else if (String(cfg.video_format || '').includes('height<=')) quality = '1080';
    S.draft = {
      save_dir: cfg.save_dir || '',
      connections: Number(cfg.connections) || 16,
      max_concurrent: Number(cfg.max_concurrent) || 3,
      mirror: !!cfg.hf_mirror,
      quality,
    };

    const conns = [4, 8, 16];
    if (!conns.includes(S.draft.connections)) conns.push(S.draft.connections);
    conns.sort((a, b) => a - b);
    buildSeg($('#setConn'), conns, S.draft.connections);

    const concs = [1, 2, 3, 5];
    if (!concs.includes(S.draft.max_concurrent)) concs.push(S.draft.max_concurrent);
    concs.sort((a, b) => a - b);
    buildSeg($('#setConc'), concs, S.draft.max_concurrent);

    buildSeg($('#setQuality'), ['best', '1080', 'audio'], S.draft.quality, (v) => QUALITY[v] || v);

    $('#setSaveDir').value = S.draft.save_dir;
    $('#setMirror').setAttribute('aria-checked', S.draft.mirror ? 'true' : 'false');
    $('#setNote').textContent = '';
    $('#settingsSave').disabled = false;
    $('#settingsMask').classList.remove('hidden');
  }
  function closeSettings() { $('#settingsMask').classList.add('hidden'); }

  async function saveSettings() {
    if (!S.draft) return;
    const d = S.draft;
    const patch = {
      save_dir: d.save_dir,
      connections: Number(d.connections),
      max_concurrent: Number(d.max_concurrent),
      hf_mirror: !!d.mirror,
      audio_only: d.quality === 'audio',
      video_format: d.quality === '1080' ? 'bv*[height<=1080]+ba/b' : 'bv*+ba/b',
    };
    const btn = $('#settingsSave');
    btn.disabled = true;
    $('#setNote').textContent = '正在重启引擎…';
    try {
      const res = await window.lafeng.saveConfig(patch);
      if (!res || !res.ok) {
        $('#setNote').textContent = '重启失败：' + ((res && (res.error || res.tail)) || '未知错误');
        btn.disabled = false;
        return;
      }
      S.port = res.port;
      S.config = Object.assign({}, S.config, res.config || {});
      closeSettings();
      toast('设置已保存，引擎已重启');
      refreshNow();
    } catch (err) {
      $('#setNote').textContent = '保存失败：' + err.message;
      btn.disabled = false;
    }
  }

  async function openDoctor() {
    $('#doctorOut').textContent = '正在体检，稍等…';
    $('#doctorMask').classList.remove('hidden');
    try {
      const out = await window.lafeng.doctor();
      $('#doctorOut').textContent = (out || '').trim() || '（没有输出）';
    } catch (err) {
      $('#doctorOut').textContent = '体检失败：' + err.message;
    }
  }
  function closeDoctor() { $('#doctorMask').classList.add('hidden'); }

  /* ------------------------------------------------ events */
  function bind() {
    $('#addForm').addEventListener('submit', async (e) => {
      e.preventDefault();
      const input = $('#urlInput');
      const btn = $('#addBtn');
      btn.disabled = true;
      const ok = await submitUrls(input.value);
      if (ok) input.value = '';
      btn.disabled = false;
      input.focus();
    });

    $('#multiBtn').addEventListener('click', () => {
      const wrap = $('#multiWrap');
      wrap.classList.toggle('hidden');
      if (!wrap.classList.contains('hidden')) $('#multiText').focus();
    });
    $('#multiCancel').addEventListener('click', () => $('#multiWrap').classList.add('hidden'));
    $('#multiSubmit').addEventListener('click', async () => {
      const ta = $('#multiText');
      const btn = $('#multiSubmit');
      btn.disabled = true;
      const ok = await submitUrls(ta.value);
      if (ok) { ta.value = ''; $('#multiWrap').classList.add('hidden'); }
      btn.disabled = false;
    });
    $('#multiText').addEventListener('keydown', (e) => {
      if ((e.metaKey || e.ctrlKey) && e.key === 'Enter') { e.preventDefault(); $('#multiSubmit').click(); }
    });

    $('#nav').addEventListener('click', (e) => {
      const item = e.target.closest('.nav-item');
      if (!item) return;
      S.view = item.dataset.view;
      document.querySelectorAll('.nav-item').forEach((el) => el.classList.toggle('active', el === item));
      renderAll(true);
      $('#scroll').scrollTop = 0;
    });

    $('#list').addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-act]');
      if (!btn) return;
      const id = btn.dataset.id;
      const act = btn.dataset.act;
      if (act === 'open') {
        const t = S.tasks.find((x) => String(x.id) === String(id));
        await window.lafeng.openPath(t && t.file_path ? t.file_path : '');
        return;
      }
      if (btn.tagName === 'BUTTON') btn.disabled = true;
      try {
        await api('POST', `/api/tasks/${id}/${act}`);
        refreshNow();
      } catch (err) {
        toast(err.message, true, 3000);
        if (btn.tagName === 'BUTTON') btn.disabled = false;
      }
    });

    $('#empty').addEventListener('click', (e) => {
      const chip = e.target.closest('[data-fill]');
      if (!chip) return;
      const input = $('#urlInput');
      input.value = chip.dataset.fill;
      input.focus();
    });

    $('#extBtn').addEventListener('click', async () => {
      const ok = await window.lafeng.revealExtension();
      if (ok) toast('已打开扩展文件夹：在浏览器扩展管理页「加载已解压的扩展程序」选它', false, 4200);
      else toast('没找到扩展目录：' + (S.info ? S.info.extDir : ''), true, 3600);
    });

    $('#settingsBtn').addEventListener('click', openSettings);
    $('#settingsClose').addEventListener('click', closeSettings);
    $('#settingsCancel').addEventListener('click', closeSettings);
    $('#settingsMask').addEventListener('click', (e) => { if (e.target === $('#settingsMask')) closeSettings(); });
    $('#settingsSave').addEventListener('click', saveSettings);
    $('#setChooseDir').addEventListener('click', async () => {
      const p = await window.lafeng.chooseDir();
      if (p && S.draft) { S.draft.save_dir = p; $('#setSaveDir').value = p; }
    });
    const segPick = (sel, key, after) => {
      $(sel).addEventListener('click', (e) => {
        const b = e.target.closest('button[data-val]');
        if (!b || !S.draft) return;
        S.draft[key] = b.dataset.val;
        $(sel).querySelectorAll('button').forEach((x) => x.classList.toggle('on', x === b));
        if (after) after(b.dataset.val);
      });
    };
    segPick('#setConn', 'connections', (v) => { S.draft.connections = Number(v); });
    segPick('#setConc', 'max_concurrent', (v) => { S.draft.max_concurrent = Number(v); });
    segPick('#setQuality', 'quality');
    $('#setMirror').addEventListener('click', () => {
      if (!S.draft) return;
      S.draft.mirror = !S.draft.mirror;
      $('#setMirror').setAttribute('aria-checked', S.draft.mirror ? 'true' : 'false');
    });

    $('#miniBtn').addEventListener('click', async () => {
      if (!window.lafeng.enterMini) { toast('当前版本不支持迷你窗'); return; }
      try { await window.lafeng.enterMini(); } catch (err) { toast('进入迷你窗失败：' + (err && err.message ? err.message : err), true); }
    });

    $('#doctorBtn').addEventListener('click', openDoctor);
    $('#doctorClose').addEventListener('click', closeDoctor);
    $('#doctorOk').addEventListener('click', closeDoctor);
    $('#doctorMask').addEventListener('click', (e) => { if (e.target === $('#doctorMask')) closeDoctor(); });

    document.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      if (!$('#settingsMask').classList.contains('hidden')) closeSettings();
      else if (!$('#doctorMask').classList.contains('hidden')) closeDoctor();
      else if (!$('#multiWrap').classList.contains('hidden')) $('#multiWrap').classList.add('hidden');
    });

    document.addEventListener('dragover', (e) => e.preventDefault());
    document.addEventListener('drop', (e) => {
      e.preventDefault();
      const text = (e.dataTransfer && e.dataTransfer.getData('text')) || '';
      if (!text.trim()) return;
      const input = $('#urlInput');
      input.value = text.trim().split(/\s+/)[0];
      input.focus();
    });

    window.addEventListener('focus', () => {
      if ($('#settingsMask').classList.contains('hidden') && $('#doctorMask').classList.contains('hidden') && $('#multiWrap').classList.contains('hidden')) {
        $('#urlInput').focus();
      }
    });
  }

  async function init() {
    try {
      const info = await window.lafeng.info();
      S.info = info;
      S.port = info.port;
      S.config = Object.assign({}, info.config || {});
      const isMac = info.platform === 'darwin' || /Mac/i.test(navigator.platform);
      if (isMac) document.body.classList.add('darwin');
      if (info.platform === 'android') {
        S.mobile = true;
        document.body.classList.add('mobile');
        EMPTY.all = {
          icon: 'download', title: '还没有任务',
          sub: '粘贴 HTTP(S) 直链，回车即开工。<br>安卓精简版：多线程直链下载 · 断点续传。',
          suggests: [],
        };
      }
      document.documentElement.classList.add('shell-' + (info.shell || (window.__TAURI__ ? 'tauri' : 'electron')));
    } catch (err) {
      toast('初始化失败：' + err.message, true, 4000);
    }
    if (!window.lafeng.enterMini) $('#miniBtn').classList.add('hidden');
    bind();
    $('#urlInput').focus();
    tick();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
