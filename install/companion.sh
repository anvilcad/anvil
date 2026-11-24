#!/usr/bin/env bash
# Offer one of anvil's companion tools (a separate ownbox tool) during anvil's install/update.
# ownbox has no dependencies between tools, so anvil asks for them here.
#   install/companion.sh TOOL ENV_VAR "WHAT IT IS" "COST"
#   e.g. install/companion.sh anvil-motion ANVIL_MOTION "motion: assemblies that move" "about 360 MB, 1 minute"
# On a terminal: asks once (default yes). A "no" is remembered in the anvil data dir,
#   so updates stop asking; delete that file (path printed) or set ENV_VAR=1 to install.
# Without a terminal: ENV_VAR=1 installs, anything else skips and prints the command.
# A failed companion install never fails anvil's. Running ownbox inside an ownbox
# lifecycle step is safe: ownbox locks installed.json only around its own write.
set -uo pipefail
tool=$1 var=$2 what=$3 cost=$4
data="${ANVIL_DATA:-${XDG_DATA_HOME:-$HOME/.local/share}/anvil}"
declined="$data/$tool-declined"
# before companion.sh, electronics.sh kept its "no" here
[ "$tool" = anvil-circuits ] && [ -f "$data/electronics-declined" ] && mv "$data/electronics-declined" "$declined"
hint="add it any time with: ownbox install $tool"

if ! command -v ownbox >/dev/null; then
  echo "anvil: ownbox not on PATH, cannot offer $tool; $hint"; exit 0
fi
if ownbox list 2>/dev/null | grep -q "^$tool "; then
  echo "anvil: $what ($tool) already installed"; exit 0
fi
want="${!var:-}"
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
