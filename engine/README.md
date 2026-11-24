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

### Beyond one linear PDE (E2)

| Capability | How it is written | How it works |
|---|---|---|
| several parts in one PDE | `"region": ["nozzle", "body"]` | gmsh fragment gives a conformal mesh (perfect contact). Each part uses its own material. |
| contact resistance | `"interfaces": [{"between": [A, B], "type": "contact", "expr": "h_c*(T_other - T)"}]` | Interface nodes are duplicated for one side, and the term is assembled on both sides. |
| one equation feeding another | just use the field: `... - E/(1-2*nu)*alpha*(T - T0)*I` | Equations are solved in dependency order (`order` in the results). A steady equation fed by a transient field is solved quasi-statically. |
| nonlinear terms | `div(k0*(1 + beta*(T - T0))*grad(T))`, flux `eps*sigma_SB*(T_inf**4 - T**4)` | Newton with the symbolic Jacobian, with backtracking. Transients use backward Euler. |
| named sub-expressions | `"definitions": [{"name": "eps", "expr": "sym_grad(u)"}]` | inlined before checking |
| free body | `{"type": "rigid"}` | removes the rigid-body modes that the dirichlet conditions leave free |
| heat flow / force through a face | `flux(T, region)`, `flux(u, region)` | Consistent: the reaction on dirichlet faces and the BC integral on flux faces. |
| averages | `mean(f, region)` | `integral(f)/integral(1)` on the same mesh |
| equilibrium chemistry | `T_ad = equilibrium_T(gas, HP)`, `equilibrium_X(gas, HP, CO2)` | Cantera, with `gas` a `mixture` quantity |
| kinetics | `{"kind": "reactor", "mixture": "gas", "model": "const_pressure"}` | Cantera ReactorNet. Exposes the series `gas.T`, `gas.p` and `gas.X_<sp>`. |

**Why `flux()` and not the gradient.**

| Reading of Q | Error on the k(T) slab |
|---|---|
| P1 face gradient, `integral(-k*dot(grad(T), n), R)` | −1.3 % |
| `flux(T, R)` | 1e-15 |
| P2 face gradient | −0.017 %, at about 4× the solve cost |

Defaulting scalar fields to P2 would not pay for itself. On the torch it took the solve from 4.2 s to 17.8 s and moved T_max by 0.004 K and Q_tip by 1e-5 relative, because those flows integrate boundary-condition expressions, which are already consistent. `validate` warns when a study integrates a gradient over a dirichlet face.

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

## Memory (contract 23.1)

A large solve once took a 16 GB laptop from 2 GB to 16 GB plus swap. The engine now works inside a memory budget.

**Budget.** `ANVIL_MEM_BUDGET` sets it (e.g. `6G`); the default is 40 % of RAM, and `engine.info` reports it.

**Isolation.** The server solves each study in a spawned child process. Its address space is capped at its starting size plus the budget (`RLIMIT_AS`). A solve that runs away is stopped and reported as kind `budget`; it never takes the machine.

**Choosing a solver.** Before every linear solve the engine estimates memory and picks a method:

| Method | Memory (fitted on this box) | When it is used |
|---|---|---|
| Direct LU (SuperLU) | 3D fill grows like N^1.67 at about 22 bytes per factor nonzero | estimate under min(budget left, 512 MiB) (`ANVIL_DIRECT_MAX`) |
| pyamg smoothed aggregation + CG (GMRES if non-symmetric) | about 60 bytes per matrix nonzero | otherwise; vector fields use rigid-body modes as the near-null space |
| none: error of kind `budget` | — | when neither fits; the error names the `mesh_size` that would fit |

| Measured | Direct LU | AMG |
|---|---|---|
| P1, 24k unknowns | 555 MiB | 10 MiB |
| P2 vector, 8k unknowns | 123 MiB | 17 MiB |

**Meshing.** gmsh needs 1.5–4 KB per tet. Running out under the cap is also reported as `budget`.

**mesh_convergence.** It refines less, or reports `not_run`, when the refined run would not fit, and says so.

**Results.** Each result carries `resources`: `peak_rss`, `method`, `dofs`, `elements` and `wall_s`, per equation and for the refined run.

