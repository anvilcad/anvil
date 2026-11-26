#!/usr/bin/env bash
# Push the current worktree's commits to main only if the agent suite passes ON WHAT IS PUSHED.
#
#   agent/dev/push.sh            # from anywhere inside a worktree with committed work
#
# Why (2026-11-26): anvil-ba pushed red to main four times, each time with the suite's
# result printed but not gating the push (`pytest | tail && git commit`, then
# `pytest > log; echo rc; git commit`). A note did not stop the fifth shape; this does.
# Not a git hook: worktrees share the repository's .git, so a pre-push hook would also
# gate anvil-f8's and anvil-19's pushes (engine and app), which this suite says nothing about.
#
# Order: refuse uncommitted tracked changes; fetch and rebase onto origin/main; run the
# agent suite on the rebased tree (what is tested is what is pushed); push HEAD:main.
set -euo pipefail
top=$(git rev-parse --show-toplevel)
cd "$top"
if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    echo "push.sh: uncommitted changes to tracked files; commit or drop them first" >&2
    git status --short --untracked-files=no >&2
    exit 1
fi
git fetch -q origin
git rebase -q origin/main
ahead=$(git rev-list --count origin/main..HEAD)
if [ "$ahead" -eq 0 ]; then
    echo "push.sh: nothing to push (HEAD is origin/main)"
    exit 0
fi
log=$(mktemp)
echo "push.sh: $ahead commit(s) on origin/main; running the agent suite"
if ! (cd agent && UV_CACHE_DIR="${UV_CACHE_DIR:-/mnt/anvil/cache/uv}" \
        uv run --extra dev pytest -q >"$log" 2>&1); then
    tail -20 "$log" >&2
    echo "push.sh: the agent suite FAILED on the rebased tree; NOT pushing (log: $log)" >&2
    exit 1
fi
tail -1 "$log"
git push -q origin HEAD:main
echo "push.sh: pushed $(git rev-parse --short HEAD)"
rm -f "$log"
