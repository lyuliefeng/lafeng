#!/usr/bin/env python3
"""纯标准库生成拉风图标：圆角青黛底 + 白色飞燕。

输出：
  build/icon.png / build/icon.icns / build/icon.iconset/*
  assets/trayTemplate.png (16)  assets/trayTemplate@2x.png (32)
  assets/icon-256.png
"""

from __future__ import annotations

import struct
import subprocess
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
ASSETS = ROOT / "assets"

C_TOPLEFT = (26, 167, 155)   # #1aa79b 青
C_BOTRIGHT = (9, 84, 80)     # #095450 黛


def quad(p0, c, p1, n=14):
    pts = []
    for i in range(n + 1):
        t = i / n
        x = (1 - t) ** 2 * p0[0] + 2 * (1 - t) * t * c[0] + t * t * p1[0]
        y = (1 - t) ** 2 * p0[1] + 2 * (1 - t) * t * c[1] + t * t * p1[1]
        pts.append((x, y))
    return pts


# 1024 设计画布上的飞燕（身体 / 上翼 / 尾叉），三者并集
BODY = [
    (818, 388), (778, 348),
    *quad((778, 348), (600, 415), (400, 555), 14),
    (368, 592),
    *quad((368, 592), (585, 612), (725, 418), 14),
    (770, 398),
]
WING_UP = [
    (462, 486),
    *quad((462, 486), (355, 300), (226, 150), 14),
    *quad((226, 150), (398, 322), (588, 462), 14),
]
WING_LOW = [
    (492, 545),
    *quad((492, 545), (420, 655), (288, 742), 12),
    *quad((288, 742), (405, 640), (540, 568), 12),
]
TAIL = [(398, 548), (148, 596), (262, 590), (196, 712), (414, 606)]
BIRD_POLYS = [BODY, WING_UP, WING_LOW, TAIL]


def png_bytes(width, height, rgba: bytes) -> bytes:
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)
        raw += rgba[y * stride:(y + 1) * stride]
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + chunk(b"IEND", b""))


def fill_polygon(buf: bytearray, w: int, h: int, pts) -> None:
    """扫描线填充多边形（奇偶规则），buf 为 w*h 的 0/1 字节数组，结果取并集。"""
    edges = []
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        if y0 == y1:
            continue
        edges.append((x0, y0, x1, y1))
    ys = [p[1] for p in pts]
    y_min = max(0, int(min(ys)))
    y_max = min(h - 1, int(max(ys)) + 1)
    for y in range(y_min, y_max + 1):
        yc = y + 0.5
        xs = []
        for x0, y0, x1, y1 in edges:
            if (y0 <= yc < y1) or (y1 <= yc < y0):
                xs.append(x0 + (yc - y0) * (x1 - x0) / (y1 - y0))
        xs.sort()
        for i in range(0, len(xs) - 1, 2):
            xa = max(0, int(xs[i] + 0.5))
            xb = min(w, int(xs[i + 1] + 0.5))
            if xb > xa:
                buf[y * w + xa:y * w + xb] = b"\x01" * (xb - xa)


def render_master(size: int, ss: int = 2, bird_only: bool = False) -> tuple[int, bytearray]:
    """在 size*ss 分辨率渲染，再面积平均降采样到 size，返回 RGBA。"""
    W = size * ss
    k = W / 1024.0

    bird = bytearray(W * W)
    for poly in BIRD_POLYS:
        fill_polygon(bird, W, W, [(x * k, y * k) for x, y in poly])

    # 1) 高分辨率合成（float 预乘）
    if bird_only:
        hi = bytearray(W * W * 4)
        for y in range(W):
            row = y * W
            for x in range(W):
                if bird[row + x]:
                    i = (row + x) * 4
                    hi[i:i + 4] = b"\x0a\x0a\x0a\xff"  # 模板图用纯黑，系统按 alpha 反色
    else:
        hi = bytearray(W * W * 4)
        radius = 212.0 * k
        inset = 58.0 * k
        for y in range(W):
            row = y * W
            fy = y + 0.5
            for x in range(W):
                fx = x + 0.5
                pts = []
                # 圆角矩形内侧
                cx = min(max(fx, inset + radius), W - inset - radius)
                cy = min(max(fy, inset + radius), W - inset - radius)
                dx, dy = fx - cx, fy - cy
                if dx * dx + dy * dy > radius * radius:
                    continue
                if fx < inset or fx > W - inset or fy < inset or fy > W - inset:
                    continue
                t = (fx + fy) / (2.0 * W)
                t = t * t * (3 - 2 * t) * 0.35 + t * 0.65
                r = C_TOPLEFT[0] + (C_BOTRIGHT[0] - C_TOPLEFT[0]) * t
                g = C_TOPLEFT[1] + (C_BOTRIGHT[1] - C_TOPLEFT[1]) * t
                b = C_TOPLEFT[2] + (C_BOTRIGHT[2] - C_TOPLEFT[2]) * t
                # 左上高光
                hx, hy = fx - W * 0.26, fy - W * 0.18
                hl = max(0.0, 1.0 - (hx * hx + hy * hy) / (W * W * 0.28))
                if hl > 0:
                    r += 26 * hl
                    g += 30 * hl
                    b += 22 * hl
                if bird[row + x]:
                    r, g, b = 255, 253, 247
                i = (row + x) * 4
                hi[i] = min(255, int(r)) if not bird[row + x] else 255
                hi[i + 1] = min(255, int(g)) if not bird[row + x] else 253
                hi[i + 2] = min(255, int(b)) if not bird[row + x] else 247
                hi[i + 3] = 255

    # 2) 按 alpha 加权盒式降采样 ss×ss
    if ss == 2:
        return size, _halve(hi, W, W)
    return size, _halve(hi, W, W)


