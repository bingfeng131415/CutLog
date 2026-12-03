#!/usr/bin/env python3
"""CutLog 本地后端：只用 Python 标准库，监听 127.0.0.1。

- 提供 web/ 静态页面和数据目录（paths.DATA）下的截图
- /video/<vid> 带 Range 的本地视频流
- ffmpeg 截原分辨率帧
- 意见存 <数据目录>/data/<视频名>__<版本>/comments.json，后台线程同步到飞书（feishu.py）
"""

import base64
import json
import mimetypes
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import paths  # noqa: F401  先定好数据目录、补全 PATH
import feishu
import report
import rounds
from rounds import safe_name, split_version

ROOT = paths.APP
feishu.CWD = paths.HOME
WEB = os.path.join(ROOT, "web")
DATA = paths.DATA
CONFIG_PATH = paths.CONFIG_PATH

DEFAULT_CONFIG = {
    "port": 8765,
    "open_browser": True,
    "feishu": {
        "enabled": True,
        "identity": "user",
        "base_name": "短视频审片意见",
        "table_name": "审片意见",
        "base_token": "",
        "table_id": "",
        "url": "",
    },
    # Agent 改片：工程目录必须在 root 下才会被领走（root 也是 AI 工具改片时的工作目录）
    "agent": {"root": "~/Projects", "stale_minutes": 90},
}

LOCK = threading.RLock()          # 保护 comments.json / config.json 读写
SETUP_LOCK = threading.Lock()     # 首次建表（慢，不能占着 LOCK）
VIDEOS = {}                       # vid -> 已注册的本地视频绝对路径（只服务这些文件）
SYNC_Q = queue.Queue()


# ---------- 配置 ----------

def load_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8") as f:
            user = json.load(f)
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    return cfg


def save_config(cfg):
    with LOCK:
        tmp = CONFIG_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
        os.replace(tmp, CONFIG_PATH)


CONFIG = load_config()
if not os.path.exists(CONFIG_PATH):
    save_config(CONFIG)


# ---------- 会话 / 意见存储 ----------

def session_dir(video, version):
    d = os.path.join(DATA, safe_name(video) + "__" + safe_name(version or "v1"))
    os.makedirs(os.path.join(d, "frames"), exist_ok=True)
    os.makedirs(os.path.join(d, "marked"), exist_ok=True)
    return d


def comments_path(video, version, create=True):
    if not create:
        return os.path.join(DATA, safe_name(video) + "__" + safe_name(version or "v1"), "comments.json")
    return os.path.join(session_dir(video, version), "comments.json")


def load_comments(video, version):
    p = comments_path(video, version, create=False)
    with LOCK:
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as f:
            return json.load(f)


def save_comments(video, version, items):
    p = comments_path(video, version)
    with LOCK:
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False, indent=2)
        os.replace(tmp, p)


def update_comment(video, version, cid, **changes):
    with LOCK:
        items = load_comments(video, version)
        for c in items:
            if c["id"] == cid:
                c.update(changes)
                save_comments(video, version, items)
                return c
    return None


def agent_root():
    return os.path.realpath(os.path.expanduser((CONFIG.get("agent") or {}).get("root") or "~/Projects"))


def tilde(path):
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path and (path == home or path.startswith(home + os.sep)) else (path or "")


def under_root(path):
    if not path:
        return False
    p = os.path.realpath(os.path.expanduser(path))
    root = agent_root()
    return p == root or p.startswith(root + os.sep)


def session_info_path(video, version):
    return os.path.join(DATA, safe_name(video) + "__" + safe_name(version or "v1"), "session.json")


def load_session(video, version):
    """这条视频这个版本的设置。还没设过工程目录时，沿用同一视频最近一版的（v3 自动用 v2 的工程目录）。"""
    p = session_info_path(video, version)
    with LOCK:
        info = rounds.read_json(p, {})
    if "project_dir" not in info:  # 设成空字符串 = 本人清掉了，不再沿用
        src = inherit_project_dir(video, version)
        if src:
            info.update(project_dir=src[1], inherited_from=src[0])
            save_session(video, version, info)
    return info


def inherit_project_dir(video, version):
    """同一视频其他版本里版本号最大、工程目录还在的那个：(版本, 目录)。"""
    prefix = safe_name(video) + "__"
    best = None
    for d in os.listdir(DATA) if os.path.isdir(DATA) else []:
        if not d.startswith(prefix) or d == prefix + safe_name(version or "v1"):
            continue
        n = rounds.version_num(d[len(prefix):])
        sp = os.path.join(DATA, d, "session.json")
        if n is None or not os.path.isfile(sp):
            continue
        try:
            with open(sp, encoding="utf-8") as f:
                pd = (json.load(f).get("project_dir") or "").strip()
        except (OSError, ValueError):
            continue
        if pd and os.path.isdir(pd) and (best is None or n > best[0]):
            best = (n, d[len(prefix):], pd)
    return (best[1], best[2]) if best else None