**The bug that caused the 16 GB.** The convergence check compared fields with skfem's `basis.probes()`. Its element finder allocates about points × elements, which is over 2.5 GB at 334k elements. It now interpolates by barycentric weights instead. Bogdan's carbide-torch study (85k → 334k elements) peaks at 1.51 GB in 51 s, and every check passes.

## Threads in the solve child

Each solve runs in a spawned child (see Memory). The child's BLAS/OpenMP
threads are capped by `ANVIL_SOLVE_THREADS`, default `max(1, cpu_count // 6)`:
2 on this 12-thread box. The server process itself is not pinned. The
result's `resources.solve_threads` is what the child's BLAS actually used
(read back with threadpoolctl).

Why: several engines share the machine (the app, the agent's eval with
`--jobs 2`). They are capped in memory but were not capped in threads, and
an oversubscribed OpenBLAS spins instead of working. During an eval, a
4.6k-dof factor that takes 1.2 s on a quiet box took 171 s.

Measured on the 22.7k-dof complex H(curl) matrix from the eddy-current
test (SuperLU factor, wall seconds per solve, Ryzen 5 5600, 6c/12t):

| threads per solve | alone, quiet | 2 in parallel | 3 in parallel | 2x 12-thread BLAS + 6 busy processes |
|---|---|---|---|---|
| 1 | 7.2 | 7.5 | 8.2 | 15.4 |
| 2 | 5.8 | **6.3** | 8.3 | 16.3 |
| 4 | **5.1** | 6.4-7.0 | 10.5 | 22-25 |
| 12 (unpinned) | 8.5-13 | >300 (killed) | >240 (killed) | not run |

4.6k-dof matrix: alone 0.18 / 0.15 / 0.23-0.64 s at 1 / 4 / 12 threads;
under the synthetic load 0.42-0.69 s (1), 0.46-8.3 s (2), 0.79-3.6 s (4), >200 s (12).

Two threads is best or within 6% of best in every loaded column, and
costs 12% against four on a quiet box. Four wins only when nothing else
runs, so it is not the default. The one 8.3 s outlier at 2 threads on the
small matrix did not repeat. Set `ANVIL_SOLVE_THREADS=4` on a machine that
runs one engine at a time.

## E2 verification (tests/test_e2.py, numbers in tests/e2_results.json)

| Case | Result |
|---|---|
| Two-layer slab (304 / Al-6061), perfect contact | interface T exact to 1.5e-12 K, Q to 4e-13 |
| Same, with contact h_c = 2000 W/m²K | the 10.29 K jump is exact to 1.4e-12 K |
| Free 304 bar heated by 100 K (heat → thermo-elastic) | ΔL = αΔTL to 1.6e-14; residual stress 1e-11 MPa |
| Same bar with u_z clamped at both ends | σ_zz = −EαΔT = −331.96 MPa, to 2e-14 |
| k(T) slab, Kirchhoff transform | field error 0.043 K (P1) and 2.5e-5 K (P2); 5 Newton iterations |
| Radiating rod tip | 1.6e-12 K; 4 Newton iterations |
| Radiating copper cube, transient (202 K drop) | 0.32 K at dt = 0.5 s and 0.17 K at dt = 0.25 s, vs the lumped ODE (ratio 1.84, first order) |
| Stoichiometric propane/air T_ad | 2265.7 K vs 2250 K (Engineering Toolbox, dissociation not stated): +0.70 % |
| CH4/air constant-pressure reactor | ends at its HP equilibrium to 9e-9 K |
| `flux()` | Q exact to 1e-15 (P1, k(T)); clamp reaction +100.000 N for a −100 N tip load |

## Rocket nozzle example (examples/rocket)

A 20 bar CH4/O2 thruster (O/F 3.4 by mass) with a revolved, uncooled copper
nozzle: throat radius 10 mm, area ratio 8, 5 mm wall. Two studies.

**rocket-perf**: quasi-1D isentropic nozzle with frozen gamma from the
chamber equilibrium. The exit Mach number solves the area-Mach relation
from a guess of 3, which selects the supersonic root.

