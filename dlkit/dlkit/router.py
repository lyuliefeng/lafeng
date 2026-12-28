"""链接分流：判断一条 URL 该交给哪个引擎。

规则故意保持"可解释"：每条路由都带一句理由，方便在 `dl route` 里看清为什么这么走。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlparse

# 视频站点：交给 yt-dlp（站点专属解析器）
VIDEO_HOSTS = {
    "youtube.com": "YouTube",
    "youtu.be": "YouTube",
    "bilibili.com": "哔哩哔哩",
    "b23.tv": "哔哩哔哩",
    "bilibili.tv": "哔哩哔哩",
    "twitter.com": "X",
    "x.com": "X",
    "tiktok.com": "TikTok",
    "vimeo.com": "Vimeo",
    "twitch.tv": "Twitch",
    "reddit.com": "Reddit",
    "redd.it": "Reddit",
    "instagram.com": "Instagram",
    "douyin.com": "抖音",
    "weibo.com": "微博",
    "weibo.cn": "微博",
    "xiaohongshu.com": "小红书",
    "nicovideo.jp": "niconico",
    "dailymotion.com": "Dailymotion",
    "facebook.com": "Facebook",
    "ok.ru": "OK.ru",
    "pinterest.com": "Pinterest",
    "snapchat.com": "Snapchat",
    "streamable.com": "Streamable",
    "bitchute.com": "BitChute",
    "rumble.com": "Rumble",
}

HF_HOSTS = {"huggingface.co", "hf.co", "hf-mirror.com"}
STREAM_SUFFIXES = (".m3u8", ".mpd")


@dataclass(frozen=True)
class Route:
    kind: str  # direct | video | hf
    url: str
    site: str = ""
    reason: str = ""
    meta: dict = field(default_factory=dict)


def _host_matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def _normalize(raw: str) -> str:
    u = (raw or "").strip()
    if not u:
        raise ValueError("空链接")
    if u.startswith("hf://"):
        u = "https://huggingface.co/" + u[len("hf://"):].lstrip("/")
    if "://" not in u:
        u = "https://" + u
    return u


def _parse_hf(host: str, segs: list[str], url: str) -> Route | None:
    repo_type = "model"
    if segs and segs[0] in ("datasets", "spaces", "models"):
        repo_type = {"datasets": "dataset", "spaces": "space", "models": "model"}[segs[0]]
        segs = segs[1:]
    if len(segs) < 2:
        return None
    owner, name = segs[0], segs[1]
    rest = segs[2:]
    repo = f"{owner}/{name}"
    if rest and rest[0] in ("resolve", "raw"):
        # /resolve/ 或 /raw/ 才是文件本体 → 当作直链，用 aria2 多线程拉
        return Route("direct", url, "HuggingFace", "HF 单文件直链（aria2 分段）", {"filename": rest[-1]})
    revision = "main"
    include = ""
    single_file = False
    if rest and rest[0] in ("tree", "blob"):
        # /blob/ 是网页版文件页（不是文件本体），不能交给 aria2 直链；转交 hf download --include
        revision = rest[1] if len(rest) > 1 else "main"
        include = "/".join(rest[2:])
        single_file = rest[0] == "blob" and bool(include)
    meta = {"repo": repo, "repo_type": repo_type, "revision": revision, "include": include, "host": host}
    label = {"model": "模型", "dataset": "数据集", "space": "Space"}[repo_type]
    if single_file:
        return Route("hf", url, "HuggingFace", f"HF 单文件 {include} → hf download --include", meta)
    detail = f"{repo}" + (f" /{include}" if include else "")
    return Route("hf", url, "HuggingFace", f"HF {label} {detail} → hf download", meta)


def classify(raw: str) -> Route:
    url = _normalize(raw)
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if not host:
        raise ValueError(f"无法识别的链接: {raw}")

    path = parsed.path or ""
    segs = [s for s in path.split("/") if s]

    for hf_host in HF_HOSTS:
        if _host_matches(host, hf_host):
            route = _parse_hf(host, segs, url)
            if route:
                return route

    lower_path = path.lower()
    if lower_path.endswith(STREAM_SUFFIXES):
        return Route("video", url, "流媒体", "m3u8/mpd 分片流 → yt-dlp + ffmpeg 合并", {})

    for domain, label in VIDEO_HOSTS.items():
        if _host_matches(host, domain):
            return Route("video", url, label, f"{label} 视频页 → yt-dlp", {})

    return Route("direct", url, "", "普通直链 → aria2 多线程分段", {})


def display_name(route: Route) -> str:
    if route.kind == "hf":
        repo = route.meta.get("repo", "")
        include = route.meta.get("include", "")
        return f"{repo}/{include}" if include else repo
    if route.kind == "direct":
        name = route.meta.get("filename") or ""
        if name:
            return name
        last = urlparse(route.url).path.rstrip("/").split("/")[-1]
        return last or route.site or route.url[:60]
    return f"{route.site} 视频" if route.site else "视频"