def last_render(rn):
    """最近一次出成的版本（这次渲染中 / 失败时，看 prev）。"""
    src = rn if rn.get("state") == "done" else (rn.get("prev") or {})
    if not src.get("new_version") or not src.get("output"):
        return None
    return {"version": src["new_version"], "output": src["output"],
            "included": src.get("included") or [], "finished_ms": src.get("finished_ms")}


def round_info(video, version):
    """「这一版看完了」的进度，给侧边栏用。"""
    version = version or "v1"
    items = load_comments(video, version)
    rd, rn = rounds.load_round(video, version), rounds.load_render(video, version)
    state = rounds.round_state(rd, rn)
    info = {
        "state": state,
        "count": len(items),
        "remaining": sum(1 for c in items if c.get("status") in ("待改", "处理中")),
        "asks": sum(1 for c in items if c.get("status") == "需确认"),
        "unsynced": sum(1 for c in items if (c.get("sync") or {}).get("state") in ("pending", "error")),
        "closed_at": rd.get("closed_at"),
        "note": (rn.get("note") or "") if state in ("failed", "done") else "",
        "new_version": rn.get("new_version") if state in ("rendering", "done", "failed") else None,
        # 已出过的版本（再点一次「看完了」之后也保留，侧边栏标「已进 vN」用）
        "last": last_render(rn),
    }
    if not info["new_version"]:
        pd = load_session(video, version).get("project_dir") or ""
        vpath = next((c.get("video_path") for c in items if c.get("video_path")), None)
        if pd and os.path.isdir(pd):
            info["new_version"] = rounds.next_output(video, version, pd, vpath)[0]
    return info


def save_session(video, version, info):
    session_dir(video, version)
    with LOCK:
        rounds.write_json(session_info_path(video, version), info)


def remove_files(c):
    """删意见时一起删它的原始帧、标注图和报告图（只删数据目录里的）。"""
    d = os.path.join(DATA, safe_name(c.get("video_name")) + "__" + safe_name(c.get("version") or "v1"))
    files = [os.path.join(d, "report_img", c["id"] + ".jpg")]
    for k in ("frame", "marked"):
        if (c.get(k) or "").startswith("/data/"):
            files.append(os.path.join(DATA, urllib.parse.unquote(c[k][6:])))
    root = os.path.realpath(DATA) + os.sep
    for f in files:
        f = os.path.realpath(f)
        if f.startswith(root) and os.path.isfile(f):
            try:
                os.remove(f)
            except OSError:
                pass


def rel_data(path):
    return "/data/" + urllib.parse.quote(os.path.relpath(path, DATA))


