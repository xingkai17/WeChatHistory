#!/bin/bash
set -eu
umask 077
cd "$(dirname "$0")"
trap 'echo "启动失败，请检查 Python 3.12、网络和 Xcode 命令行工具。"; read -r -p "回车退出" _' ERR
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if [[ ! -x .venv-desktop/bin/python ]]; then
  if command -v uv >/dev/null; then uv venv --python 3.12 .venv-desktop
  else python3.12 -m venv .venv-desktop; fi
fi
py=.venv-desktop/bin/python
if [[ ! -f .venv-desktop/installed || requirements-desktop.txt -nt .venv-desktop/installed ]]; then
  if command -v uv >/dev/null; then uv pip install --python "$py" -r requirements-desktop.txt
  else "$py" -m pip install -r requirements-desktop.txt; fi
  touch .venv-desktop/installed
fi
mkdir -p ../output/wechat
for tool in vision banners; do
  target="../output/wechat/$tool"
  if [[ ! -x "$target" || "native/$tool.swift" -nt "$target" ]]; then
    if [[ "$tool" = vision ]]; then swiftc -parse-as-library native/vision.swift -o "$target.tmp.$$"
    else swiftc native/banners.swift -o "$target.tmp.$$"; fi
    mv "$target.tmp.$$" "$target"
  fi
done
"$py" -m desktop.tray --check
if [[ "${1:-}" != --check ]]; then
  nohup "$py" -m desktop.tray </dev/null >/dev/null 2>&1 &
fi
