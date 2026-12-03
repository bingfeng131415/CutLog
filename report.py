"""审片报告：把一个视频版本的意见渲染成可打印的 HTML，再用无头 Chrome 转 PDF。

只用标准库 + 本机已装的 Chrome/Edge/Chromium；都没有时前端退回浏览器打印。
"""

import html
import os
import shutil
import subprocess
import tempfile
import time
from collections import Counter

import feishu

BROWSERS = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
]


def find_browser():
    for p in BROWSERS:
        if os.path.exists(p):
            return p
    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
        p = shutil.which(name)
        if p:
            return p
    return None


def preview_jpg(src_png, out_jpg, max_w=1600):
    """报告里用压缩过的 JPG，避免 PDF 太大；失败就用原图。"""
    if os.path.exists(out_jpg) and os.path.getmtime(out_jpg) >= os.path.getmtime(src_png):
        return True
    exe = shutil.which("ffmpeg")
    if not exe:
        return False
    os.makedirs(os.path.dirname(out_jpg), exist_ok=True)
    p = subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-y", "-i", src_png,
                        "-vf", "scale='min(%d,iw)':-2" % max_w, "-q:v", "3", out_jpg],
                       capture_output=True, timeout=60)
    return p.returncode == 0 and os.path.exists(out_jpg)


def to_pdf(url, out_path, timeout=90):
    exe = find_browser()
    if not exe:
        raise RuntimeError("没找到 Chrome / Edge，无法直接生成 PDF")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="cutlog-chrome-") as prof:
        p = subprocess.run([exe, "--headless=new", "--disable-gpu", "--no-first-run",
                            "--no-default-browser-check", "--user-data-dir=" + prof,
                            "--no-pdf-header-footer", "--virtual-time-budget=15000",
                            "--print-to-pdf=" + out_path, url],
                           capture_output=True, text=True, timeout=timeout)
    if not os.path.exists(out_path) or os.path.getsize(out_path) == 0:
        raise RuntimeError("PDF 生成失败: " + (p.stderr or "")[-300:])
    return out_path


def _e(s):
    return html.escape(str(s or ""))


def build_html(video, version, items, img_url, auto_print=False):
    """items: comments.json 里的意见；img_url(c) 返回这条意见在报告里用的图片 URL 或 None。"""
    glob = [c for c in items if c.get("scope") == "全局"]
    timed = sorted([c for c in items if c.get("scope") != "全局"], key=lambda c: c.get("t_start") or 0)
    pri = Counter(c.get("priority") for c in items)
    cat = Counter(c.get("category") or "未分类" for c in items)
    status = Counter(c.get("status") or "待改" for c in items)

    def badges(c):
        p = c.get("priority") or "建议"
        out = ['<span class="b scope">%s</span>' % _e(c.get("scope"))]
        if c.get("category"):
            out.append('<span class="b">%s</span>' % _e(c["category"]))
        out.append('<span class="b %s">%s</span>' % ("must" if p == "必改" else "sug", _e(p)))
        out.append('<span class="b st">%s</span>' % _e(c.get("status") or "待改"))
        return "".join(out)

    def card(c, n):
        img = img_url(c)
        fig = '<figure><img src="%s"></figure>' % _e(img) if img else ""
        return ('<section class="card%s"><div class="no">%d</div>%s<div class="body">'
                '<div class="ts">%s</div><div class="badges">%s</div>'
                '<p class="text">%s</p>%s</div></section>') % (
            "" if img else " noimg", n, fig, _e(c.get("timestamp")), badges(c),
            _e(c.get("text")) or '<span class="muted">（仅标注，无文字）</span>',
            ('<p class="note"><b>AI 备注：</b>%s</p>' % _e(c["agent_note"])) if c.get("agent_note") else "")

    n = 0
    glob_html = ""
    if glob:
        rows = []
        for c in glob:
            n += 1
            rows.append(card(c, n))
        glob_html = "<h2>全局意见</h2>" + "".join(rows)
    timed_html = ""
    if timed:
        rows = []
        for c in timed:
            n += 1
            rows.append(card(c, n))
        timed_html = "<h2>逐条意见（按时间）</h2>" + "".join(rows)

    def chips(counter, order=None):
        keys = order or sorted(counter, key=lambda k: -counter[k])
        return " · ".join("%s %d" % (_e(k), counter[k]) for k in keys if counter.get(k))

    summary = (
        '<div class="sum"><div><b>%d</b><span>条意见</span></div>'
        '<div><b class="must">%d</b><span>必改</span></div>'
        '<div><b>%d</b><span>建议</span></div></div>'
        '<p class="dist">类别：%s<br>状态：%s</p>'
    ) % (len(items), pri.get("必改", 0), pri.get("建议", 0),
         chips(cat) or "—", chips(status, feishu.STATUSES) or "—")

    empty = '<p class="muted">这个版本还没有意见。</p>' if not items else ""
    script = "<script>window.onload=()=>setTimeout(()=>window.print(),300)</script>" if auto_print else ""
    return TEMPLATE % {
        "title": _e("审片报告 · %s %s" % (video, version)),
        "video": _e(video), "version": _e(version),
        "date": time.strftime("%Y-%m-%d %H:%M"),
        "summary": summary, "body": glob_html + timed_html + empty, "script": script,
    }


