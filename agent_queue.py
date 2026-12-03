#!/usr/bin/env python3
"""审片意见队列：让 Agent 一条一条领飞书里的「待改」意见去改片。

    python3 agent_queue.py run                  定时任务用：领一条，交给 AI 工具（默认 Claude Code）去改
    python3 agent_queue.py poll                 只领一条，打印任务（自己接调度器时用）
    python3 agent_queue.py show <record_id>     这条意见的完整信息（飞书最新 + 本地截图路径），JSON
    python3 agent_queue.py done <record_id> --note "改了什么、改在哪个文件"
    python3 agent_queue.py ask  <record_id> --note "为什么改不了 / 需要本人定什么"
    python3 agent_queue.py release <record_id>  放回「待改」（这轮没做完）
    python3 agent_queue.py remaining --video 视频名 --version v5
    python3 agent_queue.py list [--video 视频名 --version v5]
    python3 agent_queue.py render-done <key>              渲染任务做完（会检查输出文件）
    python3 agent_queue.py render-fail <key> --note "…"   渲染不了

规则：
- 同一时间只有一个任务在做（一条「处理中」的意见，或一个渲染）；超过 config.agent.stale_minutes 没写回就收回。
- 只领「工程目录」已设置、且在 config.agent.root 下的意见；没设置的跳过，不改它的状态。
- 顺序：先派渲染（本人在 CutLog 点了「这一版看完了」、且这一版没有待改/处理中的意见），
  再领意见：必改优先，然后按视频、版本、时间先后，全局意见放最后。
- 改意见只改工程源码，不渲染；渲染只在渲染任务里做（见 rounds.py）。
"""

import argparse
import fcntl
import glob
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.parse

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)
import paths  # noqa: E402
import feishu  # noqa: E402
import rounds  # noqa: E402

DATA = paths.DATA
feishu.CWD = paths.HOME
FIELDS = ["视频名", "版本", "范围", "时间戳", "秒数", "结束秒数", "意见", "类别", "优先级",
          "状态", "本地ID", "工程目录", "Claude备注", "处理时间"]


def load_cfg():
    with open(paths.CONFIG_PATH, encoding="utf-8") as f:
        cfg = json.load(f)
    agent = cfg.setdefault("agent", {})
    agent.setdefault("root", "~/Projects")
    agent.setdefault("stale_minutes", 90)
    agent.setdefault("command", "claude -p --permission-mode acceptEdits")  # run 用：AI 工具的命令，任务说明作为最后一个参数
    agent.setdefault("event_tag", "cutlog-task")  # poll 输出里任务 JSON 代码块的语言标记，接别的调度器时可改
    if not (cfg.get("feishu") or {}).get("base_token"):
        sys.exit("还没有飞书表：先在 CutLog 里保存一条意见，自动建表")
    return cfg


def sh(path):
    """拼进命令行的路径：有空格或特殊字符才加引号（中文路径不加，权限允许列表按原样匹配）。"""
    return path if re.fullmatch(r"[^\s'\"$`\\!*?;&|<>(){}\[\]#~]+", path) else shlex.quote(path)


QPY = "python3 " + sh(os.path.join(ROOT, "agent_queue.py"))


def one(v):
    """单选字段读回来是 ["待改"]，取第一个。"""
    if isinstance(v, list):
        return v[0] if v else None
    return v


def agent_root(cfg):
    return os.path.realpath(os.path.expanduser(cfg["agent"]["root"]))


def usable_project(cfg, path):
    if not path:
        return False
    p = os.path.realpath(os.path.expanduser(path))
    root = agent_root(cfg)
    return os.path.isdir(p) and (p == root or p.startswith(root + os.sep))


