# CutLog

> **让 AI 听懂你要怎么改视频。** 本地运行的审片工作台（macOS）：边看片边按 **M**，自动暂停、截原分辨率画面、在画面上画圈，写一句意见就存好；意见自动整理进飞书多维表格，还能让 AI 工具一条一条领走去改你的视频工程。
>
> **CutLog** is a local, keyboard-driven review desk for AI-made videos (macOS). Pin every note to a timestamp and an annotated full-resolution frame, sync them to a Feishu/Lark Base table, and let your AI coding agent pick them up one by one while you keep watching.

![CutLog 界面](docs/cutlog-app.png)

## 为什么做它

用 AI 做视频（HyperFrames、Remotion 这类代码动画，或 AI 生成视频）不难，难的是改成你想要的样子：

- 只说「苹果风、更丝滑、字大一点」，AI 不知道是哪一秒、画面哪个位置，越改越乱；
- 想说清楚，就得边看边手抄时间点、截图、写要求，一条 3 分钟的片子要写半小时；
- 专业审片工具（Frame.io 这类）是给多人协作设计的：按人头收费、要先把片子传上云端，而且意见是写给人看的，AI 领不走。

CutLog 是一个人用的版本：视频不出电脑，每条意见都钉在「时间点 + 原图 + 红圈」上，AI 拿到就知道改哪里。

## 三层功能

**1. 记意见**：拖进视频，看到哪里不满意按 **M**：自动暂停、截原分辨率帧，在画面上画圈、方框、箭头，写一句意见，选「必改 / 建议」。单点、片段（I / O 框选区间）、整片（G）都能记。

**2. 自动整理**：每条意见点保存，时间点、带红圈的高清截图、意见和标签自动写进飞书多维表格；看完一遍片，表格就做好了。也能一键导出 PDF 审片报告，发给剪辑师或朋友。

![审片报告示例](docs/report-preview.png)

**3. AI 协同（可选）**：表格里每条意见都有状态（待改 → 处理中 → 已改）。用飞书 CLI 把你的 AI 工具（默认 Claude Code）和这张表接起来，设个每 5 分钟的定时任务：你这边还在看片写后面的意见，AI 已经领走前面那条、改完工程、写回状态。你不用等它，它也不用等你。看完点「这一版看完了」，它再统一渲染下一版。

## 功能清单

- **拖入或选择本地视频**直接播放，不用上传
- **M 记意见**：自动暂停，用 ffmpeg 截当前帧（原分辨率），在定格画面上画 椭圆圈 / 方框 / 箭头 / 画笔，可撤销、清空
- **三种范围**：单点 / 片段（I、O 标起止）/ 全局（G，不暂停、不截图）
- **类别**（文案 / 画面 / 配音 / 字幕 / 节奏 / 音乐）+ **优先级**（必改 / 建议）
- **侧边栏**列出本版本所有意见，点击跳回对应时间；时间线上有意见标记
- **编辑已保存的意见**：双击或点「编辑」，可改文字、类别、优先级、范围、片段起止和标注，飞书里只更新改动的字段
- **导出 PDF 审片报告**：汇总统计 + 逐条带标注截图，横版竖版都排得下
- **飞书多维表格同步**（可选）：首次运行自动建表，标注截图作为附件上传
- **本地备份**：所有意见、原始帧、标注图都存在本机数据目录，不装飞书也能完整使用

## 安装（macOS）

打开「终端」（启动台 → 其他 → 终端，或 ⌘空格 搜「终端」），粘贴这一行，回车：

```bash
curl -fsSL https://raw.githubusercontent.com/bingfeng131415/CutLog/main/install.sh | bash
```

一两分钟后，桌面和「应用程序」里会出现 **CutLog** 图标，浏览器自动打开 CutLog。以后双击图标打开；用完点页面右上角 **退出**。

安装脚本会自动：
- 检查 Python（macOS 自带；没有会弹出「命令行开发者工具」安装窗口，装好后再运行一次）
- 装 ffmpeg（有 Homebrew 用 Homebrew；没有就下载一个经过校验的 ffmpeg 9.1 放进 CutLog 自己的目录，不会动系统）
- 把程序放到 `~/Library/Application Support/CutLog/app`，生成「CutLog.app」

**更新**：再运行一次同一行命令。意见、截图、飞书设置都在数据目录 `~/Library/Application Support/CutLog/`，更新不会动它们。

**卸载**：

```bash
curl -fsSL https://raw.githubusercontent.com/bingfeng131415/CutLog/main/install.sh | bash -s -- --uninstall
```

（数据目录会保留，不要了在访达里拖进废纸篓。）

<details>
<summary>不想用终端？下载 ZIP 安装</summary>

1. 在本页点 **Code → Download ZIP**，解压
2. 双击里面的 **`安装CutLog.command`**。第一次 macOS 会拦截：打开「系统设置 → 隐私与安全性」，在页面下方点「仍要打开」，再双击一次（macOS 14 及更早也可以右键 → 打开）
3. 装好后这个解压出来的文件夹就可以删了
</details>

<details>
<summary>开发者：从源码运行</summary>

```bash
git clone https://github.com/bingfeng131415/CutLog.git && cd CutLog
python3 server.py            # 直接运行（或双击 启动CutLog.command）
bash install.sh --here       # 生成「CutLog.app」，但直接用这个目录的代码
```

只用 Python 标准库，没有 pip 依赖；需要 ffmpeg（`brew install ffmpeg`）。
</details>

### 依赖一览

