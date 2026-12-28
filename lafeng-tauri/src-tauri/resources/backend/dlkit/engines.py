"""引擎封装：只负责"怎么拼命令"，不负责调度。

  direct  → aria2c（前台一次性 / 守护进程 RPC）
  video   → yt-dlp（+ ffmpeg 合并）
  hf      → hf download（HuggingFace 官方命令行）
"""

from __future__ import annotations

import glob
import json
import os
import shutil
import subprocess
import time
import urllib.request
from functools import lru_cache
from pathlib import Path


class MissingTool(RuntimeError):
    def __init__(self, tool: str, hint: str):
        super().__init__(f"缺少 {tool}，请先安装：{hint}")
        self.tool = tool
        self.hint = hint


def _first_existing(candidates) -> str:
    for c in candidates:
        if c and Path(c).expanduser().is_file():
            return str(Path(c).expanduser())
    return ""


def find_tool(name: str, cfg) -> str:
    key = {"aria2c": "aria2c_bin", "yt-dlp": "ytdlp_bin", "ffmpeg": "ffmpeg_bin", "hf": "hf_bin"}[name]
    configured = getattr(cfg, key, "") or ""
    if configured:
        hit = _first_existing([configured])
        if hit:
            return hit
    on_path = shutil.which(name)
    if on_path:
        return on_path
    home = Path.home()
    fallbacks = [
        # 本仓库配套的独立运行时（aria2c / yt-dlp，见 README「安装」）
        str(home / ".local" / "share" / "dlkit" / "runtime" / "bin" / name),
        str(home / ".local" / "bin" / name),
        f"/opt/homebrew/bin/{name}",
        f"/usr/local/bin/{name}",
        f"/usr/bin/{name}",
    ]
    extra: list[str] = []
    if name == "hf":
        for pattern in (
            "/opt/homebrew/Caskroom/miniforge/base/envs/*/bin/hf",
            str(Path.home() / "miniforge3/envs/*/bin/hf"),
            str(Path.home() / "miniconda3/envs/*/bin/hf"),
            str(Path.home() / "anaconda3/envs/*/bin/hf"),
        ):
            extra += sorted(glob.glob(pattern))
    return _first_existing(fallbacks + extra)


def require_tool(name: str, cfg, hint: str) -> str:
    path = find_tool(name, cfg)
    if not path:
        raise MissingTool(name, hint)
    return path


def tool_version(path: str, args: list[str]) -> str:
    try:
        out = subprocess.check_output([path, *args], stderr=subprocess.STDOUT, timeout=8, text=True, errors="replace")
        line = next((l.strip() for l in out.splitlines() if l.strip()), "")
        return line[:80]
    except Exception:
        return "已找到（版本未知）"


def _connections(cfg) -> int:
    return max(1, min(16, int(cfg.connections or 16)))


# ---------------------------------------------------------------- aria2

def aria2_foreground_cmd(cfg, url: str) -> list[str]:
    aria2c = require_tool("aria2c", cfg, "brew install aria2")
    c = _connections(cfg)
    return [
        aria2c,
        f"--dir={cfg.save_path}",
        f"--max-connection-per-server={c}",
        f"--split={c}",
        f"--min-split-size={cfg.min_split_size}",
        "--continue=true",
        "--auto-file-renaming=true",
        "--summary-interval=1",
        "--console-log-level=warn",
        "--enable-color=false",
        url,
    ]


def aria2_daemon_cmd(cfg, rpc_port: int, secret: str, log_path: str) -> list[str]:
    aria2c = require_tool("aria2c", cfg, "brew install aria2")
    c = _connections(cfg)
    return [
        aria2c,
        "--enable-rpc",
        f"--rpc-listen-port={rpc_port}",
        "--rpc-listen-all=false",
        f"--rpc-secret={secret}",
        f"--dir={cfg.save_path}",
        f"--max-connection-per-server={c}",
        f"--split={c}",
        f"--min-split-size={cfg.min_split_size}",
        "--continue=true",
        "--auto-file-renaming=true",
        "--max-concurrent-downloads=8",
        "--summary-interval=0",
        "--console-log-level=warn",
        "--enable-color=false",
        "--bt-save-metadata=true",
        "--seed-time=0",
        "--file-allocation=none",
        f"--log={log_path}",
        "--log-level=warn",
    ]