def to_ms(v):
    """处理时间可能读回毫秒数或日期字符串。"""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return int(v)
    s = str(v).strip()
    if s.isdigit():
        return int(s)
    for fmt in ("%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M"):
        try:
            import datetime
            dt = datetime.datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                return int(time.mktime(dt.timetuple()) * 1000)
            return int(dt.timestamp() * 1000)
        except ValueError:
            continue
    return None


def review_copy(src, project_dir, name):
    """把截图复制到 <工程目录>/_review/：数据目录在 ~/Library 下，改片的 Agent 只能读工作目录里的文件。"""
    if not src or not os.path.isfile(src) or not project_dir or not os.path.isdir(project_dir):
        return src
    d = os.path.join(project_dir, "_review")
    try:
        os.makedirs(d, exist_ok=True)
        dst = os.path.join(d, name + os.path.splitext(src)[1])
        shutil.copyfile(src, dst)
        return dst
    except OSError:
        return src


def local_comment(local_id, project_dir=None):
    """按本地ID找 CutLog 数据目录里的那条，给出截图（复制进工程的 _review/）和视频的绝对路径。"""
    if not local_id:
        return {}
    for p in glob.glob(os.path.join(DATA, "*", "comments.json")):
        try:
            with open(p, encoding="utf-8") as f:
                items = json.load(f)
        except (OSError, ValueError):
            continue
        for c in items:
            if c.get("id") == local_id:
                def abs_data(u):
                    return os.path.join(DATA, urllib.parse.unquote(u[6:])) if u else None
                return {"标注截图": review_copy(abs_data(c.get("marked")), project_dir, local_id + "_标注"),
                        "原始帧": review_copy(abs_data(c.get("frame")), project_dir, local_id + "_原始帧"),
                        "视频文件": c.get("video_path") or None,
                        "标注": c.get("shapes") or []}
    return {}


def sort_key(row):
    rid, r = row
    glob_last = 1 if one(r.get("范围")) == "全局" else 0
    vn = rounds.version_num(r.get("版本") or "")
    return (0 if one(r.get("优先级")) == "必改" else 1, r.get("视频名") or "",
            (0, vn, "") if vn is not None else (1, 0, r.get("版本") or ""), glob_last, r.get("秒数") or 0)


def by_status(cfg, statuses):
    return feishu.query_records(cfg, {"logic": "and", "conditions": [["状态", "intersects", statuses]]}, FIELDS)


def records_of(cfg, video, version):
    """这条视频这一版的全部意见（条件交给飞书过滤，本地再核一遍）。"""
    flt = {"logic": "and", "conditions": [["视频名", "==", video], ["版本", "==", version]]}
    return [(rid, r) for rid, r in feishu.query_records(cfg, flt, FIELDS)
            if r.get("视频名") == video and r.get("版本") == version]


def set_fields(cfg, rid, **fields):
    feishu.update_record(cfg, rid, fields)


def describe(cfg, rid, r):
    loc = local_comment(r.get("本地ID"), r.get("工程目录"))
    rest = remaining(cfg, r.get("视频名"), r.get("版本"), exclude=rid)
    lines = [
        "审片意见 record_id: " + rid,
        "视频：%s %s" % (r.get("视频名"), r.get("版本")),
        "范围：%s　时间：%s" % (one(r.get("范围")), r.get("时间戳")),
        "类别：%s　优先级：%s" % (one(r.get("类别")) or "未分类", one(r.get("优先级"))),
        "工程目录：%s" % r.get("工程目录"),
        "意见原话：\n" + (r.get("意见") or "（无文字，只有标注，看截图）"),
        "标注截图：%s" % (loc.get("标注截图") or "无（全局意见或本地没有）"),
        "原始帧：%s" % (loc.get("原始帧") or "无"),
        "视频文件：%s" % (loc.get("视频文件") or "未知"),
        "这条视频还剩 %d 条待改/处理中（不含这条）" % rest,
        "写回：%s done %s --note \"…\"（改不了用 ask）" % (QPY, rid),
    ]
    return "\n".join(lines)


