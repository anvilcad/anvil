# anvil

A desktop CAD modeller with a general physics engine underneath. You model
parts the direct way (sketch, push/pull), ask a question about them, and
Claude writes the physics as equations; the engine checks and solves them and
draws the result on the model.

There are no domain modules. The engine knows geometry, quantities with
units, equations and checks. A torch, a rocket nozzle and a robot joint are
the same engine with different equations.

Status: being built. Nothing below works yet.

## Layout

| Path | What | Built with |
|---|---|---|
| `engine/` | state, geometry, meshing, solvers, checks, materials DB, JSON-RPC server | Python 3.14, uv, build123d/OCP, gmsh, scikit-fem, scipy, sympy, pint, Cantera |
| `app/` | desktop UI | Electron, React, three.js |
| `agent/` | `anvil` CLI, MCP server, `claude -p` study author, research agent | Python / TS |
| `docs/CONTRACT.md` | the interface the three meet at | |

These are three parts in one repo for now and will be split into separate
repos once the contract stops moving.

## Limitations

- v0 PDE scope: scalar diffusion/reaction/advection and linear elasticity.
  Fluids, combustion as a PDE and electromagnetics are not there yet.
- No KiCad integration yet (deferred).
- AI-written equations can be wrong. Checks (units, conservation, mesh
  convergence) catch some of that, not all of it. They are a screen, not a
  verdict.