def fmt_time(t):
    t = max(0.0, float(t or 0))
    h = int(t // 3600)
    m = int((t % 3600) // 60)
    s = t - h * 3600 - m * 60
    if h:
        return "%d:%02d:%05.2f" % (h, m, s)
    return "%02d:%05.2f" % (m, s)


def timestamp_text(scope, t0, t1):
    if scope == "全局":
        return "全局"
    if scope == "片段" and t1 is not None:
        return "%s – %s" % (fmt_time(t0), fmt_time(t1))
    return fmt_time(t0)


# ---------- 视频 / ffmpeg ----------

def ffprobe(path):
    exe = shutil.which("ffprobe")
    if not exe:
        return {}
    try:
        p = subprocess.run([exe, "-v", "error", "-select_streams", "v:0",
                            "-show_entries", "stream=width,height,r_frame_rate:format=duration",
                            "-of", "json", path], capture_output=True, text=True, timeout=20)
        d = json.loads(p.stdout or "{}")
    except Exception:
        return {}
    st = (d.get("streams") or [{}])[0]
    fps = 30.0
    try:
        a, b = st.get("r_frame_rate", "30/1").split("/")
        fps = float(a) / float(b) if float(b) else 30.0
    except Exception:
        pass
    return {"width": st.get("width"), "height": st.get("height"), "fps": round(fps, 3),
            "duration": float((d.get("format") or {}).get("duration") or 0)}


def grab_frame(path, t, out):
    exe = shutil.which("ffmpeg")
    if not exe:
        raise RuntimeError("找不到 ffmpeg")
    p = subprocess.run([exe, "-hide_banner", "-loglevel", "error", "-ss", "%.3f" % max(0, t),
                        "-i", path, "-frames:v", "1", "-y", out],
                       capture_output=True, text=True, timeout=60)
    if p.returncode != 0 or not os.path.exists(out):
        raise RuntimeError("ffmpeg 截帧失败: " + (p.stderr or "")[-300:])


def pick_file():
    script = ('set f to choose file with prompt "选择要审的视频" of type '
              '{"public.movie", "public.mpeg-4", "com.apple.quicktime-movie"}\n'
              'POSIX path of f')
    p = subprocess.run(["osascript", "-e", 'tell application "System Events" to activate',
                        "-e", script], capture_output=True, text=True)
    return osa_result(p)


def osa_result(p):
    """选文件框的结果：用户点了取消（-128）返回 None；没有自动化权限等其他错误要告诉用户。"""
    if p.returncode == 0:
        return p.stdout.strip() or None
    err = p.stderr or ""
    if "-128" in err:
        return None
    if "-1743" in err or "not allowed" in err.lower():
        raise RuntimeError("macOS 没允许 CutLog 弹出选择框：打开「系统设置 → 隐私与安全性 → 自动化」，"
                           "允许运行 CutLog 的程序（终端或 python3）控制「System Events」，再点一次")
    raise RuntimeError("弹不出选择框：" + err.strip()[-200:])


def resolve_dropped(name, size):
    """浏览器拖入只给文件名和大小：用 Spotlight 找同名同大小的文件。"""
    cands = []
    try:
        q = "kMDItemFSName == '%s'" % name.replace("'", "\\'")
        p = subprocess.run(["mdfind", q], capture_output=True, text=True, timeout=10)
        cands = [l for l in p.stdout.splitlines() if l]
    except Exception:
        pass
    hit = _first_match(cands, size)
    if hit:
        return hit
    # Spotlight 没收录（刚下载、索引关了）：再到常用目录里找，跳过隐藏目录和依赖目录
    home = os.path.expanduser("~")
    for d in ["Desktop", "Downloads", "Movies", "Documents", "Projects"]:
        base = os.path.join(home, d)
        for dirpath, dirnames, filenames in os.walk(base):
            if dirpath[len(base):].count(os.sep) >= 4:
                dirnames[:] = []
            dirnames[:] = [x for x in dirnames if not x.startswith(".") and x not in SKIP_DIRS]
            if name in filenames:
                hit = _first_match([os.path.join(dirpath, name)], size)
                if hit:
                    return hit
    return None


SKIP_DIRS = {"node_modules", "__pycache__", "venv", ".venv", "Library", "build", "dist", "target"}


def _first_match(cands, size):
    for c in cands:
        try:
            if os.path.isfile(c) and (not size or os.path.getsize(c) == int(size)):
                return c
        except (OSError, ValueError):
            pass
    return None


VIDEO_EXTS = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".mpg", ".mpeg", ".ts", ".mts", ".m2ts", ".3gp", ".flv", ".wmv"}


def register_video(path):
    path = os.path.abspath(os.path.expanduser(path))
    if os.path.splitext(path)[1].lower() not in VIDEO_EXTS:
        raise RuntimeError("只能打开视频文件（%s）" % " ".join(sorted(VIDEO_EXTS)))
    if not os.path.isfile(path):
        raise RuntimeError("文件不存在: " + path)
    vid = uuid.uuid5(uuid.NAMESPACE_URL, path).hex[:12]
    VIDEOS[vid] = path
    name = os.path.basename(path)
    info = ffprobe(path)
    video_name, version = split_version(name)
    info.update({"vid": vid, "path": path, "name": name, "video_name": video_name,
                 "version": version, "url": "/video/" + vid})
    return info


# ---------- 飞书同步 ----------

def feishu_fields(c):
    f = {
        "视频名": c["video_name"],
        "版本": c["version"],
        "范围": [c["scope"]],
        "时间戳": c["timestamp"],
        "意见": c["text"],
        "类别": [c["category"]] if c.get("category") else None,
        "优先级": [c["priority"]] if c.get("priority") else None,
        "状态": [c.get("status") or "待改"],
        "本地ID": c["id"],
        "工程目录": load_session(c["video_name"], c["version"]).get("project_dir") or None,
    }
    if c["scope"] != "全局":
        f["秒数"] = round(c["t_start"], 2)
    if c["scope"] == "片段" and c.get("t_end") is not None:
        f["结束秒数"] = round(c["t_end"], 2)
    return {k: v for k, v in f.items() if v is not None}


def _patch_sync(video, version, cid, patch):
    with LOCK:
        items = load_comments(video, version)
        for c in items:
            if c["id"] == cid:
                c["sync"] = dict(c.get("sync") or {}, **patch)
                save_comments(video, version, items)
                return


def _finish_sync(video, version, cid, rev0, sync, attached0, created):
    """写回同步结果。同步途中意见被编辑过（rev 变了）就合并标记并重新排队。"""
    requeue = False
    with LOCK:
        items = load_comments(video, version)
        cur = next((x for x in items if x["id"] == cid), None)
        if cur is None:
            orphan = created and sync.get("record_id")
        else:
            orphan = None
            if cur.get("rev", 0) == rev0:
                cur["sync"] = sync
            else:
                m = dict(cur.get("sync") or {})
                m["record_id"] = sync.get("record_id") or m.get("record_id")
                if sync.get("attached") and not attached0 and not m.get("attached"):
                    m["replace"] = True  # 刚传上去的是编辑前的旧图
                m["state"] = "pending"
                cur["sync"] = m
                requeue = True
            save_comments(video, version, items)
    if orphan:  # 同步途中本地已删除：把刚建的飞书记录也删掉
        try:
            feishu.delete_record(CONFIG, orphan)
        except Exception:
            pass
    if requeue:
        SYNC_Q.put((video, version, cid))


def sync_one(video, version, cid):
    items = load_comments(video, version)
    c = next((x for x in items if x["id"] == cid), None)
    if not c:
        return
    rev0 = c.get("rev", 0)
    sync = dict(c.get("sync") or {})
    attached0 = bool(sync.get("attached"))
    created = False
    try:
        with SETUP_LOCK:
            before = json.dumps(CONFIG["feishu"], sort_keys=True)
            feishu.ensure_table(CONFIG)
            if json.dumps(CONFIG["feishu"], sort_keys=True) != before:
                save_config(CONFIG)
            if not SCHEMA_OK["done"]:  # 老表补「工程目录 / Claude备注 / 处理时间」和新状态
                feishu.ensure_schema(CONFIG)
                SCHEMA_OK["done"] = True
        rid = sync.get("record_id")
        if not rid:
            rid = sync["record_id"] = feishu.create_record(CONFIG, feishu_fields(c))
            created = True
            sync.pop("dirty", None)
            _patch_sync(video, version, cid, {"record_id": rid})
        elif sync.get("dirty"):
            f = feishu_fields(c)
            feishu.update_record(CONFIG, rid, {k: f.get(k) for k in sync["dirty"]})
            sync.pop("dirty", None)
        if c.get("marked") and not sync.get("attached"):
            if sync.get("replace"):
                feishu.clear_attachments(CONFIG, rid)
            feishu.upload_attachment(CONFIG, rid,
                                     os.path.join(DATA, urllib.parse.unquote(c["marked"][6:])))
            sync["attached"] = True
            sync.pop("replace", None)
        elif not c.get("marked") and sync.get("replace"):
            feishu.clear_attachments(CONFIG, rid)
            sync.pop("replace", None)
        sync.update(state="ok", error="", at=time.strftime("%Y-%m-%d %H:%M:%S"))
    except Exception as e:
        sync.update(state="error", error=str(e)[-500:])
        print("[飞书同步失败]", cid, e, file=sys.stderr)
    _finish_sync(video, version, cid, rev0, sync, attached0, created)


SCHEMA_OK = {"done": False}


def sync_worker():
    # 单线程串行写飞书，避免同表并发冲突
    while True:
        video, version, cid = SYNC_Q.get()
        try:
            sync_one(video, version, cid)
        except Exception:
            traceback.print_exc()


def feishu_on():
    """config 里开着、且本机装了 lark-cli 才同步；否则只存本地。"""
    return CONFIG["feishu"].get("enabled", True) and bool(shutil.which("lark-cli"))


def enqueue_sync(c):
    if feishu_on():
        SYNC_Q.put((c["video_name"], c["version"], c["id"]))


# ---------- HTTP ----------

def decode_data_url(s):
    if not s:
        return None
    if "," in s:
        s = s.split(",", 1)[1]
    return base64.b64decode(s)


class Handler(BaseHTTPRequestHandler):
    server_version = "CutLog/1.0"

    def log_message(self, fmt, *args):
        if "/api/" in str(args[0] if args else "") or (args and args[0] == 403):
            sys.stderr.write("%s\n" % (fmt % args))

    # -- 工具 --
    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}") if n else {}

    def send_file(self, path, download_range=False):
        if not os.path.isfile(path):
            return self.send_error(404)
        size = os.path.getsize(path)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        code = 200
        if download_range and rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                    if m.group(2):
                        end = min(int(m.group(2)), size - 1)
                elif m.group(2):
                    start = max(0, size - int(m.group(2)))
                if start > end:
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % size)
                    self.end_headers()
                    return
                code = 206
        length = end - start + 1
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(1024 * 1024, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def allowed(self, post=False):
        """只接受本机页面发来的请求。
        Host 必须是 127.0.0.1 / localhost：挡住 DNS 重绑定（外部网页把自己的域名解析到 127.0.0.1 来读本地文件）；
        POST 必须是 JSON、且 Origin（有的话）是本服务：外部网页的跨站 POST 要么带着别的 Origin，
        要么只能发 text/plain 等简单请求，都会被拒。"""
        port = self.server.server_address[1]
        host = (self.headers.get("Host") or "").lower()
        if host not in {"127.0.0.1:%d" % port, "localhost:%d" % port, "[::1]:%d" % port}:
            return False
        if post:
            ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            if ctype != "application/json":
                return False
            origin = self.headers.get("Origin")
            if origin and origin.lower() not in {"http://127.0.0.1:%d" % port, "http://localhost:%d" % port,
                                                 "http://[::1]:%d" % port}:
                return False
        return True

    def under(self, base, rel):
        p = os.path.realpath(os.path.join(base, rel))
        return p if p.startswith(os.path.realpath(base) + os.sep) else None

    # -- 路由 --
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self.allowed():
            return self.send_error(403)
        u = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(u.path)
        qs = dict(urllib.parse.parse_qsl(u.query))
        try:
            if path in ("/", "/index.html"):
                return self.send_file(os.path.join(WEB, "index.html"))
            if path.startswith("/web/"):
                p = self.under(WEB, path[5:])
                return self.send_file(p) if p else self.send_error(404)
            if path.startswith("/data/"):
                p = self.under(DATA, path[6:])
                return self.send_file(p) if p else self.send_error(404)
            if path.startswith("/video/"):
                p = VIDEOS.get(path[7:])
                return self.send_file(p, download_range=True) if p else self.send_error(404)
            if path == "/report":
                body = self.render_report(qs.get("video"), qs.get("version"), bool(qs.get("print")))
                data = body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                return self.wfile.write(data)
            if path == "/api/ping":
                return self.send_json({"ok": True, "app": "cutlog"})
            if path == "/api/state":
                fs = CONFIG["feishu"]
                return self.send_json({
                    "ffmpeg": bool(shutil.which("ffmpeg")),
                    "pdf": bool(report.find_browser()),
                    "feishu": {"enabled": fs.get("enabled", True),
                               "cli": bool(shutil.which("lark-cli")),
                               "ready": bool(fs.get("base_token") and fs.get("table_id")),
                               "url": fs.get("url", ""),
                               "auth": feishu.auth_status(CONFIG) if qs.get("auth") and feishu_on() else None},
                    "categories": feishu.CATEGORIES, "priorities": feishu.PRIORITIES,
                })
            if path == "/api/session":
                info = load_session(qs.get("video"), qs.get("version"))
                pd = info.get("project_dir") or ""
                return self.send_json({"project_dir": pd, "display": tilde(pd), "root": tilde(agent_root()),
                                       "under_root": under_root(pd), "exists": bool(pd) and os.path.isdir(pd),
                                       "inherited_from": info.get("inherited_from")})
            if path == "/api/round":
                return self.send_json(round_info(qs.get("video"), qs.get("version")))
            if path == "/api/comments/pull":
                return self.send_json(self.pull_status(qs.get("video"), qs.get("version")))
            if path == "/api/comments":
                return self.send_json(load_comments(qs.get("video"), qs.get("version")))
            self.send_error(404)
        except Exception as e:
            traceback.print_exc()
            self.send_json({"error": str(e)}, 500)

    def do_POST(self):
        if not self.allowed(post=True):
            return self.send_error(403, "CutLog only accepts same-origin JSON requests")
        path = urllib.parse.urlparse(self.path).path
        try:
            body = self.read_json()
            fn = {
                "/api/pick": self.api_pick,
                "/api/pick_dir": self.api_pick_dir,
                "/api/session": self.api_session,
                "/api/round/close": self.api_round_close,
                "/api/comments/status": self.api_status,
                "/api/resolve": self.api_resolve,
                "/api/open": self.api_open,
                "/api/frame": self.api_frame,
                "/api/comments": self.api_create,
                "/api/comments/update": self.api_update,
                "/api/comments/delete": self.api_delete,
                "/api/comments/retry": self.api_retry,
                "/api/feishu/setup": self.api_setup,
                "/api/report/pdf": self.api_report_pdf,
                "/api/reveal": self.api_reveal,
                "/api/quit": self.api_quit,
            }.get(path)
            if not fn:
                return self.send_error(404)
            return self.send_json(fn(body))
        except Exception as e:
            traceback.print_exc()
            self.send_json({"error": str(e)}, 500)

    # -- API --
    def api_pick_dir(self, b):
        script = 'POSIX path of (choose folder with prompt "选择这条视频的源工程目录")'
        p = subprocess.run(["osascript", "-e", 'tell application "System Events" to activate',
                            "-e", script], capture_output=True, text=True)
        path = (osa_result(p) or "").rstrip("/")
        return {"path": path} if path else {"cancel": True}

    def api_session(self, b):
        """设置这条视频（视频名+版本）的工程目录；已同步的意见一起补上「工程目录」。"""
        video, version = b["video_name"], b.get("version") or "v1"
        pd = (b.get("project_dir") or "").strip()
        if pd:
            pd = os.path.realpath(os.path.expanduser(pd))
            if not os.path.isdir(pd):
                raise RuntimeError("目录不存在：" + pd)
        info = load_session(video, version)
        info["project_dir"] = pd
        info.pop("inherited_from", None)
        save_session(video, version, info)
        if feishu_on():
            with LOCK:
                items = load_comments(video, version)
                for c in items:
                    sync = dict(c.get("sync") or {})
                    if sync.get("record_id"):
                        sync["dirty"] = sorted(set(sync.get("dirty") or []) | {"工程目录"})
                    sync["state"] = "pending"
                    c["sync"] = sync
                    c["rev"] = c.get("rev", 0) + 1
                save_comments(video, version, items)
            for c in items:
                SYNC_Q.put((video, version, c["id"]))
        return {"project_dir": pd, "display": tilde(pd), "root": tilde(agent_root()),
                "under_root": under_root(pd), "exists": bool(pd)}

    def api_round_close(self, b):
        """本人点「这一版看完了」：Agent 改完这一版的意见后渲染新版本。再点一次 = 再出一版。"""
        video, version = b["video_name"], b.get("version") or "v1"
        info = round_info(video, version)
        if info["state"] == "waiting":
            return info
        if info["state"] == "rendering":
            raise RuntimeError("正在渲染 %s，等它出来再说" % info["new_version"])
        if not info["count"]:
            raise RuntimeError("这一版还没有意见")
        if not feishu_on():
            raise RuntimeError("没接飞书：Agent 从飞书表领意见，只存本地时用不了自动渲染")
        pd = load_session(video, version).get("project_dir") or ""
        if not pd or not under_root(pd):
            raise RuntimeError("先在顶部设置工程目录（要在 %s 下），Agent 才知道去哪里渲染" % tilde(agent_root()))
        if info["unsynced"]:
            raise RuntimeError("还有 %d 条意见没写进飞书，等同步完（或点重试）再点" % info["unsynced"])
        now = time.time()
        with LOCK:
            rounds.write_json(rounds.round_path(video, version), {
                "video_name": video, "version": version, "closed_ms": int(now * 1000),
                "closed_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))})
        return round_info(video, version)

    def api_status(self, b):
        """在 CutLog 里改状态（确认 / 退回待改），推到飞书。"""
        video, version, cid, status = b["video_name"], b.get("version") or "v1", b["id"], b["status"]
        if status not in feishu.STATUSES:
            raise RuntimeError("未知状态：" + status)
        with LOCK:
            items = load_comments(video, version)
            c = next((x for x in items if x["id"] == cid), None)
            if not c:
                raise RuntimeError("找不到这条意见")
            c["status"] = status
            c["rev"] = c.get("rev", 0) + 1
            sync = dict(c.get("sync") or {})
            if feishu_on():
                if sync.get("record_id"):
                    sync["dirty"] = sorted(set(sync.get("dirty") or []) | {"状态"})
                sync["state"] = "pending"
            c["sync"] = sync
            save_comments(video, version, items)
        if feishu_on():
            SYNC_Q.put((video, version, cid))
        return c

    def pull_status(self, video, version):
        """从飞书拉回「状态 / Claude备注 / 处理时间」。本地还没推上去的状态改动优先。"""
        items = load_comments(video, version)
        ids = [c["sync"]["record_id"] for c in items if (c.get("sync") or {}).get("record_id")]
        if not ids or not feishu_on():
            return items
        try:
            remote = feishu.get_records(CONFIG, ids, ["状态", "Claude备注", "处理时间"])
        except Exception as e:
            print("[拉取飞书状态失败]", e, file=sys.stderr)
            return items
        changed = False
        with LOCK:
            items = load_comments(video, version)
            for c in items:
                r = remote.get((c.get("sync") or {}).get("record_id"))
                if not r:
                    continue
                st = (r.get("状态") or [None])[0] if isinstance(r.get("状态"), list) else r.get("状态")
                upd = {}
                if st and st != c.get("status") and "状态" not in ((c.get("sync") or {}).get("dirty") or []) \
                        and (c.get("sync") or {}).get("state") != "pending":
                    upd["status"] = st
                note = r.get("Claude备注") or ""
                if note != (c.get("agent_note") or ""):
                    upd["agent_note"] = note
                if r.get("处理时间") and r.get("处理时间") != c.get("processed_at"):
                    upd["processed_at"] = r.get("处理时间")
                if upd:
                    c.update(upd)
                    changed = True
            if changed:
                save_comments(video, version, items)
        return items

    def api_pick(self, b):
        p = pick_file()
        return register_video(p) if p else {"cancel": True}

    def api_resolve(self, b):
        p = resolve_dropped(b.get("name", ""), b.get("size"))
        return register_video(p) if p else {"path": None}

    def api_open(self, b):
        return register_video(b["path"])

    def api_frame(self, b):
        """截帧：优先 ffmpeg 原分辨率；前端传 data_url 时（拖入但找不到原文件）直接落盘。"""
        d = session_dir(b["video_name"], b["version"])
        fid = time.strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
        out = os.path.join(d, "frames", fid + ".png")
        src = "ffmpeg"
        if b.get("data_url"):
            with open(out, "wb") as f:
                f.write(decode_data_url(b["data_url"]))
            src = "browser"
        else:
            vpath = VIDEOS.get(b.get("vid"))
            if not vpath:
                raise RuntimeError("视频未注册，无法用 ffmpeg 截帧")
            grab_frame(vpath, float(b["t"]), out)
        return {"frame_id": fid, "url": rel_data(out), "source": src}

    def api_create(self, b):
        video, version = b["video_name"], b.get("version") or "v1"
        d = session_dir(video, version)
        scope = b.get("scope", "单点")
        t0 = float(b.get("t_start") or 0)
        t1 = b.get("t_end")
        t1 = float(t1) if t1 is not None else None
        cid = "c" + time.strftime("%Y%m%d%H%M%S") + uuid.uuid4().hex[:4]
        ts = timestamp_text(scope, t0, t1)
        c = {
            "id": cid, "video_name": video, "version": version,
            "video_path": VIDEOS.get(b.get("vid"), b.get("video_path", "")),
            "scope": scope, "t_start": t0, "t_end": t1 if scope == "片段" else None,
            "timestamp": ts, "category": b.get("category") or "",
            "priority": b.get("priority") or "建议", "status": "待改",
            "text": (b.get("text") or "").strip(), "shapes": b.get("shapes") or [],
            "frame": None, "marked": None, "frame_source": b.get("frame_source"),
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "sync": {"state": "pending" if feishu_on() else "off"},
        }
        if scope != "全局" and b.get("frame_id"):
            fp = os.path.join(d, "frames", b["frame_id"] + ".png")
            if os.path.exists(fp):
                c["frame"] = rel_data(fp)
            if b.get("marked_data_url"):
                mp = os.path.join(d, "marked", cid + ".png")
                with open(mp, "wb") as f:
                    f.write(decode_data_url(b["marked_data_url"]))
                c["marked"] = rel_data(mp)
        with LOCK:
            items = load_comments(video, version)
            items.append(c)
            save_comments(video, version, items)
        enqueue_sync(c)
        return c

    def api_update(self, b):
        """编辑已保存的意见。只把真正改动的飞书字段标脏，避免覆盖别人在飞书里改的「状态」。"""
        video, version, cid = b["video_name"], b.get("version") or "v1", b["id"]
        d = session_dir(video, version)
        with LOCK:
            items = load_comments(video, version)
            c = next((x for x in items if x["id"] == cid), None)
            if not c:
                raise RuntimeError("找不到这条意见（可能已删除）")
            old_fields = feishu_fields(c)
            scope = b.get("scope") or c["scope"]
            t0 = float(b["t_start"]) if b.get("t_start") is not None else c["t_start"]
            t1 = b.get("t_end")
            t1 = float(t1) if (scope == "片段" and t1 is not None) else None
            if scope == "全局":
                t0 = 0.0
            c.update(scope=scope, t_start=t0, t_end=t1, timestamp=timestamp_text(scope, t0, t1),
                     category=b.get("category") or "", priority=b.get("priority") or c["priority"],
                     text=(b.get("text") or "").strip())
            old_marked = c.get("marked")
            image_changed = False
            if scope == "全局":
                image_changed = bool(old_marked)
                c.update(frame=None, marked=None, shapes=[])
            else:
                if b.get("frame_id"):
                    fp = os.path.join(d, "frames", b["frame_id"] + ".png")
                    if os.path.exists(fp):
                        c["frame"] = rel_data(fp)
                        c["frame_source"] = b.get("frame_source") or c.get("frame_source")
                if b.get("marked_data_url"):
                    mp = os.path.join(d, "marked", "%s_%s.png" % (cid, time.strftime("%H%M%S")))
                    with open(mp, "wb") as f:
                        f.write(decode_data_url(b["marked_data_url"]))
                    c["marked"] = rel_data(mp)
                    c["shapes"] = b.get("shapes") or []
                    image_changed = True
            if image_changed and old_marked and old_marked != c.get("marked"):
                try:
                    os.remove(os.path.join(DATA, urllib.parse.unquote(old_marked[6:])))
                except OSError:
                    pass
            new_fields = feishu_fields(c)
            changed = sorted(k for k in set(old_fields) | set(new_fields)
                             if old_fields.get(k) != new_fields.get(k))
            if not changed and not image_changed:
                return c
            c["rev"] = c.get("rev", 0) + 1
            c["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            sync = dict(c.get("sync") or {})
            if feishu_on():
                sync["dirty"] = sorted(set(sync.get("dirty") or []) | set(changed))
                if image_changed:
                    if sync.get("attached"):
                        sync["replace"] = True
                    sync["attached"] = False
                sync.update(state="pending", error="")
            c["sync"] = sync
            save_comments(video, version, items)
        if feishu_on():
            SYNC_Q.put((video, version, cid))
        return c

    def api_delete(self, b):
        video, version, cid = b["video_name"], b["version"], b["id"]
        with LOCK:
            items = load_comments(video, version)
            c = next((x for x in items if x["id"] == cid), None)
            items = [x for x in items if x["id"] != cid]
            save_comments(video, version, items)
        if c:
            remove_files(c)
        remote = None
        if c and (c.get("sync") or {}).get("record_id") and b.get("remote", True):
            try:
                feishu.delete_record(CONFIG, c["sync"]["record_id"])
                remote = "deleted"
            except Exception as e:
                remote = "error: " + str(e)[-200:]
        return {"ok": True, "remote": remote}

    def api_retry(self, b):
        if not feishu_on():
            raise RuntimeError("没接飞书，不用同步")
        with LOCK:
            old = next((x for x in load_comments(b["video_name"], b["version"]) if x["id"] == b["id"]), None)
            c = old and update_comment(b["video_name"], b["version"], b["id"],
                                       sync=dict(old.get("sync") or {}, state="pending"))
        if c:
            SYNC_Q.put((c["video_name"], c["version"], c["id"]))
        return {"ok": bool(c)}

    def render_report(self, video, version, auto_print=False):
        items = load_comments(video, version)
        d = os.path.join(DATA, safe_name(video) + "__" + safe_name(version or "v1"))

        def img_url(c):
            src = c.get("marked") or c.get("frame")
            if not src:
                return None
            png = os.path.join(DATA, urllib.parse.unquote(src[6:]))
            if not os.path.exists(png):
                return None
            jpg = os.path.join(d, "report_img", c["id"] + ".jpg")
            return rel_data(jpg) if report.preview_jpg(png, jpg) else src

        return report.build_html(video, version, items, img_url, auto_print)

    def api_report_pdf(self, b):
        video, version = b["video_name"], b.get("version") or "v1"
        q = urllib.parse.urlencode({"video": video, "version": version})
        if not report.find_browser():
            return {"fallback": "/report?" + q + "&print=1"}
        self.render_report(video, version)  # 先把报告用的 JPG 生成好
        name = "审片报告_%s_%s_%s.pdf" % (safe_name(video), safe_name(version), time.strftime("%Y%m%d_%H%M"))
        out = os.path.join(session_dir(video, version), "reports", name)
        port = self.server.server_address[1]
        report.to_pdf("http://127.0.0.1:%d/report?%s" % (port, q), out)
        return {"url": rel_data(out), "path": out, "name": name}

    def api_reveal(self, b):
        p = os.path.realpath(b.get("path", ""))
        if not p.startswith(os.path.realpath(DATA) + os.sep) or not os.path.exists(p):
            raise RuntimeError("只能在访达里显示 CutLog 数据目录里的文件")
        subprocess.run(["open", "-R", p])
        return {"ok": True}

    def api_quit(self, b):
        """网页上的「退出」：回完这个请求再停服务。没同步完的意见下次启动会重新排队。"""
        threading.Thread(target=self.server.shutdown, daemon=True).start()
        return {"ok": True}

    def api_setup(self, b):
        with SETUP_LOCK:
            feishu.ensure_table(CONFIG)
            save_config(CONFIG)
        return {"ok": True, "feishu": CONFIG["feishu"]}


def already_running(port):
    import urllib.request
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/ping" % port, timeout=1) as r:
            return json.loads(r.read()).get("app") == "cutlog"
    except Exception:
        return False


def main():
    os.makedirs(DATA, exist_ok=True)
    port = int(os.environ.get("PORT") or CONFIG.get("port") or 8765)
    url = "http://127.0.0.1:%d/" % port
    if already_running(port):
        print("CutLog 已在运行：", url)
        webbrowser.open(url)
        return
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=sync_worker, daemon=True).start()
    # 启动时把上次没同步成功的意见重新排队
    for d in sorted(os.listdir(DATA)):
        p = os.path.join(DATA, d, "comments.json")
        if os.path.isfile(p):
            try:
                with open(p, encoding="utf-8") as f:
                    items = json.load(f)
            except (OSError, ValueError) as e:
                print("跳过读不了的意见文件：%s（%s）" % (p, e))
                continue
            for c in items:
                if (c.get("sync") or {}).get("state") in ("pending", "error"):
                    enqueue_sync(c)
    print("CutLog 已启动：", url, "（数据在 %s）" % paths.HOME)
    if CONFIG.get("open_browser", True) and not os.environ.get("NO_BROWSER"):
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