def remaining(cfg, video, version, exclude=None):
    rows = by_status(cfg, ["待改", "处理中"])
    return sum(1 for rid, r in rows
               if rid != exclude and r.get("视频名") == video and r.get("版本") == version)


def receipt(first, events=None, notice=None):
    """一次 poll 的结果：一句话 + 要派的任务（0 或 1 个）+ 提醒。"""
    return {"msg": first, "events": events or [], "notice": notice or []}


def emit(cfg, res):
    """poll：打印一句话，再把任务和提醒放进一个 JSON 代码块，给调度器解析。"""
    print(res["msg"])
    body = {}
    if res["events"]:
        body["events"] = res["events"]
    if res["notice"]:
        body["notice"] = res["notice"]
    if body:
        print("\n```%s\n" % cfg["agent"]["event_tag"] + json.dumps(body, ensure_ascii=False) + "\n```")


def check_event(e):
    """任务格式校验：type、id、subject 只用 ASCII，summary/detail 有长度上限，保证调度器和通知渠道收得下。"""
    assert re.match(r"^[a-z][a-z0-9_.-]{0,63}$", e["type"]), "type 不合法"
    assert 1 <= len(e["id"]) <= 200, "id 长度不合法"
    assert re.match(r"^[A-Za-z0-9#._:/@-]*$", e.get("subject") or "") and len(e.get("subject") or "") <= 100, "subject 不合法"
    assert len(e.get("summary") or "") <= 200 and len(e.get("detail") or "") <= 4000, "summary/detail 太长"
    assert re.match(r"^(https?://[\x21-\x7e]+)?$", e.get("link") or "") and len(e.get("link") or "") <= 500, "link 不合法"


def all_renders():
    """数据目录里所有 render.json：[(path, dict)]"""
    return [(p, rounds.read_json(p)) for p in glob.glob(os.path.join(DATA, "*", "render.json"))]


def find_render(key):
    for p, rn in all_renders():
        if rn.get("key") == key:
            return p, rn
    sys.exit("找不到这个渲染任务：" + key)


def local_unsynced(video, version):
    """本地还没写进飞书的意见（刚保存、同步中或同步失败）：飞书里查不到，渲染要等它们。"""
    items = rounds.read_json(os.path.join(rounds.vdir(video, version), "comments.json"), [])
    return sum(1 for c in items if (c.get("sync") or {}).get("state") in ("pending", "error"))


def ready_round(cfg, todo_rows, notices, now):
    """本人点了「看完了」、还没派过渲染、这一版的意见都处理完了的那一版。没有就返回 None。"""
    for p in sorted(glob.glob(os.path.join(DATA, "*", "round.json"))):
        rd = rounds.read_json(p)
        video, version, closed = rd.get("video_name"), rd.get("version"), rd.get("closed_ms")
        if not (video and version and closed):
            continue
        rn = rounds.load_render(video, version)
        if rn.get("for") == closed:
            continue  # 这次「看完了」已经派过（渲染中 / 已出 / 失败）
        if any(r.get("视频名") == video and r.get("版本") == version for _, r in todo_rows):
            continue  # 还有待改的，先改完
        if local_unsynced(video, version):
            continue
        proj = rounds.project_dir(video, version)
        if not usable_project(cfg, proj):
            rounds.write_json(rounds.render_path(video, version), {
                "for": closed, "key": rounds.key_of(video, version), "state": "failed",
                "video_name": video, "version": version, "finished_ms": now,
                "note": "工程目录没设置或不在 %s 下，没法渲染" % cfg["agent"]["root"]})
            notices.append({"title": "没法渲染新版本", "text": "%s %s：工程目录没设置或不在 %s 下。" % (
                video, version, cfg["agent"]["root"])})
            continue
        return video, version, closed, proj
    return None


