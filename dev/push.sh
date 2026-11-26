#!/usr/bin/env bash
# Push this worktree's commits to main only when every component they touch passes its gate,
# checked on the tree that is pushed.
#
#   dev/push.sh             run the gates, then push HEAD:main
#   dev/push.sh --dry-run   run the gates, push nothing
#
# Gates (by the paths that differ from origin/main after the rebase):
#   agent/ or docs/  the agent suite (uv run --extra dev pytest -q in agent/); it holds the
#                    contract status and trim tests, hence docs/.
#   app/             npx tsc --noEmit && npx vitest run in app/ (anvil-19's gate). A worktree
#                    with no app/node_modules gets a symlink to $ANVIL_APP_NODE_MODULES
#                    (default /mnt/anvil/anvil/app/node_modules), as anvil-19 does by hand.
#   engine/          an oracle PASS record for this exact engine tree:
#                    $ANVIL_ORACLE_RECORDS/engine-<tree hash>.json (default /mnt/anvil/oracle-records),
#                    {"engine_tree": "<hash>", "result": "PASS", "failed": 0, ...}, written by the
#                    engine oracle. Keyed by the tree of engine/ (the lang pin is in engine/uv.lock),
#                    so an engine that main moved under you needs its own oracle.
#   anything else    no gate; listed.
#
# Why (manager-18, 2026-11-26): red agent pushes (anvil-ba, four times) and an engine batch
# that reached main before its oracle (bf39801, four false refusals). Owner: anvil-ba.
# Opt-in per builder. Not a git hook: worktrees share .git, so a hook would gate every
# builder at once. Gates run on exit codes only, never on piped output.
set -euo pipefail
dry=0
[ "${1:-}" = "--dry-run" ] && dry=1
top=$(git rev-parse --show-toplevel)
cd "$top"
# Only from a linked worktree: in the main checkout (shared by every builder) the rebase
# below would move the HEAD everyone works from (anvil-19, 2026-11-26).
if [ "$(git rev-parse --absolute-git-dir)" = "$(cd "$(git rev-parse --git-common-dir)" && pwd)" ]; then
    echo "push.sh: this is the repository's main checkout, shared by every builder; run it from your own worktree (git worktree add)" >&2
    exit 1
fi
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
changed=$(git diff --name-only origin/main..HEAD)
want() { printf '%s\n' "$changed" | grep -q "^$1"; }
echo "push.sh: $ahead commit(s) on origin/main, touching: $(printf '%s\n' "$changed" | cut -d/ -f1 | sort -u | tr '\n' ' ')"
log=$(mktemp -d)
fail() { echo "push.sh: $1; NOT pushing (logs: $log)" >&2; exit 1; }

if want agent/ || want docs/; then
    echo "push.sh: agent gate: the agent suite"
    if ! (cd agent && UV_CACHE_DIR="${UV_CACHE_DIR:-/mnt/anvil/cache/uv}" \
            uv run --extra dev pytest -q >"$log/agent.log" 2>&1); then
        tail -15 "$log/agent.log" >&2
        fail "the agent suite FAILED on the rebased tree"
    fi
    echo "  $(tail -1 "$log/agent.log")"
fi

if want app/; then
    echo "push.sh: app gate: tsc --noEmit && vitest run"
    if [ ! -e app/node_modules ]; then
        nm="${ANVIL_APP_NODE_MODULES:-/mnt/anvil/anvil/app/node_modules}"
        [ -d "$nm" ] || fail "app/node_modules missing and $nm not found (set ANVIL_APP_NODE_MODULES)"
        ln -s "$nm" app/node_modules
    fi
    if ! (cd app && npx tsc --noEmit >"$log/app-tsc.log" 2>&1 \
            && npx vitest run >"$log/app-vitest.log" 2>&1); then
        tail -15 "$log"/app-*.log >&2
        fail "the app gate FAILED on the rebased tree"
    fi
    echo "  $(grep -E 'Tests +[0-9]+' "$log/app-vitest.log" | tail -1 | tr -s ' ')"
fi

if [ "$(git rev-parse HEAD:engine)" != "$(git rev-parse origin/main:engine)" ]; then
    tree=$(git rev-parse HEAD:engine)
    rec="${ANVIL_ORACLE_RECORDS:-/mnt/anvil/oracle-records}/engine-$tree.json"
    echo "push.sh: engine gate: an oracle PASS for engine tree $tree"
    [ -f "$rec" ] || fail "no oracle record for engine tree $tree ($rec): run the full engine oracle on this tree first"
    python3 - "$rec" "$tree" <<'PY' || fail "the oracle record $rec is not a PASS for this tree"
import json, sys
r = json.load(open(sys.argv[1]))
ok = r.get("engine_tree") == sys.argv[2] and r.get("result") == "PASS" and r.get("failed") == 0
print(f"  oracle: {r.get('result')}, {r.get('passed')} passed / {r.get('failed')} failed, {r.get('date', '?')}")
sys.exit(0 if ok else 1)
PY
fi

others=$(printf '%s\n' "$changed" | grep -vE '^(agent|app|engine|docs)/' || true)
[ -n "$others" ] && echo "push.sh: no gate for: $(printf '%s\n' "$others" | tr '\n' ' ')"
if [ "$dry" -eq 1 ]; then
    echo "push.sh: --dry-run: every gate passed; not pushing"
    exit 0
fi
if ! git push -q origin HEAD:main 2>"$log/push.err"; then
    if grep -q "non-fast-forward\|fetch first" "$log/push.err"; then
        # Someone pushed while the gates ran (2026-11-26, anvil-19's app commit during the agent
        # suite). Nothing reached main; the gates must run again on the new base.
        fail "main moved while the gates ran (someone pushed); run dev/push.sh again: it rebases and re-checks"
    fi
    cat "$log/push.err" >&2
    fail "git push failed"
fi
echo "push.sh: pushed $(git rev-parse --short HEAD)"
rm -rf "$log"
