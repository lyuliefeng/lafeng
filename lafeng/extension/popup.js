'use strict';

let currentTab = null;
let port = 18765;

const $ = (s) => document.querySelector(s);

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

let toastTimer = null;
function toast(msg, isError = false) {
  const el = $('#toast');
  el.textContent = msg;
  el.classList.toggle('err', !!isError);
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2200);
}

function renderConn(alive) {
  $('#conn').classList.toggle('on', !!alive);
  $('#conn').classList.toggle('off', !alive);
  $('#connText').textContent = alive ? '拉风已连接' : '拉风未运行';
}

function renderItems(items) {
  const list = $('#list');
  const empty = $('#empty');
  if (!items || !items.length) {
    list.innerHTML = '';
    empty.style.display = '';
    return;
  }
  empty.style.display = 'none';
  list.innerHTML = items.map((it, idx) => {
    const cls = it.type === 'DASH' ? 'dash' : (it.type === '音频' ? 'audio' : '');
    return `<div class="item">
      <span class="tag ${cls}">${esc(it.type)}</span>
      <span class="u" title="${esc(it.url)}">${esc(it.url)}</span>
      <button type="button" data-idx="${idx}">下载</button>
    </div>`;
  }).join('');
}

async function refresh() {
  if (!currentTab) return;
  const state = await chrome.runtime.sendMessage({ type: 'qn:state', tabId: currentTab.id });
  if (state && state.ok) {
    port = state.port;
    $('#port').value = port;
    renderConn(state.alive);
    renderItems(state.items);
    window.__items = state.items || [];
  }
}

async function download(urls, btn) {
  if (btn) btn.disabled = true;
  const res = await chrome.runtime.sendMessage({ type: 'qn:download', urls });
  if (res && res.ok) {
    toast(`已交给拉风（${(res.ids || []).length} 个任务）`);
  } else {
    toast((res && res.error) || '发送失败', true);
  }
  if (btn) btn.disabled = false;
}

(async function init() {
  const tabs = await chrome.tabs.query({ active: true, currentWindow: true });
  currentTab = tabs[0] || null;
  if (currentTab) {
    $('#pageUrl').textContent = currentTab.url || '—';
    if (!/^https?:/i.test(currentTab.url || '')) {
      $('#pageBtn').disabled = true;
      $('#pageBtn').textContent = '当前页面不支持';
    }
  }
  await refresh();
  const ping = await chrome.runtime.sendMessage({ type: 'qn:ping' });
  if (ping && ping.ok) {
    renderConn(ping.alive);
    if (!ping.alive) port = ping.port;
    if (ping.alive) $('#port').value = ping.port;
  }
})();

$('#pageBtn').addEventListener('click', (e) => {
  if (!currentTab || !currentTab.url) return;
  download([currentTab.url], e.currentTarget);
});

$('#list').addEventListener('click', (e) => {
  const btn = e.target.closest('button[data-idx]');
  if (!btn) return;
  const it = (window.__items || [])[Number(btn.dataset.idx)];
  if (it) download([it.url], btn);
});

$('#clearBtn').addEventListener('click', async () => {
  if (!currentTab) return;
  await chrome.runtime.sendMessage({ type: 'qn:clear', tabId: currentTab.id });
  refresh();
});

$('#savePort').addEventListener('click', async () => {
  const val = Number($('#port').value);
  if (!val || val < 1 || val > 65535) { toast('端口不对', true); return; }
  await chrome.runtime.sendMessage({ type: 'qn:setPort', port: val });
  port = val;
  const ping = await chrome.runtime.sendMessage({ type: 'qn:ping' });
  renderConn(ping && ping.alive);
  toast(ping && ping.alive ? `已保存，${val} 端口连着拉风` : `已保存端口 ${val}`);
});

setInterval(async () => {
  const ping = await chrome.runtime.sendMessage({ type: 'qn:ping' });
  if (ping && ping.ok) renderConn(ping.alive);
}, 2500);