| | engine | Cantera isentropic expansion to the same exit pressure |
|---|---|---|
| chamber temperature | 3449 K | 3449 K |
| exit velocity | 2837 m/s | 2823 m/s frozen (+0.5%), 3012 m/s shifting equilibrium |
| exit temperature | 1715 K | 1647 K frozen (+4%: gamma held at its chamber value) |

Also: exit Mach 3.136, mass flow 0.349 kg/s, thrust 820 N, Isp 239 s at sea
level. The exit pressure is 0.33 bar, under the Summerfield separation
line (about 0.4 x ambient), so the sea-level figures are optimistic.

**rocket-wall**: transient heating of the copper wall, then thermal stress
with the flange clamped.
- Gas-side h is Bartz at the throat, 8.0 kW/(m2 K), scaled by (r_t/r)^1.8.
  The radius r is the wall point's own distance from the axis, so the
  profile needs no lookup table. Bartz's viscosity and Prandtl number come
  from the chamber equilibrium (equilibrium_mu/Pr).
- The gas-side wall sees the chamber temperature, not the slightly lower
  adiabatic-wall temperature, which errs hot. The Bartz sigma correction
  is taken as 1.
- Peak wall temperature at 1.2 s:

  | mesh | 4 mm | 2.5 mm | 1.6 mm |
  |---|---|---|---|
  | peak T, 20 ms steps | 1296.2 K | 1295.6 K | 1297.2 K |

  With 10 ms steps at 2.5 mm: 1296.9 K.
- The throat reaches the C11000 solidus (1065 C, 1338 K) at about
  **1.29 s**. Requirement `no_melt` passes at 1.2 s (margin 3.2%). The
  model has no phase change, so results past that time are not physical.
- Hot-face mean von Mises, linear elastic: 132 MPa at 0.5 s and 193 MPa at
  1.2 s (2.5 mm mesh; the 4 mm mesh gives 117 MPa at 0.5 s, so the
  surface-averaged stress is not mesh-converged). Annealed copper yields at
  about 70 MPa, so the wall yields within the first few tenths of a
  second. Read the stress as the onset of plasticity, not as a design
  value.
- The 2.5 mm heat + stress run: 139k dofs, 44 s, 1.97 GiB peak.

**rocket-wall-plastic**: the same heating with J2 plasticity (contract section 32), through the burn and
the cool-down (5 time segments).
- Yield strength is a table in temperature: NASA rows for C11000 up to about 900 K, then a labelled
  tail falling to the solidus. `f_melt` scales where the tail starts and `sy_scale` scales the whole
  table. Above about 0.5 of the melting temperature real copper creeps, which this rate-independent
  model ignores. The plastic strains below are therefore a LOWER bound.
- Results (examples/rocket/results/plastic_*.json; driver run_plastic.py):

  | run | local max T | max plastic strain | plastic volume | hot-face mean residual von Mises | max von Mises | wall | peak |
  |---|---|---|---|---|---|---|---|
  | base | 1298 K at 1.2 s | 4.97% | 59% | 19.8 MPa | 53.1 MPa (at the end; run before r49) | 27 min | 2.26 GiB |
  | f_melt 0.5 | 1298 K | 4.96% | 58% | 19.6 MPa | 53.1 MPa (over the run) | 45 min | 2.03 GiB |
  | sy_scale 0.87 | 1298 K | 4.99% | 62% | 18.1 MPa | 46.2 MPa (over the run) | 40 min | 1.92 GiB |
  | both | not converged: the plastic tangent PCG stalled (residual 9e-2), and a direct solve needed 2.0 GiB with 1.78 GiB left | | | | | 12 min | |

  The hot-face mean temperature peaks at 831 K in all three runs. A what-if on the yield table
  does not touch the heat solve. The three runs barely differ in strain: plastic strain here is set by the
  thermal mismatch, not by the yield level.
- In the base run 59% of the volume yields. Hot-face mean plastic strain grows from 0.0011 to 0.0023
  during cool-down: reverse yielding. Isotropic hardening has no Bauschinger effect, so this is
  approximate.
- `time_convergence` on this study does not fit in 3 GiB: it holds a second full transient at half the
  step and was killed at 3.0 GiB after 61 min. Not yet available at this mesh.

## Time schemes (solver.time_scheme)

