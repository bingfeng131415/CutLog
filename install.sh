#!/bin/bash
# CutLog 一键安装 / 更新（macOS）
#
#   curl -fsSL https://raw.githubusercontent.com/bingfeng131415/CutLog/main/install.sh | bash
#
# 再运行一次就是更新；意见、截图、飞书设置都在「数据目录」，更新不会动。
#
#   bash install.sh --from <目录>   用本地下载好的代码安装（双击「安装CutLog.command」走这条）
#   bash install.sh --here           不复制，直接用 install.sh 所在的目录（开发者 / git clone 用户）
#   bash install.sh --uninstall      卸载程序和图标（数据目录保留，要删自己删）
set -euo pipefail

REPO="bingfeng131415/CutLog"
BRANCH="${CUTLOG_BRANCH:-main}"
HOME_DIR="$HOME/Library/Application Support/CutLog"     # 数据目录（和 paths.py 一致）
CODE_DIR="$HOME_DIR/app"                                 # 程序
BIN_DIR="$HOME_DIR/bin"                                  # 没有 Homebrew 时 ffmpeg 放这里
APP="$HOME/Applications/CutLog.app"
DESKTOP_APP="$HOME/Desktop/CutLog.app"
PORT="${PORT:-8765}"

# 固定版本的 ffmpeg 静态包（https://ffmpeg.martin-riedl.de ，9.1 release）和它们的 sha256
FF_BASE="https://ffmpeg.martin-riedl.de/download/macos"
FF_arm64="arm64/1795207104_9.1"
FF_arm64_ffmpeg="1f66e9a690a7f1c9e60b012379f8869c11818d1797f45b21dbb2f2564ba61ae1"
FF_arm64_ffprobe="6ef2df5f575042923a28537ab37adf936f28bf3e7b85de23a1447ed447ec1dbd"
FF_amd64="amd64/1795212433_9.1"
FF_amd64_ffmpeg="35b3d82cccc2c1d644d49d15f5e57eb913a08ef68f798042c90eecec62c51f1e"
FF_amd64_ffprobe="41ca7b7cba7992e33f1da3f1bf54db8ec103a4d387b1bfac3162062e8b1074ad"

say()  { printf '\033[1m%s\033[0m\n' "$*"; }
ok()   { printf '  \033[32m✓\033[0m %s\n' "$*"; }
warn() { printf '  \033[33m!\033[0m %s\n' "$*"; }
die()  { printf '\n\033[31m没装成：%s\033[0m\n' "$*" >&2; exit 1; }

export PATH="$BIN_DIR:/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT

quit_running() {
  if curl -fs -m 2 "http://127.0.0.1:$PORT/api/ping" 2>/dev/null | grep -q '"app": "cutlog"'; then
    curl -fs -m 3 -X POST -H "Content-Type: application/json" "http://127.0.0.1:$PORT/api/quit" -d '{}' >/dev/null 2>&1 || true
    sleep 1
    ok "已关掉正在运行的 CutLog"
  fi
}

MODE="download"; SRC=""
case "${1:-}" in
  --from) MODE="copy"; SRC="${2:?--from 后面要跟代码目录}";;
  --here) MODE="here"; SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)";;
  --uninstall)
    say "卸载 CutLog"
    quit_running
    rm -rf "$APP"; [ -L "$DESKTOP_APP" ] && rm -f "$DESKTOP_APP"
    rm -rf "$CODE_DIR" "$BIN_DIR"
    ok "程序和图标已删除"
    echo "  数据（意见、截图、飞书设置）还在：$HOME_DIR"
    echo "  不要了就在访达里把这个文件夹拖进废纸篓。"
    exit 0;;
  "") ;;
  *) die "不认识的参数：$1";;
esac

say "安装 CutLog"
[ "$(uname)" = "Darwin" ] || die "CutLog 目前只支持 macOS"

# 1. Python 3.9+（macOS 自带，没有就装「命令行工具」）
PY=""
for c in /usr/bin/python3 /opt/homebrew/bin/python3 /usr/local/bin/python3; do
  if [ -x "$c" ] && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then
  xcode-select --install >/dev/null 2>&1 || true
  die "这台 Mac 还没有 Python。已弹出「命令行开发者工具」安装窗口，点「安装」，装好后再运行一次安装命令。"
fi
ok "Python：$("$PY" --version 2>&1)"

