#!/usr/bin/env bash
# A private engine for app tests that cannot be confused with someone else's.
# 2026-11-26: a test started its engine on a port another process already held; the start failed ("address already
# in use"), the port's pid was read back without checking whose it was, and the test's project.new and edits went to
# that other engine. This script refuses a taken port, and reports the engine only when the process listening on the
# port is inside the systemd scope this script started.
#   dev/private-engine.sh start PORT SRC_ROOT DATA_DIR ENV_FILE   (SRC_ROOT: a checkout whose engine/src to run)
#   dev/private-engine.sh stop ENV_FILE
# A19_ENGINE_MAX / A19_ENGINE_BUDGET raise the cgroup cap and the engine's budget (defaults 1200M / 900M) for a study
# that needs more; such a run is a HEAVY job (announce START/DONE).
set -euo pipefail
# '|| true': nothing listening yet is a normal answer, not a failure (set -e and pipefail would end the script)
listener() { ss -ltnpH "sport = :$1" 2>/dev/null | grep -o 'pid=[0-9]*' | head -1 | cut -d= -f2 || true; }
case "${1:-}" in
  start)
    port=$2 src=$3 data=$4 envf=$5
    # a SRC without engine code would silently run the shared venv's editable install (the shared tree), not SRC
    [ -d "$src/engine/src/anvil_engine" ] || { echo "private-engine: $src has no engine/src/anvil_engine; refusing (it would run another tree's engine)" >&2; exit 2; }
    case "$port" in 179[2][0-9]) ;; *) echo "private-engine: $port is outside anvil-19's range 17920-17929 (manager-18, 2026-11-26)" >&2; exit 2 ;; esac
    if [ -n "$(listener "$port")" ] || ss -ltnH "sport = :$port" | grep -q .; then
      echo "private-engine: port $port is already in use (pid $(listener "$port")); pick another" >&2; exit 2
    fi
    # the checkout's own venv when it has one: the shared venv's anvil-lang pin can lag main's (2026-11-26: main
    # needed 56d3155, the shared venv had 3338fab, and every solve failed with an ImportError)
    venv="$src/engine/.venv/bin/python"; [ -x "$venv" ] || venv=/mnt/anvil/anvil/engine/.venv/bin/python
    unit="a19-engine-$port-$$"
    # any exit before the engine is verified as ours stops what was launched: on 2026-11-26 a crash after the launch
    # (set -e on an empty lookup) left an engine running for 5 h 42 min with no env file to stop it by
    trap 'systemctl --user stop "$unit.scope" 2>/dev/null || true' EXIT
    mkdir -p "$data"
    ( cd "$data" && ANVIL_DATA="$data" ANVIL_MEM_BUDGET="${A19_ENGINE_BUDGET:-900M}" PYTHONPATH="$src/engine/src" setsid nohup \
        systemd-run --user --scope -q --unit "$unit" -p MemoryMax="${A19_ENGINE_MAX:-1200M}" -p MemorySwapMax=0 \
        "$venv" -m anvil_engine.server serve --port "$port" > "$data/engine.log" 2>&1 & )
    for i in $(seq 1 60); do
      pid=$(listener "$port")
      if [ -n "$pid" ]; then
        if grep -q "/$unit.scope" "/proc/$pid/cgroup" 2>/dev/null; then
          printf 'UNIT=%s\nEPID=%s\nPORT=%s\n' "$unit" "$pid" "$port" > "$envf"
          trap - EXIT  # verified and recorded: it is now stopped by 'stop ENV_FILE'
          echo "private-engine: pid $pid on $port, in $unit.scope"; exit 0
        fi
        echo "private-engine: port $port answered by pid $pid, which is NOT in $unit.scope; refusing" >&2
        systemctl --user stop "$unit.scope" 2>/dev/null || true; exit 3
      fi
      if ! systemctl --user is-active -q "$unit.scope" 2>/dev/null && [ "$i" -gt 3 ]; then
        echo "private-engine: the engine exited before listening:" >&2; tail -3 "$data/engine.log" >&2; exit 4
      fi
      sleep 0.5
    done
    echo "private-engine: nothing listening on $port after 30 s" >&2; systemctl --user stop "$unit.scope" 2>/dev/null || true; exit 4 ;;
  stop)
    envf=$2; [ -f "$envf" ] || { echo "private-engine: no $envf" >&2; exit 2; }
    . "$envf"
    # the scope's cgroup disappears on stop, and its memory.peak with it: read it first (cgroup figure, page cache
    # included) so every heavy run can quote a measured peak
    cg=$(systemctl --user show -p ControlGroup --value "$UNIT.scope" 2>/dev/null)
    pk=$([ -n "$cg" ] && cat "/sys/fs/cgroup$cg/memory.peak" 2>/dev/null)
    [ -n "$pk" ] && echo "private-engine: $UNIT memory peak $((pk / 1048576)) MiB (cgroup, includes page cache)"
    # stop only our own scope (it holds exactly the process we started)
    systemctl --user stop "$UNIT.scope" 2>/dev/null || true
    rm -f "$envf"; echo "private-engine: stopped $UNIT" ;;
  *) sed -n 2,9p "$0" >&2; exit 2 ;;
esac
