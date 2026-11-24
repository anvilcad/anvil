#!/usr/bin/env bash
# Offer anvil electronics (the separate anvil-circuits tool) during anvil's install/update.
# ownbox has no dependencies between tools, so anvil asks for it here.
#   On a terminal: asks once. "no" is remembered in the anvil data dir, so updates
#     stop asking; delete that file (path printed) or set ANVIL_ELECTRONICS=1 to be asked again.
#   Without a terminal: ANVIL_ELECTRONICS=1 installs, anything else skips. Skipping is the
#     default because it downloads KiCad and builds ngspice (several GB, 10+ minutes).
# A failed electronics install never fails anvil's. Running ownbox inside an ownbox
# lifecycle step is safe: ownbox locks installed.json only around its own write.
set -uo pipefail
data="${ANVIL_DATA:-${XDG_DATA_HOME:-$HOME/.local/share}/anvil}"
declined="$data/electronics-declined"
hint="add it any time with: ownbox install anvil-circuits"

if ! command -v ownbox >/dev/null; then
  echo "anvil: ownbox not on PATH, cannot offer electronics; $hint"; exit 0
fi
if ownbox list 2>/dev/null | grep -q '^anvil-circuits '; then
  echo "anvil: electronics (anvil-circuits) already installed"; exit 0
fi
want="${ANVIL_ELECTRONICS:-}"
if [ -z "$want" ] && [ -f "$declined" ]; then
  echo "anvil: electronics skipped (declined earlier, $declined); $hint"; exit 0
fi
if [ -z "$want" ] && [ -t 0 ]; then
  printf 'Also install anvil electronics (schematics, circuit simulation, microcontroller emulation)?\n'
  printf 'It downloads KiCad and builds ngspice: several GB and 10+ minutes. [Y/n] '
  read -r a || a=n
  case "$a" in
    n|N|no|No) want=0; mkdir -p "$data"; date -u +%FT%TZ > "$declined" ;;
    *) want=1 ;;
  esac
fi
if [ "$want" = 1 ]; then
  rm -f "$declined"
  ownbox install anvil-circuits --yes \
    || echo "anvil: electronics install failed; anvil itself is fine. Retry with: ownbox install anvil-circuits"
else
  echo "anvil: electronics not installed; $hint"
fi
exit 0