# 2. 程序
mkdir -p "$HOME_DIR" "$HOME/Applications"
quit_running
case "$MODE" in
  here)
    [ -f "$SRC/server.py" ] || die "$SRC 里没有 server.py"
    CODE="$SRC"
    ok "程序：直接用 $CODE";;
  copy|download)
    if [ "$MODE" = "download" ]; then
      echo "  下载程序…"
      curl -fsSL "https://codeload.github.com/$REPO/tar.gz/refs/heads/$BRANCH" | tar -xz -C "$TMP" \
        || die "下载失败：检查网络后再试一次（仓库没公开时也会这样）"
      SRC="$(find "$TMP" -mindepth 1 -maxdepth 1 -type d | head -1)"
    fi
    [ -f "$SRC/server.py" ] || die "$SRC 里没有 server.py"
    rm -rf "$CODE_DIR.new"
    mkdir -p "$CODE_DIR.new"
    # 只拷程序，不拷数据和个人配置
    (cd "$SRC" && tar -cf - --exclude ./data --exclude ./config.json --exclude ./.git \
       --exclude ./__pycache__ --exclude ./.claude .) | (cd "$CODE_DIR.new" && tar -xf -)
    if [ "$(cd "$SRC" && pwd -P)" != "$(cd "$CODE_DIR" 2>/dev/null && pwd -P || echo none)" ]; then
      rm -rf "$CODE_DIR" && mv "$CODE_DIR.new" "$CODE_DIR"
    else
      rm -rf "$CODE_DIR.new"
    fi
    CODE="$CODE_DIR"
    ok "程序：$CODE";;
esac

# 3. ffmpeg / ffprobe
if command -v ffmpeg >/dev/null && command -v ffprobe >/dev/null; then
  ok "ffmpeg：$(command -v ffmpeg)"
elif command -v brew >/dev/null; then
  echo "  用 Homebrew 安装 ffmpeg（几分钟）…"
  brew install ffmpeg >/dev/null || die "brew install ffmpeg 失败，手动运行一次看看报错"
  ok "ffmpeg：Homebrew"
else
  case "$(uname -m)" in arm64) A=arm64;; x86_64) A=amd64;; *) die "不认识的芯片：$(uname -m)";; esac
  mkdir -p "$BIN_DIR"
  for tool in ffmpeg ffprobe; do
    dir_var="FF_$A"; sum_var="FF_${A}_$tool"
    echo "  下载 $tool…"
    curl -fsSL "$FF_BASE/${!dir_var}/$tool.zip" -o "$TMP/$tool.zip" || die "下载 $tool 失败"
    got="$(shasum -a 256 "$TMP/$tool.zip" | cut -d' ' -f1)"
    [ "$got" = "${!sum_var}" ] || die "$tool 校验不通过（文件可能被改过），没有安装"
    (cd "$TMP" && unzip -oq "$tool.zip") && mv "$TMP/$tool" "$BIN_DIR/$tool" && chmod +x "$BIN_DIR/$tool"
  done
  "$BIN_DIR/ffmpeg" -version >/dev/null 2>&1 || die "ffmpeg 装好了但运行不了"
  ok "ffmpeg：$BIN_DIR（9.1）"
fi

# 4. CutLog.app：双击启动后台服务并打开浏览器，不留终端窗口
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$CODE/mac/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"
VERSION="$(cd "$CODE" && git rev-parse --short HEAD 2>/dev/null || date +%Y%m%d)"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>CutLog</string>
  <key>CFBundleDisplayName</key><string>CutLog</string>
  <key>CFBundleIdentifier</key><string>io.github.cutlog</string>
  <key>CFBundleExecutable</key><string>cutlog</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>LSUIElement</key><true/>
</dict></plist>
PLIST
cat > "$APP/Contents/MacOS/cutlog" <<LAUNCH
#!/bin/bash
# 由 install.sh 生成。启动 CutLog 后台服务；已经在运行时只打开浏览器。
CODE="$CODE"
PY="$PY"
LOG="$HOME_DIR/logs/server.log"
mkdir -p "\$(dirname "\$LOG")"
# 拿登录 shell 的 PATH（lark-cli 等装在用户自己的目录里），再补上常见位置
LOGIN_PATH="\$(/bin/zsh -lc 'printf %s "\$PATH"' 2>/dev/null </dev/null || true)"
export PATH="$BIN_DIR:/opt/homebrew/bin:/usr/local/bin:\$HOME/.local/bin:\${LOGIN_PATH:-/usr/bin:/bin}"
if [ ! -f "\$CODE/server.py" ]; then
  osascript -e 'display alert "找不到 CutLog 程序" message "重新运行一次安装命令就好。"' >/dev/null
  exit 1
fi
cd "\$CODE"
echo "---- \$(date '+%F %T') 启动" >>"\$LOG"
nohup "\$PY" server.py >>"\$LOG" 2>&1 &
LAUNCH
chmod +x "$APP/Contents/MacOS/cutlog"
touch "$APP"
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP" >/dev/null 2>&1 || true
ok "应用：$APP"

if [ -e "$DESKTOP_APP" ] && [ ! -L "$DESKTOP_APP" ]; then
  warn "桌面上已经有一个「CutLog.app」，没有覆盖"
else
  ln -sfn "$APP" "$DESKTOP_APP"
  ok "桌面图标：CutLog"
fi

# 5. 打开
open "$APP"
echo
say "装好了 🎬  CutLog 已经在浏览器里打开。"
echo "  以后双击桌面或「应用程序」里的「CutLog」打开；用完点页面右上角「退出」。"
echo "  数据（意见、截图、飞书设置）在：$HOME_DIR"
echo "  更新：再运行一次安装命令。卸载：在安装命令最后加 -s -- --uninstall"
echo
echo "  可选：同步到飞书多维表格，需要先装 lark-cli 并登录："
echo "        lark-cli auth login --domain base,drive"
