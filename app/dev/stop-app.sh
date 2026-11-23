#!/usr/bin/env bash
# Stop only this checkout's Electron (matched by its binary path, not by name).
bin="$(builtin cd -- "$(dirname "$0")/.." && pwd)/node_modules/electron/dist/electron"
for p in $(pgrep -x electron); do [ "$(readlink -f /proc/$p/exe 2>/dev/null)" = "$(readlink -f "$bin")" ] && kill "$p" 2>/dev/null; done
sleep 1; true
