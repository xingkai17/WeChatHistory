#!/bin/bash
set -eu
umask 077
cd "$(dirname "$0")"
mkdir -p ../output/wechat
if [[ ! -x ../output/wechat/vision || native/vision.swift -nt ../output/wechat/vision ]]; then
    swiftc -parse-as-library native/vision.swift -o ../output/wechat/vision
fi
if [[ "${1:-}" == "--combined" ]]; then
    shift
    if [[ ! -x ../output/wechat/banners || native/banners.swift -nt ../output/wechat/banners ]]; then
        swiftc native/banners.swift -o ../output/wechat/banners
    fi
    exec ../output/wechat/ai/env/bin/python -u -m collector.combined "$@"
fi
entry=collector.history
if [[ "${1:-}" == "--watch" ]]; then
    shift
    entry=collector.watch
elif [[ "${1:-}" == "--all" ]]; then
    shift
    entry=collector.passive
fi
exec uv run --with opencv-python-headless --with numpy python -m "$entry" "$@"
