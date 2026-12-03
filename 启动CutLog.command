#!/bin/bash
# 双击启动 CutLog：起本地服务并打开浏览器。关掉这个终端窗口即退出。
cd "$(dirname "$0")" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$PATH"
exec /usr/bin/env python3 server.py