def render_event(cfg, video, version, closed, proj, now):
    items = rounds.read_json(os.path.join(rounds.vdir(video, version), "comments.json"), [])
    vpath = next((c.get("video_path") for c in items if c.get("video_path")), None)
    new_version, out = rounds.next_output(video, version, proj, vpath)
    rows = [r for _, r in records_of(cfg, video, version)]
    fixed = [r for r in rows if one(r.get("状态")) in ("已改", "已确认")]
    asks = [r for r in rows if one(r.get("状态")) == "需确认"]
    key = rounds.key_of(video, version)
    q = QPY
    lines = [
        "任务：渲染新版本（不是改意见）。本人在 CutLog 里点了「这一版看完了」，这一版的意见都处理完了。",
        "渲染任务 key: " + key,
        "视频：%s %s → %s" % (video, version, new_version),
        "工程目录：" + proj,
        "输出文件：%s（就用这个路径和文件名）" % out,
        "这一版改了 %d 条；需确认（没改，等本人定）%d 条" % (len(fixed), len(asks)),
    ]
    for r in fixed[:15]:
        lines.append("  · %s %s" % (r.get("时间戳"), (r.get("意见") or "（只有标注）")[:40]))
    lines += ["渲染完写回：%s render-done %s" % (q, key),
              "渲染不了：%s render-fail %s --note \"…\"" % (q, key)]
    event = {
        "id": "cutlog-%s-%d" % (key, now),
        "type": "review.fix",  # 和改意见同一种事件类型，手册按 detail 第一行分流
        "subject": "cutlog:render/" + key,
        "summary": ("渲染新版本：%s %s → %s" % (video, version, new_version))[:200],
        "detail": "\n".join(lines)[:4000],
    }
    check_event(event)  # 先确认任务格式没问题，再记「渲染中」
    old = rounds.load_render(video, version)
    prev = {k: old.get(k) for k in ("new_version", "output", "included", "finished_ms")} \
        if old.get("state") == "done" else old.get("prev")  # 上次出成的版本，侧边栏「已进 vN」用
    rounds.write_json(rounds.render_path(video, version), {
        "for": closed, "key": key, "state": "rendering", "video_name": video, "version": version,
        "new_version": new_version, "output": out, "project_dir": proj, "started_ms": now, "prev": prev})
    return event


def cmd_poll(cfg, args):
    now = int(time.time() * 1000)
    stale_ms = int(cfg["agent"]["stale_minutes"]) * 60 * 1000
    notices = []
    for rid, r in by_status(cfg, ["处理中"]):
        started = to_ms(r.get("处理时间"))
        if started and now - started < stale_ms:
            return receipt("上一条还在处理：%s %s %s" % (r.get("视频名"), r.get("版本"), r.get("时间戳")))
        set_fields(cfg, rid, **{"状态": ["待改"], "处理时间": now})
        notices.append({"title": "审片意见超时退回", "fyi": True,
                        "text": "%s %s %s 处理超过 %s 分钟没写回，已退回「待改」，会重新领。" % (
                            r.get("视频名"), r.get("版本"), r.get("时间戳"), cfg["agent"]["stale_minutes"])})
    for p, rn in all_renders():
        if rn.get("state") != "rendering":
            continue
        if now - int(rn.get("started_ms") or 0) < stale_ms:
            return receipt("上一个渲染还在进行：%s %s → %s" % (rn.get("video_name"), rn.get("version"),
                                                     rn.get("new_version")))
        rn.update(state="failed", finished_ms=now,
                  note="渲染超过 %s 分钟没写回，在 CutLog 里点「重新渲染」再来一次" % cfg["agent"]["stale_minutes"])
        rounds.write_json(p, rn)
        notices.append({"title": "渲染超时", "text": "%s %s → %s：%s" % (
            rn.get("video_name"), rn.get("version"), rn.get("new_version"), rn["note"])})

    rows = by_status(cfg, ["待改"])
    found = ready_round(cfg, rows, notices, now)
    if found:
        event = render_event(cfg, *found, now)
        return receipt("派出渲染任务：%s" % event["summary"], events=[event], notice=notices or None)

    ready = [(rid, r) for rid, r in rows if usable_project(cfg, r.get("工程目录"))]
    skipped = len(rows) - len(ready)
    if not ready:
        msg = "没事可做：没有可领的审片意见"
        if skipped:
            msg += "（%d 条待改没设工程目录或不在 %s 下，跳过）" % (skipped, cfg["agent"]["root"])
        return receipt(msg, notice=notices or None)

    rid, r = sorted(ready, key=sort_key)[0]
    event = {
        "id": "cutlog-%s-%d" % (rid, now),
        "type": "review.fix",
        "subject": "cutlog:" + rid,  # 只用 ASCII：字母数字和 # . _ : / @ -
        "summary": ("%s %s %s：%s" % (r.get("视频名"), r.get("版本"), r.get("时间戳"),
                                     r.get("意见") or "（只有标注）"))[:200],
        "detail": describe(cfg, rid, r)[:4000],
    }
    if cfg["feishu"].get("url"):
        event["link"] = cfg["feishu"]["url"]
    check_event(event)  # 先确认任务格式没问题，再标「处理中」，免得领了却派不出去
    set_fields(cfg, rid, **{"状态": ["处理中"], "处理时间": now})
    return receipt("领到一条审片意见：%s %s %s" % (r.get("视频名"), r.get("版本"), r.get("时间戳")),
                   events=[event], notice=notices or None)


