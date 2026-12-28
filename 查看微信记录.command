#!/bin/bash
set -eu
cd "$(dirname "$0")"
url=http://127.0.0.1:18765/
if curl -fsS --noproxy '*' --max-time 2 "$url" 2>/dev/null | grep -q '微信记录 · 本地档案'; then
    open "$url"
    exit 0
fi
python3 viewer.py &
pid=$!
trap 'kill "$pid" 2>/dev/null || true' EXIT
for i in {1..40}; do
    kill -0 "$pid" || exit 1
    if curl -fsS --noproxy '*' --max-time 2 "$url" 2>/dev/null | grep -q '微信记录 · 本地档案'; then
        open "$url"
        break
    fi
    sleep 0.25
done
wait "$pid"