def _halve(src: bytearray, w: int, h: int) -> bytearray:
    nw, nh = w // 2, h // 2
    out = bytearray(nw * nh * 4)
    for y in range(nh):
        r0 = (2 * y) * w * 4
        r1 = (2 * y + 1) * w * 4
        for x in range(nw):
            a_sum = r_sum = g_sum = b_sum = 0
            for idx in (r0 + 8 * x, r0 + 8 * x + 4, r1 + 8 * x, r1 + 8 * x + 4):
                a = src[idx + 3]
                if a:
                    r_sum += src[idx] * a
                    g_sum += src[idx + 1] * a
                    b_sum += src[idx + 2] * a
                    a_sum += a
            o = (y * nw + x) * 4
            if a_sum:
                out[o] = r_sum // a_sum
                out[o + 1] = g_sum // a_sum
                out[o + 2] = b_sum // a_sum
                out[o + 3] = a_sum // 4
    return out


def scale(img: bytearray, size: int) -> bytearray:
    cur = img
    s = size
    while s > 1:
        cur = _halve(cur, s, s)
        s //= 2
    return cur


def write(path: Path, size: int, rgba: bytearray) -> None:
    if not path.parent.exists():
        path.parent.mkdir(parents=True)
    path.write_bytes(png_bytes(size, size, rgba))


def main() -> None:
    for d in (BUILD, ASSETS):
        if not d.exists():
            d.mkdir(parents=True)

    size, img = render_master(1024, 2)
    by = {1024: img}
    cur, s = img, 1024
    while s > 16:
        cur = _halve(cur, s, s)
        s //= 2
        by[s] = cur
        # 1024->512->...->16 ; 32->16 一步只能取 16 需从 32 再半
    # 补充 16（512 链已到 16）
    write(BUILD / "icon.png", 1024, img)
    iconset = BUILD / "icon.iconset"
    mapping = [
        ("icon_16x16.png", 16), ("icon_16x16@2x.png", 32),
        ("icon_32x32.png", 32), ("icon_32x32@2x.png", 64),
        ("icon_128x128.png", 128), ("icon_128x128@2x.png", 256),
        ("icon_256x256.png", 256), ("icon_256x256@2x.png", 512),
        ("icon_512x512.png", 512), ("icon_512x512@2x.png", 1024),
    ]
    for name, sz in mapping:
        write(iconset / name, sz, by[sz])
    write(ASSETS / "icon-256.png", 256, by[256])

    # 渲染层自带一份（打包后前端目录自包含）
    r_assets = ROOT / "renderer" / "assets"
    if not r_assets.exists():
        r_assets.mkdir(parents=True)
    write(r_assets / "icon-256.png", 256, by[256])

    # 浏览器扩展图标
    ext_icons = ROOT / "extension" / "icons"
    if not ext_icons.exists():
        ext_icons.mkdir(parents=True)
    for sz in (16, 32, 128):
        write(ext_icons / f"{sz}.png", sz, by[sz])

    try:
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(BUILD / "icon.icns")], check=True)
        print("icns written")
    except Exception as e:
        print("iconutil skipped:", e)

    # 托盘模板图（透明底 + 黑色飞燕，裁切居中）
    _, timg = render_master(256, 2, bird_only=True)
    # 裁切到内容边界
    minx, miny, maxx, maxy = 256, 256, -1, -1
    for y in range(256):
        for x in range(256):
            if timg[(y * 256 + x) * 4 + 3] > 8:
                minx, miny = min(minx, x), min(miny, y)
                maxx, maxy = max(maxx, x), max(maxy, y)
    crop_w, crop_h = maxx - minx + 1, maxy - miny + 1
    sq = int(max(crop_w, crop_h) * 1.0)
    canvas = bytearray(256 * 256 * 4)
    ox = (256 - crop_w) // 2 - minx
    oy = (256 - crop_h) // 2 - miny
    for y in range(max(0, miny), min(256, maxy + 1)):
        for x in range(max(0, minx), min(256, maxx + 1)):
            i = (y * 256 + x) * 4
            if timg[i + 3]:
                tx, ty = x + ox, y + oy
                if 0 <= tx < 256 and 0 <= ty < 256:
                    j = (ty * 256 + tx) * 4
                    canvas[j:j + 4] = b"\x00\x00\x00\xff"
    t32 = _halve(canvas, 256, 256)  # 128
    t32 = _halve(t32, 128, 128)    # 64
    t32 = _halve(t32, 64, 64)      # 32
    t16 = _halve(t32, 32, 32)      # 16
    write(ASSETS / "trayTemplate@2x.png", 32, t32)
    write(ASSETS / "trayTemplate.png", 16, t16)

    # 目录里的应用窗口小图标（512）
    write(ASSETS / "icon-512.png", 512, by[512])
    print("icons done:", sorted(p.name for p in ASSETS.iterdir()))


if __name__ == "__main__":
    main()
