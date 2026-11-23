# anvil engine

The Python process behind anvil. It holds the project state, rebuilds the
geometry from its feature history, and turns study documents (equations as
text) into solved, checked results. It serves all of this as JSON-RPC over
WebSocket on `ws://127.0.0.1:7878`. The interface is `../docs/CONTRACT.md`.

There is no heat module, no structural module and no gas module. The engine
knows geometry, quantities with units, equations and checks. A heat study and
a beam study are the same code path with different text.

## How it works

| Stage | Module | What happens |
|---|---|---|
| geometry | `geometry.py` | Feature history is replayed with build123d (OpenCascade) in SI metres. Faces get stable refs (`e1.top`, `e2.side.3`, `h1.wall`, `sh1.inner.e1.side.0`, `s1.profile[0]`). A ref names the face by the feature that created it and its role there. Area-weighted geometric voting re-attributes refs after every rebuild. |
| parse | `expr.py` | sympy syntax plus `dt grad div laplacian dot sym_grad tr I integral volume area length`. Every equation and boundary value is checked for dimension (pint) and tensor shape before anything is solved. |
| plan | `study.py` | Symbols resolve in this order: quantities, study params, constants, project params, material of the equation's region. Algebraic equations are matched to unknowns by bipartite matching. Blocks are ordered by strongly connected components. |
| compile | `lower.py` | A PDE lowers to a linear form over the unknown's atoms (`u_i`, `du_i/dx_j`, `dt u_i`) with sympy coefficients. `div(...)` terms are kept whole so the weak form can integrate them by parts. |
| solve | `fem.py`, `mesh.py` | gmsh tetrahedra from the B-rep, with gmsh surfaces matched back to face refs. scikit-fem assembles the generic weak form (P1 for scalars, P2 for vectors). Time stepping uses the theta scheme, backward Euler by default. Algebraic blocks go through sympy/scipy and ODEs through `solve_ivp`. |
| checks | `study.py` | `units`, a balance check (`energy_balance`/`mass_balance`/`force_balance` are one generic check), and `mesh_convergence`. |
| materials | `materials.py` | sqlite at `$ANVIL_DATA/materials.db`, plus Cantera species (`species:C4H10,n-butane`, `species:CH4`) from the bundled `gri30.yaml` and `nasa_gas.yaml`. |
| server | `server.py`, `project.py` | JSON-RPC methods, notifications, and an autosave to `$ANVIL_DATA/session` that is restored on start. |

### Boundary conditions

A study may use these boundary types:

- `dirichlet` (aliases `value`, `fixed`). An optional `components: ["x", "z"]` makes it partial.
- `flux` (aliases `neumann`, `traction`, `robin`). The value is n·(|a|F) for the equation's single `a*div(F)` term. For `rho*cp*dt(T) = div(k*grad(T))` and for `= k*laplacian(T)` alike, that is k ∂T/∂n, the rate into the body per area. For elasticity it is the traction σ·n. The value may be linear in the unknown (Robin) and may use the outward normal `n`.
- `natural` (alias `insulated`). This is also the default on faces with no condition: zero flux.

### Checks, and what they can and cannot tell you

- **Balance.** The test function 1 is integrated over the domain and over time: storage + volume terms + every boundary term = 0. The result is graded on the variationally consistent Dirichlet flux, the residual at the fixed dofs. A fail therefore means a formulation or assembly error.
- **Flux gap.** The same Dirichlet flux is also recovered from the solution gradient and reported as `flux_gap`. A gap above 5 % only *warns*: the boundary flux is under-resolved there, for example at a thermal shock or a clamped corner, even when the field is accurate.
- **mesh_convergence.** The study is re-solved with every gmsh size scaled by 1/1.6, which gives about 3–4× the tets. The check reports the largest surface change as a fraction of the field's range over the run, and the change in every derived scalar. It warns above 1 % and fails above 5 %.
- Results whose checks fail are returned with status `failed_checks`, not hidden.

## Verified against analytic solutions

`uv run pytest` runs 16 tests. `tests/test_analytic.py` goes through the full study pipeline from equation text and writes `tests/analytic_results.json`.

| Case | Mesh | Error |
|---|---|---|
| Steel slab, fixed T both ends, Q = kAΔT/L | 433 tets P1 | 3.5e-14 relative (P1 is exact for a linear profile; this proves plumbing, not accuracy) |
| Slab, fixed base, convection h = 50 on the end | 433 tets P1 | 4.8e-12 K |
| Copper cube, lumped cooling over one time constant (285.9 s), 200 BE steps | P1 | 0.080 K vs exp(−t/τ); 0.006 K vs the exact backward-Euler recurrence, so the rest is time-step lag |
| Semi-infinite steel bar, 80 K step, 60 s, 240 steps | 2465 tets P1 | max 0.012 K at 5–30 mm (0.08 % of the rise) |
| Cantilever 10×10×100 mm steel, 100 N tip load, **P1** | 433 tets, 570 dofs | **−46.6 %** vs Timoshenko (shear locking). The engine's own mesh_convergence check FAILS it (33 % change on refine). |
| Same, **P2** (default for vector fields) | 433 tets, 2994 dofs | −0.88 % vs Timoshenko, −0.11 % vs Euler–Bernoulli |

