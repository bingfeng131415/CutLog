"""一版看完 → 渲染新版本：server.py 和 agent_queue.py 共用的小工具。

一条视频的一个版本（<视频名>__<版本>/）里有两份文件，各自只有一方写：
- round.json   server.py 写：本人点了「这一版看完了」 {video_name, version, closed_ms, closed_at}
- render.json  agent_queue.py 写：渲染任务的进度 {for, key, state, new_version, output, included, note, …}
  for == round.closed_ms 表示这次「看完了」已经派过渲染；state: rendering / done / failed

Claude 改意见只改工程源码，不渲染；本人点了「看完了」、这一版没有待改/处理中的意见时，
agent_queue.py poll 才派一个渲染任务。新版本号取已有的最大版本号 + 1，不覆盖已有文件。
"""

import hashlib
import json
import os
import re

import paths

VERSION_RE = re.compile(r"[_\-\s.（(]*(?:v|V|ver|版本)\s*(\d+(?:\.\d+)?)[)）]?$")
MEDIA_EXT = (".mp4", ".mov", ".m4v", ".webm", ".mkv")
SKIP_DIRS = {"node_modules", ".git", "_review", ".cache", "dist-cache", "__pycache__"}


def safe_name(s):
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", (s or "").strip())
    return s[:80] or "未命名"


def split_version(filename):
    """"口播_v3.mp4" -> ("口播", "v3")；没写版本号时默认 v1。"""
    stem = os.path.splitext(filename)[0]
    m = VERSION_RE.search(stem)
    if m and m.start() > 0:
        return stem[:m.start()], "v" + m.group(1)
    return stem, "v1"


def version_num(v):
    m = re.match(r"^\s*(?:v|V|ver|版本)?\s*(\d+(?:\.\d+)?)\s*$", v or "")
    return float(m.group(1)) if m else None


def vdir(video, version):
    return os.path.join(paths.DATA, safe_name(video) + "__" + safe_name(version or "v1"))


def key_of(video, version):
    """渲染任务的短 id（事件 subject 只收 ASCII）。"""
    return "r" + hashlib.sha1(("%s\n%s" % (video, version or "v1")).encode("utf-8")).hexdigest()[:10]


def read_json(p, default=None):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {} if default is None else default


def write_json(p, obj):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def round_path(video, version):
    return os.path.join(vdir(video, version), "round.json")


def render_path(video, version):
    return os.path.join(vdir(video, version), "render.json")


def load_round(video, version):
    return read_json(round_path(video, version))


def load_render(video, version):
    return read_json(render_path(video, version))


def round_state(rd, rn):
    """open（还没点看完了）/ waiting（点了，等改完或等领）/ rendering / done / failed"""
    closed = rd.get("closed_ms")
    if not closed:
        return "open"
    if rn.get("for") == closed:
        return rn.get("state") or "waiting"
    return "waiting"


def project_dir(video, version):
    return (read_json(os.path.join(vdir(video, version), "session.json")).get("project_dir") or "").strip()


def _media_versions(folder, video, depth=2):
    """folder 下（最多 depth 层）同一视频名的视频文件版本号。"""
    found = []
    if not folder or not os.path.isdir(folder):
        return found
    base = folder.rstrip(os.sep).count(os.sep)
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        if root.count(os.sep) - base >= depth:
            dirs[:] = []
        for name in files:
            if name.lower().endswith(MEDIA_EXT):
                n, v = split_version(name)
                if n == video and version_num(v) is not None:
                    found.append(version_num(v))
    return found


def next_output(video, version, proj, video_path=None):
    """新版本号和输出路径：已有最大版本号 + 1（看数据目录、工程目录、当前视频所在目录），不覆盖已有文件。

    当前视频在工程目录里时，新文件放在它旁边并沿用它的命名（口播V2.mp4 → 口播V3.mp4）；
    否则放工程目录根下：<视频名>_v<N>.mp4。
    """
    nums = [version_num(version) or 1]
    prefix = safe_name(video) + "__"
    if os.path.isdir(paths.DATA):
        for d in os.listdir(paths.DATA):
            if d.startswith(prefix):
                n = version_num(d[len(prefix):])
                if n is not None:
                    nums.append(n)
    nums += _media_versions(proj, video)
    if video_path:
        nums += _media_versions(os.path.dirname(video_path), video, depth=1)
    new = int(max(nums)) + 1

    proj_real = os.path.realpath(proj) if proj else ""
    vp_real = os.path.realpath(video_path) if video_path else ""
    in_proj = bool(proj_real and vp_real and vp_real.startswith(proj_real + os.sep))
    stem = os.path.splitext(os.path.basename(video_path or ""))[0]
    m = VERSION_RE.search(stem) if in_proj else None
    while True:
        if in_proj and m and m.start() > 0:
            name = stem[:m.start(1)] + str(new) + stem[m.end(1):] + os.path.splitext(video_path)[1]
            out = os.path.join(os.path.dirname(vp_real), name)
        else:
            out = os.path.join(proj_real or proj or "", "%s_v%d.mp4" % (safe_name(video), new))
        if not os.path.exists(out):
            return "v%d" % new, out
        new += 1
