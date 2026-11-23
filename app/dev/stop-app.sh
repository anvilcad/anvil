#!/usr/bin/env bash
# Stop only this checkout's Electron (matched by its binary path, not by name).
# Signal the main process only: it closes its GPU/renderer children itself.
# Killing the children directly made them abort with SIGTRAP and leave a core
# dump on every stop.
bin="$(builtin cd -- "$(dirname "$0")/.." && pwd)/node_modules/electron/dist/electron"
for p in $(pgrep -x electron); do
  [ "$(readlink -f /proc/$p/exe 2>/dev/null)" = "$(readlink -f "$bin")" ] || continue
  tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null | grep -q -- '--type=' && continue
  kill "$p" 2>/dev/null
done
for _ in 1 2 3 4 5; do
  left=0
  for p in $(pgrep -x electron); do [ "$(readlink -f /proc/$p/exe 2>/dev/null)" = "$(readlink -f "$bin")" ] && left=1; done
  [ $left = 0 ] && break; sleep 0.5
done
true