`"be"` (backward Euler, the default) or `"bdf2"`. `"theta": 0.5` (Crank–Nicolson) remains for linear
equations. BDF2 takes its first step with backward Euler; that step's O(dt^2) local error keeps the
method second order. Nonlinear equations and transient Picard loops use the same stepper, so BDF2
applies to them too.

Time error (against a fine-step run on the same mesh; space error excluded), measured 2026-11-23:

| case | steps | BE | BDF2 | CN (theta 0.5) |
|---|---|---|---|---|
| lumped copper cube, tau | 10 / 20 / 40 / 80 | 1.41 / 0.721 / 0.364 / 0.183 K | 0.134 / 0.0318 / 0.0078 / 0.0019 K | 0.035 / 0.015 / 0.0077 / 0.0011 K |
| semi-infinite bar, step at t = 0, 60 s | 10 / 20 / 40 / 80 | 1.03 / 0.522 / 0.262 / 0.132 K | 0.095 / 0.0204 / 0.0048 / 0.0012 K | **1.25** / 0.433 / 0.026 / 0.0005 K |
| Joule loop (nonlinear, transient Picard), 600 s | 10 / 20 / 40 | 2.27 / 1.14 / 0.568 K | 0.095 / 0.023 / 0.0051 K | not available (nonlinear) |

- Error ratio per halving: BE 1.97–2.00, BDF2 4.0–4.5, as first and second order should be.
- Crank–Nicolson rings on the boundary step (at 10 steps it is worse than BE) and converges
  irregularly on the lumped case. Its amplification factor is about −1 for stiff modes, so incompatible
  initial or boundary data is not damped. BDF2 damps it.
- Cost: the same per step for all three (one factorisation; BDF2 only changes the matrix and the
  right-hand side). In the Joule loop BDF2 at 10 steps is 6x more accurate than BE at 40 steps, at
  about a third of the time.
- The Joule loop's fine-step solution agrees with the independent 1D method-of-lines reference to
  0.0002 K. That number is a check of the whole transient Picard path, not of BDF2.

## Plasticity (contract section 32)

Small-strain von Mises plasticity with linear isotropic hardening, as a block on an elasticity
equation. Radial return at quadrature points, consistent tangent, Newton per increment.

How it is built: the equation is compiled with the elastic stress in place of the J2 stress, so loads,
tractions, Dirichlet values, dimension checks and planning are the generic ones. The solve then adds
c*(f_int(U) - K_el U), which replaces the elastic term with the J2 internal force. With no plastic
strain and no eigenstrain the correction is exactly zero (checked to 3e-16).

Load path:
- With a transient field in the block (e.g. temperature in the eigenstrain), the plastic equation is
  solved at every step of that field's time grid, carrying history; `at` only picks the output steps.
- With loads that depend on t, it follows the study's time grid (load, then unload).
- Otherwise it ramps all loads proportionally in `increments` steps, and fields get `"axis": "increments"`.

Verified (tests/test_e4.py, numbers in tests/e4_results.json):

| case | engine | reference | error |
|---|---|---|---|
| uniaxial tension past yield, every increment | reaction force | A(sy + EH/(E+H)(eps - sy/E)) | 4e-14 |
| unload 0.4 % -> 0.2 % (t-dependent BC) | -3613.86 N | elastic unload, exact | 2e-14 |
| thermal driver: heat, yield in compression, cool | residual +145.3 MPa | 1-D return map on the same T(t) | 2.5e-15 |
| thick cylinder, plane strain: bore displacement (elastic) | 9.766 um | Lame 9.788 um | 0.23 % |
| thick cylinder: first yield | none at 0.95 p_y, 3.6 % of volume at 1.10 p_y | p_y = 108.1 MPa | bracketed |
| thick cylinder: plastic radius at 0.8 / 0.97 p_L | 13.106 / 17.353 mm | Hill 13.077 / 17.189 mm | 0.2 / 1.0 % |
| thick cylinder: collapse at 1.05 p_L | "load limit reached at about 95.3 %" | p_L/1.05 p_L = 95.24 % | 0.06 points |

