"""守护进程：aria2 RPC + 任务调度循环 + 本地 Web 面板。

职责：
  1. 起一个只监听 127.0.0.1 的 aria2c（RPC），直链任务走它
  2. 每秒扫一遍任务表：取消/暂停/续跑的意图 → 转给 aria2 或子进程
  3. 把排队任务按 max_concurrent 派发给对应引擎
  4. 回收完成的子进程（yt-dlp / hf），记下产物路径
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from pathlib import Path

from . import engines, tasks, webui
from . import config as cfgmod

ARIA_KEYS = [
    "gid", "status", "totalLength", "completedLength", "downloadSpeed",
    "errorCode", "errorMessage", "files", "dir",
]


class Aria2RPC:
    def __init__(self, port: int, secret: str, timeout: float = 5.0):
        self.url = f"http://127.0.0.1:{port}/jsonrpc"
        self.secret = secret
        self.timeout = timeout
        self._id = 0
        self._lock = threading.Lock()

    def call(self, method: str, *params):
        with self._lock:
            self._id += 1
            rid = self._id
        payload = json.dumps({
            "jsonrpc": "2.0", "id": rid, "method": method if method.startswith("aria2.") else "aria2." + method,
            "params": [f"token:{self.secret}", *params],
        }).encode("utf-8")
        req = urllib.request.Request(self.url, data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        if "error" in data:
            raise RuntimeError(f"aria2 rpc error: {data['error'].get('message')}")
        return data["result"]


class Daemon:
    def __init__(self, cfg):
        self.cfg = cfg
        cfg.ensure_dirs()
        self.db = str(cfg.db_path)
        self.secret = os.urandom(12).hex()
        self.aria_proc: subprocess.Popen | None = None
        self.rpc: Aria2RPC | None = None
        self.procs: dict[int, subprocess.Popen] = {}
        self._hf_track: dict[int, dict] = {}
        self._hf_totals: dict[int, int] = {}
        self.stop_evt = threading.Event()
        self._log_lock = threading.Lock()
        self.log_path = cfg.logs_dir / "daemon.log"

    # ------------------------------------------------------------ logging
    def log(self, msg: str) -> None:
        line = f"[{time.strftime('%m-%d %H:%M:%S')}] {msg}\n"
        with self._log_lock:
            try:
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(line)
            except Exception:
                pass

    # ------------------------------------------------------------ pidfile hygiene
    def _pidfile(self) -> Path:
        return cfgmod.home() / "aria2.pid"

    @staticmethod
    def _looks_like_aria2(pid: int) -> bool:
        try:
            out = subprocess.run(["lsof", "-p", str(pid), "-Fn"], capture_output=True, text=True, timeout=3).stdout
            return "aria2" in out.lower()
        except Exception:
            return False

    def _clean_stale_aria2(self) -> None:
        """上次异常退出可能留下孤儿 aria2c 占着 RPC 端口：按 pidfile 清掉。"""
        pf = self._pidfile()
        if not pf.exists():
            return
        try:
            pid = int(pf.read_text().strip())
        except Exception:
            pid = 0
        if pid > 1 and self._looks_like_aria2(pid):
            try:
                os.kill(pid, signal.SIGTERM)
                for _ in range(15):
                    time.sleep(0.1)
                    try:
                        os.kill(pid, 0)
                    except OSError:
                        break
                else:
                    os.kill(pid, signal.SIGKILL)
                self.log(f"cleaned stale aria2 pid={pid}")
            except OSError:
                pass
        try:
            pf.unlink()
        except OSError:
            pass

    # ------------------------------------------------------------ lifecycle
    def start(self) -> None:
        self.log(f"daemon start pid={os.getpid()} web={self.cfg.web_host}:{self.cfg.web_port}")
        self._clean_stale_aria2()
        cmd = engines.aria2_daemon_cmd(self.cfg, self.cfg.rpc_port, self.secret, str(self.cfg.logs_dir / "aria2.log"))
        aria_log = open(self.cfg.logs_dir / "aria2-stdout.log", "a", encoding="utf-8")
        self.aria_proc = subprocess.Popen(cmd, stdout=aria_log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        self.rpc = Aria2RPC(self.cfg.rpc_port, self.secret)
        ready = False
        for _ in range(50):
            try:
                self.rpc.call("getVersion")
                ready = True
                break
            except Exception:
                if self.aria_proc.poll() is not None:
                    break
                time.sleep(0.2)
        if not ready:
            try:
                self.aria_proc.terminate()
            except Exception:
                pass
            raise RuntimeError(f"aria2c RPC 未就绪，检查端口 {self.cfg.rpc_port} 是否被占用，日志见 {self.cfg.logs_dir / 'aria2.log'}")
        try:
            self._pidfile().write_text(str(self.aria_proc.pid), encoding="utf-8")
        except Exception:
            pass
        stale = tasks.reset_stale(self.db)
        if stale:
            self.log(f"resume {stale} interrupted task(s) -> queued")

    def shutdown(self) -> None:
        if self.stop_evt.is_set():
            return
        self.stop_evt.set()
        self.log("daemon stop")
        for tid, proc in list(self.procs.items()):
            try:
                proc.terminate()
            except Exception:
                pass
        tasks.reset_stale(self.db)
        if self.aria_proc and self.aria_proc.poll() is None:
            try:
                self.rpc.call("shutdown") if self.rpc else None
            except Exception:
                pass
            # aria2 1.37 收到 RPC shutdown 后自身还要约 4 秒才退；等 1 秒后直接 SIGTERM，
            # 进度已实时写进 tasks.db、断点控制文件也已落盘，不必干等
            try:
                self.aria_proc.wait(timeout=1.0)
            except Exception:
                try:
                    self.aria_proc.terminate()
                except Exception:
                    pass
                try:
                    self.aria_proc.wait(timeout=1.0)
                except Exception:
                    self.aria_proc.kill()
        try:
            self._pidfile().unlink()
        except OSError:
            pass

    def run(self, on_ready=None) -> None:
        self.start()
        thread = threading.Thread(target=self._loop, daemon=True)
        thread.start()
        server = webui.make_server(self.cfg)
        self.log(f"web panel ready at http://{self.cfg.web_host}:{self.cfg.web_port}")
        if on_ready:
            try:
                on_ready()
            except Exception:
                pass
        try:
            server.serve_forever(poll_interval=0.4)
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            self.shutdown()

    # ------------------------------------------------------------ main loop
    def _loop(self) -> None:
        while not self.stop_evt.is_set():
            try:
                self._tick()
            except Exception:
                self.log("tick error:\n" + traceback.format_exc())
            self.stop_evt.wait(0.8)

    def _tick(self) -> None:
        rows = tasks.list_tasks(self.db, limit=400)

        # 1) 取消意图：干掉 aria2 任务 / 子进程（子进程的读取线程会收尾）
        for r in rows:
            if r["status"] != "canceled":
                continue
            if r["gid"]:
                try:
                    self.rpc.call("forceRemove", r["gid"])
                except Exception:
                    pass
                tasks.update(self.db, r["id"], gid="", speed=0)
            proc = self.procs.get(r["id"])
            if proc and proc.poll() is None:
                try:
                    proc.terminate()
                except Exception:
                    pass

        # 2) 同步 aria2 任务进度与终态
        if self.rpc is not None:
            self._poll_aria(rows)

        # 2.5) 同步 hf 子进程任务进度（按输出目录字节增量算进度 / 速度 / ETA）
        self._poll_hf_progress(rows)

        # 3) 派发排队任务
        rows = tasks.list_tasks(self.db, limit=400)
        busy = sum(1 for r in rows if r["status"] in ("running", "paused"))
        limit = max(1, int(self.cfg.max_concurrent))
        for r in sorted(rows, key=lambda x: x["id"]):
            if busy >= limit:
                break
            if r["status"] != "queued":
                continue
            self._dispatch(r)
            busy += 1

        # 4) 清理已经不在表里的子进程记录
        for tid in list(self.procs):
            if self.procs[tid].poll() is not None:
                self.procs.pop(tid, None)

    def _poll_aria(self, rows: list[dict]) -> None:
        try:
            active = self.rpc.call("tellActive", ARIA_KEYS)
            waiting = self.rpc.call("tellWaiting", 0, 100, ARIA_KEYS)
            stopped = self.rpc.call("tellStopped", 0, 100, ARIA_KEYS)
        except Exception:
            return
        info = {d["gid"]: d for d in [*active, *waiting, *stopped]}
        for r in rows:
            gid = r["gid"]
            if not gid or r["status"] not in ("running", "paused"):
                continue
            d = info.get(gid)
            if not d:
                continue
            st = d.get("status")
            if st == "active":
                if r["status"] == "paused":
                    try:
                        self.rpc.call("pause", gid)
                    except Exception:
                        pass
                    continue
                total = int(d.get("totalLength") or 0)
                done = int(d.get("completedLength") or 0)
                speed = int(d.get("downloadSpeed") or 0)
                fields = {"downloaded": done, "total": total, "speed": speed,
                          "progress": min(done / total, 1.0) if total else 0.0,
                          "eta": int((total - done) / speed) if speed > 0 and total > done else 0}
                tasks.update(self.db, r["id"], **fields)
            elif st in ("waiting", "paused"):
                if r["status"] == "running":
                    try:
                        self.rpc.call("unpause", gid)
                    except Exception:
                        pass
            elif st == "complete":
                files = d.get("files") or []
                path = files[0].get("path", "") if files else ""
                tasks.update(self.db, r["id"], status="done", progress=1.0, speed=0, eta=0,
                             file_path=path, gid="")
            elif st == "error":
                msg = d.get("errorMessage") or f"aria2 错误码 {d.get('errorCode')}"
                tasks.update(self.db, r["id"], status="failed", speed=0, eta=0, error=msg[:300], gid="")
            elif st == "removed":
                if r["status"] != "canceled":
                    tasks.update(self.db, r["id"], status="canceled", speed=0, eta=0, gid="")

    # ------------------------------------------------------------ hf progress
    def _resolve_hf_total(self, task_id: int, meta: dict) -> None:
        """后台查期望总大小（Hub API 可能要 1~2 秒或限流重试），不阻塞派发。"""
        try:
            total = engines.hf_expected_total(self.cfg, meta)
        except Exception:
            total = 0
        if total > 0:
            tr = self._hf_track.get(task_id)
            if tr is None:
                return
            self._hf_totals[task_id] = total
            tr["total"] = total

    def _poll_hf_progress(self, rows: list[dict]) -> None:
        now = time.time()
        active: set[int] = set()
        for r in rows:
            if r["kind"] != "hf" or r["status"] != "running":
                continue
            tid = r["id"]
            cur = tasks.get(self.db, tid)
            if not cur or cur["status"] != "running":
                continue
            active.add(tid)
            tr = self._hf_track.get(tid)
            if tr is None:
                meta = cur.get("meta_obj") or {}
                repo = meta.get("repo") or ""
                if not repo:
                    continue
                tr = {"dir": self.cfg.save_path / "hf" / repo.split("/")[-1], "last_size": 0, "last_t": now,
                      "total": self._hf_totals.get(tid, 0)}
                self._hf_track[tid] = tr
            total = tr.get("total") or self._hf_totals.get(tid, 0)
            tr["total"] = total
            size = engines.dir_size(tr["dir"])
            fields: dict = {}
            if size != cur.get("downloaded"):
                fields["downloaded"] = size
            if total and total != cur.get("total"):
                fields["total"] = total
            if total > 0:
                prog = min(size / total, 1.0)
                if abs(prog - (cur.get("progress") or 0)) > 1e-4:
                    fields["progress"] = prog
            dt = now - tr["last_t"]
            if dt >= 0.5:
                delta = size - tr["last_size"]
                speed = int(delta / dt) if delta > 0 else 0
                tr["last_size"] = size
                tr["last_t"] = now
                if speed != cur.get("speed"):
                    fields["speed"] = speed
                if total > size and speed > 0:
                    eta = int((total - size) / speed)
                    if eta != cur.get("eta"):
                        fields["eta"] = eta
                elif cur.get("eta") and speed == 0:
                    fields["eta"] = 0
            if fields:
                tasks.update(self.db, tid, **fields)
        for tid in list(self._hf_track):
            if tid not in active:
                self._hf_track.pop(tid, None)
                self._hf_totals.pop(tid, None)

    def _dispatch(self, r: dict) -> None:
        tid, kind = r["id"], r["kind"]
        meta = r.get("meta_obj") or {}
        if kind == "direct":
            try:
                gid = self.rpc.call("addUri", [r["url"]], engines.aria2_task_options(self.cfg))
            except Exception as e:
                tasks.update(self.db, tid, status="failed", error=f"提交 aria2 失败: {e}"[:300])
                return
            tasks.update(self.db, tid, status="running", gid=gid, error="",
                         progress=0.0, downloaded=0, total=0, speed=0, eta=0)
            self.log(f"dispatch #{tid} direct gid={gid}")
            return

        if kind in ("video", "stream"):
            try:
                cmd = engines.ytdlp_daemon_cmd(self.cfg, r["url"])
                env = engines.ytdlp_env(self.cfg)
            except Exception as e:
                tasks.update(self.db, tid, status="failed", error=str(e)[:300])
                return
            tasks.update(self.db, tid, status="running", error="")
            self.log(f"dispatch #{tid} yt-dlp")
            threading.Thread(target=self._run_proc_task,
                             args=(tid, cmd, env, "ytdlp", None), daemon=True).start()
            return

        if kind == "hf":
            try:
                hf_bin = engines.find_tool("hf", self.cfg)
                cmd, local_dir = engines.hf_task_cmd(self.cfg, meta)
                env = engines.hf_env(self.cfg, hf_bin)
            except Exception as e:
                tasks.update(self.db, tid, status="failed", error=str(e)[:300])
                return
            tasks.update(self.db, tid, status="running", error="", downloaded=0, total=0, speed=0, eta=0)
            self._hf_track[tid] = {"dir": Path(local_dir), "last_size": 0, "last_t": time.time(),
                                   "total": self._hf_totals.get(tid, 0)}
            threading.Thread(target=self._resolve_hf_total, args=(tid, meta), daemon=True).start()
            self.log(f"dispatch #{tid} hf {meta.get('repo')}")
            threading.Thread(target=self._run_proc_task,
                             args=(tid, cmd, env, "hf", str(local_dir)), daemon=True).start()
            return

        tasks.update(self.db, tid, status="failed", error=f"未知任务类型 {kind}")

    # ------------------------------------------------------------ subprocess engines
    def _run_proc_task(self, task_id: int, cmd: list[str], env: dict, engine: str, local_dir: str | None) -> None:
        log_file = self.cfg.logs_dir / f"task-{task_id}.log"
        started = time.time()
        tail: list[str] = []
        proc = None
        try:
            with open(log_file, "w", encoding="utf-8") as log:
                try:
                    proc = subprocess.Popen(
                        cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        stdin=subprocess.DEVNULL, text=True, errors="replace",
                        bufsize=1, env=env, cwd=str(self.cfg.save_path),
                    )
                except Exception as e:
                    tasks.update(self.db, task_id, status="failed", error=f"启动 {engine} 失败: {e}"[:300])
                    return
                self.procs[task_id] = proc
                try:
                    for line in proc.stdout:
                        log.write(line)
                        tail.append(line.rstrip("\n"))
                        if len(tail) > 50:
                            tail.pop(0)
                        self._parse_line(task_id, engine, line)
                        row = tasks.get(self.db, task_id)
                        if row is None:
                            proc.terminate()
                            break
                        if row["status"] == "canceled" and proc.poll() is None:
                            proc.terminate()
                    rc = proc.wait()
                finally:
                    self.procs.pop(task_id, None)
        except Exception:
            self.log(f"task #{task_id} worker crash:\n" + traceback.format_exc())
            tasks.update(self.db, task_id, status="failed", error="下载线程异常，见 daemon.log")
            return

        row = tasks.get(self.db, task_id)
        if row is None or row["status"] == "canceled":
            return
        if rc == 0:
            path = local_dir if engine == "hf" else self._newest_file(started)
            tasks.update(self.db, task_id, status="done", progress=1.0, speed=0, eta=0, file_path=path or "")
            self.log(f"task #{task_id} {engine} done -> {path}")
        else:
            err = next((l for l in reversed(tail) if "ERROR" in l or "error" in l.lower()), "")
            if not err:
                err = tail[-1] if tail else f"{engine} 退出码 {rc}"
            tasks.update(self.db, task_id, status="failed", speed=0, eta=0, error=err[:300])
            self.log(f"task #{task_id} {engine} failed rc={rc}: {err[:120]}")

    @staticmethod
    def _to_float(token: str) -> float:
        try:
            v = float(token)
        except (TypeError, ValueError):
            return 0.0
        return v if v == v and v >= 0 else 0.0  # 过滤 NaN/负数

    def _parse_line(self, task_id: int, engine: str, line: str) -> None:
        if engine == "ytdlp" and line.startswith("DLKITPROG "):
            parts = line.split()
            if len(parts) < 6:
                return
            done, total, total_est, speed, eta = (self._to_float(p) for p in parts[1:6])
            total = total or total_est
            fields = {"downloaded": int(done), "total": int(total), "speed": int(speed), "eta": int(eta)}
            if total > 0:
                fields["progress"] = min(max(done / total, 0.0), 1.0)
            tasks.update(self.db, task_id, **fields)
        elif engine == "hf":
            # tqdm 进度条："Downloading ...:  45%|####      | 1.2G/2.6G [00:30<01:00, 40MB/s]"
            hits = re.findall(r"(\d{1,3})%\|", line)
            if hits:
                tasks.update(self.db, task_id, progress=min(int(hits[-1]) / 100.0, 1.0))

    def _newest_file(self, since: float) -> str:
        best, best_mtime = "", 0.0
        root = self.cfg.save_path
        try:
            for dirpath, dirnames, filenames in os.walk(root):
                depth = len(Path(dirpath).relative_to(root).parts)
                if depth >= 2:
                    dirnames[:] = []
                for name in filenames:
                    if name.endswith((".part", ".ytdl", ".aria2", ".tmp")) or name.startswith("."):
                        continue
                    p = Path(dirpath) / name
                    try:
                        m = p.stat().st_mtime
                    except OSError:
                        continue
                    if m >= since - 2 and m > best_mtime:
                        best, best_mtime = str(p), m
        except Exception:
            pass
        return best


def probe(cfg) -> bool:
    """Web 面板是否在运行（即守护进程是否在跑）。"""
    try:
        with urllib.request.urlopen(f"http://{cfg.web_host}:{cfg.web_port}/api/health", timeout=0.6) as resp:
            return resp.status == 200
    except Exception:
        return False


def ensure_running(cfg) -> bool:
    """没跑就拉起一个后台守护进程，等它就绪。"""
    if probe(cfg):
        return True
    cfg.ensure_dirs()
    project_root = str(Path(__file__).resolve().parent.parent)
    log = open(cfg.logs_dir / "daemon-stdout.log", "a", encoding="utf-8")
    subprocess.Popen(
        [sys.executable, "-m", "dlkit", "serve"],
        stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        start_new_session=True, cwd=project_root,
    )
    for _ in range(40):
        time.sleep(0.25)
        if probe(cfg):
            return True
    return False
