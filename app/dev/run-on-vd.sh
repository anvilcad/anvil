#!/usr/bin/env bash
# Dev launcher: the built app in a use-computer virtual desktop, detached, log in /tmp/anvil-app.log.
# Usage: dev/run-on-vd.sh [vd-name] [engine-url]
# With no engine url it starts the MOCK engine on 17878 and points the app at it.
set -euo pipefail
here="$(builtin cd -- "$(dirname "$0")/.." && pwd)"
vd="${1:-anvil}"
url="${2:-}"
if [ -z "$url" ]; then
  url="ws://127.0.0.1:17878"
  if ! (exec 3<>/dev/tcp/127.0.0.1/17878) 2>/dev/null; then
    nohup node "$here/dev/mock-engine/server.mjs" --port 17878 --quiet >/tmp/anvil-mock.log 2>&1 &
    sleep 0.5
  fi
fi
exec "$here/bin/anvil-app" --vd "$vd" --engine "$url" -- --force-renderer-accessibility >/tmp/anvil-app.log 2>&1
