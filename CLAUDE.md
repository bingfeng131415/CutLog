# CutLog — 项目约定

本地短视频审片工作台（Mac）。本地网页 + Python 小后端，意见写入飞书多维表格，本地 data/ 留完整备份。

## 运行

- 用户：`install.sh` 一键安装（见 README），生成 `~/Applications/CutLog.app` 和桌面图标；双击启动后台服务并开浏览器，网页右上角「退出」停服务（`/api/quit`）。
- 开发：`python3 server.py` 或双击 `启动CutLog.command`；`bash install.sh --here` 生成指向当前目录的 .app。默认 http://127.0.0.1:8765/
- 环境变量：`PORT=` 换端口，`NO_BROWSER=1` 不自动开浏览器，`CUTLOG_HOME=` 换数据目录（测试用）
- `/?path=/绝对路径/视频.mp4` 可直接打开某个视频（给脚本 / Agent 用）
- 依赖：系统自带 `python3`（3.9，**只用标准库，不要引入 pip 依赖**）、`ffmpeg`/`ffprobe`、`lark-cli`（已 `auth login`）

## 结构

```
paths.py       程序目录 / 数据目录；首次运行把老位置的 config.json、data/ 搬到数据目录；补全 PATH
server.py      HTTP 服务 + API + 本地存储 + 飞书同步队列（单线程串行写飞书）
feishu.py      飞书适配层：只负责调 lark-cli；表结构 FIELDS 在这里
report.py      审片报告：HTML 模板 + 无头 Chrome 转 PDF（找不到浏览器时前端退回 window.print）
agent_queue.py Agent 改片队列：run（领一条交给 AI 工具）/ poll（只领不跑）/ show / done / ask / release / list / render-done / render-fail（只走 feishu.py）
rounds.py      「这一版看完了 → 渲染新版本」的共用工具：版本号解析、round.json / render.json、算下一版输出路径
skill/改片手册.md  AI 工具每条意见照着做的手册（`agent_queue.py run` 交任务时让它按这份做）
web/           index.html / style.css / app.js（原生 JS，无构建步骤）
install.sh     一键安装 / 更新 / 卸载（--from 本地目录、--here 开发模式、--uninstall）
安装CutLog.command  ZIP 用户双击安装（= install.sh --from 当前目录）
mac/           App 图标（make_icon.py 生成 AppIcon.icns）
skill/SKILL.md 给 Agent 用的说明：怎么打开 CutLog、怎么读意见
```

## 关键约定

0. **开源项目**（MIT）。不要把 config.json、data/、个人 token / 路径提交进仓库；新功能在没装 lark-cli / Chrome 时也要能降级使用。
   **本地服务只认本机页面**：所有请求校验 Host（127.0.0.1 / localhost），POST 还要 `Content-Type: application/json` 且 Origin 同源；用 curl 调 POST 接口要带 `-H "Content-Type: application/json"`。`/api/open` 只接受视频扩展名。
   **程序和数据分开**：数据目录 `~/Library/Application Support/CutLog/`（config.json、data/、logs/server.log、bin/ 放无 Homebrew 时的 ffmpeg）。更新只替换程序目录，路径一律从 `paths.py` 取。
1. **feishu.py 是唯一碰飞书的地方。** server.py 只调用 `ensure_table / create_record / upload_attachment / delete_record / list_records`。
   以后换成开放平台 HTTP 接口时，保持这几个函数签名不变，重写 feishu.py 即可。
2. **lark-cli 一律 `--as user`**（config.json 的 `feishu.identity` 可改）。需要的授权：`lark-cli auth login --domain base,drive`。
   2026-11-26 已验证：`+record-upload-attachment` 能把 PNG 传进附件字段，下载回来与本地文件 md5 一致，所以不需要开放平台接口兜底。
3. **编辑只推改动的字段。** 不把本地「状态」写回飞书（状态归剪辑/审片人在飞书里改）。意见有 `rev`，同步途中被编辑会合并标记后重新排队。
4. **先本地、后飞书。** 保存意见时先写 data/，再进同步队列；失败标 `sync.state=error`，侧边栏可重试；启动时自动重排 pending/error。
4. **截图坐标用归一化 (0–1)。** 标注 shapes 存 `{type, color, w, pts:[[x,y],...]}`，`w` 是线宽千分比（相对长边），所以浏览器预览帧和 ffmpeg 原帧可以互换，以后能重新渲染。
5. **截帧优先 ffmpeg 原分辨率**（`-ss t -i file -frames:v 1`）。拖入的文件靠 Spotlight（`mdfind` 同名同大小）反查绝对路径；找不到时退回浏览器 canvas 截帧（同样是视频原始分辨率），`frame_source` 记 `ffmpeg` / `browser`。
6. **视频名和版本**从文件名拆：`口播_v3.mp4` → (`口播`, `v3`)，无版本号默认 `v1`；页面顶部可改，改动按视频路径存 localStorage。
7. UI 文案、注释用中文。

