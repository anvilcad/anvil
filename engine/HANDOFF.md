# Engine handoff, 2026-11-26 (anvil-f8)

What the engine work of 2026-11-25/26 (the exo-trial night) left behind: what landed, what is open, and
where things are. Every hash is from `git log` / the push output. The previous handoff (2026-11-24) is in
git history; its still-open items are carried into "Open" below.

## State at handoff

- `main` carries all engine work. Nothing of mine is uncommitted; branches on my worktree
  (`/mnt/anvil/f8-dev`: f8-dev, f8-land, f8-m17, f8-blas, f8-m2, f8-handoff) are all merged or superseded.
- Last full suite: **165 passed / 0 failed** at `ae7a343` (main's engine before M17), 671 s, peak
  2.52 GiB, run from a pinned worktree. Records against the committed ones: 335/356 identical, 7 noise-list
  fields, 14 last-digit or wording changes, no physics change. Everything after it (`a12b1c5` M17,
  `7cd3921` OpenBLAS, `8d123fe` M2) passed the light suite plus analytic (130 / 132 / 134), not the full
  suite. **Run a full oracle at the next main before an installed user updates.**
- anvil-lang is pinned at `20a05fa` (FDM plastics incl. PA-CF, material classes with their sources).
- Ports: 7878/7879 belong to the INSTALLED anvil (trial users). Dev engines use 17878 or private ports.
- Tools that must survive a reboot live in `/mnt/anvil/f8-tools`: `recdiff.py` (records diff with the noise
  list, written before the runs), `base-ae7a343/` (the committed records used as the last baseline),
  `repro_bracket.py`. `/tmp` is tmpfs: a reboot (gaming mode) wipes it.

## Landed (2026-11-25/26)

| Commit | What |
|---|---|
| 95e7280 | Relative client paths refused (project.open/save; mesh files in an unsaved project) |
| ed82bc5 | ANVIL_SESSION_DIR; materials.db in WAL with a 30 s busy timeout |
| 5f3fd13, a9cdc64 | engine.feature_ops (the feature schema validate uses); saved projects with unknown feature fields open with warnings; extrude honours `profile` (it never had) |
| 01ae37a, 9a8aa61 | F5: lumped ODEs honour time.dt (it was silently ignored: 100 steps) and LSODA's max step; time_convergence proves the halved step was used. F4: `t` in algebraic equations |
| 1dd06d4 | F2 unknown study kinds refused; F3 a study's own requirements evaluated; a quantity named `qa` was read as quecto-annum by the requirement parser |
| ddf509a | Time block parsed by anvil_lang.timegrid (shared with anvil-motion) |
| b828505 | F8: a study's names win over unit names in expressions; exact parameter substitution (pint's gave "2 N" -> 2) |
| 5271ee9 | 5(a): sweeps of studies without fields run in-process (20.42 s -> 0.23 s for 9 points) |
| 1e8d1e4 | F14: the explicit algebraic fast path ran again (00fe988's undefined OPS was swallowed) and series grids cached: the trial's 10k-step study 262 s -> 4.2 s |
| 7031b42 | M23 error names the unmatched mesh surface |
| bcbebab | The quiet-window batch: silent-except audit, F20 busy guard + epoch, F22 convergence measure, M28 results persist with the project, M27 solver.method, M21 param.delete, set_workshop, M29 export path/overwrite, M25 part-relative material source, M22 turned shafts + mass notes, M19 measure posed instances, request ids on progress |
| a014ade, b6b8cf2 | M20: assembly.bond_set (resolved refs) and a hole thread tag (contract r79) |
| 1a881d4 | M23 root cause: gmsh curvature sizing put nodes 1.37 mm outside a sliver face. Every mesh is now checked against the B-rep and redone without curvature sizing when off |
| 8aac121, ae7a343 | F20 discard test; M30 mesh_convergence falls back to a coarser mesh on a memory failure |
| a12b1c5 | M17: every RPC param checked against its handler's signature; part.* take "part" (gated: app 123 calls, agent replay 1,653, live 7 cases, 0 refused) |
| 7cd3921 | An OpenBLAS allocation failure (it prints and carries on) is reported as out of memory, never a later symptom |
| 8d123fe | M2: unknown material ids refused with suggestions; FDM plastics seeded; BOM carries the material class |
| 733f320 | TPU95-HF rows split into their own record (anvil-ba's finding); upgrades drop moved seed rows |
| 5ebc4fe | PA-CF seeded (three sheets, every value checked against the PDF text); materials.set_class {id, class, source} |

Contract revisions written: r77 (motion recorded runs), r78 (seat ids `a~b` and one sign), r79 (bonds, threads).

## Open

From the trial: **nothing open on the engine side.**

1. **A full oracle** at the next main (see State).
2. Carried from 2026-11-24, still unmeasured:
   - the VOLUME the topology manifold repair adds (the 2,728-element count is pinches, not volume);
   - time_convergence memory on the rocket wall plastic study (OOM at 3 GiB before 3dad32d);
   - the "both" rocket variant (f_melt 0.5, sy_scale 0.87) stalls in the plastic tangent PCG;
   - STEP read-back after tessellation in the ownbox install smoke test.
   - The large-vector AMG-CG stall (bracket verification, 85k unknowns) now gets a direct-solve fallback
     under solver.method auto when it fits the budget (M27); not re-measured on that bracket.

3. Later, not now (manager-18, 2026-11-26): move motion's time tables (`TABLE_INTERP`, `_table_jumps` in
   anvil-motion's study.py: linear / minjerk / pchip / cubic, and the jump warning) into anvil-lang as the one
   implementation, when an engine study first needs smooth time tables; anvil-motion repins then.

## Limitations found and not fixed

- A mesh redone without curvature sizing has fewer elements on curved faces (hip_plate: about 6,900 tets
  against 15,700); the study warns, and mesh_convergence judges it.
- Material records are typical values from one manufacturer per material (mostly Polymaker), not design
  allowables; print settings change them.
- Neat PA12 is not seeded (PA12-CF is: Bambu PAHT-CF). TPU95 has no tensile-strength row (only its HF sibling has one).
- study.eval cannot reduce fields: the server keeps no solution fields after a solve.
- The vertex extreme of a P2 field is 0.080 K low on the heater board (exact for P1, the default).
- Organic topology parts are mesh solids; fillets and booleans on them may fail.
