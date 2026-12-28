"""配置与目录布局。

所有运行数据集中在 DLKIT_HOME（默认 ~/.dlkit），可用环境变量覆盖，方便测试或多套并存。
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, fields
from pathlib import Path


def home() -> Path:
    return Path(os.environ.get("DLKIT_HOME") or (Path.home() / ".dlkit")).expanduser()


@dataclass
class Config:
    save_dir: str = str(Path.home() / "Downloads" / "dlkit")
    connections: int = 16
    min_split_size: str = "1M"
    max_concurrent: int = 3
    web_host: str = "127.0.0.1"
    web_port: int = 18765
    rpc_port: int = 16800
    video_format: str = "bv*+ba/b"
    audio_only: bool = False
    hf_mirror: bool = False
    hf_transfer: bool = False
    aria2c_bin: str = ""
    ytdlp_bin: str = ""
    ffmpeg_bin: str = ""
    hf_bin: str = ""

    @property
    def db_path(self) -> Path:
        return home() / "tasks.db"

    @property
    def logs_dir(self) -> Path:
        return home() / "logs"

    @property
    def config_path(self) -> Path:
        return home() / "config.json"

    @property
    def save_path(self) -> Path:
        return Path(self.save_dir).expanduser()

    def ensure_dirs(self) -> None:
        self.save_path.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

    def public(self) -> dict:
        """给 Web 面板看的字段（不含可执行文件路径细节以外的敏感项，本来也没有敏感项）。"""
        d = asdict(self)
        d["save_dir"] = str(self.save_path)
        d["web_url"] = f"http://{self.web_host}:{self.web_port}"
        return d


def load() -> Config:
    path = home() / "config.json"
    cfg = Config()
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            raw = {}
        known = {f.name for f in fields(Config)}
        for k, v in raw.items():
            if k in known:
                setattr(cfg, k, v)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(cfg), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return cfg


def save(cfg: Config) -> None:
    path = cfg.config_path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(asdict(cfg), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
