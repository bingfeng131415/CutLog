"""CutLog 的文件位置：程序和数据分开放，更新、重装程序都不会动到数据。

- 程序：这个文件所在的目录（git clone 的目录，或 install.sh 装到的 ~/Library/Application Support/CutLog/app）
- 数据：~/Library/Application Support/CutLog/（config.json、data/、logs/、bin/）
  环境变量 CUTLOG_HOME 可以改到别处（测试或多份数据时用）

老版本把 config.json 和 data/ 放在程序目录里；第一次运行新版本时自动搬过来。
"""

import os
import shutil

APP = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.abspath(os.path.expanduser(
    os.environ.get("CUTLOG_HOME") or "~/Library/Application Support/CutLog"))
DATA = os.path.join(HOME, "data")
CONFIG_PATH = os.path.join(HOME, "config.json")
LOGS = os.path.join(HOME, "logs")
BIN = os.path.join(HOME, "bin")        # install.sh 在没有 Homebrew 时把 ffmpeg/ffprobe 放这里


def _migrate():
    """把程序目录里的老 config.json 和 data/<视频>__<版本>/ 搬到 HOME（只搬一次，已存在的不覆盖）。"""
    if os.path.realpath(APP) == os.path.realpath(HOME):
        return
    old_cfg = os.path.join(APP, "config.json")
    if os.path.isfile(old_cfg) and not os.path.exists(CONFIG_PATH):
        shutil.move(old_cfg, CONFIG_PATH)
    old_data = os.path.join(APP, "data")
    if os.path.isdir(old_data):
        for name in os.listdir(old_data):
            src = os.path.join(old_data, name)
            if name.startswith(".") or not os.path.isdir(src):
                continue
            dst = os.path.join(DATA, name)
            if not os.path.exists(dst):
                shutil.move(src, dst)


def add_login_path():
    """cron / launchd 下 PATH 很短：补上登录 shell 的 PATH（nvm、volta、npm-global 装的 claude、lark-cli 在这里）。"""
    import pwd
    import subprocess
    try:
        sh = pwd.getpwuid(os.getuid()).pw_shell or "/bin/zsh"
        out = subprocess.run([sh, "-lc", 'printf %s "$PATH"'], capture_output=True, text=True,
                             timeout=10, stdin=subprocess.DEVNULL).stdout
    except (OSError, KeyError, subprocess.SubprocessError):
        return
    cur = os.environ.get("PATH", "").split(os.pathsep)
    os.environ["PATH"] = os.pathsep.join(cur + [p for p in out.split(os.pathsep) if p and p not in cur])


def setup():
    for d in (HOME, DATA, LOGS):
        os.makedirs(d, exist_ok=True)
    _migrate()
    # 双击 .app 启动时 PATH 很短：补上常见的命令位置，让 ffmpeg / lark-cli 找得到
    extra = [BIN, "/opt/homebrew/bin", "/usr/local/bin", os.path.expanduser("~/.local/bin")]
    cur = os.environ.get("PATH", "").split(os.pathsep)
    os.environ["PATH"] = os.pathsep.join([p for p in extra if p not in cur] + cur)


setup()
