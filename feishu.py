"""飞书多维表格适配层。

只负责调用 lark-cli，server.py 不直接碰 lark-cli。以后要换成开放平台 HTTP 接口，
只需按同样的函数签名重写本文件：

    ensure_table(cfg) -> cfg              首次运行建 Base + 表，把 token 写回 cfg
    create_record(cfg, fields) -> str     新增一条记录，返回 record_id
    update_record(cfg, record_id, fields) 只改传入的字段（None = 清空）
    upload_attachment(cfg, record_id, path)
    clear_attachments(cfg, record_id)     清空附件格
    delete_record(cfg, record_id)
    auth_status() -> dict
"""

import json
import shutil
import subprocess

# 表结构：server.py 写记录时用的字段名必须和这里一致
CATEGORIES = ["文案", "画面", "配音", "字幕", "节奏", "音乐"]
SCOPES = ["单点", "片段", "全局"]
PRIORITIES = ["必改", "建议"]
# 处理中 / 需确认 给 Agent 改片用：领走一条时标处理中，改不了时标需确认
STATUSES = ["待改", "处理中", "已改", "需确认", "已确认"]
STATUS_COLORS = {"待改": "Carmine", "处理中": "Orange", "已改": "Turquoise", "需确认": "Yellow", "已确认": "Green"}

FIELDS = [
    {"name": "视频名", "type": "text"},
    {"name": "版本", "type": "text"},
    {"name": "范围", "type": "select", "multiple": False,
     "options": [{"name": n} for n in SCOPES]},
    {"name": "时间戳", "type": "text"},
    {"name": "秒数", "type": "number",
     "style": {"type": "plain", "precision": 2}},
    {"name": "标注截图", "type": "attachment"},
    {"name": "意见", "type": "text"},
    {"name": "类别", "type": "select", "multiple": False,
     "options": [{"name": n} for n in CATEGORIES]},
    {"name": "优先级", "type": "select", "multiple": False,
     "options": [{"name": n} for n in PRIORITIES]},
    {"name": "状态", "type": "select", "multiple": False,
     "options": [{"name": n, "hue": STATUS_COLORS[n]} for n in STATUSES]},
    {"name": "结束秒数", "type": "number",
     "style": {"type": "plain", "precision": 2}},
    {"name": "本地ID", "type": "text"},
    {"name": "提交时间", "type": "created_at"},
    {"name": "工程目录", "type": "text", "description": "这条视频的源工程目录，Agent 改片时用"},
    {"name": "Claude备注", "type": "text", "description": "Agent 改完写：改了什么、改在哪个文件"},
    {"name": "处理时间", "type": "datetime", "style": {"format": "yyyy/MM/dd HH:mm"}},
]

ATTACHMENT_FIELD = "标注截图"


class FeishuError(Exception):
    pass


def _identity(cfg):
    return (cfg.get("feishu") or {}).get("identity") or "user"


