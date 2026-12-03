#!/usr/bin/env python3
"""画 CutLog 的 App 图标（只用标准库），输出 mac/AppIcon.icns。

画面：深色圆角底 + 一块播放画面 + 红色批注椭圆圈 + 底部时间线和一个意见标记。
改完运行：python3 mac/make_icon.py
"""
import math
import os
import shutil
import struct
import subprocess
import tempfile
import zlib

N = 1024
HERE = os.path.dirname(os.path.abspath(__file__))


def rrect(px, py, cx, cy, hw, hh, r):
    qx, qy = abs(px - cx) - hw + r, abs(py - cy) - hh + r
    return math.hypot(max(qx, 0), max(qy, 0)) + min(max(qx, qy), 0) - r


def tri(px, py, pts):
    d = -1e9
    for i in range(3):
        (x1, y1), (x2, y2) = pts[i], pts[(i + 1) % 3]
        ex, ey = x2 - x1, y2 - y1
        l = math.hypot(ex, ey)
        d = max(d, ((py - y1) * ex - (px - x1) * ey) / l)
    return d


def ellipse_ring(px, py, cx, cy, rx, ry, ang, w):
    c, s = math.cos(ang), math.sin(ang)
    x, y = (px - cx) * c + (py - cy) * s, -(px - cx) * s + (py - cy) * c
    k = math.hypot(x / rx, y / ry)
    return abs((k - 1) * min(rx, ry)) - w / 2


def cov(d):  # 有符号距离 → 覆盖率（1px 抗锯齿）
    return min(1.0, max(0.0, 0.5 - d))


def over(dst, rgb, a):
    return tuple(dst[i] * (1 - a) + rgb[i] * a for i in range(3)), a


def render():
    rows = []
    play = [(452, 380), (452, 560), (598, 470)]
    for y in range(N):
        row = bytearray([0])
        for x in range(N):
            px, py = x + 0.5, y + 0.5
            bg = rrect(px, py, 512, 512, 412, 412, 186)
            a0 = cov(bg)
            if a0 <= 0:
                row += b"\0\0\0\0"
                continue
            t = (py - 100) / 824
            col = (30 - 10 * t, 33 - 10 * t, 42 - 10 * t)                       # 底色，上浅下深
            col, _ = over(col, (46, 52, 64), cov(rrect(px, py, 512, 450, 310, 200, 40)))   # 画面
            col, _ = over(col, (240, 242, 246), cov(tri(px, py, play)))                     # 播放键
            col, _ = over(col, (255, 59, 59), cov(ellipse_ring(px, py, 540, 440, 225, 140, -0.18, 26)))  # 红圈
            col, _ = over(col, (70, 76, 90), cov(rrect(px, py, 512, 760, 310, 9, 9)))     # 时间线
            col, _ = over(col, (240, 242, 246), cov(rrect(px, py, 357, 760, 155, 9, 9)))  # 已播放
            col, _ = over(col, (255, 59, 59), cov(rrect(px, py, 640, 760, 12, 34, 12)))   # 意见标记
            row += bytes([int(round(c)) for c in col]) + bytes([int(round(a0 * 255))])
        rows.append(bytes(row))
    raw = b"".join(rows)

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", N, N, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def main():
    tmp = tempfile.mkdtemp()
    png = os.path.join(tmp, "icon.png")
    with open(png, "wb") as f:
        f.write(render())
    iconset = os.path.join(tmp, "AppIcon.iconset")
    os.makedirs(iconset)
    for size in (16, 32, 128, 256, 512):
        for scale in (1, 2):
            px = size * scale
            name = "icon_%dx%d%s.png" % (size, size, "@2x" if scale == 2 else "")
            subprocess.run(["sips", "-z", str(px), str(px), png, "--out", os.path.join(iconset, name)],
                           check=True, capture_output=True)
    out = os.path.join(HERE, "AppIcon.icns")
    subprocess.run(["iconutil", "-c", "icns", iconset, "-o", out], check=True)
    shutil.copy(png, os.path.join(HERE, "AppIcon.png"))
    shutil.rmtree(tmp)
    print(out)


if __name__ == "__main__":
    main()