def cmd_run(cfg, args):
    """领一条任务，直接交给 AI 工具（默认 Claude Code 无界面模式）按改片手册去做。给 cron / launchd 每 5 分钟跑一次。"""
    res = cmd_poll(cfg, args)
    print(res["msg"])
    for n in res["notice"]:
        print("提醒：%s：%s" % (n.get("title"), n.get("text")))
    if not res["events"]:
        return
    with open(os.path.join(ROOT, "skill", "改片手册.md"), encoding="utf-8") as f:
        manual = f.read()  # 直接写进任务说明：AI 工具在工程目录里跑，不一定读得到程序目录
    cmd = shlex.split(args.agent or cfg["agent"]["command"])
    exe = shutil.which(cmd[0])
    if not exe:
        for e in res["events"]:
            release_event(cfg, e)
        sys.exit("没跑成：找不到 AI 工具命令「%s」（config.json 的 agent.command 或 --agent 指定），任务已放回" % cmd[0])
    for e in res["events"]:
        prompt = "按下面的改片手册做这个任务。\n\n<改片手册>\n%s\n</改片手册>\n\n<任务>\n%s\n</任务>" % (manual, e["detail"])
        print("交给 %s：%s" % (cmd[0], e["summary"]), flush=True)
        try:
            r = subprocess.run([exe] + cmd[1:] + [prompt], cwd=agent_root(cfg))
            code = r.returncode
        except OSError as err:
            code = "启动失败：%s" % err
        # AI 工具退出了，任务却还停在「处理中 / 渲染中」（出错、配额用完、忘了写回）：马上放回，不让它卡住队列
        if still_open(cfg, e):
            release_event(cfg, e)
            sys.exit("没做完：%s 退出（%s），没写回，任务已放回" % (cmd[0], code))
        if code:
            print("提醒：%s 退出码 %s，但任务已写回" % (cmd[0], code))


def still_open(cfg, e):
    subj = e.get("subject") or ""
    try:
        if subj.startswith("cutlog:render/"):
            return find_render(subj.split("/", 1)[1])[1].get("state") == "rendering"
        if subj.startswith("cutlog:"):
            rec = feishu.get_records(cfg, [subj.split(":", 1)[1]], ["状态"]).get(subj.split(":", 1)[1]) or {}
            return one(rec.get("状态")) == "处理中"
    except (SystemExit, Exception):
        return False
    return False


