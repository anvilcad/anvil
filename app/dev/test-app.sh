#!/usr/bin/env bash
# A dev/test launch of the app that cannot attach to the INSTALLED anvil's services.
# Since 2026-11-25 ports 7878 (engine) and 7879 (agent) belong to the installed anvil the exo-trial team uses
# (manager-18). bin/anvil-app defaults to exactly those ports, so a test launch that leaves one out talks to the
# trial's live services. This wrapper requires the engine, refuses 7878/7879, and points the agent at 17929, the top
# of anvil-19's own range (17920-17929, manager-18), unless one is given (Ask then says it cannot connect instead of reaching someone else's agent).
#   dev/test-app.sh --engine ws://127.0.0.1:17890 [--agent URL] [--motion URL] [--circuits URL] [--vd NAME] [...]
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
args=("$@")
engine="" agent=""
for ((i = 0; i < ${#args[@]}; i++)); do
  case "${args[i]}" in
    --engine) engine="${args[i+1]:-}" ;;
    --agent) agent="${args[i+1]:-}" ;;
  esac
done
[ -n "$engine" ] || { echo "test-app: --engine is required (a private engine, e.g. ws://127.0.0.1:17890)" >&2; exit 2; }
for u in "$engine" "$agent"; do
  case "$u" in
    *:7878|*:7878/*|*:7879|*:7879/*) echo "test-app: $u is the installed anvil's port (exo-trial); use a private one" >&2; exit 2 ;;
  esac
done
[ -n "$agent" ] || args+=(--agent ws://127.0.0.1:17929)
exec "$here/bin/anvil-app" "${args[@]}"
