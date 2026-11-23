#!/usr/bin/env bash
# Launch the built app N times against an engine and print the [timing] marks
# (ms after the Electron process started). Needs a display: runs on a
# use-computer virtual desktop through bin/anvil-app.
#   dev/measure-launch.sh [N=7] [engine-url=ws://127.0.0.1:17878] [vd=anvil]
set -euo pipefail
n=${1:-7}; url=${2:-ws://127.0.0.1:17878}; vd=${3:-anvil}
here=$(cd "$(dirname "$0")/.." && pwd)
for i in $(seq 1 "$n"); do
  ANVIL_TIMING_QUIT=1 "$here/bin/anvil-app" --engine "$url" --vd "$vd" 2>&1 | grep -a '\[timing\]' | tr '\n' ' '
  echo
done
