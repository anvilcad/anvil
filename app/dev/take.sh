#!/usr/bin/env bash
# The walkthrough take's private stack: an engine capped in a cgroup, an agent
# service pointed at it, and the app on a use-computer virtual desktop. Nothing
# touches the shared engine (7878) or agent service (7879).
#   dev/take.sh start DIR [example]   copy engine/examples/<example> (or start empty) into DIR and start
#   dev/take.sh status
#   dev/take.sh stop
# The engine runs under systemd-run --scope with MemoryMax=3G and no swap, and
# its own budget (contract 23.1) is set to 2G so it refuses or switches solver
# before the cgroup kills it.
# It acts only on what it started: pids and the scope unit are recorded at start
# and stop touches nothing else (a by-name stop killed a reviewer's app once).
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
ENGINE_PORT=17880 AGENT_PORT=17879
port_pid() { ss -ltnp 2>/dev/null | grep ":$1 " | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2; }
state="${XDG_STATE_HOME:-$HOME/.local/state}/anvil-app/take.env"
mkdir -p "$(dirname "$state")"
case "${1:-}" in
  start)
    dir=${2:?usage: take.sh start DIR [example]}; ex=${3:-}
    [ -f "$state" ] && { echo "take.sh: a take is already recorded ($state); stop it first" >&2; exit 1; }
    for p in $ENGINE_PORT $AGENT_PORT; do [ -z "$(port_pid $p)" ] || { echo "take.sh: port $p is in use by someone else; not starting" >&2; exit 1; }; done
    unit="anvil-take-engine-$$"
    mkdir -p "$dir/data" "$dir/project"
    cp "$repo/engine/.anvil-data/materials.db" "$dir/data/"
    proj=()
    if [ -n "$ex" ]; then
      cp "$repo/engine/examples/$ex/$ex.anvil.json" "$dir/project/"
      [ -d "$repo/engine/examples/$ex/studies" ] && cp -r "$repo/engine/examples/$ex/studies" "$dir/project/"
      proj=(--project "$dir/project/$ex.anvil.json")
    fi
    (cd "$dir" && ANVIL_DATA="$dir/data" ANVIL_MEM_BUDGET=2G setsid nohup systemd-run --user --scope -q \
      -p MemoryMax=3G -p MemorySwapMax=0 --unit "$unit" \
      "$repo/engine/.venv/bin/python" -m anvil_engine.server serve --port $ENGINE_PORT "${proj[@]}" > "$dir/engine.log" 2>&1 &)
    for _ in $(seq 1 30); do [ -n "$(port_pid $ENGINE_PORT)" ] && break; sleep 0.5; done
    (cd "$dir" && setsid nohup "$repo/agent/.venv/bin/anvil" serve --url ws://127.0.0.1:$ENGINE_PORT --port $AGENT_PORT > "$dir/agent.log" 2>&1 &)
    for _ in $(seq 1 30); do [ -n "$(port_pid $AGENT_PORT)" ] && break; sleep 0.5; done
    (ANVIL_AGENT_URL=ws://127.0.0.1:$AGENT_PORT setsid nohup "$repo/app/bin/anvil-app" --engine ws://127.0.0.1:$ENGINE_PORT --vd anvil > "$dir/app.log" 2>&1 &)
    printf 'ENGINE_PID=%s\nAGENT_PID=%s\nUNIT=%s\nDIR=%s\n' "$(port_pid $ENGINE_PORT)" "$(port_pid $AGENT_PORT)" "$unit" "$dir" > "$state"
    echo "engine pid $(port_pid $ENGINE_PORT), agent pid $(port_pid $AGENT_PORT), scope $unit; logs in $dir"
    ;;
  status)
    [ -f "$state" ] || { echo "no take recorded"; exit 0; }
    . "$state"
    for n in ENGINE_PID AGENT_PID; do pid=${!n}; kill -0 "$pid" 2>/dev/null && echo "$n $pid running" || echo "$n $pid gone"; done
    systemctl --user is-active "$UNIT.scope" 2>/dev/null | sed "s/^/scope $UNIT: /" || true
    app="${XDG_STATE_HOME:-$HOME/.local/state}/anvil-app/anvil.pid"
    [ -f "$app" ] && kill -0 "$(cat "$app")" 2>/dev/null && echo "app $(cat "$app") running" || echo "app not running"
    ;;
  stop)
    "$repo/app/dev/stop-app.sh" anvil
    [ -f "$state" ] || { echo "no take recorded; nothing else stopped"; exit 0; }
    . "$state"
    for pid in "$AGENT_PID" "$ENGINE_PID"; do [ -n "$pid" ] && kill "$pid" 2>/dev/null || true; done
    systemctl --user stop "$UNIT.scope" 2>/dev/null || true
    rm -f "$state"
    echo stopped
    ;;
  *) echo "usage: take.sh start DIR [example] | status | stop" >&2; exit 2 ;;
esac