## Install

```bash
cd engine
UV_CACHE_DIR=/mnt/anvil/cache/uv uv sync
uv run anvil-engine serve            # ws://127.0.0.1:7878, restores the last session
uv run anvil-engine serve --project examples/torch/torch.anvil.json
uv run pytest                        # about 10 s
```

All dependencies have wheels for CPython 3.14: build123d 0.13 / OCP 8.0, gmsh 4.15, scikit-fem 12, scipy, sympy, pint, Cantera 3.2 and websockets.
`ANVIL_DATA` defaults to `${XDG_DATA_HOME:-~/.local/share}/anvil` and holds `materials.db` and `session/` (field blobs and section meshes of solved studies, a few MB each). It is never inside the checkout, so an update or remove cannot touch it. On a box with a small root disk, set `ANVIL_DATA` to a bigger volume.

## Usage: the torch example

`examples/torch/torch.anvil.json` is a body (shelled aluminium can) plus a brass nozzle.
`examples/torch/studies/torch-heat.json` has 18 equations and one PDE:

- canister pressure of a 30 % butane / 70 % propane liquid from NIST Antoine fits and Raoult's law
- butane vapour fraction
- choked flow through a 0.15 mm jet, with γ from Cantera cp
- butane generation rate
- heating values computed from Cantera formation enthalpies
- flame power
- force on a 4 mm valve seat
- transient conduction in the nozzle, with flame, bore and air convection
- heat-flow integrals over the nozzle faces

```bash
uv run python examples/torch/run.py        # drives the running engine over the API
```

Result on 2026-11-23 (24 124 tets, 120 steps, 27 s, status `ok`):

| Quantity | Value |
|---|---|
| p_b | 2.075 bar (n-butane at 20 °C) |
| p_c | 6.64 bar |
| y_b | 0.094 |
| mdot | 25.6 mg/s |
| mdot_b | 3.08 mg/s |
| LHV_b | 45.72 MJ/kg (NIST ΔcH 2877.5 kJ/mol gives 45.72) |
| P_flame | 1.19 kW |
| F_valve | 7.07 N |
| nozzle tip temperature after 60 s | 167 °C |
| heat into the tip | 10.5 W (0.88 % of the flame power) |

Checks: units pass, energy balance pass, mesh_convergence warn (1.1 %).
The heat-transfer coefficients and the flame temperature are labelled engineering estimates in the study. They are not measured, and the answer is only as good as they are.

## Limitations

What works today is listed above. What does not exist yet:

- **PDE scope.** v0 covers linear scalar second-order PDEs (diffusion, reaction, advection) and linear elasticity, one field per PDE. The following fail `validate` with `not_supported`: nonlinear terms in the unknown (k(T), radiation T⁴), coupled multi-field PDEs, a PDE inside an equation loop, and time-varying scalars feeding a PDE. Fluids, combustion as a PDE and electromagnetics do not exist.
- **Advection.** Standard Galerkin, no stabilisation. At high Péclet numbers it oscillates, and only mesh_convergence will hint at it.
- **Time stepping.** Backward Euler is first order: 0.08 K lag on the lumped case with 200 steps. Set `solver.theta = 0.5` for Crank–Nicolson.
- **Solver.** Direct sparse solves (SuperLU), without iterative solvers or preconditioners. Meshes well above about 10⁵ dofs get slow and memory-hungry, and there is no adaptivity.
- **mesh_convergence** doubles the solve cost and compares against a single refinement, without extrapolation. It is a screen, not an error estimate.
- **Geometry.** Face refs survive rebuilds only while the face exists. A region whose face was consumed (push/pull over it) resolves empty and fails validate. Region selectors are face-based; `length(region)` sums the region's face edges. Boolean ops need the tool part built earlier in the document.
- **Materials.** Seed rows cite the page that was actually read. Values no fetched page confirmed say `UNVERIFIED` in their source: ν for brass, 304, copper and ABS, and ABS density. 304 cp and the air properties come from Incropera tables quoted from memory and are labelled so. Validate warns when a study uses an unverified value.
- **Cantera.** The engine has thermo only (cp, h, s, M at 298.15 K and 1 atm, ideal gas). It does no kinetics or equilibrium, and has no butane kinetics bundled.
- **One shared project state.** It is shared by every client, on purpose.