Hill's plastic radius assumes an incompressible elastic zone; at nu = 0.3 the 1 % difference is within
what that assumption explains, so it is not an error estimate of the engine.

## Tables: interp() (contract section 34)

`interp(x, xs, ys)` is clamped piecewise-linear interpolation, for any property that varies along a
quantity: k(T), cp(T), sigma_y(T). The lists may be inline (`[300 K, 600 K]`, each entry a quantity,
parameters allowed) or vector constants with a source. An inline table gets a missing-source warning.

- In a PDE it lowers to a piecewise expression of x. If x is the unknown itself, the equation goes to
  Newton, with the segment slope as the derivative.
- The clamp is never silent. Every call site gets an `interp_range` check after the solve: the fraction
  of evaluation points outside the table and the min/max x seen. It warns if that fraction is above 0
  and never fails.
  - Field x: values at the vertices of its parts, at every saved step.
  - Scalar or parameter x: its values.
  - A compound expression x: reported as not checked.

Verified: interpolation and clamping exact (algebraic, including a degC table); k(T) conduction against
the exact Kirchhoff solution: midpoint 423.6075 K vs 423.6068 K. With the hot end beyond the table,
43.7 % of the points are reported outside and the solve continues with k clamped.

## Segmented time grids (contract section 35)

`"time": {"segments": [{"end": "1.2 s", "steps": 60}, {"end": "60 s", "steps": 60}, {"end": "3 h", "steps": 60}]}`
for processes with two time scales (a burn and its cool-down, a load and a hold). Each segment is uniform.
BDF2 restarts with one backward-Euler step where the step size changes, which keeps it second order:
with the step doubling at a boundary, the time error still drops 4.07x when every segment's step count
doubles (lumped cube, against a fine uniform run on the same mesh). Everything that walks the grid follows
it: transient PDEs, transient Picard loops, the plasticity driver path, `at`.

- Validate warns when a segment's step is more than 20x the previous one.
- The optional `time_convergence` check re-solves with every segment's step count doubled. It compares
  the final scalar values and the final field states (same mesh), with the mesh_convergence thresholds
  (pass below 1 %, warn below 5 %, else fail). It doubles the cost of the solve.

## Generative design: topology optimisation (contract section 39)

A `topology` block on an elasticity equation turns the part into a design domain: the engine finds where
material carries the load and where it can go, then returns that shape as a new part, solved again as an
ordinary part.

How it works:

1. **SIMP.** Element densities rho in [0, 1], stiffness E(rho) = Emin + rho^p (E - Emin), p = 3. A cone
   filter of radius `filter_radius` sets the minimum member size, independent of the mesh. OC updates;
   one linear elastic solve per iteration.
2. **Crisp designs** (default `crisp: true`). A Heaviside projection with beta continuation (beta
   1 -> 16, doubled every 20 iterations; Wang, Lazarov and Sigmund 2011) pushes densities to 0 or 1.
   `results.topology.grey_fraction` is the share of elements with 0.1 < rho < 0.9.
3. **Surface.** Threshold at rho >= 0.5, then the outward boundary of that element set.
   - Manifold repair: elements touching only along an edge or at a single vertex get their neighbours
     added, because gmsh rejects such a surface. The number of added elements is reported.
   - Taubin smoothing. Vertices on the domain boundary stay put, so support and load faces keep their
     positions.
   - Quadric decimation (fast-simplification). Its error bound is a quarter of the filter radius, the
     measured error is reported, and decimation is skipped when the library is missing.
4. **Verification, always.** The design part is swapped for the extracted solid in a throwaway copy of
   the project. Every region on it is remapped by geometric coincidence, and the study runs as plain
   linear elasticity. `results.topology.verified` carries max von Mises, max displacement, compliance,
   limits pass/fail, and the mapped area of each load/support region. The optimiser's own numbers are
   reported separately and are never the answer.
5. **Part.** `topology.make_part {study}` writes `exports/<part>.stl` and adds a part with the op
   `mesh_solid {file}`: sewn triangles, coplanar facets merged into real faces.
6. **Mass objective (v1).** Bisects the volume fraction. Each probe is a full optimisation plus its
   verification. The answer is labelled "smallest volume fraction found meeting the verified limits",
   because v1 does not prove a minimum mass.