def aria2_task_options(cfg) -> dict:
    """addUri 的 options：分段、续传、重名自动改名。"""
    c = _connections(cfg)
    return {
        "dir": str(cfg.save_path),
        "split": str(c),
        "max-connection-per-server": str(c),
        "min-split-size": str(cfg.min_split_size),
        "continue": "true",
        "auto-file-renaming": "true",
    }


# ---------------------------------------------------------------- yt-dlp

def _strip_host_node_env(env: dict) -> None:
    """WorkBuddy 宿主的 NODE_OPTIONS shim / ELECTRON_RUN_AS_NODE 会污染 yt-dlp 拉起的 node 子进程。"""
    env.pop("ELECTRON_RUN_AS_NODE", None)
    opts = env.get("NODE_OPTIONS") or ""
    if "sandbox-center-runtime-kit" in opts or "workbuddy" in opts.lower():
        env.pop("NODE_OPTIONS", None)


def _ca_bundle_candidates(cfg):
    ytdlp = find_tool("yt-dlp", cfg)
    cands = []
    if ytdlp:
        cands.append(Path(ytdlp).parent.parent / "ssl" / "cacert.pem")
        cands.append(Path(ytdlp).parent.parent / "ssl" / "cert.pem")
    cands.append(Path.home() / ".local" / "share" / "dlkit" / "runtime" / "ssl" / "cacert.pem")
    conda = os.environ.get("CONDA_PREFIX")
    if conda:
        cands.append(Path(conda) / "ssl" / "cacert.pem")
    cands.append(Path("/etc/ssl/cert.pem"))
    return cands


def ytdlp_env(cfg) -> dict:
    """yt-dlp 专用环境：
    - conda-forge 运行时 Python 的 OpenSSL 默认 CA 路径是打包机占位符，必须显式给 SSL_CERT_FILE
    - PATH 补 /opt/homebrew/bin 等，保证 yt-dlp 找到 node（JS 挑战求解）与其它辅助
    - 去掉宿主注入的 node shim 环境
    """
    env = dict(os.environ)
    _strip_host_node_env(env)
    parts = [p for p in env.get("PATH", "").split(os.pathsep) if p]
    extra = ["/opt/homebrew/bin", "/usr/local/bin", str(Path.home() / ".local" / "bin")]
    cand_node = os.environ.get("LAFENG_NODE") or ""
    if cand_node and Path(cand_node).is_file():
        extra.insert(0, str(Path(cand_node).parent))
    for d in reversed(extra):
        if Path(d).is_dir() and d not in parts:
            parts.insert(0, d)
    env["PATH"] = os.pathsep.join(parts)
    if not env.get("SSL_CERT_FILE"):
        for c in _ca_bundle_candidates(cfg):
            if c.is_file():
                env["SSL_CERT_FILE"] = str(c)
                break
    if env.get("SSL_CERT_FILE"):
        env.setdefault("REQUESTS_CA_BUNDLE", env["SSL_CERT_FILE"])
        env.setdefault("CURL_CA_BUNDLE", env["SSL_CERT_FILE"])
    return env


def find_js_runtime() -> str:
    """给 yt-dlp 用的 JS 运行时名（默认只启用 deno，node 需显式 --js-runtimes node）。"""
    cands = []
    if os.environ.get("LAFENG_NODE"):
        cands.append(os.environ["LAFENG_NODE"])
    cands += [shutil.which("node") or "", "/opt/homebrew/bin/node", "/usr/local/bin/node",
              str(Path.home() / ".local/bin/node")]
    for c in cands:
        if c and Path(c).is_file():
            return "node"
    for c in [shutil.which("deno") or "", str(Path.home() / ".deno/bin/deno")]:
        if c and Path(c).is_file():
            return "deno"
    return ""


def _ytdlp_base(cfg) -> list[str]:
    ytdlp = require_tool("yt-dlp", cfg, "brew install yt-dlp")
    args = [ytdlp, "--newline", "--no-color"]
    if cfg.audio_only:
        args += ["-f", "ba/b", "-x", "--audio-format", "mp3"]
    else:
        args += ["-f", cfg.video_format or "bv*+ba/b", "--merge-output-format", "mp4",
                 "--concurrent-fragments", "8"]
    args += ["-P", str(cfg.save_path), "-o", "%(title).150B [%(id)s].%(ext)s"]
    js = find_js_runtime()
    if js:
        args += ["--js-runtimes", js]
    ffmpeg = find_tool("ffmpeg", cfg)
    if ffmpeg:
        args += ["--ffmpeg-location", str(Path(ffmpeg).parent)]
    return args


