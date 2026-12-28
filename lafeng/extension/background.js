'use strict';

/**
 * 拉风嗅探扩展 · service worker
 * - webRequest 监听页面请求里的媒体流（m3u8 / mpd / mp4 / webm / mov / flv / mkv）
 * - 按标签页缓存（chrome.storage.session）
 * - 接收弹窗与页面悬浮按钮的下载请求，POST 给本机拉风后端
 */

const DEFAULT_PORT = 18765;
const MEDIA_RE = /\.(m3u8|mpd|mp4|webm|mov|m4v|mkv|flv|mp3)(\?|#|$)/i;
const MAX_ITEMS = 24;

function mediaType(url) {
  const m = url.split(/[?#]/)[0].match(/\.([a-z0-9]+)$/i);
  const ext = (m ? m[1] : '').toLowerCase();
  if (ext === 'm3u8') return 'HLS';
  if (ext === 'mpd') return 'DASH';
  if (ext === 'mp4' || ext === 'webm' || ext === 'mov' || ext === 'm4v' || ext === 'mkv' || ext === 'flv') return 'MP4';
  if (ext === 'mp3') return '音频';
  return '媒体';
}

function tabKey(tabId) {
  return 'tab:' + tabId;
}

async function getItems(tabId) {
  const key = tabKey(tabId);
  const data = await chrome.storage.session.get(key);
  return (data[key] && data[key].items) || [];
}

async function setItems(tabId, items) {
  const key = tabKey(tabId);
  if (!items.length) await chrome.storage.session.remove(key);
  else await chrome.storage.session.set({ [key]: { items, ts: Date.now() } });
  try {
    await chrome.action.setBadgeText({ tabId, text: items.length ? String(items.length) : '' });
    await chrome.action.setBadgeBackgroundColor({ tabId, color: '#0e736b' });
  } catch (_) { /* 标签页可能已关闭 */ }
  try {
    await chrome.tabs.sendMessage(tabId, { type: 'qn:media', count: items.length });
  } catch (_) { /* 页面可能没有 content script */ }
}

async function clearTab(tabId) {
  await setItems(tabId, []);
}

/* ---------------- 嗅探 ---------------- */
chrome.webRequest.onBeforeRequest.addListener(
  async (details) => {
    if (details.tabId < 0) return;
    const url = details.url || '';
    if (!/^https?:/i.test(url)) return;
    if (!MEDIA_RE.test(url)) return;
    // HLS 分片 .ts 不展示
    if (/\.ts(\?|#|$)/i.test(url)) return;
    const items = await getItems(details.tabId);
    if (items.some((it) => it.url === url)) return;
    items.unshift({ url, type: mediaType(url), ts: Date.now() });
    if (items.length > MAX_ITEMS) items.length = MAX_ITEMS;
    await setItems(details.tabId, items);
  },
  { urls: ['http://*/*', 'https://*/*'], types: ['media', 'xmlhttprequest', 'other', 'object'] }
);

chrome.tabs.onUpdated.addListener((tabId, changeInfo) => {
  if (changeInfo.status === 'loading' || changeInfo.url) clearTab(tabId);
});
chrome.tabs.onRemoved.addListener((tabId) => clearTab(tabId).catch(() => {}));

/* ---------------- 与前端通信 ---------------- */
async function getPort() {
  const data = await chrome.storage.local.get('port');
  const p = Number(data.port);
  return p > 0 && p < 65536 ? p : DEFAULT_PORT;
}

async function postToLafeng(urls) {
  const port = await getPort();
  try {
    const res = await fetch(`http://127.0.0.1:${port}/api/tasks`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: urls.join('\n') }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) return { ok: false, error: data.error || `HTTP ${res.status}` };
    return { ok: true, ids: data.ids || [] };
  } catch (err) {
    return { ok: false, error: '连不上拉风：' + (err && err.message ? err.message : 'network') };
  }
}

async function ping() {
  const port = await getPort();
  try {
    const res = await fetch(`http://127.0.0.1:${port}/api/health`, { cache: 'no-store' });
    return res.ok;
  } catch (_) {
    return false;
  }
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  const type = msg && msg.type;
  (async () => {
    try {
      if (type === 'qn:state') {
        const items = await getItems(msg.tabId);
        sendResponse({ ok: true, items, port: await getPort(), alive: await ping() });
      } else if (type === 'qn:download') {
        if (!msg.urls || !msg.urls.length) return sendResponse({ ok: false, error: '没有可下载的链接' });
        sendResponse(await postToLafeng(msg.urls));
      } else if (type === 'qn:ping') {
        sendResponse({ ok: true, alive: await ping(), port: await getPort() });
      } else if (type === 'qn:clear') {
        await clearTab(msg.tabId);
        sendResponse({ ok: true });
      } else if (type === 'qn:setPort') {
        await chrome.storage.local.set({ port: Number(msg.port) || DEFAULT_PORT });
        sendResponse({ ok: true });
      } else {
        sendResponse({ ok: false, error: 'unknown message' });
      }
    } catch (err) {
      sendResponse({ ok: false, error: String(err && err.message ? err.message : err) });
    }
  })();
  return true;
});
