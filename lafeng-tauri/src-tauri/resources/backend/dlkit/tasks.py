"""SQLite 任务队列。

守护进程、CLI、Web 面板三方都只通过这张表对话：
  - 谁都可以写状态（cancel / pause / retry）
  - 守护进程是唯一把 queued 变成 running 的执行者
"""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

from . import config as cfgmod
from .router import classify, display_name

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    url TEXT NOT NULL,
    kind TEXT NOT NULL,
    site TEXT DEFAULT '',
    title TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued',
    progress REAL DEFAULT 0,
    downloaded INTEGER DEFAULT 0,
    total INTEGER DEFAULT 0,
    speed INTEGER DEFAULT 0,
    eta INTEGER DEFAULT 0,
    file_path TEXT DEFAULT '',
    error TEXT DEFAULT '',
    gid TEXT DEFAULT '',
    meta TEXT DEFAULT '{}',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
"""

UPDATABLE = {
    "title", "status", "progress", "downloaded", "total", "speed",
    "eta", "file_path", "error", "gid", "meta",
}
FINAL_STATES = {"done", "failed", "canceled"}


def db_path(path=None) -> Path:
    return Path(path) if path else cfgmod.load().db_path


def connect(path=None) -> sqlite3.Connection:
    p = db_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=8000")
    con.executescript(SCHEMA)
    return con


def _to_dict(row) -> dict:
    d = dict(row)
    try:
        d["meta_obj"] = json.loads(d.get("meta") or "{}")
    except Exception:
        d["meta_obj"] = {}
    return d


def update(path, task_id: int, **fields) -> None:
    if not fields:
        return
    bad = set(fields) - UPDATABLE
    if bad:
        raise ValueError(f"不允许更新的字段: {sorted(bad)}")
    fields["updated_at"] = time.time()
    cols = ", ".join(f"{k}=?" for k in fields)
    vals = []
    for k, v in fields.items():
        if k == "meta" and not isinstance(v, str):
            v = json.dumps(v, ensure_ascii=False)
        vals.append(v)
    con = connect(path)
    try:
        con.execute(f"UPDATE tasks SET {cols} WHERE id=?", [*vals, task_id])
        con.commit()
    finally:
        con.close()


def get(path, task_id: int) -> dict | None:
    con = connect(path)
    try:
        row = con.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        return _to_dict(row) if row else None
    finally:
        con.close()


def list_tasks(path=None, limit: int = 200) -> list[dict]:
    con = connect(path)
    try:
        rows = con.execute("SELECT * FROM tasks ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [_to_dict(r) for r in rows]
    finally:
        con.close()


def add_urls(path, urls: list[str]) -> list[int]:
    now = time.time()
    ids: list[int] = []
    con = connect(path)
    try:
        for raw in urls:
            u = (raw or "").strip()
            if not u:
                continue
            route = classify(u)  # 非法链接在这里就抛 ValueError，整批不落库
            title = display_name(route)
            cur = con.execute(
                "INSERT INTO tasks (url, kind, site, title, status, meta, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (route.url, route.kind, route.site, title, "queued",
                 json.dumps(route.meta, ensure_ascii=False), now, now),
            )
            ids.append(int(cur.lastrowid))
        con.commit()
    finally:
        con.close()
    return ids


def request_cancel(path, task_id: int) -> bool:
    row = get(path, task_id)
    if not row or row["status"] in FINAL_STATES:
        return False
    update(path, task_id, status="canceled", speed=0, eta=0)
    return True


def request_pause(path, task_id: int) -> bool:
    row = get(path, task_id)
    if not row or row["status"] != "running" or row["kind"] != "direct":
        return False
    update(path, task_id, status="paused", speed=0, eta=0)
    return True


def request_resume(path, task_id: int) -> bool:
    row = get(path, task_id)
    if not row or row["status"] != "paused":
        return False
    update(path, task_id, status="running")
    return True


def request_retry(path, task_id: int) -> bool:
    row = get(path, task_id)
    if not row or row["status"] not in FINAL_STATES:
        return False
    update(path, task_id, status="queued", progress=0.0, downloaded=0, total=0,
           speed=0, eta=0, error="", gid="", file_path="")
    return True


def request_delete(path, task_id: int) -> bool:
    row = get(path, task_id)
    # gid 非空说明守护进程还没把 aria2 任务摘掉，这时删行会留下孤儿下载
    if not row or row["status"] not in FINAL_STATES or row.get("gid"):
        return False
    con = connect(path)
    try:
        con.execute("DELETE FROM tasks WHERE id=?", (task_id,))
        con.commit()
    finally:
        con.close()
    return True


def reset_stale(path) -> int:
    """守护进程启动/退出时调用：把中断的 running/paused 退回 queued。"""
    con = connect(path)
    try:
        cur = con.execute(
            "UPDATE tasks SET status='queued', gid='', speed=0, eta=0, updated_at=? "
            "WHERE status IN ('running', 'paused')", (time.time(),))
        con.commit()
        return cur.rowcount
    finally:
        con.close()
