#!/usr/bin/env bash
# Stop ONE app window: the one bin/anvil-app launched under NAME (its --vd name,
# or "default"). Usage: dev/stop-app.sh NAME
#
# It used to stop every Electron started from this checkout's binary. On
# 2026-11-24 that killed a UX reviewer's app (same binary, another desktop) in
# the middle of its review. Now it stops only the pid recorded at launch, and
# only if that pid is still this checkout's Electron main process.
# Signal the main process only: it closes its GPU/renderer children itself
# (killing the children made them abort with SIGTRAP and dump core).
set -u
name="${1:-}"
[ -n "$name" ] || { echo "usage: dev/stop-app.sh NAME   (the --vd name used at launch, or default)" >&2; exit 2; }
rundir="${XDG_STATE_HOME:-$HOME/.local/state}/anvil-app"
pidfile="$rundir/$name.pid"
[ -f "$pidfile" ] || { echo "stop-app: no app launched as '$name' ($pidfile missing)"; exit 0; }
p="$(cat "$pidfile")"
bin="$(builtin cd -- "$(dirname "$0")/.." && pwd)/node_modules/electron/dist/electron"
if [ "$(readlink -f /proc/$p/exe 2>/dev/null)" != "$(readlink -f "$bin")" ] || tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null | grep -q -- '--type='; then
  echo "stop-app: pid $p from '$name' is not this checkout's app any more; not touching it"; rm -f "$pidfile"; exit 0
fi
kill "$p" 2>/dev/null
for _ in 1 2 3 4 5 6 7 8 9 10; do kill -0 "$p" 2>/dev/null || break; sleep 0.5; done
rm -f "$pidfile"
