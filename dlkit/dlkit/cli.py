"""命令行入口：dl <命令>。"""

from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
import unicodedata
import urllib.request
import webbrowser

from . import __version__, daemon, engines, router, tasks
from . import config as cfgmod

STATUS_LABEL = {
    "queued": "排队中", "running": "下载中", "paused": "已暂停",
    "done": "已完成", "failed": "失败", "canceled": "已取消",
}
KIND_LABEL = {"direct": "直链", "video": "视频", "stream": "流媒体", "hf": "HuggingFace"}

HINTS = {"aria2c": "brew install aria2", "yt-dlp": "brew install yt-dlp", "hf": "pip install -U huggingface_hub", "ffmpeg": "brew install ffmpeg"}


def _w(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def _pad(s: str, width: int) -> str:
    return s + " " * max(0, width - _w(s))


def _fmt_size(n) -> str:
    if not n or n <= 0:
        return "-"
    units = ["B", "KB", "MB", "GB", "TB"]
    x, i = float(n), 0
    while x >= 1024 and i < len(units) - 1:
        x /= 1024
        i += 1
    return (f"{x:.0f}" if i == 0 else f"{x:.1f}") + " " + units[i]


def _fmt_eta(sec) -> str:
    if not sec or sec <= 0:
        return "-"
    sec = int(sec)
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


# ------------------------------------------------------------------ doctor

def cmd_doctor(cfg) -> int:
    print(f"dlkit {__version__} · 引擎体检\n")
    ok_all = True
    for name, args in (("aria2c", ["--version"]), ("yt-dlp", ["--version"]), ("ffmpeg", ["-version"]), ("hf", ["--version"])):
        path = engines.find_tool(name, cfg)
        if path:
            print(f"  ✓ {_pad(name, 8)} {_pad(engines.tool_version(path, args), 30)} {path}")
        else:
            ok_all = False
            flag = "" if name == "ffmpeg" else "  ← 缺失，装法：" + HINTS[name]
            print(f"  ✗ {_pad(name, 8)} 未找到{flag}")
    print("\n配置")
    print(f"  数据目录  {cfgmod.home()}")
    try:
        cfg.ensure_dirs()
    except Exception:
        pass
    print(f"  保存目录  {cfg.save_path}  {'（可写）' if os.access(str(cfg.save_path), os.W_OK) else '（不可写！）'}")
    print(f"  分段连接  {cfg.connections}（单服务器 aria2 上限 16）   并行任务 {cfg.max_concurrent}")
    alive = daemon.probe(cfg)
    print(f"  Web 面板  http://{cfg.web_host}:{cfg.web_port}  守护进程：{'运行中' if alive else '未启动'}")
    rows = tasks.list_tasks(str(cfg.db_path), limit=500)
    cnt: dict[str, int] = {}
    for r in rows:
        cnt[r["status"]] = cnt.get(r["status"], 0) + 1
    summary = "  ".join(f"{STATUS_LABEL.get(k, k)} {v}" for k, v in sorted(cnt.items())) or "暂无任务"
    print(f"  任务队列  {summary}")
    if not ok_all:
        print("\n有引擎缺失，缺失项对应的任务类型会在入库后直接标记失败；补装后重启 dl serve 即可。")
    return 0 if ok_all else 1


# ------------------------------------------------------------------ route

def cmd_route(cfg, urls: list[str]) -> int:
    for u in urls:
        try:
            r = router.classify(u)
        except ValueError as e:
            print(f"✗ {u}\n    {e}")
            continue
        print(f"→ [{r.kind}] {router.display_name(r)}\n    理由：{r.reason}\n    地址：{r.url}")
        if r.meta:
            print(f"    参数：{r.meta}")
    return 0


# ------------------------------------------------------------------ get (一次性前台下载)

def cmd_get(cfg, urls: list[str]) -> int:
    cfg.ensure_dirs()
    rc = 0
    for u in urls:
        try:
            r = router.classify(u)
        except ValueError as e:
            print(f"✗ 跳过 {u}: {e}", file=sys.stderr)
            rc = 1
            continue
        print(f"\n== [{KIND_LABEL.get(r.kind, r.kind)}] {router.display_name(r)}\n   {r.reason}")
        try:
            if r.kind == "direct":
                code = subprocess.call(engines.aria2_foreground_cmd(cfg, r.url))
            elif r.kind in ("video", "stream"):
                code = subprocess.call(engines.ytdlp_foreground_cmd(cfg, r.url), env=engines.ytdlp_env(cfg))
            else:  # hf
                hf = engines.require_tool("hf", cfg, HINTS["hf"])
                cmd, _local = engines.hf_task_cmd(cfg, r.meta)
                code = subprocess.call(cmd, env=engines.hf_env(cfg, hf))
        except engines.MissingTool as e:
            print(f"✗ {e}", file=sys.stderr)
            return 1
        if code != 0:
            rc = code
            print(f"✗ 下载失败（退出码 {code}）", file=sys.stderr)
    return rc


# ------------------------------------------------------------------ add / list

def cmd_add(cfg, urls: list[str]) -> int:
    try:
        ids = tasks.add_urls(str(cfg.db_path), urls)
    except ValueError as e:
        print(f"✗ {e}", file=sys.stderr)
        return 1
    if not ids:
        print("没有可提交的链接")
        return 1
    rows = {r["id"]: r for r in tasks.list_tasks(str(cfg.db_path), limit=500)}
    for tid in ids:
        r = rows[tid]
        print(f"  #{tid} [{KIND_LABEL.get(r['kind'], r['kind'])}] {r['title']}")
    if daemon.ensure_running(cfg):
        print(f"\n已入队 {len(ids)} 个任务，守护进程在跑：dl list 看进度 · dl open 开面板")
        return 0
    print("\n任务已入库，但守护进程没起来。手动跑 `dl serve` 看报错（日志 ~/.dlkit/logs/daemon.log）", file=sys.stderr)
    return 1


def cmd_list(cfg, _args) -> int:
    rows = tasks.list_tasks(str(cfg.db_path), limit=60)
    if not rows:
        print("队列是空的。用 `dl add <链接>` 或 `dl get <链接>` 开始。")
        return 0
    print(f"{_pad('ID', 5)}{_pad('状态', 10)}{_pad('进度', 9)}{_pad('速度', 12)}{_pad('进度条', 14)}标题")
    for r in reversed(rows):
        pct = f"{int((r['progress'] or 0) * 100)}%"
        speed = f"{_fmt_size(r['speed'])}/s" if r["speed"] else "-"
        filled = int((r["progress"] or 0) * 10)
        bar = "█" * filled + "░" * (10 - filled) if r["status"] == "running" else ""
        title = r["title"] or r["url"]
        title = title[:34] + "…" if _w(title) > 68 else title
        print(f"{_pad(str(r['id']), 5)}{_pad(STATUS_LABEL.get(r['status'], r['status']), 10)}{_pad(pct, 9)}{_pad(speed, 12)}{_pad(bar, 14)}{title}")
        if r["status"] == "failed" and r["error"]:
            print(f"      ↳ {r['error'][:100]}")
        if r["status"] == "done" and r["file_path"]:
            print(f"      ↳ {r['file_path']}")
    return 0


# ------------------------------------------------------------------ 任务操作

def _apply(cfg, tids: list[str], fn, verb: str) -> int:
    rc = 0
    for raw in tids:
        try:
            tid = int(raw)
        except ValueError:
            print(f"✗ 不是任务编号: {raw}", file=sys.stderr)
            rc = 1
            continue
        row = tasks.get(str(cfg.db_path), tid)
        if not row:
            print(f"✗ #{tid} 不存在", file=sys.stderr)
            rc = 1
            continue
        if fn(str(cfg.db_path), tid):
            print(f"✓ #{tid} 已{verb}  {row['title'] or row['url']}")
        else:
            print(f"✗ #{tid} 当前是「{STATUS_LABEL.get(row['status'], row['status'])}」，不能{verb}", file=sys.stderr)
            rc = 1
    return rc


# ------------------------------------------------------------------ serve / open

def cmd_serve(cfg, args) -> int:
    if args.port:
        cfg.web_port = int(args.port)
    d = daemon.Daemon(cfg)

    def _on_term(_signum, _frame):
        raise KeyboardInterrupt

    try:
        signal.signal(signal.SIGTERM, _on_term)  # kill / 关机时也走优雅退出，别留孤儿 aria2c
    except Exception:
        pass

    def ready():
        print("dlkit 守护进程已启动")
        print(f"  面板    http://{cfg.web_host}:{cfg.web_port}")
        print(f"  保存    {cfg.save_path}")
        print(f"  队列    {cfg.db_path}")
        print("  Ctrl+C 停止；未完成任务下次 `dl serve` 自动续跑\n")

    try:
        d.run(on_ready=ready)
    except RuntimeError as e:
        print(f"✗ {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        pass
    return 0


def cmd_open(cfg, _args) -> int:
    if not daemon.ensure_running(cfg):
        print("✗ 守护进程没起来：跑 `dl serve` 看报错，或查 ~/.dlkit/logs/daemon.log", file=sys.stderr)
        return 1
    url = f"http://{cfg.web_host}:{cfg.web_port}"
    print(f"面板：{url}")
    try:
        webbrowser.open(url)
    except Exception:
        pass
    return 0


def cmd_stop(cfg, _args) -> int:
    if not daemon.probe(cfg):
        print("守护进程本来就没在跑")
        return 0
    try:
        req = urllib.request.Request(
            f"http://{cfg.web_host}:{cfg.web_port}/api/shutdown",
            data=b"{}", method="POST", headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=2).read()
    except Exception as e:
        print(f"✗ 停止请求失败：{e}", file=sys.stderr)
        return 1
    for _ in range(40):
        time.sleep(0.2)
        if not daemon.probe(cfg):
            print("✓ 守护进程已停止（未完成任务退回排队，下次 dl serve 自动续跑）")
            return 0
    print("✗ 守护进程 8 秒内没退出，可手动结束进程", file=sys.stderr)
    return 1


# ------------------------------------------------------------------ parser

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="dl", description="dlkit · 个人下载台（aria2c × yt-dlp × hf × ffmpeg）")
    p.add_argument("--version", action="version", version=f"dlkit {__version__}")
    sub = p.add_subparsers(dest="cmd", metavar="命令")

    sub.add_parser("doctor", help="检查引擎、目录与守护进程状态")
    s = sub.add_parser("route", help="只看分流结果，不下载")
    s.add_argument("urls", nargs="+")

    s = sub.add_parser("get", help="前台直接下载（不经队列，适合临时下单个文件）")
    s.add_argument("urls", nargs="+")

    s = sub.add_parser("add", help="入队；守护进程没跑会自动拉起")
    s.add_argument("urls", nargs="+")

    sub.add_parser("list", help="看队列")

    s = sub.add_parser("serve", help="前台运行守护进程 + 本地面板")
    s.add_argument("--port", type=int, default=None, help="覆盖面板端口")

    sub.add_parser("open", help="打开本地面板（必要时拉起守护进程）")
    sub.add_parser("stop", help="停止后台守护进程（任务退回排队）")

    for name, helptext in (("cancel", "取消任务"), ("pause", "暂停直链任务"), ("resume", "继续任务"),
                           ("retry", "重试已结束的任务"), ("rm", "删除已结束的任务")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("ids", nargs="+")

    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.cmd:
        parser.print_help()
        return 0
    cfg = cfgmod.load()
    cmd = args.cmd
    if cmd == "doctor":
        return cmd_doctor(cfg)
    if cmd == "route":
        return cmd_route(cfg, args.urls)
    if cmd == "get":
        return cmd_get(cfg, args.urls)
    if cmd == "add":
        return cmd_add(cfg, args.urls)
    if cmd == "list":
        return cmd_list(cfg, args)
    if cmd == "serve":
        return cmd_serve(cfg, args)
    if cmd == "open":
        return cmd_open(cfg, args)
    if cmd == "stop":
        return cmd_stop(cfg, args)
    db = str(cfg.db_path)
    if cmd == "cancel":
        return _apply(cfg, args.ids, tasks.request_cancel, "取消")
    if cmd == "pause":
        return _apply(cfg, args.ids, tasks.request_pause, "暂停")
    if cmd == "resume":
        rc = _apply(cfg, args.ids, tasks.request_resume, "继续")
        if rc == 0:
            daemon.ensure_running(cfg)
        return rc
    if cmd == "retry":
        rc = _apply(cfg, args.ids, tasks.request_retry, "重试")
        if rc == 0 and daemon.ensure_running(cfg):
            print("守护进程已就绪，重试任务开始排队执行")
        return rc
    if cmd == "rm":
        return _apply(cfg, args.ids, tasks.request_delete, "删除")
    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