def _parse(text):
    text = (text or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        # 有些命令会在 JSON 前打印提示行
        i = text.find("{")
        if i >= 0:
            try:
                return json.loads(text[i:])
            except ValueError:
                pass
    return None


def _error_message(data, raw):
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        if err.get("type") == "authentication":
            return "飞书未登录或授权已过期：在终端运行 lark-cli auth login --domain base,drive"
        msg = err.get("message") or ""
        if err.get("hint"):
            msg += "（" + str(err["hint"])[:200] + "）"
        return msg or json.dumps(err, ensure_ascii=False)[:500]
    return (raw or "lark-cli 执行失败")[-500:]


CWD = None  # 运行 lark-cli 的目录；server / agent_queue 设成数据目录（附件都在它下面）


def _run(args, timeout=120):
    exe = shutil.which("lark-cli")
    if not exe:
        raise FeishuError("找不到 lark-cli，请先安装并登录")
    try:
        p = subprocess.run([exe] + args, capture_output=True, text=True,
                           timeout=timeout, cwd=CWD)
    except subprocess.TimeoutExpired:
        raise FeishuError("lark-cli 超时: " + " ".join(args[:2]))
    out = (p.stdout or "").strip()
    data = _parse(out)
    if data is None:
        data = _parse(p.stderr)
    if p.returncode != 0 or (isinstance(data, dict) and data.get("ok") is False):
        raise FeishuError(_error_message(data, (p.stderr or "").strip() or out))
    return data if data is not None else out


def _find(obj, keys):
    """在嵌套 JSON 里找第一个出现的 key（lark-cli 输出结构可能随版本变化）。"""
    if isinstance(obj, dict):
        for k in keys:
            v = obj.get(k)
            if v:
                return v
        for v in obj.values():
            r = _find(v, keys)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _find(v, keys)
            if r:
                return r
    return None


def auth_status(cfg=None):
    try:
        data = _run(["auth", "status"], timeout=20)
    except FeishuError as e:
        return {"ok": False, "message": str(e)}
    ident = _identity(cfg) if cfg else "user"
    user = ((data or {}).get("identities") or {}).get(ident) or {}
    return {"ok": bool(user.get("available")),
            "user": user.get("userName"),
            "message": user.get("message", "")}


def ensure_table(cfg):
    """config 里没有 base_token/table_id 时自动建 Base 和表，返回更新后的 cfg。"""
    fs = cfg.setdefault("feishu", {})
    if fs.get("base_token") and fs.get("table_id"):
        return cfg
    data = _run([
        "base", "+base-create",
        "--name", fs.get("base_name") or "短视频审片意见",
        "--table-name", fs.get("table_name") or "审片意见",
        "--fields", json.dumps(FIELDS, ensure_ascii=False),
        "--time-zone", "Asia/Shanghai",
        "--as", _identity(cfg),
    ])
    base_token = _find(data, ["base_token", "app_token"])
    table_id = _find(data, ["table_id"])
    if not base_token:
        raise FeishuError("建表返回里没有 base_token: " + json.dumps(data, ensure_ascii=False)[:500])
    if not table_id:
        tables = _run(["base", "+table-list", "--base-token", base_token,
                       "--as", _identity(cfg)])
        table_id = _find(tables, ["table_id", "id"])
    fs["base_token"] = base_token
    fs["table_id"] = table_id
    fs["url"] = _find(data, ["url", "base_url"]) or ""
    return cfg


def ensure_schema(cfg):
    """老表补字段、补「状态」选项（不动已有选项的颜色和顺序之外的东西）。返回补了什么。"""
    data = _run(["base", "+field-list"] + _base_args(cfg))
    fields = ((data or {}).get("data") or {}).get("fields") or []
    have = {f.get("name"): f for f in fields}
    added = []
    missing = [f for f in FIELDS if f["name"] not in have]
    if missing:
        _run(["base", "+field-create", "--base-token", cfg["feishu"]["base_token"],
              "--table-id", cfg["feishu"]["table_id"], "--as", _identity(cfg),
              "--json", json.dumps(missing, ensure_ascii=False)])
        added += [f["name"] for f in missing]
    st = have.get("状态")
    if st:
        opts = st.get("options") or []
        names = [o.get("name") for o in opts]
        lacking = [n for n in STATUSES if n not in names]
        if lacking:
            by_name = {o["name"]: {k: o[k] for k in ("name", "hue", "lightness") if k in o} for o in opts}
            new_opts = [by_name.get(n) or {"name": n, "hue": STATUS_COLORS[n], "lightness": "Lighter"}
                        for n in STATUSES]
            new_opts += [by_name[n] for n in names if n not in STATUSES]  # 用户自己加的选项保留
            body = {"name": "状态", "type": "select", "multiple": False, "options": new_opts}
            _run(["base", "+field-update"] + _base_args(cfg) +
                  ["--field-id", st.get("id") or "状态", "--json", json.dumps(body, ensure_ascii=False), "--yes"])
            added += ["状态:" + n for n in lacking]
    return added


def get_records(cfg, record_ids, fields=None):
    """按 record_id 读若干条，返回 {record_id: {字段名: 值}}。"""
    out = {}
    ids = list(record_ids)
    for i in range(0, len(ids), 50):
        args = ["base", "+record-get"] + _base_args(cfg) + ["--format", "json"]
        for rid in ids[i:i + 50]:
            args += ["--record-id", rid]
        for f in fields or []:
            args += ["--field-id", f]
        d = (_run(args) or {}).get("data") or {}
        names = d.get("fields") or []
        for rid, row in zip(d.get("record_id_list") or [], d.get("data") or []):
            out[rid] = dict(zip(names, row))
    return out


def query_records(cfg, filter_json=None, fields=None, page=200):
    """按条件读全部记录（自动翻页），返回 [(record_id, {字段名: 值})]。"""
    base = ["base", "+record-list"] + _base_args(cfg) + ["--format", "json", "--limit", str(page)]
    if filter_json:
        base += ["--filter-json", json.dumps(filter_json, ensure_ascii=False)]
    for f in fields or []:
        base += ["--field-id", f]
    out, offset = [], 0
    while True:
        d = (_run(base + ["--offset", str(offset)]) or {}).get("data") or {}
        names = d.get("fields") or []
        rows = list(zip(d.get("record_id_list") or [], d.get("data") or []))
        out += [(rid, dict(zip(names, row))) for rid, row in rows]
        if not d.get("has_more") or not rows:
            return out
        offset = int(d.get("next_offset") or offset + len(rows))


def _base_args(cfg):
    fs = cfg["feishu"]
    return ["--base-token", fs["base_token"], "--table-id", fs["table_id"],
            "--as", _identity(cfg)]


def create_record(cfg, fields):
    payload = {"create_records": [fields]}
    data = _run(["base", "+record-batch-create"] + _base_args(cfg) +
                ["--json", json.dumps(payload, ensure_ascii=False)])
    ids = _find(data, ["record_id_list", "record_ids"])
    if isinstance(ids, list) and ids:
        return ids[0]
    rid = _find(data, ["record_id"])
    if not rid:
        raise FeishuError("新增记录没有返回 record_id: " + json.dumps(data, ensure_ascii=False)[:500])
    return rid


def upload_attachment(cfg, record_id, path, field=ATTACHMENT_FIELD):
    return _run(["base", "+record-upload-attachment"] + _base_args(cfg) +
                ["--record-id", record_id, "--field-id", field, "--file", path],
                timeout=300)


def update_record(cfg, record_id, fields):
    """只提交传进来的字段；值为 None 表示清空该单元格。"""
    payload = {"update_records": {record_id: fields}}
    return _run(["base", "+record-batch-update"] + _base_args(cfg) +
                ["--json", json.dumps(payload, ensure_ascii=False)])


def attachment_tokens(cfg, record_id, field=ATTACHMENT_FIELD):
    data = _run(["base", "+record-get"] + _base_args(cfg) +
                ["--record-id", record_id, "--field-id", field, "--format", "json"])
    tokens = []

    def walk(o):
        if isinstance(o, dict):
            if o.get("file_token"):
                tokens.append(o["file_token"])
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk((data or {}).get("data") if isinstance(data, dict) else data)
    return tokens


def clear_attachments(cfg, record_id, field=ATTACHMENT_FIELD):
    """删掉附件格里现有的所有文件（编辑标注后先清再传新图）。"""
    tokens = attachment_tokens(cfg, record_id, field)
    if not tokens:
        return None
    args = ["base", "+record-remove-attachment"] + _base_args(cfg) + \
        ["--record-id", record_id, "--field-id", field, "--yes"]
    for t in tokens:
        args += ["--file-token", t]
    return _run(args)


def delete_record(cfg, record_id):
    return _run(["base", "+record-delete"] + _base_args(cfg) +
                ["--record-id", record_id, "--yes"])


def list_records(cfg, limit=500):
    """给以后 Agent 读表用：返回记录列表（原样 JSON）。"""
    return _run(["base", "+record-list"] + _base_args(cfg) +
                ["--limit", str(limit)])