def ytdlp_foreground_cmd(cfg, url: str) -> list[str]:
    return [*_ytdlp_base(cfg), "--progress", url]


def ytdlp_daemon_cmd(cfg, url: str) -> list[str]:
    template = "DLKITPROG %(progress.downloaded_bytes)s %(progress.total_bytes)s %(progress.total_bytes_estimate)s %(progress.speed)s %(progress.eta)s"
    return [*_ytdlp_base(cfg), "--progress", "--progress-template", template, url]


# ---------------------------------------------------------------- hf

def hf_task_cmd(cfg, meta: dict) -> tuple[list[str], Path]:
    hf = require_tool("hf", cfg, "pip install -U huggingface_hub（或 brew install huggingface-cli）")
    repo = meta["repo"]
    repo_type = meta.get("repo_type") or "model"
    local_dir = cfg.save_path / "hf" / repo.split("/")[-1]
    args = [hf, "download", repo, "--repo-type", repo_type, "--local-dir", str(local_dir)]
    if meta.get("include"):
        args += ["--include", meta["include"]]
    revision = meta.get("revision") or "main"
    if revision != "main":
        args += ["--revision", revision]
    return args, local_dir


@lru_cache(maxsize=4)
def _hf_transfer_available(hf_bin: str) -> bool:
    try:
        first = Path(hf_bin).read_text(encoding="utf-8", errors="replace").splitlines()[0]
        if not first.startswith("#!"):
            return False
        python = first[2:].strip().split()[0]
        return subprocess.run([python, "-c", "import hf_transfer"], capture_output=True, timeout=8).returncode == 0
    except Exception:
        return False


def sum_hf_sizes(siblings: list, include: str) -> int:
    """按 include 规则（单文件 / 目录前缀 / 空=整仓）汇总 Hub 清单里的文件总字节。"""
    inc = (include or "").strip("/")
    total = 0
    for s in siblings or []:
        name = s.get("rfilename") or ""
        if not name:
            continue
        if inc and not (name == inc or name.startswith(inc + "/")):
            continue
        size = s.get("size")
        if size is None:
            size = (s.get("lfs") or {}).get("size") or 0
        total += int(size or 0)
    return total


def dir_size(path) -> int:
    """递归统计目录真实占用字节（含 .cache 里的 .incomplete，隐藏目录也计入）。"""
    total = 0
    for dp, _dn, fn in os.walk(path):
        for f in fn:
            try:
                total += os.lstat(os.path.join(dp, f)).st_size
            except OSError:
                pass
    return total


def hf_expected_total(cfg, meta: dict) -> int:
    """向 Hub / 镜像的模型 API 查该任务（含 include 过滤）的期望总字节数；失败返回 0。"""
    repo = (meta or {}).get("repo") or ""
    if not repo:
        return 0
    repo_type = (meta or {}).get("repo_type") or "model"
    kind = {"model": "models", "dataset": "datasets", "space": "spaces"}.get(repo_type, "models")
    base = "https://hf-mirror.com" if cfg.hf_mirror else "https://huggingface.co"
    url = f"{base}/api/{kind}/{repo}?blobs=true"
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "dlkit/0.1"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return sum_hf_sizes(data.get("siblings") or [], (meta or {}).get("include") or "")
        except Exception:
            if attempt == 0:
                time.sleep(1.2)
    return 0


def hf_env(cfg, hf_bin: str) -> dict:
    env = dict(os.environ)
    env.setdefault("PYTHONUNBUFFERED", "1")
    if cfg.hf_mirror:
        env.setdefault("HF_ENDPOINT", "https://hf-mirror.com")
        # 镜像 + Xet 大文件会卡死（hf_xet 走 cas-bridge 分块，实测 80MB 后连接挂起）；
        # 关掉 Xet 走普通 HTTP 流式下载，hf-mirror 实测约 70 MB/s
        env.setdefault("HF_HUB_DISABLE_XET", "1")
    if cfg.hf_transfer and _hf_transfer_available(hf_bin):
        env["HF_HUB_ENABLE_HF_TRANSFER"] = "1"
    return env
