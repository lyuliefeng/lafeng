'use strict';

/**
 * 拉风嗅探扩展 · 页面悬浮按钮
 * 页面里有 <video> 或后台嗅到媒体流时，右下角出现「拉风下载」按钮，点击即把当前页链接交给拉风。
 */

(() => {
  const HOST_ID = 'lafeng-sniff-host';
  let mediaCount = 0;
  let toastTimer = null;

  function hasVideo() {
    return !!document.querySelector('video, audio');
  }

  function ensureHost() {
    let host = document.getElementById(HOST_ID);
    if (host) return host.shadowRoot;
    host = document.createElement('div');
    host.id = HOST_ID;
    host.style.cssText = 'all: initial; position: fixed; right: 22px; bottom: 92px; z-index: 2147483646; font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Microsoft YaHei", sans-serif;';
    const root = host.attachShadow({ mode: 'open' });
    root.innerHTML = `
      <style>
        :host { all: initial; }
        .wrap { display: flex; flex-direction: column; align-items: flex-end; gap: 8px; }
        button {
          display: inline-flex; align-items: center; gap: 8px;
          border: 1px solid rgba(255, 255, 255, .16); cursor: pointer;
          background: linear-gradient(135deg, #127d74 0%, #0a5852 100%);
          color: #fdfbf6; font-size: 13px; font-weight: 600; letter-spacing: .5px;
          padding: 9px 15px 9px 12px; border-radius: 999px;
          box-shadow: 0 10px 24px -10px rgba(6, 50, 46, .75), 0 1px 0 rgba(255, 255, 255, .25) inset;
          font-family: inherit; transition: transform .12s ease, box-shadow .12s ease, opacity .2s ease;
        }
        button:hover { transform: translateY(-1px); box-shadow: 0 14px 28px -12px rgba(6, 50, 46, .85), 0 1px 0 rgba(255, 255, 255, .25) inset; }
        button:active { transform: translateY(0); }
        button.busy { opacity: .68; cursor: default; }
        svg { width: 15px; height: 15px; flex: none; }
        .note {
          background: #26221c; color: #fbf7ef; font-size: 11.5px; padding: 5px 10px;
          border-radius: 8px; max-width: 230px; line-height: 1.5; box-shadow: 0 8px 20px -10px rgba(0,0,0,.5);
          opacity: 0; transform: translateY(4px); transition: opacity .18s ease, transform .18s ease; pointer-events: none;
        }
        .note.show { opacity: 1; transform: none; }
        .note.err { background: #8f3227; }
        .count { background: rgba(255,255,255,.2); border-radius: 999px; padding: 0 6px; font-size: 11px; font-weight: 500; }
      </style>
      <div class="wrap">
        <div class="note" id="note"></div>
        <button id="btn" type="button" title="把当前页交给拉风下载">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3v12"/><path d="M7 11l5 5 5-5"/><path d="M4 20h16"/></svg>
          <span id="label">拉风下载</span>
          <span class="count" id="count" style="display:none"></span>
        </button>
      </div>`;
    root.getElementById('btn').addEventListener('click', onClick);
    (document.documentElement || document.body).appendChild(host);
    return root;
  }

  function showNote(text, err = false) {
    const root = ensureHost();
    const note = root.getElementById('note');
    note.textContent = text;
    note.classList.toggle('err', err);
    note.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => note.classList.remove('show'), 2600);
  }

  async function onClick() {
    const root = ensureHost();
    const btn = root.getElementById('btn');
    if (btn.classList.contains('busy')) return;
    btn.classList.add('busy');
    try {
      const res = await chrome.runtime.sendMessage({ type: 'qn:download', urls: [location.href] });
      if (res && res.ok) showNote('已交给拉风，去「拉风」看进度');
      else showNote('没送到：' + ((res && res.error) || '拉风没开？'), true);
    } catch (err) {
      showNote('连不上扩展后台，刷新页面再试', true);
    }
    btn.classList.remove('busy');
  }

  function sync() {
    const show = location.protocol.startsWith('http') && (hasVideo() || mediaCount > 0);
    const host = document.getElementById(HOST_ID);
    if (!show) {
      if (host) host.remove();
      return;
    }
    const root = ensureHost();
    const badge = root.getElementById('count');
    if (mediaCount > 0) {
      badge.style.display = '';
      badge.textContent = '流 ' + mediaCount;
    } else {
      badge.style.display = 'none';
    }
  }

  chrome.runtime.onMessage.addListener((msg) => {
    if (msg && msg.type === 'qn:media') {
      mediaCount = Number(msg.count) || 0;
      sync();
    }
  });

  // 首屏可能还在加载视频元素；轻量轮询兜底
  let ticks = 0;
  const timer = setInterval(() => {
    sync();
    ticks += 1;
    if (ticks > 20) clearInterval(timer); // 约 40 秒后停掉首屏轮询，后续靠消息触发
  }, 2000);

  // 动态插入 <video> 的 SPA 站点：观察 DOM（节流）
  let pending = false;
  const mo = new MutationObserver(() => {
    if (pending) return;
    pending = true;
    setTimeout(() => { pending = false; sync(); }, 600);
  });
  try { mo.observe(document.documentElement, { childList: true, subtree: true }); } catch (_) { /* ignore */ }

  sync();
})();
