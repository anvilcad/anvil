#!/usr/bin/env bash
# Launch the built app inside a use-computer virtual desktop (this box boots
# headless; never `desktop on`). Usage: dev/run-on-vd.sh [vd-name] [engine-url]
# With no engine url it starts the MOCK engine on 17878 and points the app at it.
set -euo pipefail
here="$(builtin cd -- "$(dirname "$0")/.." && pwd)"
vd="${1:-anvil}"
url="${2:-}"
envfile="$HOME/.local/state/use-computer/desktops/$vd.env"
[ -f "$envfile" ] || use-computer vd start "$vd" --size 1920x1080 >/dev/null
for _ in $(seq 50); do [ -f "$envfile" ] && break; sleep 0.2; done
if [ -z "$url" ]; then
  url="ws://127.0.0.1:17878"
  if ! (exec 3<>/dev/tcp/127.0.0.1/17878) 2>/dev/null; then
    nohup node "$here/dev/mock-engine/server.mjs" --port 17878 --quiet >/tmp/anvil-mock.log 2>&1 &
    sleep 0.5
  fi
fi
set -a; . "$envfile"; set +a
export ANVIL_ENGINE_URL="$url" ELECTRON_OZONE_PLATFORM_HINT=wayland
exec "$here/node_modules/electron/dist/electron" "$here" --ozone-platform=wayland --force-renderer-accessibility "${@:3}" >/tmp/anvil-app.log 2>&1
