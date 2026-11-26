# Bracket: topology optimisation of a small wall bracket

A 60 x 30 x 3 mm steel plate, clamped on its left end face (`plate.wall`) and loaded with 100 N
downward on its right end face (`plate.load`). `studies/bracket-topology.json` keeps the stiffest
40 % of the plate (SIMP, objective compliance), extracts the design as a closed surface, and
verifies it: the extracted shape becomes a part, and a plain elasticity solve on that part checks
the limits (0.2 mm, 100 MPa). The optimiser's own compliance is reported beside the verified
numbers, never in their place.

It exists so that users, Ask and fixtures have one topology study that runs in under a minute
(measured 42 s, 678 MiB peak, 100 iterations; `expected` in the study). The
block's keys and limits are in `engine.study_kinds` -> `blocks.topology` (`anvil study kinds`),
and in contract section 39.

## Choices

- **3 mm mesh, one element through the thickness.** The design is plate-like (2.5D); a finer
  mesh changes the members' detail, not the layout.
- **100 iterations.** The crisp projection sharpens every 20 iterations; at 40 the design is
  still 43 % grey, at 100 it is 11 % grey. The engine oracle (`tests/test_examples.py`) runs
  40 iterations with pinned numbers; at 20 the design is too grey for the extracted surface to
  mesh, and verification does not run.
- **4.5 mm filter radius**, 1.5 x the mesh size: the filter sets the minimum member size, and
  below about 1.5 elements it stops controlling checkerboards.
- **Quadratic elements** (the default). Topology optimisation refuses `solver.order 1`.
- **Load as a uniform shear** `F/A_end` on the end face. A per-area load on a region the optimiser
  thinned would total less force, so load and support faces stay solid (`keep_bc_regions`,
  default true).

## Limitations

- One load case. Keep-outs only as `void` regions on the design part.
- A kept face (here the wall and load ends, via `keep_bc_regions`) keeps the whole element layer under
  it: 3 mm at this mesh. On a coarse mesh that can be most of the design's volume; a `keep_depth`
  setting is planned.
- The mass objective (not used here) bisects the volume fraction; it is not stress-constrained
  minimum mass.
- The stress check on the verified part is the quadrature-point maximum on a faceted surface:
  a screen, not a fatigue number.
- validate's time and memory estimates are calibrated on one measured case.
