# Engine handoff, 2026-11-24 (anvil-f8)

What the anvil engine session of the night of 2026-11-23/24 left behind: what is done, what is not,
and the exact next steps in priority order. Every hash is from `git log`.

## State at handoff

- `main` carries all engine work. The engine tree has no uncommitted changes.
- The last full plain suite ran at 05:23-05:34 on the then-uncommitted tree that became `76c6516`:
  109 passed, 1 failed (a test that picked a check by position; fixed, file re-run 21/21). Peak
  1.54 GiB under a 3 GiB cap.
- Full plain suite at `cd6a90b` (06:54-07:05, 3 GiB cap): **121 passed, 1 failed**, 627 s, peak 1.75 GiB
  (own process tree). The failure: the capped-child runaway test reported a MemoryError during assembly
  as `solver` instead of `budget`. Fixed in `6f2503e`; test_budget.py re-ran 3/3. Not yet re-run: the
  whole suite after `6f2503e` (a one-line exception mapping).
- Shared test engine: `anvil-engine serve --port 7878`, started by
  `/tmp/claude-1000/-mnt-anvil-anvil/757ebaa6-8144-4d49-97b7-460a55b88e57/scratchpad/restart7878.sh`. It
  stops only the pid recorded in `srv7878.pid`. It runs the engine at the time of the last restart (`engine.hello` reports `engine_rev`). The
  scratchpad does not survive the power-off; recreate the script from this description if needed.

## Done tonight (after the 76c6516 commit)

| Commit | What |
|---|---|
| f009faf | hole.at: holes positioned from two edges; param.set warns when a centre-placed hole moved |
| 92e98a5 | study.eval (stored scalars, parameters, geometry; no field reductions, r61a) |
| 687f5dc | extrude.on lists; multi-match faces move along their own normals |
| 3dad32d | time_convergence keeps its re-solve on disk (value bit-identical; rocket saving NOT measured) |
| b6003f8 | Empty STEP after any tessellation, for every part (build123d Compound(children=) reparenting) |
| 941b379 | Extrusion follows the sketch plane normal, not polygon winding |
| 3cccb85 | Validate warns when a multi-part equation's parts do not touch |
| be140ad | field_bounds: sources on every part; spatially varying Robin terms bounded |
| 6a8afee | Checks report not_run with a reason instead of skipping (a balance over nothing was a pass) |
| bcd9402 | pattern and mirror ops; checks_version and engine_rev on results and engine.hello |
| cad0ed7 | Workshop budget parses as money ("300 EUR") |
| 520afaa | max/min of a field over a region in study equations; vertex gap measured |
| 9df7a74 | Default feature ids p/m for pattern/mirror |
| 05548a4 | mesh_convergence sizes the refined re-solve from the base solve's measured growth |
| f0fe242, 1de37aa | engine_rev = last engine commit, +dirty only for source edits |
| 2172021 | Topology: scaled-AMG CG path when the direct solve does not fit |

Contract: r59 to r64, r61a, r62a, r66, r67 (sections 39.1 and 44 to 50).

## Next steps, in order

1. **Re-run anvil-ba's beginner-bracket eval case** to confirm `05548a4`: mesh_convergence must either
   refine at a smaller factor or report not_run, never die with MemoryError. Transcript:
   `agent/dev/data/eval/20261124-060347/beginner-bracket.jsonl`.
2. **Verification of large parts stalls in the general solver's AMG-CG.** The bracket re-run at 07:08
   failed verification: residual 5.19e-07 after 501 iterations against ITER_TOL 1e-10, on the ordinary
   elasticity solve of the extracted part (about 85k unknowns). The 06:35 run of a nearly identical part
   verified. Same remedy family as 2172021 (scaled AMG, more iterations, a realistic tolerance), measured
   against the direct solve. This is the general solver path, so it affects any large vector study.
3. **Measure how much VOLUME the manifold repair adds** on the bracket. The element count (2728 wide rule,
   2723 narrow rule) is the number of pinches a tet threshold produces, not proof of inflation: the narrow
   rule adds one element per pinch and barely changed the count. Report the rho >= 0.5 set's volume next
   to the repaired one. Then the 4-probe mass search (about 2 h; schedule it early in a session).
4. **Measure time_convergence memory on the rocket wall plastic study.** It was OOM-killed at 3 GiB
   before `3dad32d`. The saving is the point of CR-31 and is unmeasured.
5. **The "both" rocket variant** (f_melt 0.5 and sy_scale 0.87) stalls in the plastic tangent PCG.
   Try a line-searched direct solve when the budget allows (manager's note). Do not loosen the
   tolerance.
6. **Install smoke test**: STEP read-back after tessellation goes into the ownbox install check.

## Bracket topology result

Reviewer L-bracket (ux-review2 session), compliance, vf 0.4, filter 6 mm, mesh 3.8 mm, 80 iterations,
wall and shelf kept automatically. The run took 2172021's scaled-AMG CG path; the direct solve did not fit
the 3 GiB cap.

| Quantity | Value |
|---|---|
| Elements / unknowns | 11059 / 66750 |
| Wall / peak | 1085 s (11.5 s per iteration) / 1.37 GiB |
| Volume fraction / c_opt over c_solid | 0.396 / 2.956 |
| Grey fraction | 0.031 (crisp projection); not converged by the 0.01 change criterion |
| Surface | 4950 -> 2474 triangles, decimation error 0.32 mm (bound 1.5 mm), closed, 1 piece |
| Manifold repair | 2728 elements added. Re-run at 07:08 with the narrow rule (one densest element per pinch): 2723. The count is the number of pinches, not a volume share; the added volume is unmeasured |
| Verification | 14392 elements; max von Mises 6.26 MPa; max displacement 9.8 um; 113 s |
| Mapped regions | bracket.wall area ratio 0.998 (12 faces), bracket.shelf 1.0 (1 face) |

Not available: the verified-to-optimiser compliance ratio. The driver did not print the optimiser's
absolute compliance. The validate estimate (460 s) was 2.4x low here, because the scaled-AMG path is
slower per iteration than the direct path it was calibrated on.

Re-run at 07:08 (narrow repair, otherwise identical): 1101 s, peak 1.51 GiB, the same vf / ratio / grey and
surface, but verification FAILED in the general AMG-CG (next step 2).

Earlier attempts, same night: plain AMG-CG stalled at 3.8 mm (residual 4.7e-4) and at 4.6 mm (8.6e-7).
That led to 2172021.

## Limitations found tonight and not fixed

- The topology validate estimate is calibrated on one case and says nothing about solver path or
  convergence risk.
- study.eval cannot reduce fields: the server keeps no solution fields after a solve.
- The vertex extreme of a P2 field is 0.080 K low on the heater board (exact for P1, the default).
- Organic topology parts are mesh solids; fillets and booleans on them may fail.