| 依赖 | 用途 | 必需？ |
|---|---|---|
| Python 3.9+ | 后端（只用标准库） | 必需，macOS 自带 |
| ffmpeg | 截原分辨率帧、压缩报告图片 | 必需，安装脚本会装 |
| Google Chrome / Edge | 导出 PDF | 可选，没有就退回浏览器打印 |
| [lark-cli](https://github.com/larksuite/cli) | 同步到飞书多维表格 | 可选 |

### 接入飞书（可选）

```bash
lark-cli auth login --domain base,drive
```

登录后保存第一条意见时，会自动在你的飞书云空间建一个「短视频审片意见」多维表格，链接显示在页面右上角。
不想同步：把数据目录里 `config.json` 的 `feishu.enabled` 改成 `false`。没装 lark-cli 时自动只存本地。

### 只能在 Mac 上用吗？

目前是。选文件弹窗、拖入视频找路径、在访达中显示这几处用了 macOS 自带的功能，其余部分（本地服务、网页、飞书同步、PDF）本身跨平台，Windows 版在计划中。

## 快捷键

| 键 | 作用 |
|---|---|
| 空格 | 播放 / 暂停 |
| ← / → | 后退 / 前进 1 秒（⇧ 5 秒） |
| , / . | 上一帧 / 下一帧 |
| M | 记意见（暂停 + 定格；已标 I/O 时默认为片段） |
| I / O / X | 标片段起点 / 终点 / 清除 |
| G | 全局意见 |
| E / R / A / P | 椭圆 / 方框 / 箭头 / 画笔 |
| ⌘Z | 撤销一笔 |
| ⌘↩ | 保存 |
| Esc | 取消 |

## 产出

- **飞书多维表格**：每条意见一行，字段：视频名、版本、范围、时间戳、秒数、结束秒数、标注截图、意见、类别、优先级、状态（待改 / 已改 / 已确认）、本地ID、提交时间
- **PDF 审片报告**：侧边栏「导出 PDF」，存到数据目录的 `data/<视频名>__<版本>/reports/`
- **本地数据**：都在 `~/Library/Application Support/CutLog/data/<视频名>__<版本>/`：`comments.json`、`frames/`（原始帧）、`marked/`（标注图）

视频名和版本从文件名自动识别：`口播_v3.mp4` → 视频名「口播」、版本「v3」，页面顶部可改。

## 让 AI 自动改片（可选）

接了飞书后，可以让 AI 工具定时从表里领「待改」意见，一条一条改你的视频工程（默认用 [Claude Code](https://docs.claude.com/en/docs/claude-code/overview)）：

1. 在 CutLog 顶部给视频设置 **工程目录**（视频的源工程，比如 HyperFrames / Remotion 项目；默认只认 `~/Projects` 下的目录）
2. 设一个每 5 分钟跑一次的定时任务（见下面），它会领一条意见（状态变「处理中」），交给 AI 按 [skill/改片手册.md](skill/改片手册.md) 去改
3. AI 只改工程代码、不渲染，改完运行 `agent_queue.py done <record_id> --note "改了什么"`，表里状态变「已改」并写上备注，侧边栏标「未渲染」；拿不准就 `ask`，状态变「需确认」
4. 你看完这一版，点侧边栏的 **这一版看完了**。AI 改完剩下的意见后渲染下一版（v5 → v6；版本号取已有最大的 + 1，不会覆盖），侧边栏出现「打开 v6」
5. 侧边栏显示每条的状态和 AI 的备注，你点「确认改好了」或「退回重改」；打开 v6 时自动沿用 v5 的工程目录

边看边记时 AI 就开始改，但只要你没点「这一版看完了」，就不会出新版本，所以不会出现你还在记第 3 条、它已经渲染出一个只改了 2 条的新版本。

**定时任务**（三选一）：

```bash
# 1. crontab -e，加一行（程序目录用 install.sh 装的就是下面这个）
*/5 * * * * /usr/bin/python3 "$HOME/Library/Application Support/CutLog/app/agent_queue.py" run >> "$HOME/Library/Application Support/CutLog/logs/agent.log" 2>&1

# 2. 手动跑一次，看看会领到什么
python3 agent_queue.py run

# 3. 已经有自己的调度器：只领不跑，任务在输出的 JSON 代码块里
python3 agent_queue.py poll
```

- 换 AI 工具：改数据目录 `config.json` 里的 `agent.command`（默认 `claude -p --permission-mode acceptEdits`，任务说明作为最后一个参数传进去），或者 `run --agent "你的命令"`。
- AI 能跑哪些命令（ffmpeg、渲染命令等）由它自己的权限设置决定；Claude Code 写在工程目录上一层的 `.claude/settings.json`。
- 同一时间只派一个任务；定时任务重叠时后来的那次直接退出。AI 工具退出后意见还停在「处理中」（异常退出或忘了写回），会马上退回「待改」，不会卡住队列。
- cron 的 PATH 很短：`agent_queue.py` 会先读登录 shell 的 PATH，用 nvm / volta / npm-global 装的 `claude`、`lark-cli` 也能找到。

## 隐私

CutLog 只监听本机 `127.0.0.1`，视频不会离开你的电脑。开启飞书同步时，只上传意见文字和标注截图到你自己的飞书账号。

## 开发

项目结构、数据格式和约定见 [CLAUDE.md](CLAUDE.md)。给 AI Agent 用的说明见 [skill/SKILL.md](skill/SKILL.md)。

路线图：语音录入意见、SRT 口播原句对齐、Remotion 场景映射、Windows 版。

## License

[MIT](LICENSE)