## 数据格式

数据目录下的 `data/<视频名>__<版本>/`（URL 里是 `/data/...`）
- `session.json`：这条视频的设置，目前只有 `project_dir`（工程目录）；没设过时自动沿用同一视频最近一版的（记 `inherited_from`），设成空串 = 不沿用
- `round.json`：本人点「这一版看完了」（只有 server.py 写）`{video_name, version, closed_ms, closed_at}`；再点一次 = 再出一版
- `render.json`：渲染任务进度（只有 agent_queue.py 写）`{for: closed_ms, key, state: rendering|done|failed, new_version, output, included: [本地ID], note}`
- `comments.json`：意见数组
- `frames/<frame_id>.png`：ffmpeg 原始帧
- `marked/<comment_id>.png`：带标注的成图（上传到飞书「标注截图」）
- `report_img/<comment_id>.jpg`：报告用的压缩图（≤1600px，可随时删，会重建）
- `reports/审片报告_<视频名>_<版本>_<时间>.pdf`

一条意见：

```json
{
  "id": "c20261126180415xxxx", "video_name": "口播", "version": "v3",
  "video_path": "/Users/.../口播_v3.mp4",
  "scope": "单点|片段|全局", "t_start": 5.2, "t_end": null, "timestamp": "00:05.20",
  "category": "文案|画面|配音|字幕|节奏|音乐", "priority": "必改|建议", "status": "待改",
  "text": "…", "shapes": [...], "frame": "/data/...", "marked": "/data/...",
  "frame_source": "ffmpeg", "created_at": "2026-11-26 18:04:15",
  "sync": {"state": "ok|pending|error|off", "record_id": "rec…", "attached": true, "error": ""}
}
```

## 飞书表结构（feishu.FIELDS）

视频名、版本、范围(单选)、时间戳、秒数、标注截图(附件)、意见、类别(单选)、优先级(单选)、状态(单选：待改/已改/已确认)，
另加：结束秒数（片段用）、本地ID（对回 data/ 里的记录）、提交时间（自动）。
首次同步时 `ensure_table` 自动 `+base-create` 建表，token 写回 config.json。改字段要同时改 `FIELDS` 和 `server.feishu_fields`，已建好的表需要手动 `+field-create` 补字段。

## API（server.py）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | /api/pick | 弹 Mac 原生选文件框 |
| POST | /api/resolve `{name,size}` | 拖入文件反查路径 |
| POST | /api/open `{path}` | 注册视频，返回 vid/尺寸/fps/视频名/版本 |
| GET | /video/<vid> | 视频流（支持 Range） |
| POST | /api/frame `{video_name,version,vid,t}` 或 `{…,data_url}` | 截帧 |
| GET | /api/comments?video=&version= | 意见列表 |
| POST | /api/comments | 新建意见（含 marked_data_url） |
| POST | /api/comments/update | 编辑已保存意见；只把改动的飞书字段记进 `sync.dirty`，换图时 `sync.replace` |
| POST | /api/comments/delete / retry | 删除（连飞书记录）/ 重试同步 |
| POST | /api/feishu/setup | 手动触发建表 |
| GET | /report?video=&version=[&print=1] | 审片报告 HTML |
| POST | /api/report/pdf `{video_name,version}` | 生成 PDF，返回 path/url；无浏览器时返回 `fallback` |
| POST | /api/reveal `{path}` | 在访达中显示（仅限数据目录下） |
| POST | /api/quit | 停止服务（网页「退出」按钮） |
| GET | /api/state?auth=1 | ffmpeg / 飞书状态 |
| GET | /api/round?video=&version= | 「这一版看完了」进度：state open/waiting/rendering/done/failed、剩几条、下一版号、上次出的版本 |
| POST | /api/round/close `{video_name,version}` | 本人点「这一版看完了 / 再出一版 / 重新渲染」；要求工程目录已设置、意见都已同步 |

## 测试

