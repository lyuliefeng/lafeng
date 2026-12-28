"""端到端测试用的本地文件服务：支持 Range 的 /test.bin（3 MB）和涓流速度的 /slow.bin。

用法：python3 tests/fixture_server.py 18991
"""

from __future__ import annotations

import random
import shutil
import subprocess
import sys
import tempfile
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SIZE = 3 * 1024 * 1024
DATA = bytes(random.Random(42).randbytes(SIZE))


def make_clip() -> bytes | None:
    """用 ffmpeg 生成 1 秒带音轨的测试 MP4，用来验证 yt-dlp 链路。"""
    if not shutil.which("ffmpeg"):
        return None
    out = Path(tempfile.mkdtemp(prefix="dlkit-clip-")) / "clip.mp4"
    try:
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y",
             "-f", "lavfi", "-i", "testsrc=size=320x240:rate=15:duration=1",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
             "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-shortest", "-movflags", "+faststart", str(out)],
            check=True, capture_output=True, timeout=60,
        )
        return out.read_bytes() if out.exists() and out.stat().st_size > 0 else None
    except Exception:
        return None


CLIP = make_clip()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _serve(self, head_only: bool = False):
        name = self.path.split("?")[0].rsplit("/", 1)[-1]
        if name == "test.bin":
            data, step, delay = DATA, 128 * 1024, 0.0
        elif name == "slow.bin":
            data, step, delay = DATA, 16 * 1024, 0.15
        elif name == "clip.mp4" and CLIP:
            data, step, delay = CLIP, 64 * 1024, 0.0
        else:
            self.send_error(404)
            return

        total = len(data)
        start, end = 0, total - 1
        status = 200
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes="):
            spec = rng[6:].split(",")[0].strip()
            a, _, b = spec.partition("-")
            if a:
                start = int(a)
            if b:
                end = int(b)
            elif not a:
                start = max(0, total - int(b or 0))
            end = min(end, total - 1)
            if start > end or start >= total:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{total}")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            status = 206

        body = data[start:end + 1]
        self.send_response(status)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if head_only:
            return
        for i in range(0, len(body), step):
            try:
                self.wfile.write(body[i:i + step])
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                return
            if delay:
                time.sleep(delay)

    def do_GET(self):
        self._serve(False)

    def do_HEAD(self):
        self._serve(True)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18991
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.daemon_threads = True
    print(f"fixture server on http://127.0.0.1:{port}", flush=True)
    srv.serve_forever()