TEMPLATE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>%(title)s</title>
<style>
@page { size: A4; margin: 14mm 14mm 16mm; @bottom-center { content: counter(page) " / " counter(pages); font: 9px -apple-system, "PingFang SC", sans-serif; color: #999; } }
* { box-sizing: border-box; }
body { margin: 0; font: 11.5px/1.6 -apple-system, BlinkMacSystemFont, "PingFang SC", "Helvetica Neue", sans-serif; color: #1d1d1f; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
.page { max-width: 182mm; margin: 0 auto; padding: 8mm 0; }
header { border-bottom: 2px solid #1d1d1f; padding-bottom: 10px; margin-bottom: 14px; display: flex; align-items: flex-end; gap: 16px; }
header h1 { font-size: 22px; margin: 0; letter-spacing: .5px; }
header .v { font-size: 13px; color: #555; }
header .d { margin-left: auto; color: #888; font-size: 10.5px; text-align: right; }
.sum { display: flex; gap: 28px; margin: 6px 0 4px; }
.sum div { display: flex; align-items: baseline; gap: 5px; }
.sum b { font-size: 24px; font-weight: 700; }
.sum span { color: #666; }
.dist { color: #555; margin: 4px 0 6px; }
h2 { font-size: 13.5px; margin: 20px 0 8px; padding-bottom: 4px; border-bottom: 1px solid #ddd; }
.card { display: flex; gap: 12px; padding: 10px 0; border-bottom: 1px solid #eee; break-inside: avoid; page-break-inside: avoid; }
.no { flex: none; width: 20px; height: 20px; border-radius: 50%%; background: #1d1d1f; color: #fff; font-size: 10.5px; font-weight: 600; display: flex; align-items: center; justify-content: center; margin-top: 2px; }
figure { margin: 0; flex: 0 1 auto; max-width: 56%%; }
figure img { display: block; max-width: 100%%; max-height: 86mm; border-radius: 4px; }
.body { flex: 1; min-width: 0; }
.ts { font: 600 12px ui-monospace, Menlo, monospace; color: #b45309; }
.badges { margin: 4px 0 6px; display: flex; flex-wrap: wrap; gap: 4px; }
.b { font-size: 10px; padding: 0 6px; border-radius: 3px; background: #f0f0f2; color: #444; line-height: 17px; }
.b.must, b.must { color: #d92d20; }
.b.must { background: #fde8e7; }
.b.sug { background: #e7f0fd; color: #1f5fbf; }
.b.st { background: #fff; border: 1px solid #ddd; }
.text { margin: 0; white-space: pre-wrap; word-break: break-word; font-size: 12.5px; }
.muted { color: #999; }
.note { margin: 6px 0 0; font-size: 11px; color: #3b6f66; background: #eef8f6; border-left: 2px solid #2fa891; padding: 4px 7px; border-radius: 3px; white-space: pre-wrap; }
.note b { font-weight: 600; }
footer { margin-top: 18px; color: #aaa; font-size: 9.5px; text-align: center; }
@media screen { body { background: #e9e9ec; } .page { background: #fff; padding: 14mm; margin: 16px auto; box-shadow: 0 2px 16px rgba(0,0,0,.12); } }
</style></head>
<body><div class="page">
<header><div><h1>审片报告</h1><div class="v">%(video)s · %(version)s</div></div><div class="d">导出时间<br>%(date)s</div></header>
%(summary)s
%(body)s
<footer>由 CutLog 生成</footer>
</div>%(script)s</body></html>"""