没有自动化测试（路线图里）。改完手动走一遍：打开视频 → M 单点画圈保存 → I/O + M 片段 → G 全局 → 检查数据目录和飞书表。
安装脚本在隔离环境测：`HOME=/tmp/fakehome PORT=8799 bash install.sh --from .`（会 open 新 app；它在真 HOME 下启动，端口被占就只开浏览器）。
测试视频可以用 `ffmpeg -f lavfi -i testsrc2=size=1920x1080:rate=30:duration=20 -f lavfi -i sine -shortest -c:v libx264 -pix_fmt yuv420p 测试_v1.mp4` 生成。

## Agent 改片（飞书表 ⇄ Claude）

```
CutLog 记意见 ──写入──▶ 飞书表（状态=待改，工程目录=…）
                          │  定时任务每 5 分钟跑 `agent_queue.py run`（cron / launchd / 自己的调度器跑 poll）
                          ▼
             领一条：状态→处理中，生成任务（type=review.fix，detail=意见全文和写回命令）
                          │  run：`claude -p "<改片手册全文> <任务>"`（cwd=agent.root）
                          ▼
   Claude 按 skill/改片手册.md 改工程源码（不渲染）→ `agent_queue.py done/ask` 写「Claude备注」，状态→已改/需确认
                          │  CutLog 侧边栏：已改的意见标「未渲染」
                          ▼
   本人看完这一版，点「这一版看完了」→ round.json
                          │  poll：这一版没有待改/处理中了 → 派渲染任务（同一事件类型 review.fix，detail 第一行「任务：渲染新版本」）
                          ▼
   Claude 渲染到队列算好的路径（已有最大版本号 + 1，不覆盖）→ `render-done <key>`，通知本人
                          ▼
   CutLog 侧边栏显示「已出 vN · 打开 vN」，意见标「已进 vN」；打开 vN 自动沿用工程目录
```

- 状态：待改 → 处理中 → 已改 / 需确认 → 已确认（本人）。退回重改 = 回到待改。
- 同一时间只有一个任务：一条「处理中」的意见或一个渲染；超过 `config.agent.stale_minutes`（默认 90）没写回，意见退回待改、渲染标失败（本人点「重新渲染」）。
- `poll` / `run` 用数据目录里的 `agent_queue.lock` 互斥，cron 重叠时后来的直接退出；`run` 里 AI 工具退出后任务还没写回，马上放回，不等超时。`poll` / `run` 会补上登录 shell 的 PATH。
- 拼进任务说明的命令路径用 `sh()` 加引号（install.sh 装的路径有空格）。
- 为什么改和渲染分开：本人边看边记，Claude 边记边改；如果「这一版没有待改了」就渲染，本人还没记完就会出新版本，后面几条又会再渲染一次。所以渲染只由本人点「这一版看完了」触发。
- 意见的时间戳是它所在版本的画面时间；同一版前面的修改可能挪动了时间，手册要求先看截图认内容再找源码。
- 只领 **工程目录已设置且在 `config.agent.root`（默认 `~/Projects`）下** 的意见，其余跳过、不改状态。
- 权限：AI 工具只改 `config.agent.root` 下的文件；Claude Code 能跑的命令写在 `<agent.root>/.claude/settings.json` 的 allow 列表里（ffmpeg、ffprobe、`npx hyperframes render`、`npx remotion render`、队列脚本等）。新工程要别的渲染命令就加进去。
- 定时有两种接法：
  - **run（推荐）**：`*/5 * * * * /usr/bin/python3 <程序目录>/agent_queue.py run >> <数据目录>/logs/agent.log 2>&1`。领到任务就调用 `config.agent.command`（默认 `claude -p --permission-mode acceptEdits`），任务说明作为最后一个参数；命令找不到时把意见放回待改。
  - **poll**：自己的调度器跑 `agent_queue.py poll`，第一行是一句话，后面一个 JSON 代码块 `{"events": [...], "notice": [...]}`，代码块的语言标记是 `config.agent.event_tag`（默认 `cutlog-task`），按调度器的要求改。
- 推到飞书的「状态」只在本人点按钮时推；编辑意见不会覆盖飞书里的状态。拉回时本地未推送的状态改动优先。

## 路线图（以后要加）

- **语音录入**：按住键说话 → 转文字填入意见（本地 whisper 或飞书妙记）
- **SRT 口播原句对齐**：加载同名 .srt，按时间戳把对应原句带进意见（新增字段「原句」）
- **Remotion 场景映射**：读 Remotion 工程的 composition/sequence 时间表，把时间戳映射到场景组件名（新增字段「场景」）
- **Windows 版**：选文件、拖入找路径、访达定位这几处换成 Windows 的做法