Measured (tests/test_e4.py):

| Case | Result |
|---|---|
| Cantilever 40x20x2 mm, vf 0.5, filter 3 mm, plain SIMP, c_opt/c_solid | 2.680 (published top88 algorithm, independent 2D reimplementation: 2.686 at 20x10, 2.596 at 40x20) |
| Same, grey fraction plain / crisp | 0.611 / 0.095 |
| Same, crisp, load/support faces kept: surface | 916 -> 458 triangles (decimation error 0.06 mm), 198 faces after merging |
| Verified compliance / optimiser compliance | 0.945 (the part carries 66 repair elements: 855 mm3 vs 800 mm3) |
| Cost at 1670 elements (10.5k unknowns) | 0.47 s per iteration, 0.66 GiB peak; verification ~10 s; validate estimated 59 s for ~66 s measured |
| Mass objective, displacement limit 2 mm, 3 probes | 0.5 pass (1.54 mm), 0.388 fail (2.11 mm), 0.275 fail (831 mm: the design fell apart) -> 0.5 |

Put the load and support faces in `keep`. A per-area load (traction) on a face the optimiser partly
removed totals less force on the part than it did in the optimiser. Without keep, the slab's verified
compliance came out at 0.54 of the optimiser's for exactly that reason. The verification reports the
mapped area of each region and warns below 0.99.

## Modelling ops and checks added 2026-11-24 (contract sections 44-49)

| What | How | Limitation |
|---|---|---|
| `hole.at` | Centre = where inward offsets from two straight edges of the hole face meet; distances may be parameters. | Edges must be straight, non-parallel and on the hole face. `c` (from the face centre) still works, but `param.set` warns when a rebuild moved such a hole. |
| `extrude.on` lists | Each face moves along its own normal; refs `<fid>.<role>.<k>`. A multi-match string that points different ways behaves the same. | One operation per face. Coplanar strings keep their joint push and old refs. |
| `pattern`, `mirror` | Re-apply the listed features' tool shapes (linear, circular, mirror plane), in each feature's own mode; refs `<fid>.<k>.<seed>.<role>`. | The seeds must be earlier features that made a solid. A cut copy that misses the body is an error. |
| `study.eval` | An expression over parameters, constants, geometry and the stored scalars, at any time step. `[a, b, c]` gives a vector. | No field reductions: the server keeps no solution fields after a solve. Use requirements for those. |
| Sketch extrusion | Follows the sketch plane's normal, not the polygon's winding. | A clockwise outline used to extrude downward. |
| Contact warning | Validate warns when a multi-part equation's parts form groups that do not touch. | Touching means within 1e-7 m. `"disconnected_ok": true` silences it. |
| Checks | A check that cannot apply reports `not_run` with the reason. Results carry `checks_version` (2) and `engine_rev`. | A `not_run` is not a pass. A balance over only plastic, topology or eigen equations used to report pass. |
| `time_convergence` | The halved-step re-solve keeps its steps on disk (last 3 in memory). The check value is identical. | The saving on the rocket wall (OOM-killed at 3 GiB before) is not measured yet. |

## Limitations

What works today is listed above. What does not exist yet:

- **PDE scope.**
  - Covered: scalar and vector PDEs, linear or nonlinear (Newton); elasticity; eigenproblems; complex
    (time-harmonic) fields; H(curl) fields (lowest-order Nedelec); two-way coupling via Picard loops, steady
    or transient. In a transient loop the members iterate within each time step; steady members are solved
    quasi-statically at every step.
  - Refused by validate with `not_supported`: algebraic equations, eigenproblems, H(curl) fields and `at`
    inside a loop through transient PDEs; nonlinear equations for an H(curl) field; `flux()` of an H(curl)
    field.
  - A transient loop costs (iterations per step) x (one solve per member) per step. In the Joule-heating
    test that is 5.5 iterations per step on average, so about 11 solves per step.
  - Not built: fluids, combustion as a PDE.
- **H(curl) and complex solves are direct only.** There is no curl-curl (auxiliary-space) AMG, so a large
  H(curl) mesh is a budget error rather than a slow solve.
