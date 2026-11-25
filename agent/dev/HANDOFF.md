# anvil agent layer: handoff (anvil-ba, 2026-11-24 06:35)

## State

- main is green: 93 passed, 6 skipped (`uv run --extra dev pytest -q` in agent/).
- Prompt v8 is merged (c5f535d). It is byte-identical to the prompt measured,
  hash 23aa776193f6.
- Eval history for v8:
  - raw run: 25/31 at fa26294, old scorer;
  - full re-run: 28/31 at c07e8ca, scorer frozen at f4a0f5a. Only no-regions'
    pass depends on a post-hoc case change (logged in its changelog).
  - Reports: dev/data/eval-v8/ and dev/data/eval-v8b/.
  - Transcripts: dev/data/eval/20261124-053555/ and 20261124-060347/.
- Dev service: `anvil --url ws://127.0.0.1:17878 serve --port 17879` runs on
  main.
  - Ports 7878/7879 belong to the INSTALLED anvil (exo-trial, manager
    2026-11-25). Never run a dev service on them; `anvil desktop` now refuses
    another install's services there (2660b82, --attach-any overrides).
  - tmux session `anvil-serve`, PID in dev/data/serve.pid, log
    dev/data/serve.log. Stop it by that PID; it is not a systemd unit.
    Restart: the same command from agent/.

## Built tonight (all on main)

| Area | Commits |
|---|---|
| Workshop context, final.gaps, advise proposals, `anvil bom` | f387611 |
| Tool-gap advisor `anvil advise` / agent.advise, cost and safety guard | 5ce887c |
| Proposal dry run on a scratch engine (700M cap, never solves, dies with the agent) | 7912a6b, 8ed69c1 |
| `anvil desktop` honours ANVIL_ENGINE_PORT/ANVIL_AGENT_PORT | 635ca12 |
| final.plain / final.make; r57 face naming; r58 audience; param.set_label | b08b7a2, 0843611 |
| Plain step labels; agent.explain (number-screened summary) | 55d3085 |
| `where` (r55); links read-only (r53) | 88dac0f, a0357ac |
| anvil-circuits tools (12 + 3 link tools), per-session project open | 18cba41 to bc11ed8 |
| Eval: 31 cases, workshop/advise/plain/tradeoff kinds, changelogs | 400a529 to f4a0f5a |

## In flight: the next step

1. Next round (approved by the manager, not run yet). Freeze the scorer and
   cases BEFORE the run.
   - On main already (521281f):
     - the eval reads the Cd of studies the agent solved without writing (torch);
     - the advise guard removes routes the advisor declines.
   - Branch `ba-prompt-v9` (ee1197f, pushed; worktree /mnt/anvil/ba-prompt-v8
     is now on that branch): margin always "about N times over"; refused routes
     stay out of options.
   - Run: `anvil eval --rev <v9 head> --jobs 2 --out dev/data/eval-v9`. That
     is ~21 min, one heavy job, announced START and DONE. Report to the manager,
     then merge.
2. Engine finding with anvil-f8: in the beginner-bracket plasticity case,
   mesh_convergence hit a MemoryError allocating 14 to 42 MiB (cap 3 GiB,
   budget 2048M). Since 6f2503e the engine reports a MemoryError inside a solve
   as kind "budget", which the ask prompt already handles (use the mesh_size it
   names). Check in the v9 run that the bracket case now shows "budget".
   Also from f8 (6ddfda0): the general vector-elasticity AMG-CG path can stall at
   ~85k unknowns (residual 5e-7 after 501 iterations). An elasticity case that
   fails with "iterative solve did not converge" in v9 is that engine limit, not
   the agent: check the engine log before blaming the prompt.
3. circuits: sim.script, power.table and the link.* calls are live (circuitsd
   user unit). Not done yet: an eval case with a circuit question. It needs
   circuitsd in the eval or a fake, so decide which first.

4. Coming: anvil-motion-dd will send a CR for "motion studies" (docs/ASSEMBLY.md
   at 950aa1b): servo from firmware pins, motor, elastic band, gas pushing a
   piston, written in the same study language. Once it is accepted, ask authors
   them like FEM studies: add the prompt rules and eval cases, with the cases
   frozen in the same commit as the agent change.

5. anvil-lang split, step 1 landed (anvil 48868d7, pin dfd93f5). Done on the eval
   side:
   - the snapshot archives the anvil-lang commit pinned in <rev>:engine/uv.lock
     from the one clone (~/data/anvil-lang; $ANVIL_LANG_REPO overrides) and
     refuses without a pin or a clone;
   - each case engine's engine.hello lang_rev must be
     "path:<snapshot>/lang/src", or the case fails as a mixed engine.
   Verified end to end at HEAD: PIN dfd93f5, lang_rev the snapshot copy.

## Limitations

- Electronics answers are measured only by unit tests against a fake
  circuitsd plus one live smoke run. No eval case covers them yet.
- agent.explain was run live once (torch-heat, 5 s). Its number screen is a
  screen: derived numbers ("about 3 times") are not checked.
- The dry run copies only materials.db, workshop.json and mechanisms into the
  scratch engine. A proposal that depends on other ANVIL_DATA state is
  untested.
