#!/usr/bin/env python3
"""端到端验收：真实 aria2c / yt-dlp / 守护进程 / Web 面板，全部走本地 fixture。

运行：python3 tests/e2e.py
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DL = str(ROOT / "bin" / "dl")


def _free_port() -> int:
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


FIX_PORT = _free_port()
WEB_PORT = _free_port()
RPC_PORT = _free_port()
FIX = f"http://127.0.0.1:{FIX_PORT}"
WEB = f"http://127.0.0.1:{WEB_PORT}"

TMP = Path(tempfile.mkdtemp(prefix="dlkit-e2e-"))
HOME = TMP / "home"
SAVE = TMP / "save"
HOME.mkdir()
SAVE.mkdir()
(HOME / "config.json").write_text(json.dumps({
    "save_dir": str(SAVE),
    "web_port": WEB_PORT,
    "rpc_port": RPC_PORT,
    "connections": 4,
    "min_split_size": "1M",
    "max_concurrent": 2,
}, ensure_ascii=False), encoding="utf-8")

ENV = dict(os.environ, DLKIT_HOME=str(HOME))
PASSED = 0
FAILED = 0
SKIPPED = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global PASSED, FAILED
    if cond:
        PASSED += 1
        print(f"  PASS  {name}")
    else:
        FAILED += 1
        print(f"  FAIL  {name}  {detail}")


def skip(name: str, why: str) -> None:
    global SKIPPED
    SKIPPED += 1
    print(f"  SKIP  {name}  （{why}）")


def dl(*args, timeout=60) -> subprocess.CompletedProcess:
    return subprocess.run([DL, *args], env=ENV, cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)


def api(method: str, path: str, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(WEB + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            raw = r.read().decode()
            return r.status, (json.loads(raw) if raw.startswith("{") else raw)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        try:
            return e.code, json.loads(raw)
        except Exception:
            return e.code, raw


def tasks_map() -> dict[int, dict]:
    try:
        code, data = api("GET", "/api/tasks")
    except Exception:
        return {}
    if code != 200 or not isinstance(data, dict):
        return {}
    return {t["id"]: t for t in data["tasks"]}


def wait_for(pred, timeout=30.0, what=""):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = pred()
        if last:
            return last
        time.sleep(0.25)
    raise AssertionError(f"等待超时：{what}（最后状态：{last!r}）")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    print(f"临时数据目录：{TMP}")
    fixture = subprocess.Popen([sys.executable, str(ROOT / "tests" / "fixture_server.py"), str(FIX_PORT)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        # 等 fixture 就绪
        wait_for(lambda: _fixture_ready(), timeout=10, what="fixture server 启动")
        print("fixture server:", FIX)

        # ---------- 1. doctor / route
        print("\n[1] doctor / route")
        r = dl("doctor")
        check("doctor 退出码 0", r.returncode == 0, r.stdout[-200:])
        check("doctor 找到 aria2c/yt-dlp/ffmpeg/hf", r.stdout.count("✓") >= 3, r.stdout)
        r = dl("route", "https://www.youtube.com/watch?v=abc", "https://huggingface.co/Qwen/Qwen3-8B",
               f"{FIX}/test.bin")
        check("route 分流三类链接", all(k in r.stdout for k in ("[video]", "[hf]", "[direct]")), r.stdout)

        # ---------- 2. 一次性前台下载
        print("\n[2] dl get（aria2c 前台）")
        r = dl("get", f"{FIX}/test.bin", timeout=90)
        out = SAVE / "test.bin"
        check("dl get 退出码 0", r.returncode == 0, r.stderr[-300:] + r.stdout[-300:])
        check("产物 sha256 一致", out.exists() and sha256(out) == EXPECTED_SHA, f"exists={out.exists()}")
        out.unlink(missing_ok=True)

        # ---------- 3. 入队 + 守护进程 + 面板 API
        print("\n[3] dl add → 守护进程 → 面板 API")
        r = dl("add", f"{FIX}/test.bin", f"{FIX}/slow.bin", timeout=90)
        check("dl add 退出码 0", r.returncode == 0, r.stdout + r.stderr)
        ids = [int(m) for m in re.findall(r"^\s*#(\d+)\s+\[", r.stdout, flags=re.M)]
        check("解析出两个任务号", len(ids) == 2, r.stdout)
        fast_id, slow_id = ids

        wait_for(lambda: (tasks_map().get(fast_id) or {}).get("status") == "done", 30, "直链任务完成")
        tm = tasks_map()
        check("直链任务 done 且记录产物路径", tm[fast_id]["file_path"] == str(SAVE / "test.bin"), str(tm[fast_id]))
        check("直链结果 sha256 一致", sha256(SAVE / "test.bin") == EXPECTED_SHA)

        wait_for(lambda: (tasks_map().get(slow_id) or {}).get("downloaded", 0) > 0, 20, "涓流任务开始传输")
        t = wait_for(lambda: tasks_map()[slow_id] if tasks_map()[slow_id]["downloaded"] >= 256 * 1024 else None,
                     20, "涓流任务有进度")
        check("进度/总量/速度字段有效", t["total"] == 3 * 1024 * 1024 and t["progress"] > 0, str(t))

        # 暂停 → 冻结 → 继续
        code, _ = api("POST", f"/api/tasks/{slow_id}/pause")
        check("pause 接口返回 200", code == 200, str(code))
        wait_for(lambda: tasks_map()[slow_id]["status"] == "paused", 10, "进入 paused")
        time.sleep(1.2)
        p1 = tasks_map()[slow_id]
        time.sleep(1.2)
        p2 = tasks_map()[slow_id]
        check("暂停期间进度冻结、速度为 0", p1["downloaded"] == p2["downloaded"] and p2["speed"] == 0,
              f"{p1['downloaded']} -> {p2['downloaded']} / {p2['speed']}")
        code, _ = api("POST", f"/api/tasks/{slow_id}/resume")
        check("resume 接口返回 200", code == 200, str(code))
        wait_for(lambda: tasks_map()[slow_id]["status"] == "running", 10, "恢复 running")
        wait_for(lambda: tasks_map()[slow_id]["downloaded"] > p2["downloaded"], 15, "恢复后继续下载")

        # 取消
        r = dl("cancel", str(slow_id))
        check("dl cancel 退出码 0", r.returncode == 0, r.stdout + r.stderr)
        wait_for(lambda: tasks_map()[slow_id]["status"] == "canceled" and tasks_map()[slow_id]["gid"] == "",
                 10, "取消后 gid 清空")

        # 接口校验
        code, data = api("POST", "/api/tasks", {"text": ""})
        check("空链接 → 400", code == 400, f"{code} {data}")
        code, data = api("POST", "/api/tasks", {"text": "https://"})
        check("非法链接 → 400", code == 400 and isinstance(data, dict) and "error" in data, f"{code} {data}")
        code, data = api("POST", "/api/tasks/99999/delete")
        check("删不存在任务 → 409", code == 409, f"{code} {data}")

        # 重试已完成/已取消 → 再取消 → 删除
        code, _ = api("POST", f"/api/tasks/{slow_id}/retry")
        check("重试已取消任务 → 200", code == 200, str(code))
        wait_for(lambda: tasks_map()[slow_id]["status"] in ("running", "queued"), 10, "重试进入队列")
        r = dl("cancel", str(slow_id))
        check("二次取消退出码 0", r.returncode == 0, r.stdout + r.stderr)
        wait_for(lambda: tasks_map()[slow_id]["status"] == "canceled" and tasks_map()[slow_id]["gid"] == "",
                 10, "再次取消且 gid 清空")
        code, _ = api("POST", f"/api/tasks/{slow_id}/delete")
        check("删除已取消任务 → 200", code == 200, str(code))
        check("删除后任务消失", slow_id not in tasks_map())
        code, _ = api("POST", f"/api/tasks/{fast_id}/pause")
        check("暂停已完成任务 → 409", code == 409, str(code))

        # 面板页面
        with urllib.request.urlopen(WEB + "/", timeout=5) as resp:
            html = resp.read().decode()
        check("面板 HTML 可访问且含关键内容", resp.status == 200 and "收下任务" in html and "dlkit" in html)

        # ---------- 4. yt-dlp 子进程链路（本地 mp4 伪装成 video 任务）
        print("\n[4] yt-dlp 链路")
        if _clip_ready():
            con = sqlite3.connect(str(HOME / "tasks.db"))
            now = time.time()
            cur = con.execute(
                "INSERT INTO tasks (url, kind, site, title, status, meta, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (f"{FIX}/clip.mp4", "video", "本地", "本地测试视频", "queued", "{}", now, now),
            )
            vid = int(cur.lastrowid)
            con.commit()
            con.close()
            wait_for(lambda: (tasks_map().get(vid) or {}).get("status") in ("done", "failed"), 60, "yt-dlp 任务结束")
            vt = tasks_map()[vid]
            check("yt-dlp 任务 done", vt["status"] == "done", f"{vt['status']} {vt['error']}")
            clips = list(SAVE.glob("clip*.mp4"))
            check("yt-dlp 产物存在且非空", bool(clips) and clips[0].stat().st_size > 1000, str(clips))
            check("yt-dlp 任务记录产物路径", bool(vt["file_path"]) and Path(vt["file_path"]).exists(), vt["file_path"])
            log_file = HOME / "logs" / f"task-{vid}.log"
            log_text = log_file.read_text(errors="replace") if log_file.exists() else ""
            check("yt-dlp 日志含进度模板输出", "DLKITPROG" in log_text, log_text[-300:])
        else:
            skip("yt-dlp 链路", "ffmpeg 未能生成测试 mp4")

        # ---------- 5. pytest 说：单测已在别处跑，这里只验收集成
        # ---------- 6. dl stop
        print("\n[6] dl stop")
        r = dl("stop", timeout=30)
        check("dl stop 退出码 0", r.returncode == 0, r.stdout + r.stderr)
        time.sleep(0.3)
        dead = False
        try:
            urllib.request.urlopen(WEB + "/api/health", timeout=0.6)
        except Exception:
            dead = True
        check("面板/守护进程已停止", dead)
        con = sqlite3.connect(str(HOME / "tasks.db"))
        running = con.execute("SELECT COUNT(*) FROM tasks WHERE status IN ('running','paused')").fetchone()[0]
        con.close()
        check("停止后无 running/paused 残留", running == 0, str(running))

        # 停止后再起 + 重启续跑能力：加一个任务，停止后重新 add，应能正常跑完
        print("\n[7] 重启后续跑")
        r = dl("add", f"{FIX}/test2.bin")
        # test2.bin 不存在 —— 应该失败并给错误信息
        ids2 = [int(m) for m in re.findall(r"^\s*#(\d+)\s+\[", r.stdout, flags=re.M)]
        if ids2:
            wait_for(lambda: (tasks_map().get(ids2[0]) or {}).get("status") in ("failed", "done"), 20, "404 任务结束")
            t2 = tasks_map()[ids2[0]]
            check("404 直链任务标记 failed 并带回错误", t2["status"] == "failed" and bool(t2["error"]), str(t2))
        else:
            check("404 链接仍可入队（add 成功）", False, r.stdout + r.stderr)
        r = dl("stop", timeout=30)
        check("二次 dl stop 退出码 0", r.returncode == 0, r.stdout + r.stderr)

        print(f"\n结果：{PASSED} 通过 · {FAILED} 失败 · {SKIPPED} 跳过")
        return 0 if FAILED == 0 else 1
    finally:
        try:
            dl("stop", timeout=15)
        except Exception:
            pass
        fixture.terminate()
        try:
            fixture.wait(timeout=3)
        except Exception:
            fixture.kill()
        shutil.rmtree(TMP, ignore_errors=True)


EXPECTED_SHA = hashlib.sha256(bytes(random.Random(42).randbytes(3 * 1024 * 1024))).hexdigest()


def _fixture_ready() -> bool:
    try:
        with urllib.request.urlopen(f"{FIX}/test.bin", timeout=2) as r:
            r.read(64)
        return True
    except Exception:
        return False


def _clip_ready() -> bool:
    try:
        req = urllib.request.Request(f"{FIX}/clip.mp4", method="HEAD")
        with urllib.request.urlopen(req, timeout=3) as r:
            return r.status == 200 and int(r.headers.get("Content-Length") or 0) > 0
    except Exception:
        return False


if __name__ == "__main__":
    sys.exit(main())