def release_event(cfg, e):
    """AI 工具没启动起来或没写回：把刚领的意见放回「待改」，渲染任务标失败。"""
    subj = e.get("subject") or ""
    if subj.startswith("cutlog:render/"):
        key = subj.split("/", 1)[1]
        p, rn = find_render(key)
        rn.update(state="failed", note="AI 工具没做完这次渲染，在 CutLog 里点「重新渲染」再来一次")
        rounds.write_json(p, rn)
    elif subj.startswith("cutlog:"):
        set_fields(cfg, subj.split(":", 1)[1], **{"状态": ["待改"]})


def get_one(cfg, rid):
    rec = feishu.get_records(cfg, [rid], FIELDS).get(rid)
    if not rec:
        sys.exit("找不到这条记录：" + rid)
    return rec


def cmd_show(cfg, args):
    r = get_one(cfg, args.record_id)
    out = {k: (one(v) if k in ("范围", "类别", "优先级", "状态") else v) for k, v in r.items()}
    out["record_id"] = args.record_id
    out.update(local_comment(r.get("本地ID"), r.get("工程目录")))
    out["这条视频还剩（不含这条）"] = remaining(cfg, r.get("视频名"), r.get("版本"), exclude=args.record_id)
    print(json.dumps(out, ensure_ascii=False, indent=2))


def finish(cfg, args, status):
    r = get_one(cfg, args.record_id)
    old = (r.get("Claude备注") or "").strip()
    note = args.note.strip()
    stamp = time.strftime("%m-%d %H:%M")
    merged = (old + "\n" if old else "") + "[%s] %s" % (stamp, note)
    set_fields(cfg, args.record_id, **{"状态": [status], "Claude备注": merged[-3000:],
                                       "处理时间": int(time.time() * 1000)})
    left = remaining(cfg, r.get("视频名"), r.get("版本"), exclude=args.record_id)
    print("已标「%s」：%s %s %s" % (status, r.get("视频名"), r.get("版本"), r.get("时间戳")))
    print("这条视频还剩 %d 条待改/处理中" % left)
    print("不要渲染：本人在 CutLog 里点「这一版看完了」后，会单独派一个渲染任务。")


