#!/bin/bash
# 从 GitHub 下载 ZIP 解压后，双击这个文件安装（第一次如果被 macOS 拦截：右键 → 打开）。
# 装好后程序在「应用程序」和桌面上，这个下载的文件夹就可以删了。
cd "$(dirname "$0")" || exit 1
bash install.sh --from "$(pwd)"
echo
read -n 1 -s -r -p "按任意键关闭这个窗口"