- What-if solves (`study.solve` with `overrides`) are kept only until the
  next change to the project, and are never autosaved. A what-if result
  that arrives after the project changed is discarded. Performance
  requirements never read what-if results.
- **Plasticity.**
  - One part per plastic equation (one material).
  - Isotropic hardening only: no Bauschinger effect, so cyclic loading is approximate.
  - Small strain; no creep or rate dependence; E may not depend on temperature (yield may).
  - No contact, no `rigid` boundaries.
  - On a driver time grid an increment cannot be cut back (the driving field exists only at its own
    steps); a failure there is reported with its time.
  - The memory estimate holds the committed state plus one trial copy of the history (10 doubles per
    quadrature point each) and the stress temporaries.
- **Generative design (v1).**
  - Organic results are mesh solids: hundreds of planar facets, not B-rep surfaces. Fillets and booleans
    on them may fail. Editing the shape means changing the study and re-running the design, not
    pushing faces.
  - One load case. Real brackets need several (gap 1 in contract section 39).
  - No stress constraint inside the optimiser (no MMA). The mass objective bisects the volume fraction
    against verified limits, at (bisection_steps) x (one optimisation + one verification).
  - No manufacturing constraints beyond the minimum member size and an optional symmetry plane: no
    overhang angle, no draw direction.
  - Verification stress is the quadrature-point maximum on a faceted part. Sharp facet corners
    concentrate stress, so treat it as a screen. Displacement and compliance are the robust numbers.
  - The cost estimate is calibrated on one measured case.
  - Densities often still oscillate at 100 iterations (`converged: false` is reported as such).
- **BDF2 and theta** are separate schemes: setting both is a validation error.
- **Advection.** Standard Galerkin, no stabilisation. At high Péclet numbers it oscillates, and only mesh_convergence will hint at it.
- **Time stepping.** Backward Euler is first order: 0.08 K lag on the lumped case with 200 steps. Set `solver.theta = 0.5` for Crank–Nicolson.
- **Solver.**
  - Direct LU for small problems, AMG-preconditioned Krylov above that.
  - The `rigid` boundary type needs a direct solve, a saddle point, so above the budget it is refused.
  - AMG on strongly non-symmetric (advection-dominated) problems is not tuned.
  - There is no adaptivity.
- **mesh_convergence** doubles the solve cost and compares against a single refinement, without extrapolation. It is a screen, not an error estimate.
- **Geometry.** Face refs survive rebuilds only while the face exists. A region whose face was consumed (push/pull over it) resolves empty and fails validate. Region selectors are face-based; `length(region)` sums the region's face edges. Boolean ops need the tool part built earlier in the document.
- **Materials.** Seed rows cite the page that was actually read. Values no fetched page confirmed say `UNVERIFIED` in their source: ν for brass, 304, copper and ABS, and ABS density. 304 cp and the air properties come from Incropera tables quoted from memory and are labelled so. Validate warns when a study uses an unverified value.
- **Cantera.** The engine has thermo only (cp, h, s, M at 298.15 K and 1 atm, ideal gas). It does no kinetics or equilibrium, and has no butane kinetics bundled.
- **Cantera 3.2.0 wheel on CPython 3.14.10 / numpy 2.5.5.** `import cantera` segfaults (exit 139) when it is the first extension module imported in a process; importing anything first, e.g. `ruamel.yaml`, avoids it, and the engine does. `gas["CO2"]` trips numpy's resize refcheck, so the engine indexes `X` by `species_index`.
- **GRI-Mech 3.0** is validated for methane/natural gas. Its propane/butane kinetics are not trustworthy: propane did not ignite at 1000 K within 0.1 s. Equilibrium (thermo only) is fine for C3/C4. v1 accepts only Cantera's bundled mechanisms.
- **E2 scope gaps:**
  - not_supported: a state-dependent factor outside `div`; contact interfaces in a nonlinear problem; theta ≠ 1 for nonlinear transients; a two-way loop between PDEs (no Picard iteration yet).
  - A coupled field must live on the same parts (and mesh) as the equation that reads it.
  - `flux()` counts a fixed dof that is shared with a neighbouring dirichlet face (an edge node) in both faces' totals.
- **One shared project state.** It is shared by every client, on purpose.
