# anvil agent layer: handoff (anvil-ba, 2026-11-26 01:05)

## State

- main is green: 148 passed, 6 skipped (`uv run --extra dev pytest -q` in agent/).
- Ask prompt: v9 is merged (c64dc98), hash c59c65bfe6d9. Research and advise
  prompts changed tonight too (below); they are not part of the ask eval.
- Eval cases: v17, 39 cases. Five are research cases (v16, v17), each run
  once and passing; the ask cases were last run in full as v9.
- Dev service: NOT running. The box rebooted at 23:45 on 11-25 and killed the
  tmux session `anvil-serve`. If you need it, run it from agent/:
  `anvil --url ws://127.0.0.1:17878 serve --port 17879`, in tmux, with the PID
  in dev/data/serve.pid. Ports 7878/7879 belong to the INSTALLED anvil
  (exo-trial): never use them for dev.
- Work in a private worktree, not the shared checkout /mnt/anvil/anvil.
  Teammates run engines from the shared one, so uncommitted edits there leak.
  Mine was /mnt/anvil/ba-work (detached, clean, safe to remove).

## Landed 2026-11-25 evening to 11-26 01:00

| Area | Commits |
|---|---|
| Exo-trial fixes: desktop owner guard, engine start/stop/status, absolute paths, feature ops, typed assembly args (M17), study validate on documents, grid sweeps, --json clean, copied_material lint | 2660b82 to 6be0396 |
| Ask places and seats parts (assembly_seat), params_set, features_add, motion_clearance | 8805672, 6c66adf, be7a6e8, 8c7cf6e |
| Prompt v9 merged (eval 4/16 to 16/16 on the A-D set, see the reports) | c64dc98 |
| M17: the agent sends "part" to part.add/delete/set_material/set_color. Live gate: 7 cases on main + M17, no call refused (dev/data/eval-m17b) | 0a46a55 |
| M22: the BOM routes by material.class (printers make plastics only; each part has make.route) and plain extrusions have machines | cc3a886 |
| Research reads PDFs (document_fetch: pdftotext per page, cites url#page=N; a 403/429 is a block, not retried) | 23a7311 |
| materials.put checks in research: the grade is quoted and matches the id's family, no sibling grade, a range is _low/_high + a midpoint | 23a7311 |
| Research eval cases (synthetic sheets in agent/eval/documents) + snapshot fix | f3997c3, 772fbb9 |
| Research sets the material class from the sheet's own phrase (materials_set_class, research only) | 600223d |
| Class eval cases (stated: composite; unstated: stays classless) | e5982fe |

- PA-CF: research seeded three grades from PDFs, 39 rows. anvil-f8 checked
  every value against the PDFs and seeded them (engine 5ebc4fe, anvil-lang
  20a05fa) as composite, with the sheets' phrases as class sources.
- First research-eval run: 0/3, a harness bug (no datasheets in the
  snapshot, so every link was a 404); rerun 3/3; class cases 2/2.
  Those three runs' raw files are LOST: they were written under my worktree's
  ignored dev/data and deleted with `git worktree remove` (commit 772fbb9
  says "raw kept"; it no longer is). Their numbers are in the commit bodies
  and my messages to the manager. A fresh run of all five research cases at
  7784af6, 5/5, is the record now: dev/data/eval-research-rerun in the
  shared tree.

## Open: the next steps

1. Prompt v10, the ask prompt. Freeze the cases and scorer BEFORE the run,
   then run both prompts on the same rev and get the manager's GO.
   - sg90-hold must make a motion run: in the M17 gate it answered from the
     static study, motion_run false, number right.
   - slab-degrees: both halves.
   - The motion_run criterion accepts a completed run with failed checks, and
     the report says "completed with failed check", distinct from ok. This
     goes in the changelog, frozen before the run.
   - M25: constants sourced `part:<part>#<prop>` once the engine has it. Until
     then, a value-less `materials:<id>#<prop>@<row>` reference already works.
   - Seat ids a~b and the sign rule (live in anvil-motion 79cacba).
   - Memory (trial2 incident, 2026-11-26: a t2-struct Ask meshed a shell FEA
     itself and its solve worker reached 3.0 GB, inside the old default
     budget of 40 % of RAM). The engine has the pieces since 4229710
     (anvil-f8): the default budget is min(3 GiB, MemAvailable - 1 GiB),
     floored at 0.5 GiB. study.validate replies with `memory`:
     {budget_bytes, equations: [{equation, mesh_size_mm, elements, unknowns,
     memory_bytes}]}. A solve's first progress message says "heat: meshing at
     0.3 mm, ~12k elements, ~0.40 GiB estimated (budget 2.25 GiB)". Over
     budget, the solve is refused before meshing, with kind budget and a
     mesh_size that would fit. To do: study_run/study_solve lead with that
     estimate (from validate), and the prompt says it before solving. On a
     budget refusal, coarsen once to the engine's mesh_size and say so, or
     ask; never retry the same mesh. The estimate is a cost model (a screen),
     and the RLIMIT is the hard stop.
   - Solve durations (trial2: "typical 38 s" during a 13-minute FEA ask).
     Since 2026-11-26 the heartbeat sends no typical figure during a solve
     (ask.SOLVE_TOOLS). To do: measure seconds per element per solve type
     (static elastic, heat, transient, ...) from the eval transcripts and the
     engine logs, then quote "~N min for ~K elements" from validate's
     memory.equations. Until it is measured, say nothing rather than a
     number.
   - Run a fresh main baseline on the current engine at the eval's normal
     cap. At a 1.5 GiB cap, beginner-bracket can now end in the engine's
     honest out-of-memory error (anvil-f8's 7cd3921); that is not a
     regression.
2. trial2 #4/#5: `anvil study functions` (functions and reserved names)
   once anvil-f8 lists them. #1 needs nothing more: when study.validate
   {study} lands, `study validate @file` uses it.
3. Expose new engine methods once engine.info lists them: param.delete,
   project.set_workshop, engine.busy (`anvil study status`), geometry.export
   path/overwrite, geometry.measure instance.
4. Remove the algebraic-sweep parallel-1 stopgap once engine 5(a) has
   shipped. Check engine.info / the engine log first.
5. Proposal: the eval pins a private motiond at a fixed anvil-motion rev.
6. Class evals are thin: one run each. A sheet that states the family only
   indirectly (a CF-filled grade in a table footnote) is untested.

## Limitations

- The research checks are screens on what the agent wrote, not proof it read
  the sheet right. They catch the three M2 mistakes and close variants. A
  mislabelled grade that happens to name the right family passes them. In
  every eval run so far, the prompt alone produced the right rows, so no
  check has refused a live mistake yet.
- document_fetch reads text only. Scanned-image PDFs return a warning and no
  values. pdftotext can lose table headings (it did on PolyMide PA6-CF; the
  agent used the footnotes, and anvil-f8 confirmed them).
- Electronics answers are measured only by unit tests against a fake
  circuitsd plus one live smoke run. No eval case covers them yet.
- The dry run copies only materials.db, workshop.json and mechanisms into the
  scratch engine. A proposal that depends on other ANVIL_DATA state is
  untested.