def probe_duration(path):
    exe = shutil.which("ffprobe")
    if not exe:
        return None
    try:
        p = subprocess.run([exe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                           capture_output=True, text=True, timeout=30)
        return float(p.stdout.strip())
    except (ValueError, OSError, subprocess.SubprocessError):
        return None


def cmd_render_done(cfg, args):
    p, rn = find_render(args.key)
    out = rn.get("output") or ""
    if rn.get("state") != "rendering":
        sys.exit("这个渲染任务现在是「%s」，不是渲染中：没有写回" % rn.get("state"))
    if not os.path.isfile(out) or os.path.getsize(out) == 0:
        sys.exit("没找到输出文件（或是空文件）：%s。渲染到这个路径后再运行；渲染不了用 render-fail" % out)
    dur = probe_duration(out)
    if dur is not None and dur <= 0:
        sys.exit("输出文件读不出时长，可能没渲染完整：" + out)
    video, version = rn["video_name"], rn["version"]
    rows = [r for _, r in records_of(cfg, video, version)]
    included = [r.get("本地ID") for r in rows if one(r.get("状态")) in ("已改", "已确认") and r.get("本地ID")]
    asks = [r for r in rows if one(r.get("状态")) == "需确认"]
    rn.update(state="done", finished_ms=int(time.time() * 1000), included=included, duration=dur,
              note=args.note or "")
    rounds.write_json(p, rn)
    port = int(cfg.get("port") or 8765)
    print("已登记新版本 %s：%s（时长 %s 秒）" % (rn["new_version"], out, "%.1f" % dur if dur else "未知"))
    print("CutLog 打开：http://127.0.0.1:%d/?path=%s" % (port, urllib.parse.quote(out)))
    print("这一版改进去 %d 条；需确认（没改）%d 条" % (len(included), len(asks)))
    for r in asks:
        print("  · 需确认 %s %s" % (r.get("时间戳"), (r.get("意见") or "")[:40]))


def cmd_render_fail(cfg, args):
    p, rn = find_render(args.key)
    rn.update(state="failed", finished_ms=int(time.time() * 1000), note=args.note.strip()[:500])
    rounds.write_json(p, rn)
    print("已标渲染失败：%s %s → %s（本人可在 CutLog 里点「重新渲染」）" % (
        rn.get("video_name"), rn.get("version"), rn.get("new_version")))


def cmd_release(cfg, args):
    set_fields(cfg, args.record_id, **{"状态": ["待改"]})
    print("已放回待改：" + args.record_id)


def cmd_remaining(cfg, args):
    print(remaining(cfg, args.video, args.version))


def cmd_list(cfg, args):
    rows = feishu.query_records(cfg, None, FIELDS)
    for rid, r in sorted(rows, key=sort_key):
        if args.video and r.get("视频名") != args.video:
            continue
        if args.version and r.get("版本") != args.version:
            continue
        print("%s\t%s\t%s %s\t%s\t%s\t%s" % (rid, one(r.get("状态")), r.get("视频名"), r.get("版本"),
                                          r.get("时间戳"), one(r.get("优先级")), (r.get("意见") or "")[:40]))


def main():
    ap = argparse.ArgumentParser(description="CutLog 审片意见队列")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("poll")
    p = sub.add_parser("run")
    p.add_argument("--agent", help="AI 工具命令，默认 config.json 的 agent.command（claude -p --permission-mode acceptEdits）")
    for name in ("show", "release"):
        p = sub.add_parser(name)
        p.add_argument("record_id")
    for name in ("done", "ask"):
        p = sub.add_parser(name)
        p.add_argument("record_id")
        p.add_argument("--note", required=True)
    p = sub.add_parser("remaining")
    p.add_argument("--video", required=True)
    p.add_argument("--version", required=True)
    p = sub.add_parser("list")
    p.add_argument("--video")
    p.add_argument("--version")
    p = sub.add_parser("render-done")
    p.add_argument("key")
    p.add_argument("--note", default="")
    p = sub.add_parser("render-fail")
    p.add_argument("key")
    p.add_argument("--note", required=True)
    args = ap.parse_args()
    cfg = load_cfg()
    if args.cmd in ("poll", "run"):
        paths.add_login_path()
        # 定时任务重叠时（上一次还在等 AI 工具），后来的直接退出，免得同一条意见被领两次
        lock = open(os.path.join(paths.HOME, "agent_queue.lock"), "w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            msg = "没事可做：上一次领任务还没结束，这次跳过"
            return emit(cfg, receipt(msg)) if args.cmd == "poll" else print(msg)
    try:
        if args.cmd == "poll":
            emit(cfg, cmd_poll(cfg, args))
        elif args.cmd == "run":
            cmd_run(cfg, args)
        elif args.cmd == "show":
            cmd_show(cfg, args)
        elif args.cmd == "done":
            finish(cfg, args, "已改")
        elif args.cmd == "ask":
            finish(cfg, args, "需确认")
        elif args.cmd == "release":
            cmd_release(cfg, args)
        elif args.cmd == "remaining":
            cmd_remaining(cfg, args)
        elif args.cmd == "list":
            cmd_list(cfg, args)
        elif args.cmd == "render-done":
            cmd_render_done(cfg, args)
        elif args.cmd == "render-fail":
            cmd_render_fail(cfg, args)
    except feishu.FeishuError as e:
        # 退出码非 0：调度器会记成「没跑成」，下一轮再来
        sys.exit("没跑成：飞书出错：" + str(e))


if __name__ == "__main__":
    main()
