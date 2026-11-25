#!/usr/bin/env bash
# Offer, or keep up to date, one of anvil's companion tools (separate ownbox tools).
# ownbox has no dependencies between tools, so anvil's own lifecycle handles them.
#   install/companion.sh [--update | --update-only] TOOL [ENV_VAR "WHAT IT IS" "COST"]
#     (no flag)      setup: offer to install TOOL if it is missing.
#     --update       update: if TOOL is installed, `ownbox update TOOL` too (Bogdan,
#                    2026-11-25: "ownbox update anvil should update all adjacent
#                    packages"); if it is missing, offer it as during setup.
#     --update-only  update TOOL if installed, never offer it (e.g. the anvil-lang CLI).
# ownbox skips an update whose commit hasn't changed, so this costs nothing when the
# companion is current, and its services are not restarted.
# On a terminal the install offer asks once (default yes). A "no" is remembered in the
# anvil data dir, so updates stop asking; delete that file (path printed) or set
# ENV_VAR=1 to install. Without a terminal: ENV_VAR=1 installs, anything else skips.
# A failed companion install or update never fails anvil's. Running ownbox inside an
# ownbox lifecycle step is safe: ownbox locks installed.json only around its own write.
set -uo pipefail
mode=setup
case "${1:-}" in
  --update) mode=update; shift ;;
  --update-only) mode=update-only; shift ;;
esac
tool=$1 var=${2:-} what=${3:-$1} cost=${4:-}
data="${ANVIL_DATA:-${XDG_DATA_HOME:-$HOME/.local/share}/anvil}"
declined="$data/$tool-declined"
# before companion.sh, electronics.sh kept its "no" here
[ "$tool" = anvil-circuits ] && [ -f "$data/electronics-declined" ] && mv "$data/electronics-declined" "$declined"
hint="add it any time with: ownbox install $tool"

if ! command -v ownbox >/dev/null; then
  echo "anvil: ownbox not on PATH, cannot offer or update $tool; $hint"; exit 0
fi

if ownbox list 2>/dev/null | grep -q "^$tool "; then
  if [ "$mode" = setup ]; then
    echo "anvil: $what ($tool) already installed"; exit 0
  fi
  # anvil-motion keeps recorded runs in flight; restarting it would kill them.
  if [ "$tool" = anvil-motion ]; then
    st="$(ownbox list 2>/dev/null | awk '$1=="anvil-motion"{print $3}')/.venv/bin/anvil-motion"
    if [ -x "$st" ] && ! "$st" status >/dev/null 2>&1; then
      echo "anvil: $tool is busy (a run is active); not updating it now. Later: ownbox update $tool"
      exit 0
    fi
  fi
  echo "anvil: updating $tool too"
  ownbox update "$tool" --yes \
    || echo "anvil: updating $tool failed; anvil itself is fine. Retry with: ownbox update $tool"
  exit 0
fi

[ "$mode" = update-only ] && exit 0

want="${var:+${!var:-}}"
if [ -z "$want" ] && [ -f "$declined" ]; then
  echo "anvil: $tool skipped (declined earlier, $declined); $hint"; exit 0
fi
if [ -z "$want" ] && [ -t 0 ]; then
  printf 'Also install anvil %s?\nIt takes %s. [Y/n] ' "$what" "$cost"
  read -r a || a=n
  case "$a" in
    n|N|no|No) want=0; mkdir -p "$data"; date -u +%FT%TZ > "$declined" ;;
    *) want=1 ;;
  esac
fi
if [ "$want" = 1 ]; then
  rm -f "$declined"
  ownbox install "$tool" --yes \
    || echo "anvil: $tool install failed; anvil itself is fine. Retry with: ownbox install $tool"
else
  echo "anvil: $tool not installed; $hint"
fi
exit 0
