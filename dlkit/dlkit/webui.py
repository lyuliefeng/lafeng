"""本地面板：标准库 http.server + 一页内嵌 HTML（不依赖任何外部 CDN / 前端构建）。

接口：
  GET  /                  面板页面
  GET  /api/health        存活探针
  GET  /api/tasks         任务列表 + 关键配置
  POST /api/tasks         {"text": "一行一个链接"} 或 {"urls": [...]}
  POST /api/tasks/<id>/<cancel|pause|resume|retry|delete>
"""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from . import __version__, tasks

TASK_ACTION = re.compile(r"^/api/tasks/(\d+)/(cancel|pause|resume|retry|delete)$")
MAX_BODY = 1_000_000

ACTION_HINT = {
    "cancel": "任务已经结束，无需取消",
    "pause": "只有直链任务在下载中才能暂停",
    "resume": "任务当前不在暂停状态",
    "retry": "只有已结束（完成/失败/取消）的任务能重试",
    "delete": "只能删除已结束的任务；进行中的先取消，等状态落定再删",
}

INDEX_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>dlkit · 个人下载台</title>
<style>
:root{
  --paper:#f5f0e4; --card:#fbf8f1; --ink:#2a2520; --muted:#8a7f70; --line:#e3d9c7;
  --accent:#b2472e; --accent-ink:#fff8f2;
  --green:#2f6f5e; --amber:#9a7222; --red:#b33a2f;
}
*{box-sizing:border-box}
html{background:var(--paper)}
body{
  margin:0;color:var(--ink);line-height:1.55;-webkit-font-smoothing:antialiased;
  font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Hiragino Sans GB","Microsoft YaHei",sans-serif;
  background:
    radial-gradient(900px 420px at 12% -8%, #fdfaf3 0%, rgba(253,250,243,0) 70%),
    repeating-linear-gradient(0deg, rgba(90,70,40,0) 0 31px, rgba(90,70,40,.035) 31px 32px),
    var(--paper);
  min-height:100vh;
}
.wrap{max-width:860px;margin:0 auto;padding:42px 22px 64px}
header{display:flex;justify-content:space-between;align-items:flex-end;gap:16px;margin-bottom:24px}
h1{font-family:"Songti SC","Noto Serif SC",Georgia,serif;font-size:36px;margin:0;letter-spacing:.5px;font-weight:700;line-height:1.1}
h1 .dot{color:var(--accent)}
.sub{margin:6px 0 0;color:var(--muted);font-size:13px}
.stats{font-size:13px;color:var(--muted);text-align:right;white-space:nowrap;padding-bottom:4px;font-variant-numeric:tabular-nums}
.composer{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:14px 16px 12px;margin-bottom:26px;
  box-shadow:0 1px 0 rgba(255,255,255,.6) inset, 0 18px 34px -26px rgba(70,50,25,.55)}
textarea{width:100%;border:0;outline:0;background:transparent;resize:vertical;min-height:74px;font-size:14.5px;color:var(--ink);font-family:inherit;line-height:1.6}
textarea::placeholder{color:#b5a996}
.composer-foot{display:flex;justify-content:space-between;align-items:center;border-top:1px dashed var(--line);padding-top:10px;margin-top:6px}
.hint{font-size:12px;color:var(--muted)}
.btn{border:1px solid var(--line);background:var(--card);color:var(--ink);padding:5px 12px;border-radius:999px;font-size:12.5px;cursor:pointer;transition:transform .12s,border-color .12s,background .12s;font-family:inherit}
.btn:hover{border-color:#cfc2ab;transform:translateY(-1px)}
.btn:active{transform:none}
.btn.primary{background:var(--accent);border-color:var(--accent);color:var(--accent-ink);padding:8px 20px;font-size:13.5px;font-weight:600;letter-spacing:.3px}
.btn.primary:hover{background:#9f3e28;border-color:#9f3e28}
.btn.primary:disabled{opacity:.55;cursor:default;transform:none}
.task{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:13px 16px 11px;margin-bottom:10px}
.task-head{display:flex;justify-content:space-between;align-items:baseline;gap:12px}
.task-title{font-weight:600;font-size:14.5px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;min-width:0}
.task-id{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;color:var(--muted);font-size:11.5px;margin-right:7px;font-weight:400}
.chip{font-size:11.5px;padding:2px 10px;border-radius:999px;white-space:nowrap;border:1px solid transparent;flex:none}
.chip.queued{background:#efe8da;color:#7a6c57}
.chip.running{background:#e2efe9;color:var(--green);border-color:#c6e0d5}
.chip.paused{background:#f6ecd6;color:var(--amber)}
.chip.done{background:#e6eedc;color:#4d6b34}
.chip.failed{background:#f7e1da;color:var(--red)}
.chip.canceled{background:#eee9e0;color:#8d8375}
.task-url{font-size:12px;color:var(--muted);overflow:hidden;text-overflow:ellipsis;white-space:nowrap;margin-top:1px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
.bar{height:6px;background:#ece3d3;border-radius:999px;overflow:hidden;margin:10px 0 8px}
.bar > i{display:block;height:100%;width:0;border-radius:999px;background:linear-gradient(90deg,#c8613f,#b2472e);transition:width .45s ease}
.bar.done > i{background:#6d9351}
.bar.failed > i{background:#c0705f}
.bar.canceled > i{background:#c9bfae}
.bar.indet > i{width:32%;animation:indet 1.25s ease-in-out infinite}
@keyframes indet{0%{margin-left:-32%}100%{margin-left:100%}}
.task-meta{display:flex;justify-content:space-between;align-items:center;gap:10px;font-size:12px;color:var(--muted);min-height:26px}
.task-meta .nums{font-variant-numeric:tabular-nums;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.task-actions{display:flex;gap:6px;flex:none}
.task-err{font-size:12px;color:var(--red);margin-top:6px;word-break:break-all;background:#f9ece7;border-radius:8px;padding:5px 9px}
.empty{color:var(--muted);text-align:center;padding:40px 0 34px;font-size:13.5px;border:1px dashed var(--line);border-radius:12px;background:rgba(251,248,241,.5)}
footer{color:var(--muted);font-size:12px;text-align:center;margin-top:36px;line-height:1.8}
code{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;background:#ece4d4;padding:1px 5px;border-radius:5px;font-size:11.5px}
@media (max-width:560px){
  header{flex-direction:column;align-items:flex-start;gap:6px}
  .stats{text-align:left}
  .task-meta{flex-direction:column;align-items:flex-start}
}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>dlkit<span class="dot">。</span></h1>
      <p class="sub">aria2c 多线程 · yt-dlp 视频 · hf 大模型 · ffmpeg 合并</p>
    </div>
    <div class="stats" id="stat">连接中…</div>
  </header>

  <section class="composer">
    <textarea id="input" rows="3" placeholder="粘贴链接，一行一个 —— 视频页 / 直链 / m3u8 / HuggingFace 仓库都能认"></textarea>
    <div class="composer-foot">
      <span class="hint">⌘ + Enter 提交</span>
      <button id="addBtn" class="btn primary">收下任务</button>
    </div>
  </section>

  <section id="list" class="list"></section>

  <footer>
    任务队列存于 <code>~/.dlkit/tasks.db</code>，关掉本页进程仍在后台跑<br>
    CLI：<code>dl add</code> · <code>dl list</code> · <code>dl open</code> · <code>dl doctor</code>
  </footer>
</div>

<script>
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const STATUS = {queued:'排队中', running:'下载中', paused:'已暂停', done:'已完成', failed:'失败', canceled:'已取消'};
const KIND = {direct:'直链', video:'视频', stream:'流媒体', hf:'HuggingFace'};

function fmtSize(n){
  if(!n || n < 0) return '';
  const u = ['B','KB','MB','GB','TB'];
  let x = n, i = 0;
  while(x >= 1024 && i < u.length - 1){ x /= 1024; i++; }
  return (i === 0 ? x.toFixed(0) : x.toFixed(x >= 100 ? 0 : 1)) + ' ' + u[i];
}
function fmtSpeed(n){ return n > 0 ? fmtSize(n) + '/s' : ''; }
function fmtEta(s){
  if(!s || s < 0) return '';
  s = Math.round(s);
  const m = Math.floor(s / 60), h = Math.floor(m / 60);
  return h > 0 ? h + ':' + String(m % 60).padStart(2,'0') + ':' + String(s % 60).padStart(2,'0')
               : m + ':' + String(s % 60).padStart(2,'0');
}

function actionsOf(t){
  const list = [];
  if(t.status === 'queued') list.push(['cancel','取消']);
  if(t.status === 'running'){
    if(t.kind === 'direct') list.push(['pause','暂停']);
    list.push(['cancel','取消']);
  }
  if(t.status === 'paused') list.push(['resume','继续'], ['cancel','取消']);
  if(['done','failed','canceled'].includes(t.status)) list.push(['retry','重试'], ['delete','删除']);
  return list.map(([a, label]) => '<button class="btn" data-id="' + t.id + '" data-action="' + a + '">' + label + '</button>').join('');
}

function card(t){
  const pct = Math.round((t.progress || 0) * 100);
  const indet = t.status === 'running' && t.kind !== 'direct' && !t.total && (t.progress || 0) === 0;
  const bits = [];
  if(t.status === 'running' && !indet) bits.push(pct + '%');
  if(t.speed > 0) bits.push(fmtSpeed(t.speed));
  if(t.eta > 0 && t.status === 'running') bits.push('剩 ' + fmtEta(t.eta));
  if(t.total > 0 && t.status === 'running') bits.push(fmtSize(t.downloaded) + ' / ' + fmtSize(t.total));
  if(t.status === 'done' && t.file_path) bits.push('→ ' + t.file_path);
  if(t.status === 'failed' && !t.error) bits.push('无详细信息');
  if(t.status === 'queued') bits.push('等待派发');
  if(t.status === 'running' && !bits.length) bits.push('准备中…');
  const barClass = ['done','failed','canceled'].includes(t.status) ? t.status : '';
  return '<article class="task">'
    + '<div class="task-head"><div class="task-title"><span class="task-id">#' + t.id + '</span>' + esc(t.title || t.url) + '</div>'
    + '<span class="chip ' + t.status + '">' + (STATUS[t.status] || t.status) + '</span></div>'
    + '<div class="task-url" title="' + esc(t.url) + '">' + esc(KIND[t.kind] || t.kind) + ' · ' + esc(t.url) + '</div>'
    + '<div class="bar ' + barClass + (indet ? ' indet' : '') + '"><i style="width:' + (indet ? 32 : pct) + '%"></i></div>'
    + '<div class="task-meta"><span class="nums">' + esc(bits.join(' · ')) + '</span>'
    + '<span class="task-actions">' + actionsOf(t) + '</span></div>'
    + (t.error ? '<div class="task-err">' + esc(t.error) + '</div>' : '')
    + '</article>';
}

async function refresh(){
  try{
    const res = await fetch('/api/tasks', {cache: 'no-store'});
    const data = await res.json();
    const list = data.tasks || [];
    const running = list.filter(t => t.status === 'running' || t.status === 'paused').length;
    const queued = list.filter(t => t.status === 'queued').length;
    $('#stat').textContent = list.length ? ('进行中 ' + running + ' · 排队 ' + queued + ' · 共 ' + list.length) : '队列空闲';
    $('#list').innerHTML = list.length
      ? list.map(card).join('')
      : '<div class="empty">还没有任务。把链接丢进上面的框里。</div>';
  }catch(e){
    $('#stat').textContent = '面板进程未连接';
  }
  setTimeout(refresh, 900);
}

async function add(){
  const text = $('#input').value.trim();
  if(!text) return;
  const btn = $('#addBtn');
  btn.disabled = true;
  try{
    const res = await fetch('/api/tasks', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({text})
    });
    const data = await res.json();
    if(!res.ok){ alert(data.error || '提交失败'); return; }
    $('#input').value = '';
  }catch(e){
    alert('提交失败：' + e);
  }finally{
    btn.disabled = false;
    refresh();
  }
}

$('#addBtn').addEventListener('click', add);
$('#input').addEventListener('keydown', (e) => {
  if((e.metaKey || e.ctrlKey) && e.key === 'Enter'){ e.preventDefault(); add(); }
});
$('#list').addEventListener('click', async (e) => {
  const btn = e.target.closest('button[data-action]');
  if(!btn) return;
  btn.disabled = true;
  try{
    const res = await fetch('/api/tasks/' + btn.dataset.id + '/' + btn.dataset.action, {method:'POST'});
    const data = await res.json().catch(() => ({}));
    if(!res.ok){ alert(data.error || '操作失败'); btn.disabled = false; }
  }catch(err){
    alert('操作失败：' + err);
    btn.disabled = false;
  }
  refresh();
});

refresh();
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "dlkit/" + __version__
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # 面板自己不打访问日志
        pass

    # ---- helpers
    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _error(self, msg: str, code: int = 400) -> None:
        self._json({"error": msg}, code)

    def _body_json(self) -> dict:
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return {}
        if length <= 0 or length > MAX_BODY:
            return {}
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    @property
    def cfg(self):
        return self.server.cfg  # type: ignore[attr-defined]

    # ---- GET
    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send(200, INDEX_HTML.encode("utf-8"), "text/html; charset=utf-8")
            return
        if path == "/api/health":
            self._json({"ok": True, "version": __version__})
            return
        if path == "/api/tasks":
            cfg = self.cfg
            rows = tasks.list_tasks(str(cfg.db_path), limit=200)
            self._json({
                "tasks": rows,
                "config": {
                    "save_dir": str(cfg.save_path),
                    "max_concurrent": cfg.max_concurrent,
                    "connections": cfg.connections,
                },
            })
            return
        self._error("not found", 404)

    # ---- POST
    def do_POST(self):
        path = urlparse(self.path).path
        db = str(self.cfg.db_path)

        if path == "/api/shutdown":
            self._json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
            return

        if path == "/api/tasks":
            body = self._body_json()
            urls = body.get("urls")
            if isinstance(urls, list):
                lines = [str(u) for u in urls]
            elif isinstance(urls, str):
                lines = urls.splitlines()
            else:
                lines = str(body.get("text") or "").splitlines()
            urls = [l.strip() for l in lines if l.strip()]
            if not urls:
                self._error("没有可提交的链接")
                return
            try:
                ids = tasks.add_urls(db, urls)
            except ValueError as e:
                self._error(f"链接无法识别：{e}")
                return
            self._json({"ids": ids}, 201)
            return

        m = TASK_ACTION.match(path)
        if m:
            tid, action = int(m.group(1)), m.group(2)
            fn = {
                "cancel": tasks.request_cancel,
                "pause": tasks.request_pause,
                "resume": tasks.request_resume,
                "retry": tasks.request_retry,
                "delete": tasks.request_delete,
            }[action]
            if not fn(db, tid):
                self._error(ACTION_HINT.get(action, "当前状态不允许此操作"), 409)
                return
            self._json({"ok": True})
            return

        self._error("not found", 404)


class PanelServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr, cfg):
        self.cfg = cfg
        super().__init__(addr, Handler)


def make_server(cfg) -> PanelServer:
    return PanelServer((cfg.web_host, int(cfg.web_port)), cfg)
