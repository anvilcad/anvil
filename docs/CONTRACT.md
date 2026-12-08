# anvil contract v0

This file is the boundary between the three parts of anvil. Each part is built
by a different agent, and they meet only here. Change it deliberately: bump
`contract_version`, note the change at the bottom, and tell the other builders.

**Status lines (manager-18, 2026-11-26).** A user cannot tell "documented" from
"shipped": Ask quoted r81's prices as working while the engine still refused them. Every
revision entry, and every section it changes, carries a status: `Status: agreed, not
shipped` or `Status: shipped in <component> <rev>` (several components: each with its
rev; partly shipped: which half). The builder who ships a change flips its status in the
same commit.

Status (r73): shipped in agent a4bd986.

**What the agents read (CR-ba-8).** The ask, research and advise agents get
this contract in their system prompt, so every byte is paid on every turn.
Two things are left out of that copy:
- the change log at the bottom, which is history;
- any section marked by its owner with the line `<!-- audience: not-agent -->`
  directly under its heading (another component's internals, such as an app
  protocol or a packaging note).

Everything else is included by default, so a new section never drops out
silently. A left-out section is still listed by heading in the agent's copy.
A test fails if a marked section names a method the agents call. Mark only
your own sections. Measured on 8 eval cases x 2: no change in pass rate or
latency, about 21 % lower cost with the larger trial trim.

```
            ┌──────────────┐   JSON-RPC 2.0 / WebSocket   ┌──────────────┐
            │  app/        │ ◄──────────────────────────► │  engine/     │
            │  Electron UI │      ws://127.0.0.1:7878      │  Python      │
            └──────────────┘                               │  owns state  │
            ┌──────────────┐                               │  geometry    │
            │  agent/      │ ◄────────── same API ───────► │  solvers     │
            │  claude -p,  │                               │  checks      │
            │  MCP, CLI,   │                               │  materials   │
            │  research    │                               └──────────────┘
            └──────────────┘
```

**The engine is the only thing that holds state.** The UI is one client, and
the agent layer, the CLI and the MCP server are others. Every action a human
can take in the UI is an API call, so an agent can drive the app without
touching the GUI. That is what "drivable like use-computer" means here, and
use-computer on the GUI still works as a fallback.

## 1. The core idea

The engine has **no domain modules.** It does not know what gas expansion, a
flame or a heatsink is. It knows four things:

| Concept | Meaning |
|---|---|
| geometry | parametric B-rep parts (OpenCascade), with named regions (volumes, faces, edges) |
| quantity | a named value with a unit, either a `scalar` or a `field` over a region |
| equation | `algebraic`, `ode` (in time) or `pde` (over a region), written as text |
| check | an automatic sanity test on a solved study |

A **study** is a declarative document saying "these quantities, related by
these equations, on these regions, with these boundary conditions; show me
these outputs." Claude writes studies. The engine validates them, solves them,
runs checks, and returns results the UI draws generically.

## 2. Units

- Every number in a document is a string with a unit, `"45.7 MJ/kg"`, or
  `{"value": 0.3, "unit": "1"}` for dimensionless. pint parses both.
- The engine checks dimensional consistency of every equation **before** it
  solves anything. A dimension mismatch is a `validate` error, not a warning.
- Internally everything is SI; outputs come back in the unit the study asked
  for (`"display_unit"`), defaulting to SI.

## 3. Project document (`*.anvil.json`)

```json
{
  "contract_version": 0,
  "name": "torch",
  "parameters": { "nozzle_d": "6 mm", "body_len": "120 mm" },
  "parts": [
    {
      "id": "nozzle",
      "material": "brass-c360",
      "features": [
        {"op": "sketch", "id": "s1", "plane": "XY",
         "shapes": [{"type": "circle", "r": "nozzle_d/2 + 2 mm"}]},
        {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "30 mm"},
        {"op": "hole", "id": "h1", "on": "e1.top", "d": "nozzle_d", "through": true}
      ]
    }
  ],
  "regions": {
    "nozzle.bore":  {"part": "nozzle", "select": "faces_of:h1"},
    "nozzle.outer": {"part": "nozzle", "select": "faces_of:e1.side"}
  },
  "studies": ["studies/torch-heat.json"]
}
```

- Features form an ordered, replayable history. Expressions may reference
  `parameters`; changing a parameter rebuilds geometry and marks studies stale.
- Feature ops v0: `sketch` (line, arc, circle, rect, polygon), `extrude`,
  `revolve`, `hole`, `fillet`, `chamfer`, `boolean` (union/cut/intersect),
  `shell`, `transform`. Push/pull in the UI emits `extrude` on a face.
- **Region names are the stable handle** between geometry and physics.
  Topological face ids change on rebuild; region selectors are re-resolved.

## 4. Study document

```json
{
  "id": "torch-heat",
  "question": "Gas generation at 30% butane, valve force, nozzle heat",
  "parameters": { "x_butane": {"value": 0.3, "unit": "1"} },
  "constants": [
    {"name": "LHV", "value": "45.7 MJ/kg", "source": "materials:butane#lhv"}
  ],
  "quantities": [
    {"name": "mdot", "kind": "scalar", "unit": "kg/s"},
    {"name": "Q",    "kind": "scalar", "unit": "W"},
    {"name": "T",    "kind": "field",  "unit": "K", "region": "nozzle", "initial": "293 K"}
  ],
  "equations": [
    {"id": "fuel",  "kind": "algebraic", "expr": "Q = mdot * LHV"},
    {"id": "heat",  "kind": "pde", "region": "nozzle",
     "expr": "rho*cp*dt(T) = div(k*grad(T))"}
  ],
  "boundary_conditions": [
    {"equation": "heat", "on": "nozzle.bore",  "type": "flux",
     "expr": "h_flame*(T_flame - T)"},
    {"equation": "heat", "on": "nozzle.outer", "type": "flux",
     "expr": "h_air*(T_air - T)"}
  ],
  "time": {"end": "60 s", "steps": 120},
  "outputs": [
    {"quantity": "T", "viz": "heatmap", "display_unit": "degC"},
    {"quantity": "mdot", "viz": "value"}
  ],
  "checks": ["units", "energy_balance", "mesh_convergence"]
}
```

- Symbols resolve in this order: study quantities, study parameters, study
  constants, then **material properties of the region's part** (`rho`, `cp`,
  `k`, `E`, `nu`, ...) from the materials database. A symbol that resolves
  nowhere is a `validate` error naming it.
- Expression grammar v0: sympy syntax plus the operators `dt(f)`, `grad(f)`,
  `div(F)`, `laplacian(f)`, `dot(a,b)`, `sym_grad(u)`, `tr(A)`, `I` (identity),
  and `integral(expr, region)` for coupling a field back to a scalar.
  Geometry measures are expressions too: `volume(region)`, `area(region)`
  (sugar for `integral(1, region)` over a volume or face region) and
  `length(edge_region)`. **Studies must never hard-code a measured
  dimension as a constant.** They must stay live when parameters change.
- PDE scope v0: scalar second-order PDEs (diffusion/reaction/advection, steady
  or transient) and vector linear elasticity on a part. Anything outside the
  scope fails `validate` with a clear "not supported in v0: ..." message, never
  a wrong answer.
- **Every constant with a physical value carries a `source`.** Either
  `materials:<id>#<prop>` (looked up and cited in the DB) or a free-text
  citation. No unsourced magic numbers; `validate` warns on missing sources.

## 5. Results

Status (r80): shipped in engine 469e5c0.

```json
{
  "study": "torch-heat",
  "status": "ok | failed_checks | error",
  "scalars": { "mdot": {"value": 1.2e-5, "unit": "kg/s"} },
  "fields": {
    "T": {
      "region": "nozzle", "unit": "degC",
      "mesh": "fields/T.mesh.bin",
      "times": [0, 0.5, 1.0],
      "range": [20.0, 412.3]
    }
  },
  "checks": [
    {"name": "units", "status": "pass"},
    {"name": "energy_balance", "status": "pass", "detail": "residual 0.4%"},
    {"name": "mesh_convergence", "status": "fail", "detail": "max T changed 9% on refine"}
  ]
}
```

- Field meshes are a little-endian binary blob: header (JSON length + JSON with
  vertex count, triangle count, time steps), then float32 vertex positions,
  uint32 triangle indices, float32 values per vertex per time step. The surface
  mesh only; the UI never needs the volume mesh.
- **A result whose checks failed is still returned, flagged.** The UI draws it
  hatched or red with the failing check visible. Hiding it would hide
  information; showing it unflagged would be lying.
- **An error result may carry data (r80).** When the fields solved but some
  derived outputs could not be evaluated, the result is `status: "error"` with
  `error {kind, where, message}`, the fields and every output that did
  evaluate, and `not_computed: [{name, reason}]` (a reason like "needs Bad,
  which was not computed" for an output that depends on a failed one). A
  client checks `status` before treating a result as complete.
  A failed solve may also keep result keys as diagnostics (r85: a failed
  topology mass search keeps `topology`).

## 6. API (JSON-RPC 2.0 over WebSocket, `ws://127.0.0.1:7878`)

| Method | Purpose |
|---|---|
| `project.new` / `project.open {path}` / `project.save` / `project.get` | lifecycle and full document |
| `param.set {name, value}` | change a parameter, rebuild |
| `feature.add {part, feature}` / `feature.update` / `feature.delete` | history edits |
| `part.add {id, material}` / `part.delete {part, remove_references?}` | parts; a referenced part is refused (section 57.3) |
| `part.set_material {id, material}` | change a part's material; one history entry |
| `region.set {name, part, select}` / `region.list` | named regions |
| `geometry.tessellate {part}` | display mesh for the viewport |
| `geometry.pick {part, face_index}` | what the user clicked, plus region names it belongs to |
| `geometry.measure {...}` | distances, areas, volumes, mass |
| `study.put {study}` / `study.list` / `study.get {id}` | study documents |
| `study.delete {id}` | remove a study and its results from the project |
| `study.validate {id}` | units, symbol resolution, scope; no solving |
| `study.solve {id}` | solve; streams `study.progress` notifications |
| `study.result {id}` | results document |
| `materials.get {id}` / `materials.search {q}` / `materials.put {record}` | materials DB |
| `ui.*` | camera, selection, highlight; forwarded to the UI so agents can show things |

Notifications from engine to clients: `project.changed`, `study.progress`,
`study.done`, `ui.command`.

Errors use JSON-RPC error objects with `data.kind` in
`validation | geometry | solver | not_supported | internal`.

## 7. Materials database

SQLite at `$ANVIL_DATA/materials.db`. One row per (material, property):

| field | example |
|---|---|
| material_id | `brass-c360` |
| kind | `solid`, `fluid`, `species` |
| property | `k` |
| value / unit | `115` / `W/(m*K)` |
| conditions | `{"T": "293 K"}` |
| source | URL or citation |
| added_by | `seed`, `research-agent`, `user` |

Species data (thermo for combustion) comes from Cantera's bundled data files
(e.g. `gri30.yaml`) and is reachable as `species:<name>` without a DB row.

## 8. Agent layer

- `anvil` CLI and an MCP server, both thin clients of the API above.
- `anvil ask "<question>"` runs `claude -p` with the MCP server attached. The
  loop: inspect project, look up materials, write a study, `study.validate`,
  fix, `study.solve`, read checks, fix or report. It never edits results by
  hand.
- The research agent (`anvil research "<material or question>"`) uses
  `claude -p` with web search, writes cited rows to the materials DB, and can
  propose substitute materials or a changed physical model as a study diff for
  the user to accept.

## 9. Wire details (CR-1, accepted 2026-11-23)

Where this section is more specific than sections 3–6, this section wins.

**geometry.tessellate** `{part, upto?}` →
`{part, unit:"m", positions:[x,y,z,...], normals:[...], indices:[...], face_ids:[one int per triangle = face_index], edges:[x,y,z,x,y,z,...] (segment pairs), bbox:[[min],[max]]}`.
Also `regions: {"<region name>": [face_index, ...]}` for every region resolved
on that part (CR-2), so the UI can highlight, select and fit regions without
inverting pick. Flat JSON arrays. SI metres; the UI displays mm. `upto` is a feature id:
geometry as of that feature, without mutating state (history scrubbing).

**geometry.pick** `{part, face_index}` →
`{part, face_index, ref:"e1.top", feature:"e1", surface:"plane|cylinder|cone|sphere|torus|other", area:"…", regions:[...], frame:{origin, x_dir, normal}}`.
`frame` only for planar faces, outward normal. `ref` is a face selector the
engine accepts back as `on` in feature ops; this round-trip is what
push/pull and sketch-on-face rely on, so refs must survive a rebuild where
the face still exists.

**Feature shapes**
- sketch: `{op:"sketch", id?, plane:"XY|YZ|XZ" | <face ref>, shapes:[...]}`,
  shape params in the plane's 2D frame: rect `{type:"rect", c:["x","y"], w, h}`,
  circle `{type:"circle", c:["x","y"], r}`, line `{type:"line", a:[..], b:[..]}`.
  `c` defaults to the origin. Values are unit strings or expressions.
- push/pull: `{op:"extrude", id?, on:<face ref>, distance:"12 mm"}`, negative
  cuts into the part. Sketch extrude stays `{op:"extrude", sketch, distance}`.
- `feature.add {part, feature, after?}` → `{id}` (engine assigns when absent);
  `feature.update {part, id, patch}` (merge); `feature.delete {part, id}`.

**Unconsumed sketches are visible and pullable (CR-7).** `geometry.tessellate`
includes the closed profiles of sketches not yet consumed by an extrude or
revolve as planar faces, with pick ref `<sketch id>.profile[k]` and a frame.
That ref is accepted as `on` in `extrude` (pulling a profile = extruding that
profile). Open sketch wires are included in `edges`. A new field
`sketch_faces: [face_index, ...]` marks them so the UI draws them as flat
translucent regions. Consumed profiles disappear because they became solid.
This is the core sketch → pull loop; without it a fresh sketch is invisible.

**Sketch plane frames (CR-3).** build123d's own conventions, checked
against build123d 0.13.0:

| plane | x_dir | y_dir | normal |
|---|---|---|---|
| XY | (1,0,0) | (0,1,0) | (0,0,1) |
| XZ | (1,0,0) | (0,0,1) | (0,-1,0) |
| YZ | (0,1,0) | (0,0,1) | (1,0,0) |

Local y = normal × x_dir everywhere, including face frames from
`geometry.pick`.

**Per-feature rebuild errors (CR-3).** A feature that fails to rebuild (e.g.
its `on` face vanished after a parameter change) is skipped and the rest of
the part still builds. Features depending on a skipped one may fail in turn.
`geometry.tessellate` returns `errors: {"<feature id>": {kind, message}}` for
the part. A `feature.add`/`feature.update` that fails on the new feature
itself returns a JSON-RPC error and is not applied.

**ui.\*** methods: `ui.camera {position?, target?, up?, fit?}` (fit = part id
or region name), `ui.highlight {regions?, faces?:[{part, face_index}], color?, label?, clear?}`,
`ui.select {regions? | faces?}`, `ui.show_result {study, time?}`. The engine
forwards each as notification `ui.command {command, args}`. The UI sends
`ui.report {selection:[{part, face_index, ref}], camera:{position, target}}`
on change; agents read the last one with `ui.state`.

**Field mesh blob, exact bytes:** uint32 LE `json_len`; JSON
`{vertex_count, triangle_count, time_steps, components: 1|3}` padded with
spaces so `4 + json_len` is a multiple of 4; float32 positions (metres, same
frame as tessellate); uint32 indices; float32 values laid out
`[step][vertex][component]`. Transport: `study.field {id, quantity}` →
`{data_b64}`. Clients never assume a shared filesystem. `components: 3` for
vectors such as displacement; the UI draws magnitude and may warp.

**Notifications:** `project.changed {parts:[ids], reason:"feature|param|part|region|study"}`,
`study.progress {id, fraction, message}`, `study.done {id, status}`.

## 10. Pinned semantics (agent builder questions, 2026-11-23)

- **study.solve replies at start**: `{id, started: true}`. Completion is the
  `study.done {id, status}` notification; data comes from `study.result`.
  Progress streams as `study.progress`. Clients must not hold a request open
  for the length of a solve. A solve never goes silent (r87): while the last
  `study.progress` is older than 45 s, the engine repeats it with the same
  fraction and ", m:ss elapsed" (counted from that message), so a client may
  treat 10 minutes without progress as a dead solve.
  **One solve at a time (r90; Status (r90): shipped in engine 8a395ff and 69cf046).** An engine runs one solve child at a time:
  study solves, what-if solves and field-study sweep points queue in arrival
  order. `study.solve` still replies at once, `{id, started: true,
  queued_behind}`. While queued, `study.progress {fraction 0, "queued behind X,
  m:ss"}` repeats every 45 s, and `study.cancel` stops a queued solve.
  `engine.busy` adds `running {id, seconds}` and `queued [ids]`. Before r87,
  different studies solved concurrently, each budgeting the memory cap as if
  alone; timings and peaks of overlapping solves before r90 are suspect
  (trial2's c20k2: 2x its time, 3.28 GB in a 3.5G scope).
- **study.validate returns a result, not an error**:
  `{id, valid, errors:[{where, kind, message, hint?}], warnings:[...]}`, with
  every problem reported at once. `study.solve` on an invalid study is a
  JSON-RPC error with `data.kind = "validation"` and `data.errors`.
- **Symbol resolution order** (replaces section 4's list): study quantities →
  study parameters → study constants → **project parameters** → material
  properties of the equation's region's part. Study parameters shadow
  project parameters of the same name.
- **Any equation may carry an optional `region`**, including algebraic and
  ode ones; it says which part's material properties its symbols resolve
  against. A constant may also name a property explicitly as
  `materials:<id>#<prop>`.
- **Check status words**: `pass | fail | warn | not_run`. `not_run` is never
  reported or displayed as passed; the agent says "not verified". Results
  `status` is `failed_checks` if any check is `fail`.
- **materials.put** returns `{row_id}`.
- **Result field `times` are seconds** (SI), always; display conversion is the client's job.

## 11. Agent service (`anvil serve`, ws://127.0.0.1:7879)

A separate process from the engine, so the engine never spawns claude or
inherits its failure modes; the agent stays a pure API client. JSON-RPC:

| Method | Purpose |
|---|---|
| `agent.ask {question, project?, model?}` → `{run_id}` | run the study-author loop |
| `agent.research {question, study?}` → `{run_id}` | materials / substitution research |
| `agent.cancel {run_id}` → `{cancelled: bool}` | stop a run |
| `agent.runs` → `[{run_id, kind, question, state, rejected?}]` | list runs and their state |
| `agent.reject {run_id, id}` → `{ok}` | record that the user rejected proposal `id` (log only) |
| `agent.sweep {study, params, outputs?}` → `{run_id}` | one-at-a-time sensitivity sweep (below) |

Notifications go only to the connection that started the run:
`agent.progress {run_id, event}` with `event.type` one of
`init {model, mcp_servers}`, `text {text}`, `tool_call {id, tool, input}`,
`tool_result {id, tool, is_error, output}`, `source_audit {rows, unverified}`
(research only), `error {message}`; and `agent.done {run_id, final}`.

`final` is `{type: "final", text, is_error, num_turns, duration_ms, proposals}`
or `{type: "error", message}` (claude failed, or the run was cancelled).
Research runs add `research: {rows, not_found}` and `source_audit`.

**Proposals** are changes to the user's model that the agent did not make.
The agent layer validates them and assigns the ids; a malformed one is
dropped and reported as an `error` progress event, never shown. Each is
`{id: "p1", title, why, kind, ...}`:

| kind | fields | accept means |
|---|---|---|
| `calls` | `calls: [{method, params}]`, method names as in section 6 | run the calls in order, stop at the first error |
| `study_patch` | `study, patch: [RFC 6902 ops], sources?: [url]` | `study.get` → apply the patch to the `study` document → `study.put` → `study.validate`, show the result |
| `research` | `question` | `agent.research {question}` |

Rejecting is doing nothing; `agent.reject` only logs it. Patch paths are
relative to the study document itself, not to the `{study}` reply. The CLI
applies a patch with `anvil study patch ID FILE`. `final.text` ends with
rendered `PROPOSAL p1: ...` lines for terminals; clients must use
`proposals`, not parse the text.

**Sweeps** (`agent.sweep`, CLI `anvil sweep`, MCP `study_sweep`). `params`
is a list of `"NAME=low:high[:n]"` (n ≥ 2, default 2; bare numbers take the
current value's unit) naming the study's own parameters or constants;
project parameters are refused because changing one rebuilds the shared
geometry. `outputs` are scalar names or `"max(FIELD)"`; default all.
- The study is copied into scratch ids `<study>~sweep-<k>`, which are always
  deleted afterwards. The user's study is never modified.
- Variant 0 is the baseline; every other variant changes exactly one input
  (one-at-a-time). It is **not a joint range**: combined extremes are not
  explored, and each summary `text` says so ("one-at-a-time, combined
  extremes not explored") so a min–max is never read as a worst case.
- Progress: `agent.progress {run_id, event: {type: "sweep_point", k, param
  (null = baseline), value, status, failed_checks, outputs: {name: {value,
  unit}}}}`. Variants whose checks fail are reported with `failed_checks`,
  not dropped.
- Done: `agent.done {run_id, final: {type: "sweep", study, params: [{name,
  baseline, values}], points, summary: [{output, unit, baseline, min, max,
  swing_by_param, dominant, text}]}}`, or `{type: "error", message}`.


## 12. Engine extensions adopted (from the engine builder, 2026-11-23)

- Quantity `"shape": "scalar" | "vector"` (default scalar).
- Study `"solver": {"mesh_size", "order", "theta", "refine"}`, all optional (`refine`: section 23.7); the engine
  picks defaults and reports what it used in the result.
- Boundary `type`: `dirichlet | flux | natural`, with aliases `value`/`fixed`
  → dirichlet, `neumann`/`traction`/`robin` → flux, `insulated` → natural; `foundation` (r105, section 39.2) is a
  flux built from a wearer export; `strap` (r106, section 39.3) is a tension-only strap around a wearer limb.
  Boundary expressions may use `n` (outward unit normal). Dirichlet BCs may
  constrain only some components: `"components": ["x", "z"]`.
- **Flux sign and units.** A `flux` condition gives n·(|a| F) for the
  equation's single `a*div(F)` term, i.e. the rate INTO the body per unit
  area. `rho*cp*dt(T) = div(k*grad(T))` and `rho*cp*dt(T) = k*laplacian(T)`
  take the same flux `h*(T_inf - T)` in W/m². Which side of `=` the div term
  sits on does not change the sign.
- **Engine restarts restore state.** The engine autosaves the open project
  (document + studies + results) and reopens it on start, so a restart
  never drops a user's unsaved model.
- Scalar results may carry `"series": {times, values}` (times in seconds).
- **Region refs name the feature that made the face.** A region whose
  selector resolves to no faces after a rebuild (e.g. `faces_of:e1.top`
  after a push/pull consumed that face) is reported as empty in
  `region.list` and in `geometry.tessellate.errors`. A study whose equation
  or boundary condition uses an empty region **fails `study.validate`** with
  the region named. A boundary condition must never silently vanish.

## 13. Reply shapes (pinned from the engine, 2026-11-23)

| Method | Reply |
|---|---|
| `project.get` / `project.new` / `project.open` | `{document, path: str\|null, stale_studies: [id], revision: int}`; `document.studies` is a list of ids |
| `project.save {path?}` | `{path}` |
| `param.set` | `{ok: true, stale_studies}` |
| `feature.add/update/delete`, `part.add/delete` | `{id}` |
| `region.list` | `{regions: [{name, part, select, faces: [int], error?}]}` |
| `region.set` | `{name, faces}` |
| `study.list` | `{studies: [{id, question, stale, has_result, status}]}` |
| `study.get {id}` | `{study}` |
| `study.result {id}` | section 5 document plus `stale`, `warnings`, `solve_seconds`; `fields[q]` also has `components, elements, dofs, viz` |
| `study.delete` | `{id, deleted: true}`; refused while that study is solving |
| `materials.search` | `{results: [{id, kind, name, properties\|source}]}` |

**Persistence.** Every mutating call autosaves document, studies, results and
field blobs to `$ANVIL_DATA/session/session.json`; the engine restores it on
start unless `--project` is given. The user's own `*.anvil.json` is written
only by `project.save`.

**Sketch profiles in tessellate** come after the solid's faces;
`geometry.pick` on one returns `sketch: true`. Pulling one profile consumes
only that profile.

## 14. Check semantics (pinned 2026-11-23, from the analytic test campaign)

- **energy_balance / force_balance** are graded on the consistent reaction
  flux (residual at constrained dofs). The gradient-recovered boundary flux
  is reported as `flux_gap` and can only `warn`. Reason: grading on recovered
  gradients failed accurate results. A semi-infinite step solve read 7.7%
  "imbalance" while the field matched the analytic solution to 0.08%.
- **mesh_convergence** genuinely refines (gmsh MeshSizeFactor; the nozzle
  went from 24k to 81k tets) and compares the requested outputs. It fails
  on real under-resolution, e.g. linear tets locking in bending (33% change),
  and on sharp fronts from step changes.
- **Vector fields default to P2** elements. P1 tets lock in bending: a
  10×10×100 mm cantilever was 46.6% too stiff on P1 and 0.88% off on P2
  (vs Timoshenko).

## 15. Sections, history, dirty state (CR-8, accepted 2026-11-23)

**study.section** `{id, quantity, plane:{origin, normal} (metres), time_index?}`
→ `{data_b64}`, using the same blob layout as `study.field`: the triangles where
the plane cuts the volume mesh, with values interpolated onto them, for all
time steps or the one requested. The UI calls it when the user releases the
section plane and clips the surface mesh locally in between. Probing is
client-side interpolation of a blob; there is no probe method.

**Engine-side undo/redo.** The engine is the only state holder, and agents
edit the same project, so client-side inverse ops would break as soon as an
agent edits between a user's edit and its undo.
- Every mutating call records the document (and studies) before and after
  as one history entry, labelled by method.
- `history.undo` / `history.redo` → `{revision, label}`;
  `history.list` → `{entries:[{revision, label, source}], cursor}`. A
  mutation after an undo drops the redo tail.
- `engine.hello {client: "ui" | "agent" | "cli" | <name>}`, sent once per
  connection, sets `source`, so the UI can show "Undo: Pull 20 mm" and tell
  an agent's edit from the user's.
- Results stay attached to the revision they were solved at; stale marking
  as before.

**Dirty state.** `project.get` adds `saved_revision`: the revision at the
last `project.save`/`open`, or null if never saved. Dirty means
`revision != saved_revision`. `project.changed` carries `revision`.

## 16. Multi-part domains, coupling, nonlinear terms, chemistry (CR-9, accepted 2026-11-23)

**Multi-part domains.** An equation's `region` and a field's `region` may be
a list of parts, e.g. `"region": ["nozzle", "body"]`.
- Material symbols resolve per part, so coefficients are piecewise. A
  symbol missing on any of the parts fails `validate` and names that part.
- The engine meshes the parts conformally. Touching faces become internal
  interfaces with **perfect contact by default**: u and the flux are
  continuous.
- Boundary conditions apply to external faces only. A boundary condition
  on an interface face is a `validate` error.
- Parts that do not touch are separate components of the same PDE.

Optional study list `interfaces`:

```json
"interfaces": [{"equation": "heat", "between": ["nozzle.base", "body.top"],
                "type": "contact", "expr": "h_c*(T_other - T)"}]
```

`expr` is the flux **into this side**, with the same convention as a flux
boundary condition (section 12). `T` is this side's value and `T_other` is
the other side's (in general `<field>_other`). A gap with no conduction is
contact with `h_c = 0`; there is no separate type.

**Elastic contact on interfaces (r84, written from the engine's INTERFACES_DOC, f8/contact 43fc7a9; unchanged at 2480edd).**
The same `interfaces` list couples a vector elasticity field across two touching parts. `u` is
this side's displacement, `u_other` the other side's, `n` this side's outward normal; `delta` is
the interference (0 when the parts just touch). `engine.study_kinds` carries this text as its
`interfaces` key (`anvil study kinds` prints it).

Status (r84): shipped in engine 2480edd (f8/contact: the one-sided form, the shrink-fit example
with its Lame check, and this text in engine.study_kinds; the bilateral form already solved from
9b5a8c1) and agent (anvil study kinds prints it).

| Form | `expr` | Meaning |
|---|---|---|
| bilateral | `kn*(dot(u_other - u, n) - delta)*n` | elastic contact that never separates (a normal spring) |
| one-sided | `kn*min(dot(u_other - u, n) - delta, 0)*n` | elastic contact that may separate: the spring acts only where the faces press; solved by an active set (passes until no interface facet changes state; `resources.per_equation[].contact` lists the passes) |

- **kn** is a penalty stiffness: about 100 x E/h (E the softer part's modulus, h the mesh size;
  steel at 2.5 mm: 1e16 Pa/m). It leaves a spurious interpenetration of pressure/kn; larger kn
  makes that smaller but the system stiffer, and the iterative solver (AMG-CG) may stall: give the
  budget room for the direct solve, or lower kn.
- **Sign.** "- delta" is the right sign: "+ delta" mirrors the answer (a shrunk hub grows).
- **Sign check (bilateral).** An output `sn_max = max(dot(dot(SIGMA, n), n), a.face)` on an
  algebraic equation WITH `"region": "a"`. sn_max <= 0: compression everywhere, the result holds.
  sn_max > 0: the spring is holding faces together where real parts would open; use the one-sided
  form.
- **Support (one-sided).** When the contact opens fully, a part held only by it moves freely: the
  solve stops, naming the part. Give it a support (a dirichlet condition) or a weak foundation,
  a term `- k0*u` in the equation with k0 about 1e-5 x E/L^2.
- **Limitations.**
  - The active set may not settle on large stiff contacts (trial C40, kn = 100 E/h: cycling among
    15-30 of 334 facets after 40 passes); the solve then refuses ("the contact set did not settle
    in 40 passes") rather than report a result.
  - Stiff kn can stall AMG-CG (C40: 1.49e-7 after 501 iterations against 1e-7 accepted); under
    solver method auto it falls back to a direct solve where that fits the memory budget.
- **Example.** examples/shrink-fit: studies/shrink-fit.json (bilateral, against Lame) and
  studies/shrink-fit-spin.json (one-sided, lift-off under spin, against the exact solution).

**Coupling between equations.** A field solved by one equation may appear in
another equation. There is no new grammar for this.
- The engine orders the solves by dependency and solves them in sequence.
- Which field a PDE solves for is found by matching, as for algebraic
  equations. An optional `"solve_for": "<field>"` on the equation resolves
  ambiguity.
- Results carry `"order": [equation ids in solve order]`.
- A steady PDE fed by a transient field is solved quasi-statically at every
  saved time of that field.
- A two-way loop is `not_supported` until Picard iteration lands.

**Nonlinear terms.** Terms nonlinear in the unknown are solved by Newton,
with the symbolic Jacobian of the residual with respect to u and grad u.
Examples are `k(T)` inside `div`, `T**4` in a flux condition, and
`exp(-Ea/(R*T))` sources.
- Optional solver options: `"solver": {"newton": {"tol": 1e-8, "max_iter": 30}}`.
- Non-convergence is an error of kind `solver` carrying the residual
  history. It is never a silent result.

**Definitions.** Optional study list
`"definitions": [{"name": "eps", "expr": "sym_grad(u)"}, {"name": "sigma", "expr": "lam*tr(eps)*I + 2*mu*eps"}]`.
- Named sub-expressions are inlined before checking. They may not recurse,
  and a definition may use earlier ones.
- They are part of the study the UI shows; the app displays them.

**Rigid-body boundary type.** `"type": "rigid"` on a vector-field
equation, with no `on` and no `expr`, removes the rigid-body modes of a body
that has no dirichlet support. It does this without adding stress.

**Measures and means.**
- `area(region)`, `volume(part)` and `length(region)` (r12) are exact
  B-rep values.
- `integral(f, region)` runs over the mesh. The two therefore differ by
  the discretisation: a meshed circle is a polygon.
- `mean(f, region)` = `integral(f, region) / integral(1, region)` on the
  same mesh. Use it for averages.
- `integral()` of an expression with no field (e.g. `integral(1, region)`)
  is supported. It is the mesh measure.

**Chemistry.** Cantera is a data and kinetics library, like the materials
database, not a domain module.
- Quantity kind `mixture`:

  ```json
  {"name": "gas", "kind": "mixture", "mechanism": "gri30.yaml",
   "composition": "C3H8:1, O2:5, N2:18.8", "basis": "mole",
   "T": "298.15 K", "p": "1 atm"}
  ```

  `basis` is `mole` (the default) or `mass`. `T`, `p` and composition
  amounts may be expressions over parameters.
- An unknown species, or a name that is ambiguous across the mechanism's
  species, fails `validate` and lists the candidates.
- Equilibrium is available as expression functions: `equilibrium_T(gas, HP)`,
  `equilibrium_X(gas, HP, CO2)`, also for `TP`, `UV` and `SP`. For example,
  `T_ad = equilibrium_T(gas, HP)` is an ordinary algebraic equation.
- Kinetics use a new equation kind `reactor`:
  `{"id": "burn", "kind": "reactor", "mixture": "gas", "model": "const_pressure" | "const_volume"}`.
  It integrates the mechanism's species ODEs over the study time and
  exposes the series `gas.T`, `gas.p` and `gas.X_<species>`, which other
  equations may use like any scalar series.
- Results name the mechanism file and the Cantera version.
- v1 accepts Cantera's bundled mechanisms only.

## 17. Condition-dependent material properties (2026-11-23)

A property may have several rows that differ in `conditions` (emissivity by
surface finish, k by temperature).
- `materials.get {id, all_rows?: true}`: with `all_rows`,
  `properties[name]` is a list of `{row_id, value, unit, conditions, source, added_by}`.
  Without it, the reply is unchanged (one row per property) for
  compatibility.
- Symbol resolution never picks among several rows silently. If a
  resolved property has more than one row, `study.validate` returns a
  warning naming the row it used and listing the others.
- A study selects a row explicitly with a constant sourced as
  `materials:<id>#<prop>@<row_id>`.
- The default row is the one whose conditions best match the study's
  stated conditions, if it has any; otherwise the newest non-`seed` row
  (researched or user-entered), otherwise the newest `seed` row. The
  resolved symbol's source records `@row_id`.
- Stated conditions: an optional study-level
  `"conditions": {"T": "500 K", "finish": "oxidised"}`. The row matching more
  keys wins. Numeric conditions compare as quantities, nearest wins; strings
  match case-insensitively. Ties fall back as above.

## 18. Edges, revolve axes, boolean tools, cross-part measure (CR-10, 2026-11-23)

**Edges.**
- `geometry.tessellate` adds `edge_ids: [one int per edge segment]`, which
  indexes into the part's edge list in the order the segments are emitted.
- `geometry.pick_edge {part, edge_index}` →
  `{part, edge_index, ref, curve: "line|circle|other", length, faces: [faceRefA, faceRefB], line?: {origin, dir}, circle?: {center, normal, radius}}`.
- **Finding edges on any part (r96).** Status (r96): shipped in engine f26a87c. trial2 could not find an edge on a lofted
  part (curve "other", no position, no edge list).
  - `pick_edge` adds, for every curve: `start, end, midpoint, bbox [x0,y0,z0,x1,y1,z1], length_m` (m, part
    frame); `curve` names `ellipse`, `bspline` and `bezier` too.
  - `geometry.edges {part}` → `{part, edges: [{index, ref, faces, curve, length_m, midpoint}]}`, every edge in
    pick_edge's index order (the same as `tessellate.edge_ids`), in one call.
  - `geometry.edge_near {part, point: [x,y,z] m, n: 5, face?: ref}` → `{part, edges: [...]}`: the n nearest
    edges, nearest first, each with `distance_m` and pick_edge's core fields; with `face`, only edges bordering it.
  - `geometry.faces`: a B-spline, Bezier or unclassified face reports `type: bspline|bezier|other` with
    `centroid, normal` (outward, at the centroid) and `bbox`, beside its area.
- **Skipped fillet edges on the built part (r96).** Status (r96): shipped in engine f26a87c. A `fillet_skipped` warning
  carries `skipped_edge_indices`: each skipped edge's index on the BUILT body (pick_edge / tessellate.edge_ids),
  matched by identity, else as the longest built edge lying on it (a neighbouring fillet trims it); `null` when
  none matches, never a guess, with `unmatched_edges` counting them and the message saying so. The names in
  `skipped_edges` are taken before the fillet and may not exist on the built part.
- **Stable edge ref**: `edge:<faceRefA>&<faceRefB>`, with the two refs sorted.
  - If the two faces share more than one edge, append `[k]` in a
    deterministic order: by edge midpoint, x then y then z.
  - A seam edge, with only one face, is `edge:<faceRef>#seam`.
  - An edge ref survives a rebuild exactly as long as both faces do, the
    same rule as face refs.
  - Edge refs are accepted in `fillet`/`chamfer` `edges: [...]`.
- **Sliver faces and mesh quality (r95).** Status (r95): shipped in engine f26a87c. A face under 0.001 mm2 is a part
  warning (`_slivers`, the refs and areas). It is exact geometry, usually a feature tangent to another face, and the
  engine does not move faces to remove it. A solve whose mesh's worst element is under quality 1e-3 (6 sqrt(2) V /
  l_max^3, 1 = regular) warns with the face it is next to, and names the sliver faces when they are within three
  element sizes.

**Fillets on cast parts (r94).** Status (r94): shipped in engine 695b044.
- An edge ref resolves with its two face refs in either order (`edge:e4.side.0&e2.top` and `edge:e2.top&e4.side.0`
  are the same edge); the name stays sorted.
- A `fillet` that fails names its failing edges: each selected edge is tried alone and those that fail are listed by
  ref, or the message says they fail only together (the fillets meet at corners).
- `skip_failing: true` (default false) fillets the edges that take `r` and skips the rest. The skipped edges become a
  warning on the part (`geometry.tessellate` `warnings`), and every study that uses the part warns at validate:
  "part P: f: fillet r 3 mm applied to 2 of 10 edges; 8 skipped: ...". A partial casting-fillet set is never silent.
- A drafted extrusion of straight edges has PLANAR side faces (they were B-spline, which OCC's fillet could not
  blend: trial2's cast sole failed at any radius). Arc sides stay curved. Volume is unchanged (to 1e-6); named face
  and edge refs are unchanged. Positional `face:N` / `edge:N` refs may point at different faces on drafted parts:
  positional refs are valid for the current build only (any boolean can reorder faces), and validate warns when a
  study uses one on a drafted part, naming the named ref.
- Limits: a fillet that must end against an adjacent unfilleted corner (a T-junction) can still fail; `skip_failing`
  then lists it. `max_fillet` is not exposed (a per-edge bisection, too slow for `all` on a large part).

**Revolve axis.** It may also be `"<sketch id>.line[k]"`, a line shape of
that sketch, which then becomes construction geometry and leaves the
profile. It may also be an edge ref. Both keep the axis parametric.

**Boolean tools.** A part used as a boolean tool reports
`consumed_by: "<part>#<feature id>"` in `geometry.tessellate` and in
`project.get` per part. The UI ghosts or hides it. The tool part keeps its
own history and stays editable; editing it rebuilds the target.

**Part build order.**
- Parts build in dependency order (boolean tools and cross-part refs
  first), not document order.
- A dependency cycle is a `geometry` error naming the parts.
- `project.changed.parts` lists every part whose geometry or
  `consumed_by` changed, including tool parts.

**Cross-part measure.**
`geometry.measure {a: {part, face?|edge?}, b: {part, face?|edge?}}` →
`{distance, points: [pa, pb], angle?}`. `distance` is the minimum distance
and `points` are the two closest points. `angle` is between plane normals or
line directions, when defined. Single-part measures are unchanged.

## 19. flux() (CR-11, 2026-11-23)

`flux(<field>, region)` is the consistent normal flux INTO the body through a
face region, using the section 12 convention. Its unit is the flux dimension
times area.

| Face type | flux() is |
|---|---|
| Dirichlet | the reaction (residual at the fixed dofs) |
| Flux-BC | the integral of the BC expression |
| Interface | the interface term |
| No condition | 0 |

It works for vector fields (the force on a face, e.g. a clamp reaction) and
per time step for transients.

**Use it rather than integrating a gradient.** On a P1 k(T) slab, the
gradient integral over a dirichlet face was 1.3% off, while flux() was exact
to print precision. Getting the same from P2 costs about 4x the solve time.
`validate` warns when a study integrates `dot(grad(f), n)` over a dirichlet
region and suggests flux(). The default stays P1 for scalars and P2 for
vectors. Measured on the torch, P2 cost 4.2x the time and moved T_max by
0.004 K.

## 20. Live previews (CR-12, 2026-11-23)

`feature.preview {part, feature, after?, replace?}` returns the same reply
as `geometry.tessellate` for that part, computed as if `feature` were
inserted after `after` (default: the end). With `replace: "<feature id>"`,
it is computed as if that feature's fields were replaced by `feature`.

- **Nothing is committed**: no document change, no history entry, no
  `project.changed`, no autosave, and the revision is unchanged.
- A feature that would fail returns the same JSON-RPC error `feature.add`
  would, so the UI can say "radius too large" before Apply.
- Face and edge refs in the reply are exactly what `feature.add` would
  produce.
- **It previews this part only.** Parts that depend on it (boolean
  targets, section 18) are not rebuilt. A preview is not the assembly.
- **Cost**: one rebuild of one part per call. Previews must not wait
  behind a running solve. The engine serves them on a separate path or
  returns a `busy` error the client can retry. Clients keep at most one
  preview in flight and debounce (~120 ms).

## 21. Declared ranges on estimates (CR-ba-4, 2026-11-23)

Study constants and study parameters may carry `"range": [low, high]`,
given as unit strings with the value's dimension. A value with a range is a
**labelled estimate**.
- `validate` checks that both bounds parse with the value's dimension,
  and warns if the value lies outside them. Solving ignores the range.
- `agent.sweep` accepts a bare `NAME` and uses its declared range. A name
  with no range is refused; the agent never invents one.
- The app offers a one-click sweep over exactly the declared estimates.
- The ask agent puts a range on every assumed constant. Research proposals
  may tighten ranges, citing sources.

## 22. Evaluation times and partial-domain fields (CR-13, 2026-11-23)

**`"at"` on a steady equation fed by a transient field.**
`"at": ["60 s", ...]` names the times at which the steady equation is solved.
- The default is the final time only. `"at": "all"` opts in to every
  saved time.
- A time that is not on the saved grid gets the field interpolated
  linearly between the two nearest steps. The result's field `times` are
  exactly the requested times.
- Reason: solving quasi-static stress at all 121 steps of a torch run
  peaked at over 5 GiB and was not what anyone asked for.

**Fields on part of a shared mesh.** Coupled equations solve on the union
mesh of their parts. A solved field used over parts where it was not solved
reads as zero there, e.g. the die's electric potential feeding heat over
die + pad + heatsink. Because that zero is silent physics, `validate`
**warns** and names the parts where the field is taken as zero.

## 23. Bogdan's modelling and memory requests (2026-11-23)

Source: his message of 2026-11-23 18:08. Each item is his ask, turned into a
contract.

### 23.1 Memory budget (engine; top priority)

On a large solve his RAM went from 2 GB in use to 16 GB plus swap. The cause
is direct sparse factorisation (`spsolve`/`splu`) on 3D meshes. Rules:
- **Budget.** The engine has a memory budget: `ANVIL_MEM_BUDGET`, defaulting
  to 40% of physical RAM. `engine.info` reports it.
- **Estimate before solving.** Before each linear solve the engine
  estimates peak memory from dofs and method. If the estimate is over
  budget, it switches to an iterative method (CG/GMRES with algebraic
  multigrid, pyamg). If that is still over budget, it fails with kind
  `budget`, naming the estimate, the budget, and the mesh size that would
  fit. It never just runs.
- **Hard cap.** Solves run in a child process with `RLIMIT_AS` set to the
  budget, so a runaway is killed, not the box. A killed solve is an error
  of kind `budget`.
- **Reported.** Results carry `resources: {peak_rss, method, dofs, elements, wall_s}`.
- The iterative tolerance is reported. `mesh_convergence` and the balance
  checks still apply.

**Additions (r91).** Status (r91): shipped in engine 581ba0b, 9e1ae7a, cfaaab2, d9cdab0, affe8ae and 0c99d57.
- **A stalled solve may try the direct solve beyond its estimate.** When an iterative solve stalls under
  `solver.method` auto, the direct fallback runs where its estimate fits the memory left. Inside a solve child
  (where `RLIMIT_AS` is set) it is also TRIED when the estimate is at most 4x what is left: the estimate runs high
  on thin and organic parts (a topology verification: 2.60 GiB estimated, 0.69 GiB real fill). An overrun
  fails inside the child as "a direct solve was tried beyond its estimate ... and hit the memory cap", never as
  a cgroup OOM kill. `resources.per_equation[].direct_fill {lu_nnz, lu_bytes, estimate_bytes,
  tried_beyond_estimate}` records the measured fill. In-process solves never try beyond the estimate.
- **The budget counts a solve once.** An in-process solve's "server" part is the process at the solve's start.
- **Large operators assemble in element chunks** (above 4,000 elements per sub-domain), and topology's
  iterations reuse a fixed sparsity pattern. Same results to roundoff, less memory at set-up.
- **Topology has its own per-element memory rate** (80 kB on P2 vector, measured 72 on the scaled-AMG path);
  the post-mesh gate uses it too. Validate's figure is an upper-bound estimate, not a promise.
- **Verification failures say exactly why**: mesh failed / solve refused (its budget line) / solve did not
  converge (its residual) / error. `topology.verified.budget {released_before_bytes, text}` says what the
  verification ran under, after the optimiser's freed memory is returned.

**Addition (r92).** Status (r92): shipped in engine 62943fa. The post-mesh memory gate runs a solve whose estimate is
over the budget by at most 1.5x under the memory cap, inside a solve child (RLIMIT_AS set): the estimate is an upper
bound (trial2's 4 mm half-sole: 2.79 GiB estimated, 2.28 measured, refused at 2.78 GiB of room). A real overrun is a
clean "hit the memory cap" error in the child. Progress says "running under the memory cap", and
`resources.per_equation[].memory_gate {estimate_bytes, budget_bytes, decision}` records it; the measured peak is
study-level, `resources.peak_rss` (anvil-ba). Beyond 1.5x, or in-process, it is refused as before, with the honest estimate.

**Addition (r93).** Status (r93): shipped in engine 71640ef and ea02c2d. The r92 rule also covers the solver's own iterative-path
check: an AMG estimate within 1.5x of the memory left runs under the memory cap in a solve child
(`per_equation[].solver_memory_gate`); before, "N GiB iterative ... over the M GiB left" was refused at 1.30x. That
refusal now names the budget's real make-up, not "ANVIL_MEM_BUDGET". The pre-mesh gate refuses only above 2.0x the
budget (was 1.5x): its element count is a volume estimate 1.3-1.4x high, and the post-mesh gate re-checks on the
real count (trial2's 4 mm half-sole: 49,531 estimated, 36,735 meshed).

- **Iterative elastic and topology solves correct the rigid-body modes exactly (r95).** Status (r95): shipped in engine f26a87c.
  Where the rigid-body modes are given (vector elasticity, symmetric), CG is preconditioned by the AMG V-cycle
  plus an exact correction on those six modes (Q = B (B'AB)^-1 B', in the symmetric balancing form). A body held
  only by soft (Robin/spring) supports stalled or diverged without it (a slab: elastic 3.0e-4 after 501 iterations,
  topology 5.5e12 x its start; with it, 7.4e-8 and 172-199 iterations); a fixed support is unchanged. A topology
  CG whose residual grows 1e3 x its start stops at once: in a solve child it retries direct when that fits under
  the cap; otherwise the error names the soft supports and why direct was not run, and the result keeps the CG log
  (`topology[].linear_solver.cg_failures`).
- **The elastic CG runs to a ceiling of 3000 iterations and stops early only for a reason (r100).** Status (r100):
  shipped in engine with this entry (branch f8/iter-cap; the main sha is in the landing report).
  - trial2's cuff verification (84,630 dofs, an elastic foundation) was refused at the old 500-iteration cap with a
    residual of 1.70, and reached 1.2e-7 at 1288 iterations (74 s) when given room. Before converging it first
    climbed to 96x its start.
  - CG stops early when DIVERGING (the residual is 1e6 x its start) or STALLED (the residual is not 10x below the
    highest value of its last 500 iterations). The stall is measured against the window's peak, not 500 iterations
    ago, so a climb-then-converge like the cuff's is not cut off.
  - CG's tolerance is in the preconditioned norm; when it is met but the true residual is still above the accepted
    1e-7, CG restarts from where it stopped (at most 3 times) within the same ceiling.
  - A failure says which: "stopped at the 3000-iteration ceiling while still converging (residual R, down from a
    peak of P)", "stalled: the residual stayed at R without falling 10x in 500 iterations", or "diverging: the
    residual rose to P, Nx its start". The direct fallback and the budget line are unchanged.
  - Every solve's trend is reported, not only failures: `resources.per_equation[].iteration_trend {iterations,
    start, peak, final, stop: converged | cap | stalled | diverging, restarts?}` (the longest solve) and
    `iterations_total`.
  - Not changed: GMRES (non-symmetric systems) keeps its 500 cap; topology keeps its own 3000-iteration path.
  - A restart stops as soon as the true residual reaches the acceptance, and an accepted answer is never labelled
    `stalled` (r101; trial2's cuff ran 1626 iterations to 6.9e-8 labelled "stalled", where 1288 were enough).
### 23.2 Requirements and locks (agent constraints)

Project-level `requirements`:
`[{id, text, expr?, kind: "geometry" | "performance", hard: true | false}]`.
- `expr` is a comparison in study grammar, e.g. `mass(body) <= 100 g`,
  `max(T, nozzle) <= 200 degC`, `length(nozzle.bore) >= 25 mm`.
- **Geometry** requirements are evaluated on every rebuild.
  **Performance** requirements are evaluated after every solve of a study
  whose quantities they use.
- Results appear as checks named `req:<id>`. A hard failure makes the
  result status `failed_checks`.
- A requirement with no `expr` is guidance only: shown to the agent, never
  checked.
- New methods: `requirements.list/put/delete`; `requirements.eval` returns
  the current status of every requirement.

Project-level `locks`: `[{target: "part:<id>" | "feature:<part>#<id>" | "param:<name>", by: "user"}]`.
- A mutating call from a connection whose `engine.hello` client is `agent`
  that would change a locked target fails with kind `locked`.
- The agent layer also refuses, in its own validation, any proposal that
  would change a locked target or break a hard requirement.

**Methods (CR-16).**

| Method | Reply / behaviour |
|---|---|
| `requirements.put {requirement: {id, text, expr?, kind, hard}}` | upserts by id |
| `requirements.list` | `{requirements}` |
| `requirements.delete {id}` | removes the requirement |
| `requirements.eval` | `{status: [{id, status: pass\|fail\|warn\|not_run\|guidance, value?, detail?}]}`; `guidance` means the requirement has no `expr` |
| `locks.set {target, locked: bool}` | `{locks}` |
| `locks.list` | `{locks}` |

- A connection is an agent connection if its `engine.hello` client is
  `agent`. A connection that never sent hello is treated as `ui`.
- The user applying a proposal is the user's own edit, so it is not
  blocked by locks. The card warns before Apply. The agent layer must not
  emit such proposals in the first place.

### 23.3 Annotations (draw to show the agent)

`ui.annotations` (UI → engine, stored in the session, not the document):
`[{id, kind: "circle" | "arrow" | "stroke" | "pin", points: [[x,y,z]...] (metres, on surfaces), faces: [{part, ref}], note?}]`.
- Methods: `annotations.set {items}`, `annotations.list`, `annotations.clear`.
- `agent.ask` includes the current annotations, and `agent.ask {…, snapshot: true}`
  attaches a PNG of the viewport with the annotations drawn. The UI renders
  it and the engine stores it.
- The MCP server exposes them as `annotations_list` and `view_snapshot`
  (image content).

**Snapshot transport (CR-15).**
- `annotations.set {items, snapshot?: "<base64 PNG>"}` stores the marks and,
  optionally, the viewport PNG rendered from the same canvas with the marks
  drawn. The PNG is cropped to the uncovered viewport.
- `annotations.list` → `{items, snapshot: {mime: "image/png", data_b64, width, height} | null}`.
- A snapshot over 2 MB is refused with kind `validation`.
- The MCP tool `view_snapshot` returns it as image content.
- `agent.ask {snapshot: true}` means "use the stored snapshot". The agent
  service does not render.

### 23.4 More extrusion and solid ops (engine + UI)

- `extrude` gains:
  - `direction: "one" | "both" | "symmetric"`, with `distance2` for `both`
  - `until: <face ref>` (up to a face)
  - `through_all: true`
  - `draft: "<angle>"`
  - `mode: "add" | "cut" | "new_part"`
- `mode: "cut"` with a positive `distance` cuts that depth INTO the
  material, against the face's outward normal. A negative distance on a cut
  is a validation error, so it is never ambiguous.
- `until` may name a face of the same part (`<ref>`) or of another part
  (`{part, ref}`). Extruding up to another part's face makes that part a
  build dependency (section 18, build order).
- New ops:
  - `sweep {profile, path}`: profile is a sketch profile ref, path a sketch
    wire or edge refs
  - `loft {profiles: [refs], ruled?}`
- Each is previewable (section 20), and its faces get stable refs in the
  section 3 / 18 style.

### 23.6 Display colours (CR-14)

- `part.set_color {id, color: "#rrggbb" | null}` sets or clears a part's
  display colour. It is undoable, like `part.set_material`.
- `project.get` parts carry `color` when it is set. Solving ignores it.
- Colours live in the document, so they travel with the project. They are
  not per-machine.

### 23.5 Agent model

`claude -p` runs with an explicit model. The default is `claude-opus-5-5`,
overridable by `ANVIL_CLAUDE_MODEL` or `--model`. Every run and eval report
records the model the `init` event reports. Earlier measurements used
`claude-fable-5-2`, the unpinned default, and must be re-baselined.

### 23.7 Local mesh refinement (r89)

Status (r89): shipped in engine with this entry (branch f8/refine; the main sha is in the landing report).

- **`solver.refine`: a list of bands, each `{near, size, within}`.**
  - `near`: the faces the band follows, one or a list of: a region name, a part name (every face of that part),
    or `{part, select}` with a face selector. Topology users name their keep and load/support faces.
  - `size`: the element size in the band. `within`: the band's thickness from those faces.
  - Elements within `within` of the faces are about `size`; from `within` to 2 x `within` the size grows
    linearly to `mesh_size`; beyond that, `mesh_size`. Where bands overlap the smallest size wins.
  - How: a gmsh Distance -> Threshold field per band on the gmsh surfaces of its faces, combined by Min as the
    background field. A gmsh surface belongs to a face when points sampled inside it (a 7 x 7 parametric grid,
    kept where gmsh says inside) lie on that face, so a face split by a multi-part fragment is found too, and an
    annulus is not lost to its centre of mass. The Distance field samples each surface finely enough for the
    band's size (up to 400 points per direction).
  - `mesh_convergence`'s refine factor scales every size, bands included (gmsh's MeshSizeFactor).
- **validate.**
  - Errors: a `near` that names no face or an empty region; `size` or `within` not a positive length; a band
    with other keys; `refine` not a list.
  - Warnings: `size` at or above `mesh_size` ("it refines nothing"); a band covering more than half of its
    parts' VOLUME ("the band near X covers 74 % of P by volume: close to refining it all"). Volume, not surface
    share, because volume drives the element count (anvil-ba, manager-18).
  - The element and memory estimate includes the bands: each band's volume (face area x `within`, plus its
    spill past the face set's outer edges: per unit edge length, (90 + beta)/360 of a disc of radius `within`,
    where beta is how far the neighbouring face rises above the band face, so a convex 90 deg edge spills nothing,
    a flat continuation a quarter disc and a concave 90 deg edge half a disc) at `size`,
    its transition (the next `within`) at the mean of `size` and `mesh_size`, the rest at `mesh_size` with the
    thin-wall factor. Overlapping bands are counted twice (the estimate errs high).
  - A budget refusal (section 23.1) names each contributor, largest first: "largest: the band near X at 2 mm
    is N elements, M GiB of the estimate; the interior at mesh_size 6 mm is ...". After meshing, the refusal
    uses the bands as meshed and "the rest at mesh_size". So an agent shrinks the right thing; coarsening the
    interior visibly cannot fix a band that alone exceeds the budget (anvil-ba).
  - The topology filter warning (r86) keeps checking `filter_radius` against `mesh_size`, the COARSEST element
    in the free design region: the filter enforces the minimum member only where filter_radius >= 1.5 x the
    local element size, so in a graded mesh the interior binds, not the smallest band (manager-18).
- **Reported.** `resources.refine [{near, size_m, within_m, faces, elements, mean_edge_m, unmatched_faces?}]`:
  `size_m` after the refine factor; `elements` are those whose centroid lies within `within` of the band's faces
  (measured to points sampled on their mesh facets, so up to about a quarter facet off); `mean_edge_m` is their
  mean edge length. A face of the band that matched no gmsh surface is listed and warned ("not refined there").
- **Measured** (40 x 20 x 10 mm box, `mesh_size` 5 mm, a 1 mm band 2 mm deep on the top face): 628 elements
  without the band, 10,621 with it, 7,448 in the band at a mean edge of 1.31 mm; validate estimated 11,317.
- **Measured on trial2's o2_cuff** (copy; 358 faces, `mesh_size` 6.5 mm, a band on the 10 R5 bar-root corner faces):
  - Without a band: 30,749 elements, peak 222.9 MPa.
  - A 1.5 mm band 3 mm deep meshed to 39,383 elements; validate first said 27k. Most of the band's volume was
    spill past the 269 mm of outer edge of the small faces. With the spill term, validate says 30,353. That is
    0.77 of the meshed count, against 0.74 for the same part without a band, so what is left is the base estimate's
    own error. The band's own added elements are estimated at 0.89 of those meshed. On the box above the estimate
    is unchanged (convex edges).
  - Peak stress at the corner against the band size: no band (6.5 mm) 222.9 MPa; 1.5 mm 349.3 MPa (340.0 with an
    8 mm interior); 1.0 mm 400.9 MPa. A 0.7 mm band was over the 3G budget. The peak does not converge: it sits
    about 1 mm from sharp 90 deg edges where the bar's bottom face meets the side plate next to the fillet's end,
    not on the R5 fillet. A sharp edge has no converged peak; refinement shows that, it cannot fix it.
  - The interior's size barely moves a band's peak (2.7 % between 6.5 and 8 mm). The budget refusal names the
    interior as the largest share, so a coarser interior is the way to afford a finer band.
  - The 3G gate's per-element memory figure was about 65 % high on this part (1.28 GiB measured over start at 36k
    elements).
  - Matching gmsh surfaces to B-rep faces took 1,130 s of a 1,284 s mesh. The face lookup measured every face for
    every sample point. It now measures only faces whose bounding box, grown by the tolerance, holds the point:
    the same answer (0 mismatches over 800 lookups), about 90x faster.
- **Limits.**
  - Faces only: no ball or box band yet.
  - Anisotropy is not controlled: tets in the band are isotropic, so a 4 mm skin at 2 mm has two layers.
  - Curvature sizing still acts: a band on a curved face can refine further, and the M23 off-B-rep check runs.
  - gmsh puts mean edges about 1.3 x the target size in a thin band (above).
  - Topology verification meshes the extracted part without the bands (its faces are not the design's).
  - Combined with `keep_depth` (r88, not shipped): a band alone keeps one element under a kept face, so with
    size 2 mm the kept skin is 2 mm thick.

## 24. Vector literals (2026-11-23)

The first Opus eval found that vector constants were undocumented. The
cantilever case failed because the agent could not write a sideways load.
Two forms are valid:
- Inline in expressions: `[a, b, c]`, where each component is an
  expression, e.g. `F/area*[1, 0, 0]` or `[0, 0, -rho*g]`. Units come
  from the components.
- A vector-valued parameter or constant:
  `{"value": [1, 0, 0], "unit": "1"}`, or with a unit, `{"value": [0, 0, -9.81], "unit": "m/s**2"}`.
`e_x`, `e_y` and `e_z` are predefined unit vectors.

## 25. Eigenproblems, two-way coupling, curl and complex fields (CR-18, accepted 2026-11-23)

**Eigenproblems.** A new equation kind is `eigen`:

```json
{"id": "modes", "kind": "eigen", "region": "beam", "expr": "0 = div(sig) + rho*lam*u",
 "eigenvalue": "lam", "modes": 6, "shift": "0 1/s**2"}
```

- The equation is linear in the field and in the eigenvalue symbol. The
  engine splits it into `K x = lam M x`; the terms that carry `lam` form `M`.
- `lam` is a declared scalar quantity with a unit, and units are checked as
  for any equation.
- Buckling uses the same grammar, for example
  `0 = div(sig(u)) + lam*div(S0*grad(u))`, where `S0` is a prestress
  field from an earlier solve.
- Solver: shift-invert Lanczos when the factorisation fits the section
  23.1 budget, otherwise LOBPCG with an AMG preconditioner, otherwise
  kind `budget`.
- If the eigensolver returns fewer modes than requested, or does not
  converge, that is a `solver` error, never a short list.
- Boundary conditions are as for `pde`, except that `rigid` is not allowed.
  A free body returns its rigid modes near 0, reported as such.
- Results:
  - `scalars.lam = {value: lowest, unit, modes: [all n]}`.
  - The field carries `"axis": "modes"` and `"modes": [1..n]`; transient
    and quasi-static fields carry `"axis": "times"`. The blob's step axis
    is that axis, in the same layout.
  - Mode shapes are mass-normalised.
  - For a displacement vector field, each mode reports its effective modal
    mass fraction per direction: `participation: [{x, y, z}]`.
- Algebraic equations that use `lam` are evaluated per mode, giving a
  series over modes, e.g. `f = sqrt(lam)/(2*pi)`.

**Two-way coupling (Picard).** A loop through PDEs is no longer
`not_supported`. There is no new grammar.
- Options: `"solver": {"picard": {"tol": 1e-6, "max_iter": 50, "relax": 1.0 | "aitken"}}`.
- The equations of the loop are solved in dependency order and repeated
  until the largest relative change of any field or scalar in the loop is
  below `tol`. In a transient, the loop iterates within each time step.
- Results carry `"coupling": [{loop: [ids], iterations, residuals: [...], relax, tol}]`.
- Non-convergence is kind `solver`, with the residual history (for a
  transient loop, the step and its time).
- A loop through transient PDEs iterates within each time step. Steady
  members are solved quasi-statically at every step, and converged at
  t = 0 first. Inside such a loop, algebraic equations, eigenproblems,
  H(curl) fields and `at` are `not_supported` in v0; validate says so.
- A transient loop's coupling entry is
  `{loop, transient: true, steps, iterations_per_step: [...],
  mean_iterations, max_iterations, step0_iterations, worst_step,
  residuals, relax, tol}`. Here `residuals` is the change history of
  `worst_step`, the step that needed the most iterations.

**Curl, H(curl) and complex fields.**
- New operators `curl(F)` and `cross(a, b)`.
- A vector field may declare `"space": "hcurl"` (Nedelec elements).
  The default is `"h1"`.
- A field may declare `"complex": true`. `j` is then the imaginary unit and
  is reserved: a study that defines `j` fails validation. The engine solves
  the real and imaginary parts as one coupled real system.
- New boundary type `"tangential"` (hcurl fields): `n x A = value`.
- **Gauge.** The curl-curl null space is regularised by a small `eps*A`
  term. The value of `eps` appears in `resources`, and the balance check
  states how much of the residual the regularisation accounts for.
- **Complex results.** A complex field returns the fields `<name>.re`,
  `<name>.im` and `<name>.abs`. Complex scalars are `{re, im, abs, phase}`.
- `flux(A, region)` for curl terms is the tangential flux `n x (nu curl A)`.

**Chemistry additions.** `equilibrium_gamma(gas, MODE)`,
`equilibrium_M(gas, MODE)` (the mean molar mass of the equilibrium
mixture) and `equilibrium_cp(gas, MODE)`.

## 26. r32 result shapes pinned (2026-11-23)

- Modal mass participation lives on the field info:
  `fields.<u>.participation = [{x, y, z} per mode]`, each a fraction of
  the total mass.
- Complex scalar `phase` is a plain number in radians. Clients convert it
  for display.
- Algebraic equations evaluated per mode come out like the eigenvalue:
  `scalars.f = {value: <mode 1>, unit, modes: [all n]}`.

## 27. inside() and H(curl) limits (2026-11-23)

- `inside(part)` is 1 on that part's elements and 0 elsewhere. It is
  dimensionless and usable in any expression. Use it for sources that live
  in one part of a multi-part equation: coil current, heaters, loads in a
  sub-body.
- H(curl) solves and complex solves are **direct only** in v0. Plain AMG
  stalls on curl-curl, and the Hiptmair-Xu auxiliary-space AMG is not
  built. Over budget, the engine returns kind `budget` and says so.
- Tangential boundary values (`"type": "tangential"`, zero or not) set
  n x A on that boundary. Fixing n x A fixes the flux through each loop on
  the boundary, not the field at the wall: a conductor inside a tight box
  pushes the screened flux into the air, so a "uniform field" imposed this
  way reads high near the conductor.
- Not yet supported (validate says `not_supported`): `flux()` of an
  H(curl) field.

## 28. User mechanism files (CR-19, accepted 2026-11-23)

Cantera mechanisms beyond the bundled ones (e.g. a published C4 mechanism
for butane flames) are stored as data, like materials rows. The engine never
downloads anything; the research flow fetches a mechanism and stores it with
its citation.
- **Storage.** `$ANVIL_DATA/mechanisms/<name>.yaml` plus `<name>.json`
  metadata: `{source, citation, url, licence, added_by, sha256,
  species_count, reaction_count}`.
  - `licence` is the terms statement the source gives; if the source gives
    none, it is `"unknown"`. Many published mechanisms are for research use
    only.
  - Files live outside the checkout and are preserved by update.
- **Size cap.** 20 MB per file.
- **Methods.**

  | Method | Reply / behaviour |
  |---|---|
  | `mechanisms.put {name, yaml, source, licence?, url?}` | `{name, sha256, species_count, reaction_count}`. Refused when the YAML does not load as a gas phase, when it has no source, or when it is over the cap. |
  | `mechanisms.list` | `{mechanisms: [{name, source, licence, species_count, reaction_count, bundled}]}`, bundled mechanisms included |
  | `mechanisms.get {name}` | the metadata, plus the YAML text for user files |
  | `mechanisms.delete {name}` | user files only; refused while a study references the mechanism |
- **Resolution.** A study's `"mechanism": "<name>"` resolves user files
  first, then bundled ones.
- **Results.** The `chemistry` block names the file, its `sha256`, its
  source and its licence.
- **Speed warning.** A `reactor` run on a mechanism with more than 500
  species gets a validate warning: slow, while equilibrium stays cheap.
- **Agent connections.** They may put mechanisms; such files are recorded
  with `added_by: "research-agent"`.
- **Species-only files.** A file such as `nasa_gas.yaml` named as a mixture
  mechanism is a validation error that says so.

## 29. What-if solves with parameter overrides (CR-ba-5, 2026-11-23)

`study.solve {id, overrides: {<project param>: <value>, ...}}` solves the
study as if those project parameters had those values.
- **Nothing is committed**: no change to the document, revision, history or
  autosave. Geometry is rebuilt on a copy, inside the solve child.
- The result is returned as normal. It carries
  `overrides: {...}` and `what_if: true`, and is stored under a scratch
  result id (`<study>~whatif-<k>`), never as the study's own result.
  `study.result {id: <scratch id>}` reads it.
- Performance requirements never read what-if results, so a hypothetical
  solve can't flip a real requirement to pass. `requirements.eval {overrides}`
  evaluates geometry requirements on a shadow copy and returns `not_run`
  ("needs a what-if solve") for performance ones.
- A what-if result that finishes after the project changed is discarded,
  and `study.done` reports status `discarded`.
- Scratch results are dropped when the project changes or on
  `study.delete` of the parent.
- Locks do not apply, because nothing in the model changes. The result lists
  the overridden locked parameters in `overridden_locks: [names]` (empty
  when there are none).
- `agent.sweep` may then sweep project parameters (box size, wall
  thickness) through overrides. `requirements.eval` may accept the same
  `overrides` for geometry requirements, giving the agent layer a real
  pre-check for proposals.

## 30. Transport at equilibrium; math in geometry expressions (CR-20, CR-21, 2026-11-23)

- `equilibrium_mu(gas, MODE)`, `equilibrium_k(gas, MODE)` and
  `equilibrium_Pr(gas, MODE)` give frozen transport properties at the
  equilibrium state.
  - They need a mechanism with transport data; without it, `validate`
    fails.
  - Use them instead of constants computed once, which go stale silently
    when chamber pressure or mixture ratio change.
- Geometry and parameter expressions accept the same math functions as
  studies: `sqrt`, `exp`, `log`, `sin`, `cos`, `tan`, `atan2`, `pi`,
  `min`, `max`, `abs`.

## 31. Mechanism names (2026-11-23)

A user mechanism may not take a bundled mechanism's name (`gri30`,
`h2o2`, ...). Names resolve user files first, so a user file named `gri30`
would silently change every existing gri30 study. `mechanisms.put` refuses
it and gives that reason. A mechanism's `added_by` comes from the
connection (`research-agent` for agent clients, otherwise `user`), never
from the caller.

## 32. Elastoplasticity (CR-22, accepted 2026-11-23)

A constitutive option on any vector elasticity equation, like a material
property: small-strain von Mises (J2) plasticity with linear isotropic
hardening.

```json
{"id": "stress", "kind": "pde", "region": "nozzle", "expr": "0 = div(sig_p)",
 "plasticity": {"stress": "sig_p", "E": "E", "nu": "nu", "yield": "sigma_y",
                "hardening": "H", "eigenstrain": "alpha*(T - T0)*I",
                "increments": 10,
                "outputs": {"plastic_strain": "ep", "von_mises": "svm"}}}
```

- **`stress`** names the J2 stress. It may appear only as the whole argument
  of `div()`; validate says so otherwise. The rest of `expr` (body forces)
  and all boundary conditions go through the generic compiler.
- **`E`, `nu`** are expressions.
- **`yield`** is an expression that may read known fields (e.g. σy(T)),
  evaluated at quadrature points.
- **`hardening`** is the linear isotropic modulus H; default 0, which is
  perfectly plastic.
- **`eigenstrain`** is an optional tensor, e.g. the thermal strain.
- **`outputs`** declares scalar field quantities: equivalent plastic strain
  and von Mises stress. They work in `mean()`, `max()`, requirements and the
  viewer like any field.
- **Load path, steady:** all loads (boundary values, body forces,
  eigenstrain) ramp proportionally in `increments` equal steps (default 10).
  The result is the final state. The series over increments is kept
  (`"axis": "increments"`), so a load–displacement curve can be plotted.
- **Load path, fed by a transient field:** solved at every step of the
  driver's time grid, carrying history; `at` only selects which steps are
  output. Unloading is elastic, so cooling after heating leaves residual
  stress.
- **Load path, loads that depend on `t`:** with no transient field, loads
  or boundary values that depend on `t` follow the study's time grid. This
  is how loading then unloading is expressed.
- **Cutback on a time grid (r48):** a step on a driver's or the study's
  time grid is cut back like a ramp increment, up to 5 halvings. Within a
  cut step the driving fields are interpolated linearly in time; that is
  an approximation and the result says so. A failure after 5 halvings is
  kind `solver` and names the time.
- **Cutbacks are reported:** `results.plasticity[].cutback_steps` lists
  each output step that needed one, with its time, the number of halvings
  and the smallest substep. A user must see where the solver had to
  subdivide; it is often the physics speaking.
- **Inexact linear solves:** when the tangent is solved iteratively, the
  linear tolerance is tied to `solver.newton.tol`, so tightening it
  tightens the answer.
- **Method:** radial return at quadrature points, consistent tangent, a
  global Newton iteration per increment, P2 tetrahedra.
- **Cutback:** when an increment's Newton fails, that increment is halved,
  up to 5 times, before giving up.
- **Limit load:** on a proportional ramp, if the cutbacks bottom out while
  the plastic volume fraction rises and the stiffness collapses, the error
  (kind `solver`) says "load limit reached at about X% of the applied load
  (collapse mechanism)" instead of a generic non-convergence.
- **Results** gain `"plasticity": {increments, newton_iterations (per
  increment), cutbacks, plastic_volume_fraction, limit_load_fraction
  (when reached)}`.
- **Memory:** the 23.1 estimate includes the history at quadrature points:
  the full 3x3 plastic strain tensor plus the equivalent plastic strain,
  10 doubles per point per copy, and the stress temporaries. It counts the
  committed state and one trial copy; history is overwritten each step,
  not kept per step. (Storing the symmetric 6 components is a later
  optimisation.)
- **Limitations (not in v0):**
  - kinematic hardening: no Bauschinger effect, so cyclic loading is
    approximate;
  - large strain;
  - rate dependence and creep (relevant for hot copper);
  - temperature-dependent E (yield may depend on T, E may not);
  - contact.

## 33. Time schemes (2026-11-23)

`"solver": {"time_scheme": "bdf2" | "be"}`.
- **Default `bdf2`:** second order; the first step is backward Euler.
  Measured on three references: the error drops 4.0–4.5x per halving of
  dt, against 2x for `be`, at the same cost per step.
- A study that sets only `"theta"` asks for the theta scheme (`be` family;
  `theta: 0.5` is Crank–Nicolson). Setting `time_scheme: "bdf2"` together
  with `theta != 1` is a validation error.
- Applies to linear and nonlinear transient equations and to transient
  Picard loops.

## 34. Tables: interp() (CR-23, accepted 2026-11-23)

`interp(x, xs, ys)`: piecewise-linear interpolation, for any property that
varies along a quantity: σy(T), k(T), cp(T), h(T).
- `xs` and `ys` are lists (`[300 K, 600 K, 900 K]`) or vector constants or
  parameters. `xs` must be strictly increasing and the same length as
  `ys`, with at least 2 points.
- Units: `xs` carry the dimension of `x`, `ys` the dimension of the result.
  Mixed units within a list are converted. Dimensions are checked like any
  expression.
- `x` may be a solved field; it is evaluated pointwise at quadrature points.
  In a nonlinear PDE for `x` itself, the derivative is the segment slope.
- **Clamped, never silently.**
  - Outside `[x1, xn]` the end value is used.
  - After the solve, a check `interp_range` per `interp()` call site
    reports the fraction of evaluation points where `x` fell outside the
    table, and the min/max `x` seen.
  - It warns when that fraction is above 0 and never fails.
- **Sources.**
  - Tables carry a source like constants do. An `interp()` whose lists are
    typed inline gets the missing-source validate warning.
  - Lists taken from a sourced vector constant do not get the warning.

## 35. Segmented time grids (CR-24, accepted 2026-11-23)

For processes with two time scales, such as a burn then a cool-down, a load
then a hold, or a ramp then a dwell:

```json
"time": {"segments": [{"end": "1.2 s", "steps": 60},
                      {"end": "60 s", "steps": 60},
                      {"end": "3 h", "steps": 60}]}
```

- **Grid.** An alternative to `{end, steps}`. Each segment is uniform. The
  `end` values are absolute times and strictly increasing.
- **Scheme at boundaries.** BDF2 restarts with one backward-Euler step at
  each segment boundary, so it stays second order without variable-step
  coefficients.
- **Output axis.** The concatenated grid. Everything that walks the time
  grid follows it: transient PDEs, within-step Picard loops, the
  plasticity driver path, `at` selection, time-dependent loads.
- **Step-jump warning.** Validate warns when a segment's step is more than
  20x the previous segment's ("step jumps 20 ms -> 180 s = 9000x; add an
  intermediate segment"). The first steps after a change are where the
  transient is fastest.
- **`time_convergence` check** (optional, like `mesh_convergence`):
  re-solves with every segment's step count doubled and compares the
  study's scalar outputs. The engine builder reports whether it is built.

## 36. Reductions over time in requirements (2026-11-24)

- For a transient field, `max()` and `min()` range over all saved steps as
  well as over space. A limit is about the worst moment; reading only the
  final step turned a melt check on a heat-then-cool study into a false
  pass.
- `mean_v()` is the final step.
- Explicit forms: `final(expr)` evaluates at the last step, and
  `max_t(expr)` / `min_t(expr)` range over time for a scalar series.
- The check detail names the time at which the max or min occurred.

## 37. Workshop profile, tool-gap advisor, BOM (CR-ba-6, 2026-11-24)

From Bogdan: "Add a tools section configurable. You say what do you have /
know", and the advisor "may recommend making a new tool for the job, the
cheapest way". The profile describes what the user HAS; the agent designs
for it and says plainly when a build needs something the user does not have.

**Profile (engine-owned, user-level).** One JSON document per user at
`$ANVIL_DATA/workshop.json`, kept across updates like the materials DB. A
project may name it: `"workshop": "default"`.

```json
{"currency": "EUR", "budget": "300 EUR",
 "machines": [{"id": "mk4", "kind": "printer_fdm", "name": "Prusa MK4",
               "envelope": ["250 mm", "210 mm", "220 mm"], "materials": ["PLA", "PETG"],
               "params": {"nozzle_d": "0.4 mm", "min_wall": "0.8 mm", "max_overhang_deg": 45}}],
 "stock": [{"material_id": "al-6061-t6", "form": "bar", "size": "20 mm x 20 mm x 1 m", "qty": 2, "unit": "pcs"}],
 "parts": [{"name": "608 bearing", "spec": "8x22x7 mm", "qty": 4}],
 "skills": [{"skill": "welding_mig", "level": "basic"}],
 "safety": [{"rule": "no_mains_hv", "text": "no work on mains or high voltage"}]}
```

`budget` is money, not a physical unit: a number (in `currency`), `"<amount> <ISO 4217>"`, or
`{amount, currency}`. A currency that differs from the profile's is an error (r66).


- `kind`: `printer_fdm | printer_resin | cnc_mill | lathe | laser | welder |
  soldering | furnace | hand`. `params` are kind-specific; unit strings parse.
- Skill levels: `none | basic | competent | expert`.
- Methods:

  | Method | Reply / behaviour |
  |---|---|
  | `workshop.get` | `{profile, revision}` |
  | `workshop.put {profile}` | validates (units parse, envelopes positive, ids unique), replaces, `{revision}` |
  | `workshop.patch {op, path, value?}` | one RFC 6902 operation (for the UI), validated, `{revision}` |

**Manufacturability as requirements.** From each machine the engine
generates geometry requirements named `workshop:<machine>:<rule>` (e.g.
`workshop:mk4:fits` = the part's bounding box fits the envelope in some axis
orientation; `workshop:mk4:min_wall`). They are generated only for a project that names a workshop
(`"workshop": "default"`), so unrelated projects carry no machine warnings.
`min_wall` uses the engine's wall ESTIMATE (section 38): rays from sampled
surface points, its sampling spacing stated in the check detail. They are
**soft** (warn) by default;
a project promotes one to hard when it targets that machine
(`requirements.put` with the same id and `hard: true`), so a part meant for
the CNC does not fail "fits the printer". They appear as `req:` checks like
any requirement (section 23.2).

**Ask agent.** Reads `workshop.get` at the start and states machines, stock
and safety rules up front (like annotations, requirements, locks). It
designs within envelopes and minimum walls, prefers stock on hand, and never
proposes a process the profile's safety rules exclude. Every answer carries
`final.gaps: [{need, why, severity}]`, built by the agent layer from
`workshop:` requirement results plus the model's flags; a design failing a
hard workshop requirement is never presented as buildable. A gap can be
handed to the advisor with a proposal of kind `advise {need}`.

**Tool-gap advisor** (`anvil advise`, `agent.advise {need, context?}` on
the agent service, section 11). A separate `claude -p` mode with web
search, like research; the ask mode stays without web tools. Its final:

```json
{"type": "final", "text": "...",
 "options": [{"route": "buy | borrow_or_service | build", "what": "...",
              "cost": {"low": 120, "high": 250, "currency": "EUR", "as_of": "2026-11-24",
                       "note": "prices change", "sources": ["https://..."]},
              "lead_time": "...", "skills_needed": ["..."], "safety_level": "low | medium | high"}],
 "recommendation": "...", "why": "...",
 "safety": [{"hazard": "...", "mitigation": "...", "source": "https://..."}]}
```

Enforced in the agent layer, not trusted to the model:
- A cost range cites at least one URL fetched in that session, or it is
  marked `"estimate"`. Every cost range carries `as_of` (the run date) and
  the note "prices change".
- An option that violates a profile safety rule is dropped and reported.
- An option involving molten metal, mains or high voltage, pressure, or
  toxic fumes must come with a `safety` block, or the answer is flagged.
- Hard line: nothing that is dangerous to third parties gets step-by-step
  instructions; the advisor names the route, the risks and its sources, and
  points to established guides.
- The advisor may model the tool in anvil itself (e.g. a furnace wall's heat
  loss) through the ordinary tools.

**Bill of materials.** The engine supplies per-part volume, mass and
bounding box (`geometry.measure`). The project document gains
`"purchased": [{name, spec, qty, url?}]` for bought parts, edited with
`purchased.get` and `purchased.set {items}` (validated, recorded in history). The agent layer
(`anvil bom`, MCP `bom`) lists each part with its material, mass and the
stock size covering its bounding box plus an allowance, matched against the
profile's stock and parts: `have`, `short by …`, or `buy`.

Status (r81): shipped. BOM totals: in agent 8b7cc19. Price validation: in engine 2612b4a.

**Prices and totals (r81, CR-ba-prices, 2026-11-26).** A bought part
(`purchased` item) and a workshop stock item may carry a `price`:

```json
{"amount": 4.20, "currency": "EUR", "per": "each | pack | kg | m | piece",
 "pack_qty": 10, "breaks": [{"min_qty": 50, "amount": 3.10}],
 "source": "https://... | receipt, local shop", "as_of": "2026-11-26"}
```

- Validated by the engine in `purchased.set` and `workshop.put/patch`: `currency` ISO 4217 (as
  for `budget`); `as_of` an ISO date, not in the future; `source` a non-empty string (a URL, or
  text for a quote with no page); `per: "pack"` requires `pack_qty`, an integer >= 1, and
  `pack_qty` with any other `per` is refused; `breaks[].min_qty` integers >= 1, strictly
  increasing, in the price's currency (no per-break currency).
- On a bought part, `per` each, pack, kg or m; for kg and m (filament, wire) `qty` is in that
  unit. On stock, `per` kg, m, or piece (one piece of the listed size).
- **Totals (agent layer, `anvil bom`):** a bought line is qty times the largest applicable break
  (packs rounded up to whole packs). A manufactured part costs its **material only**: its mass
  at the stock's per-kg price, its longest stock dimension at a per-m price, or one piece. That
  is not the stock used (offcuts), and **machine time is not costed**, since nothing estimates it;
  every report says so. Two sums per currency: the whole bill, and what is still to spend
  (bought parts not on hand; material not in stock). Unpriced lines are listed and make the
  total "at least". Currencies are never converted unless a rate is given with its date
  (`--rate USD:EUR=0.92@2026-11-26`). The budget is compared only when every line is in its
  currency or converted that way, and only if something is priced.

**Budgets per project and group; design options (r83, CR-ba-budgets, 2026-11-26).**

Status (r83): shipped in engine 881333c (oracle PASS on its tree) and agent ecd7fa0, f799c7b.

From trial2: one budget per workshop judged a $90 proof of concept against a $3,000 project,
and two design options needed two projects with their common lines duplicated.

- **Project `bom` block**, set whole with `project.set_bom {bom}` (`null` clears it; one history
  entry):

  ```json
  {"budget": "90 USD",
   "groups": {"wheels": {"budget": "40 USD", "label": "Wheel module"}},
   "options": {"o1": {"label": "3D-printed hub"}, "o2": {"label": "Machined hub"}}}
  ```

  `budget` and `groups.*.budget` take r81's money form; a bare number is in the workshop's
  currency (refused if the workshop has none); an explicit currency may differ from the
  workshop's. When set, the project's budget is the BOM's budget, and the workshop's is used only
  when the project has none. Group and option ids match `[a-z0-9][a-z0-9_-]{0,31}`; labels are
  non-empty; no other keys in `bom`, `groups.*` or `options.*`.
- **Tags on lines.** A purchased item (`purchased.set`) and a part (`part.set_bom {part, group?,
  options?}`, `null` clears a tag; one history entry) may carry `group` (one declared id) and
  `options` (a non-empty list of declared ids, no duplicates; `[]` is refused: omit it for a line
  common to every option).
- **No dangling tags.** A tag with an undeclared id is refused, and so is a `project.set_bom` that
  removes a group or option still in use, naming the lines ("group 'wheels' is used by
  purchased[3] 'M4 screws' and part 'hub'; retag them first").
- **Totals (agent layer, `anvil bom`).** The report says which budget applies (project or
  workshop). A subtotal per group, compared with its budget under r81's currency rules;
  ungrouped lines as "(no group)". `--option o1` totals the common lines and o1's; with options
  declared and no `--option`, one total per option (common + that option) side by side, plus the
  common subtotal. A line tagged with several options counts in each.

## 38. Export and bill-of-materials facts (CR-25, accepted 2026-11-24)

**Export.**
`geometry.export {target: {"part": id} | {"parts": [..]} | "all", format: "stl" | "step" | "3mf",
tolerance?: "0.05 mm", units?: "mm", split?: false, inline?: false}`
-> `{files: [{path, parts, format, bytes, triangles?, tolerance}]}`, or `{data_b64}` when `inline`
(always inline for an unsaved project).
- **STL:** binary, in mm by default. The tolerance is the absolute chordal deviation (default
  0.05 mm), plus an angular deflection of 0.35 rad. Both, and the triangle count, are in the reply
  and in the STL header text.
- **STEP:** AP214 from the B-rep, exact, in mm. Several parts give one file with solids named by
  part id; `split` gives one file per part.
- **3MF:** a mesh with units and one object per part (named). Material name, colour and the
  tessellation settings go in metadata.
- **Files.** They go to `<project dir>/exports/<name>.<ext>`, and an existing file is never
  overwritten (a numbered suffix is added).
- **Locks.** Export is read-only, so agent connections may use it.

**BOM facts.** `geometry.bom {}` -> `{parts: [...], purchased: [...]}`.
- **Per part:**
  - id, name, colour, material `{id, name}`;
  - volume (m3); mass (kg, or null with the reason when there is no density); surface area (m2);
  - the axis-aligned bounding box and the oriented bounding box (stock size), in mm;
  - `features: [{id, op, capability, params}]`.
- **Capabilities:**

  | op | capability | params |
  |---|---|---|
  | extrude, cut profile | `milling_2_5d` | depth, profile size |
  | revolve | `turning` | axis, max diameter |
  | hole | `drilling` | diameter, depth, through |
  | fillet / chamfer | `edge_radius` / `edge_chamfer` | r / d |
  | shell | `thin_wall` | thickness |
  | sweep / loft | `multi_axis_or_printing` | |
  | boolean cut | `pocket` | |
  | mesh_solid | `printing_or_casting` | |

- **`min_wall_estimate`:** rays cast inward along the normals from points sampled on the
  tessellated surface. It is approximate: a feature thinner than the sampling spacing (stated in the
  reply) between samples can be missed. It feeds `workshop:<machine>:min_wall`.
- **Purchased parts:** the project's `purchased` list (section 37) is returned as is.
- Threads are not modelled (gap). Matching against the workshop profile is the agent layer's job
  (section 37).

## 39. Generative design: topology optimisation (CR-26, accepted 2026-11-24)

Status (r85): shipped in engine 76c6516 (stages 1-3: SIMP, filter, OC, crisp projection,
surface, mesh_solid, verification, mass bisection; r52, r59) and 2172021 (scaled-AMG CG for
large designs); r85's additions in engine 063c755 and f0bc3e2. Not shipped: several load cases, keep-outs
from other parts or STL, stress-constrained minimum mass. Worked example: engine
`examples/bracket` (`studies/bracket-topology.json`, about 42 s). `engine.study_kinds` lists the
block's keys and limits under `blocks.topology` (and `blocks.plasticity`); the keys are the
validator's own list. validate refuses a topology block with `solver.order` 1 (the solve needs
quadratic elements).

A block on an elasticity pde, following the plasticity pattern (the named stress may appear only as
the whole argument of `div()`):

```json
{"topology": {"stress": "sig", "E": "E", "nu": "nu",
              "objective": "compliance" | "mass",
              "volume_fraction": 0.3,
              "limits": {"displacement": "0.2 mm", "stress": "200 MPa"},
              "keep": ["bracket.bolt_faces"], "void": [],
              "filter_radius": "3 mm", "penal": 3, "iterations": 100, "tol": 0.01,
              "symmetry": {"plane": "YZ"}}}
```

- **Method.** SIMP on element densities: E(rho) = Emin + rho^p (E - Emin), Emin = 1e-9 E.
  - A conic density filter of radius `filter_radius`; the radius is the minimum member size and is
    mesh-independent.
  - OC updates for the compliance objective.
  - Each iteration is one linear elastic solve under the memory budget.
  - `keep` and `void` regions fix the density at 1 and 0.
- **Mass objective (v1, stated honestly).** Stress-constrained minimum mass needs aggregated stress
  constraints (MMA) and is not in v1. v1 bisects the volume fraction: compliance-optimise, verify,
  adjust, until the VERIFIED displacement and stress meet the limits. The result is labelled
  "smallest volume fraction found meeting the verified limits", not "minimum mass".
- **Output.**
  - The density field.
  - An iso-surface at rho = 0.5 (smoothed), exported as STL.
  - A new part with the geometry op `mesh_solid` (sewn triangles -> a solid, decimated first), so
    the shape can be edited further (booleans and fillets on mesh solids may fail; that is stated)
    and re-solved.
- **Verification, always.** The original study's load and BC regions are mapped onto the new part
  by geometric coincidence (keep regions guarantee material there), and a normal elasticity solve
  runs on it. `results.topology.verified {max_von_mises, max_displacement, compliance,
  limits: pass/fail}`. The optimiser's own numbers are reported as such and are never the answer.
- **Cost.** `results.topology` carries the history (objective, volume, max density change per
  iteration), the wall time and peak memory per iteration. Validate gives an estimate of both before
  the run.

### 39.1 Additions (r59)

- **Block keys.**
  - `crisp` (default true): a Heaviside projection with beta continuation (eta 0.5, beta 1 -> `beta_max`,
    default 16). From r102 beta doubles after at least 20 iterations at a beta AND once the compliance has
    settled (relative change under 1 % over 5 iterations), and at 40 at the latest; before r102 it doubled every 20
    iterations or when the max element change was under `tol`.
  - `bisection_steps` (mass objective, 1-10, default 5).
  - The OC move limit (r104) is per element: an element whose step reverses direction has its move halved,
    one that keeps going has it grown x1.2, within [0.02, 0.2]. Before r104 it was a fixed 0.2, which let
    projected designs at beta 16 flip elements by the full move every iteration (trial2's cuff: compliance
    683.6 <-> 693.7 for 100 iterations; with r104 542.7, flat to 5e-5). Bracket at 100 iterations: 0.001639
    settled vs 0.001810 oscillating. `ANVIL_TOPO_MOVE_ADAPT=0` in the engine's environment restores the fixed
    move, to reproduce older results. The default `iterations` stays 100 and `beta_max` 16: at 200 iterations
    the bracket's verified compliance moved 0.1 % and the cuff's optimiser compliance 0.05 %; `beta_max` 32
    cut the bracket's grey from 0.080 to 0.020 but its verified part came out 0.5 % softer.
  - `keep_bc_regions` (default true): see the next bullet.
- **Load and support regions are automatic keep-ins.** Every boundary-condition region of the equation
  that lies on the design part is added to `keep` (the element layer under it stays solid), unless the
  block sets `"keep_bc_regions": false`. Reason: a per-area load on a face the optimiser partly removed
  totals less force on the part. Measured: verified compliance came out at 0.54 of the optimiser's
  without it. The area-ratio warning below stays as the safety net.
- **results.topology additions.**
  - `grey_fraction` (share of elements with 0.1 < rho < 0.9), `grey_fraction_first`,
    `projection {crisp, beta_final}`; each history entry also carries `beta` and `grey`.
  - `converged` CHANGED MEANING in r102, so compare results across it only with `convergence.criterion` in hand:
    - from r102: the relative compliance change stayed under `tol` over the last 5 iterations at `beta_max` (with
      `crisp` false: over the last 5), or the run stopped early. It is REPORTED, not a stop: the early stop keeps the
      max element change (which ends only unprojected runs), because compliance flattens well before the densities
      settle. Grey is reported separately, not part of it;
    - before r102: the last max element density change was under `tol`. With projection on, the OC move limit
      (0.2) pinned that change, so every run with projection ended `converged: false` (all 8 of trial2's
      topology runs ended at change 0.200 or 1.000, settled soles and unsettled cuffs alike).
  - `convergence {criterion, tol, iterations_at_beta_max, last_relative_changes, budget_ended_schedule}`:
    `budget_ended_schedule` is true when `iterations` ran out before beta reached `beta_max`.
  - `grey {total, cut_layer, interior, flip_fraction, flip_fraction_all, design_settled, interior_settled_below,
    flip_settled_below, band_halfwidth_filtered, band_thickness_m, interface_area_m2, expected_band_max}` (r104):
    - `cut_layer`: grey elements with a face neighbour on the other side of 0.5, or with both a solid (>= 0.9)
      and a void (<= 0.1) neighbour. The filter's band around the 0.5 surface leaves these grey at any settled
      design. `interior` is the rest of the grey: material the optimiser has not decided. Bracket, beta 16:
      total 0.080 = cut layer 0.077 + interior 0.003.
    - `flip_fraction`: the share of elements, outside the cut layer at this iteration and the one before, that
      cross 0.1/0.9 per iteration, averaged over the last 5 (an iteration where beta stepped is left out);
      `flip_fraction_all` counts the cut layer too (the bracket's layer jitters at 0.76 % per iteration while
      settled). History entries carry `grey_flips` and `grey_flips_all`.
    - `design_settled`: interior < 0.02 and flip_fraction < 0.005. It never fails a run: verification is the
      only pass/fail.
    - `expected_band_max`: interface area (element faces between the two sides of 0.5, so domain-boundary faces
      are not counted) x band thickness (2 x band_halfwidth_filtered x filter_radius; a cone filter's slope across
      an interface is 1/r, and at beta 16 grey is a filtered density within +-0.069 of 0.5) / design volume. A
      staircase area overstates a smooth surface, so this is an upper bound (bracket: 0.13 for a measured 0.080).
      A thin-walled part's band grey alone can exceed 0.05 (trial2's cuff at a 7 mm mesh: up to 0.16 at
      r 10.5 mm, 0.22 at 14 mm), which is why total grey is not the settled bar.
  - `flat_objective {ratio_to_solid, n, threshold_n, warning?}` (r104): n = ln(C/C_solid) / ln(1/vf), the
    exponent in C/C_solid = (1/vf)^n, always reported; null when vf >= 0.95 or C <= C_solid. When n < 0.3 AND
    the design did not settle, a warning: "the objective barely depends on the design (C only N% above the fully
    solid domain at volume fraction vf, n ...): the support or foundation dominates, so the layout is weakly
    determined and the remaining grey will not resolve". A flat objective whose design settled is silent. The
    0.3 is a guess fitted on 11 records from 3 problems (C/C_solid, n): bracket vf 0.4 (2.50, 1.00); trial2
    soles c20k2 vf 0.2 (3.70, 0.81), c30f9 0.3 (2.48, 0.75), v4 0.25 (2.04, 0.51), v3 0.39 (1.61, 0.50),
    c50 0.5 (1.12, 0.17), v2 0.84 (1.0004, 0.002, settled, verified pass); cuffs vf 0.3: trial2 stop-k9 (1.69,
    0.43), base-200 (1.31, 0.22), d977d7c (1.24, 0.18), halve-200 (1.02, 0.02). A raw ratio bar (1.25) was
    rejected: it depends on vf (v2 passes at 1.0004) and misses the base-200 cuff.
  - `settle_warning` and a topology warning, BEFORE extraction, when the design did not settle (not converged,
    or, from r104, not `grey.design_settled`; before r104, grey above 0.05): it says which ("the 100-iteration
    budget ended the sharpening at beta 8 of 16", "compliance still moving", and from r104 "objective settled,
    design not settled: 2.7% of elements away from the surface cross 0.1/0.9 each iteration, interior grey
    0.100 (total grey 0.26, ...)" when the compliance settled but the design did not). `converged` keeps its
    r102 meaning.
  - `verified.why` (r102): a failed or unrun verification leads with one line naming the causes: the unsettled
    design, the share of the part over the stress limit and where the worst point is, a displacement failure and
    where, the load/support faces the design only partly covers, and the edge/vertex-only joins. A failed one adds
    the line to the topology warnings ("topology design failed verification: ..."). `verified` also carries
    `max_von_mises_at_m`, `max_displacement_at_m` and `over_stress_limit_volume_fraction`.
  - `verified.compliance` (r103) is the external work f.u on the extracted part, the same quantity as the
    optimiser's `compliance`. Before r103 it was the strain energy in the part alone, which leaves out the
    energy an elastic support (a spring traction or robin term, such as a pad foundation) stores. For a fixed
    support the two are equal; for trial2's pad-supported cuff it read 215 J against 532 J for the whole
    solid domain. The part's own energy is still reported as `verified.strain_energy_in_part`.
  - `verified.solve_suspect` and `verified.limits.solve: "fail"` (r104): a negative external work (f.u < 0
    beyond 1e-6 of the part's energy) is impossible for a converged solve (the stiffness, springs included, is
    positive semi-definite), so the part is near a mechanism or the linear solve failed. Verification then
    fails (also with no limits set) and `verified.why` leads with it. Bracket at 3 iterations (grey 0.91):
    f.u = -3.3e9, which before r104 went on to the limits as a result.
  - `surface`:
    - `triangles`, `closed`, `volume_m3`, `smoothed_volume_m3`, `thresholded_volume_m3`, `threshold`;
    - `manifold_repair_elements`: elements added where the design touched only along an edge or at a
      vertex;
    - `surface_pieces`: edge-connected pieces;
    - `unfold {crossing_triangles_smoothed, vertices_restored, moved, max_move_m, rounds, check_incomplete,
      all_restored?}` (r97; `moved` and `max_move_m` r98: `vertices_restored` counts the vertices considered,
      `moved` those that changed and `max_move_m` the largest move):
      when smoothing makes the extracted surface cross itself, the crossing triangles' vertices and their
      neighbours are moved back toward the unsmoothed surface (which cannot cross itself), all of them as a last
      resort (`all_restored`), and `topology.warnings` says how many. trial2's cuff: gmsh refused a smoothed
      surface with "PLC Error: A segment and a facet intersect";
    - `decimation {triangles_in, triangles_out, reduction, max_error_bound_m, error_m, note?,
      verified_on?, decimated_failed?}`. When the verification mesh of the decimated surface fails
      (overlapping facets are the usual cause), verification retries once on the surface as extracted:
      `verified_on` is `decimated` or `undecimated`, and `decimated_failed` holds the first error. If both
      fail, `verified.error` reads "extracted surface not meshable: decimated: ...; undecimated: ..." (r86).
      Decimation may not reduce the area verification's remap finds on keep and load/support faces by more
      than 1 %; otherwise a milder reduction, then none. `decimation.protected_coverage_m2 {undecimated,
      decimated?}` and `rejected [{reduction, protected_coverage_m2}]` report it (r90; trial2's pad on a
      0.5 mm boss under a 1.25 mm error bound mapped at 0.64 / 0.38). Topology progress reads "topology
      iteration n/N ..., ~m:ss left". Status (r90): shipped in engine 8a395ff and 69cf046.
  - `islands {pieces, dropped_pieces, dropped_elements, dropped_volume_m3}` (r86): solid pieces (rho >= 0.5,
    connected through element faces) that hold no keep, load or support element are dropped before the
    surface is extracted. A piece is anchored by the keep set and every boundary-condition region of the
    equation on the part, even with `keep_bc_regions` false. An internal void is not a piece. From r90,
    pieces are VERTEX-connected: material joined only at an edge or a vertex is attached (the manifold
    repair bridges it) and is never dropped. `pinched_joins` counts the places where face-connected pieces
    meet only at an edge or a vertex, and `pinched_at_m` lists up to 20 of them. When there are any, the
    topology block and the result's warnings say "N join(s) are only edge- or vertex-connected (repaired with
    elements the optimiser did not design); the design is not reliable there: raise filter_radius or
    iterations". Joins on a kept face's outline (the vertex on the design domain's boundary, touching a kept
    element) are the kept layer, not the design: the layer under a kept face is the elements owning its
    facets, which meet only along edges where the design beside them is void. They are counted apart in
    `kept_layer_pinches`, without a warning. The shipped bracket: 1 piece, 0 design pinches, 39 kept-layer
    pinches (r86 reported "25 pieces"). Status (r90): shipped in engine 8a395ff and 69cf046.
    Decimation is quadric. Its bound is a quarter of `filter_radius`, and `error_m` is the measured
    symmetric vertex-to-surface distance. When the library is absent or no reduction meets the bound,
    it is skipped and a note says so.
  - `verified`:
    - when `verified.error` is set, `results.warnings` also holds `{where: "equations.<id>.topology.verified",
      kind: "topology_unverified", message: "topology design unverified: <error>"}` (r97), so a design that was not
      checked is never presented as checked;
    - `max_von_mises_Pa`, `max_displacement_m`, `compliance`, `elements`, `dofs`, `seconds`, `note`;
    - `regions_mapped {region: {faces, area_ratio}}`, `regions_unmapped`;
    - `warning` when a load/support region's area ratio is below 0.99;
    - `limits {displacement?, stress?, overall: pass|fail|no_limits|not_run}`;
    - on failure, `error` in place of the numbers.
    The design part is replaced by the extracted solid in a throwaway copy of the project. Regions are
    remapped by coincidence (the face centre and its vertices within 1e-6 m of the original region's
    faces), and the study runs as plain isotropic elasticity from the block's E and nu. Stress is the
    quadrature-point maximum (a screen on a faceted part).
  - `mass_search {label, volume_fraction, bracket, probes[]}` (mass objective only). Each probe carries
    `{volume_fraction, counted, reason, verified, max_von_mises_Pa, max_displacement_m, error?, warning?}`.
    `counted` (pass | fail) is the verdict the search moved on; `reason` says why ("limits pass",
    "limits fail (displacement)", "limits pass, but not counted: <warning>", "verification failed:
    <error>", including "not run: surface extraction failed: <error>"; a verification that could
    not run is never silent). A probe with a `warning` does not count as a pass. Loads and supports
    differ (r86): a load region (any non-dirichlet condition) below area ratio 0.99 disqualifies, since a
    per-area load on a partly removed face totals less force. A support region (dirichlet) counts at 0.5
    or above: it still carries the full reaction, and the verification models the smaller pad. It is
    reported in `verified.support_note` and the probe's reason. Below 0.5 it disqualifies ("support region
    X mostly removed"). A region carrying both counts as a load. A probe whose verification could not run
    (`verified.error`) is `counted: unknown`. It moves neither end of the bracket: the search tries vf + 0.05
    once, then bisects from what is known. Two unknowns in a row stop the search: "the mass search stopped:
    verification could not run at vf X and Y: <errors>" (kept in `mass_search.stopped` when a pass was
    already found) (r90; trial2: a meshing failure at 0.500 made the search climb). Status (r90): shipped in engine 8a395ff and 69cf046. When no probe passes, the solve fails
    with every probe listed by its counted verdict, reason, verified von Mises and displacement; when
    area ratio was the only cause it adds "set keep_bc_regions true, or put the load and support faces
    in keep". The error result keeps `topology` (the last probe's history and `mass_search` with every
    probe, `volume_fraction` null) (r85; trial2: the probes printed "pass" while the search counted
    them as failures, and the failed result had no topology block).
- **study.validate** replies gain `estimates: [{equation, elements, unknowns, seconds_per_iteration,
  iterations, runs, seconds, peak_memory_bytes, note}]` for topology equations. The figures are rough,
  calibrated on one measured case and stated so. A warning is added above 10 minutes. The memory figure
  is elastic: a topology block was costed as plasticity until r86 (115 against 60 kB per element).
  validate warns when `filter_radius` is below 1.5 x `mesh_size`: the filter then no longer sets the
  member size. The warning names the mesh size that would work, with its element count and estimated
  memory, or the filter the mesh supports (r86).
- **Limitation: kept layers cost mass at coarse meshes (r86).** A `keep` region, and a load or support
  region kept by `keep_bc_regions`, fixes the whole element layer under the face, so its thickness is
  the mesh size (trial2's sole: 6 mm layers against a 4 mm skin, most of a vf 0.3 design). Planned:
  local mesh refinement near kept faces first (r89), then `keep_depth` (r88); together they give a
  skin thinner than the interior's elements.
- **RPC `topology.make_part {study, id?}`** -> `{part, file, volume_m3, faces}`. MUTATING, one history
  entry.
  - Writes the extracted surface to `exports/<part>.stl` beside the project (in the data directory
    when unsaved).
  - Adds a part `<design part>-topo` (or `id`) with the source part's material,
    `origin {topology: <study>}`, and one feature `mesh_solid`.
  - Fails with `validation` when the study has no solved topology result.
- **Geometry op `mesh_solid {file}`.** A binary STL in mm, relative to the project file, becomes a
  solid: sewn triangles with coplanar facets merged into faces. Faces are referenced per face index.
  Fillets and booleans on such a part may fail; editing the shape means re-running the design.
- **Import checks and extraction clean-up (r95).** Status (r95): shipped in engine f26a87c.
  - `mesh_solid` checks the surface before sewing. Errors, by name: holes (edges of one triangle), non-manifold
    edges, flipped triangles, overlapping shells, a shell inside another facing the same way. T-junctions (a seam
    split on one side only: closed, but the edges do not pair) are repaired first. Part warnings: several separate
    bodies, with each body's volume (mass and volume include all of them); from r98 each separate body becomes
    its own solid (a shell inside another is a void of the smallest shell around it), where before r98 every
    shell went into one solid and side-by-side bodies made an invalid solid that gmsh meshed into no tetrahedra
    (trial2's cuff verification: a 0.04 cm3 sliver beside the design); self-intersecting triangles (meshing
    may fail there; a topology extraction's decimated surface can have a few). From r97 the self-intersection
    test also counts triangles crossing a neighbour that shares one vertex, and two triangles sharing an edge
    folded flat onto each other; above 20,000,000 candidate pairs it warns that the check is incomplete.
  - Topology extraction drops surface pieces that touch no keep, load or support face (a piece joined to the
    design only at an edge or a vertex), with a warning carrying the dropped volume; they never reach verification.
  - Verification maps a region onto the extracted part when the extracted triangles' vertices lie on the region's
    faces (1e-6 m) and their centres within 0.1 x the triangle's size (the chord sag on a curved face).
- **Gaps** (v1, in order of priority):
  1. multiple load cases (v1 uses one study's loads; real brackets need several);
  2. stress-constrained MMA;
  3. overhang angle and print direction (from the workshop profile);
  4. casting/draw direction and extrusion constraints.

  In v1, the only manufacturing constraints are the minimum member size (filter radius) and an
  optional symmetry plane.

### 39.2 Foundations and the structural report (r105)

For trial2's cuff, which sits on a thigh pad and is checked twice: once as a topology study, once as an ordinary
"verification-only" elasticity study on the finished part. Both paths report the same fields.

- **Boundary type `foundation`.**
  - Written as `{"equation": "el", "on": "<region>", "type": "foundation", "wearer": "<path>", "patch": "thigh_band",
    "level": "low|default|high"}`. `wearer` is the path to a wearer export (`joints.json`), relative to the
    project file. `level` defaults to `default`.
  - It reads `contact_foundation.patches.<patch>` (`kw_Pa_per_m`, `kt_Pa_per_m` at `level`,
    `tissue_depth_to_bone_m`) and the law's `eps0`, `n` and `stiffen_max`.
  - It is the linear Winkler traction `-kw (u.n) n - kt (u - (u.n) n)`, the same as the spring written by hand
    (equal to 1e-9 in the test). kw and kt enter as constants `kw__f<k>` and `kt__f<k>`, where k is the BC's
    index.
  - It applies to a vector displacement equation. A missing file, patch or level is a validation error naming
    what the export has.
- **Equation key `structural_report`.** On a displacement equation in any study:
  `{"E": ..., "nu": ..., "limits"?: {"stress"?, "displacement"?}, "points"?: {"<name>": [x, y, z]}}`.
  - E and nu are constants, parameters or material properties; the engine cannot read them out of an arbitrary
    `div(...)`.
  - Point coordinates are numbers in metres or unit strings.
  - An equation that has a `foundation` BC but no `structural_report` still gets the rigid motion, the
    deformation and the foundation state, without the stress.
- **`results.structural[]`**, one entry per such equation (not for a topology equation itself: its report is
  `verified`, below):
  - `max_displacement_m`: raw, for information.
  - `deformation {max_m, at_m}`: the displacement minus the rigid motion, i.e. what the part itself deforms.
  - `rigid_motion {rotation_deg, axis, centroid_m, centroid_translation_mm, centroid_translation_m,
    max_displacement_mm, max_displacement_at_m, at_points {<name>_mm}, weighting, note}`:
    - the rigid motion is first order, as linear elasticity represents it: u = t + w x (x - c), with c the
      centroid, t its translation and |w| the rotation;
    - it is fitted by least squares to the vertex displacements, each vertex weighted by its lumped volume (a
      quarter of each adjacent tet), so a locally refined region does not pull the fit;
    - `at_points.<name>_mm` is |t + w x (p - c)| at each named point;
    - above about 10 deg, the linear model's "rotation" also stretches the part.
  - Stress, when E and nu are given:
    - `max_von_mises_Pa` and `max_von_mises_at_m`;
    - `p99_von_mises_Pa`: the volume-weighted 99th percentile over the quadrature points. This is the robust
      figure; the max is one quadrature point.
    - `over_stress_limit_volume_fraction`.
  - `limits {stress, displacement, overall}`:
    - stress is judged on the max;
    - displacement is judged on `deformation.max_m` when the equation has no fixed support (dirichlet or
      rigid), i.e. a part riding on springs or foundations only (trial2-db's ruling);
    - with a fixed support, displacement is judged on the raw displacement. A best rigid fit of a clamped
      cantilever takes out part of its real bending: a 2.09 mm tip passed a 2 mm limit that way.
    - `displacement_judged_on` says which.
  - `foundation[] {on, patch, level, source, kw_Pa_per_m, kt_Pa_per_m, depth_to_bone_m, max_compression_m,
    d_over_h, law_stiffening_at_max, tension_area_fraction, normal_force_N, warnings?}`:
    - `max_compression_m` is the largest u.n into the tissue (outward from the part) over the patch;
    - `law_stiffening_at_max` is the export law's factor (d/(eps0 h))^n at that point, capped at
      `stiffen_max - 1`;
    - `tension_area_fraction` is the share of the patch where u.n < 0: the linear foundation pulls there, which
      tissue cannot.
    - Warnings fire when d/h > 0.5 or the stiffening > 10 %; the linear foundation is then too soft, and these
      are the triggers for a nonlinear foundation and a bone stop.
    - A warning also fires when the tension area is > 10 %: skin glued to the part, so stress and displacement
      there are not physical.
  - `why`: one line made of the failed limits (p99 and the worst point for stress) and the foundation warnings.
    A failed `overall`, and every foundation warning, also go into the result's `warnings`.
- **Topology.**
  - The verification sub-study runs the same report, using the block's E, nu and the new block key `points`.
  - `verified` gains `deformation`, `rigid_motion`, `p99_von_mises_Pa`, `foundation` and
    `displacement_judged_on`.
  - `verified.limits.displacement` is judged as above: on the deformation when nothing fixes the part. This
    CHANGED in r105: it was always the raw displacement. `verified.max_displacement_m` stays raw.
  - `verified.peak_at_pinched_join` and `peak_to_pinched_join_m`: the stress peak lies within the filter radius
    of an edge- or vertex-only join, so it is a singularity of the extracted mesh. `why` then says "at a pinched
    join (singular)" next to the p99. Up to 500 join locations are kept (was 20).
  - Foundation warnings are topology warnings ("verification foundation: ...") and go in `verified.why`,
    whatever the verdict.
  - `grey.cut_layer_churn` (info only): the share of the cut layer new to it per iteration, averaged over the
    settle window. It catches a surface that keeps sliding, which `flip_fraction` cannot see. History entries
    carry `cut_layer_churn`.

### 39.3 Straps (r106)

For trial2's cuff, which is held on the thigh by webbing straps behind the leg. Straps are a verification feature:
they run in an ordinary linear static elasticity study on a finished part, and the EA x pretension matrix is a
`study.sweep` (section 56) over study parameters.

- **Boundary type `strap`.**
  - Written as `{"equation": "el", "type": "strap", "z": "110 mm", "width": "38 mm", "EA": "strap_EA",
    "pretension": "strap_T0", "wearer": "<path to joints.json>", "segment"?: "thigh", "part"?: "<part>",
    "anchors"?: ["<region at one edge>", "<region at the other>"], "length"?: ..., "end_thickness"?: ...}`.
  - Each number is a value with units, a plain number in SI, or the name of a study parameter or constant (an
    expression). Use a parameter for anything a sweep varies.
  - The strap is a horizontal loop at height `z` in the wearer frame, with the limb's axis along z. The wearer
    export's `files.<segment>.stl` (in its `units`, mm by default) gives the limb. The part must be in the same
    frame.
  - `part` defaults to the equation's first part. `pretension` defaults to 0.
- **Geometry.**
  - The free arc is the widest angular gap of the part's surface in the band z +- width/2, about the centroid of
    the limb's cross-section at z. The arc must be at least 20 deg.
  - The two end faces are the part's boundary facets within 8 deg of the gap's edges whose outward normal points
    into the gap (`n.e_theta` > 0.7).
  - The anchor patches are the end faces inside the band. With `anchors`, they are the named regions inside the
    band, assigned to the nearer edge.
  - `L0` = the limb's cross-section arc across the gap + the two run-ins (anchor centroid to the limb surface).
    `length` overrides it.
  - At each anchor, the strap direction is the limb contour's tangent at the nearest point, pointing into the
    free arc.
- **Refusals** (a solve error naming the strap):
  - the band overhangs an end face, i.e. the end face's z range does not cover z +- width/2 within 0.5 mm. The
    engine never clips the band.
  - an anchor is more than 30 mm from the limb surface (the wearer frame is not the part's);
  - the limb has no cross-section at z;
  - no end face at an edge;
  - straps on an equation with a `topology` block (validation, `not_supported`).
  - straps in anything but a linear static solve: no time, nonlinearity, contact, `rigid` or complex fields.
- **Model.**
  - Each strap has one tension T = T0 - (EA/L0) g.u. g spreads the strap direction over each anchor patch (an
    area mean), so -g.u is the strap's stretch, and the part carries T g: a uniform traction of T/A along the
    strap at each anchor.
  - The system is (K + sum_active (EA/L0) g g^T) u = f + sum_active T0 g. K is factored once. K^-1 f and
    K^-1 g give every active set by Woodbury, with no refactor.
  - Tension only: a strap whose T < 0 is dropped, and a dropped strap that would stretch is re-added. Up to 10
    passes. A set that cycles or does not settle is a solver error.
  - EA = 0 with no pretension is exactly no strap.
- **Report: `results.structural[].straps[]`** (a strap alone makes the equation report, as a foundation does):
  - `where`, `z_m`, `width_m`, `EA_N`, `pretension_N`, `L0_m`, `length_from`;
  - `wrap {arc_m, run_in_m, limb_perimeter_m, free_share}`;
  - `tension_N`, `strain` (T/EA), `active`, `stretch_m`, `force_on_part_N` (T times the sum of the two
    directions);
  - `anchors[] {edge_deg, anchor_area_m2, band_end_face_area_m2, anchor_area_ratio, centroid_m, direction,
    displacement_along_strap_mm}`;
  - `note`, `warnings?`.
  - Also `strap_active_set_passes`. `foundation[]` entries gain `force_N`, the Winkler traction's resultant, so
    that applied load + foundation + straps sum to zero.
  - The rigid motion, the deformation and the stress (section 39.2) include the straps.
- **Warnings** (in the result's `warnings`, as "strap: ...", and in `why`):
  - strain over 5 %: outside a linear EA for webbing (rough);
  - `anchor_area_ratio` under 50 %: "anchor patch mostly removed: add the anchor regions to topology keep".
    - The reference area is width x the end wall's width. That wall width is the median, over z slices of
      width/4 (at least 2 mm), of the end face's extent across the wall, so a hollowed band does not lower it
      while most of the end's height is intact.
    - `end_thickness` sets it.
    - On trial2's intact sleeve domain the ratios read 0.91 and 0.99.
  - A slack strap is reported (`active` false), not warned.
- **Topology and straps.**
  - Straps are not carried by the OC loop, so `keep_bc_regions` does not protect their anchors.
  - **A topology run whose result will be verified with straps must list the anchor regions in `keep`.**
    Otherwise the run can hollow the end walls the straps pull on, and the verification then anchors to what is
    left (and warns) or refuses.
- **Limits.**
  - The strap is frictionless on the skin.
  - The tissue under the strap, in series with it, and the buckle's compliance are not modelled.
  - The strap direction is fixed at the undeformed geometry (small displacement).
  - The anchor force is a uniform traction over the patch. A real slot or rivet is not modelled, so the stress
    at the hardware is understated.
  - The foundation `level` is a string, so kw low/high is two study copies, not a sweep.

## 40. Links to external services (CR-circuits-1)

Status (r53): shipped in engine 76c6516 and anvil-circuits 3e2afe7 (circuitsd link.plan/push/update/temperatures). Implemented by both: a citation is shipped only where both services reach r53.

A **link** records that some parts and parameters in the project were
generated from a document another service owns. The first such service is
anvil-circuits (a KiCad board becomes parts; component power becomes
parameters). The engine does not know what a PCB is: it stores the
record, enforces ownership, and propagates staleness. The external service
is an ordinary API client and writes geometry and parameters with the
existing ops.

**Project document.** A new top-level list, `links`:

```json
"links": [{
  "id": "blinky",
  "service": "anvil-circuits",
  "kind": "pcb",
  "source": {"file": "electronics/blinky/blinky.kicad_pcb",
             "hash": "sha256:3f1c...", "label": "blinky rev B"},
  "parts": ["blinky_pcb", "blinky_U1", "blinky_D1"],
  "parameters": ["P_blinky_U1", "P_blinky_D1"],
  "basis": {"P_blinky_U1": "estimate", "P_blinky_D1": "spice"},
  "status": "fresh",
  "updated": "2026-11-24T02:30:00Z"
}]
```

- `id` is unique in the project. Part ids and parameter names a link owns
  should be prefixed with the link id, which is the service's job, not
  something the engine enforces.
- `source.file` is relative to the project file's directory. `source.hash`
  is the service's hash of the source document at the last update. The
  engine never reads the file itself.
- `basis` is free text per parameter, stating how the value was obtained
  (`spice`, `run`, `estimate`, ...). The UI shows it next to the value.
- `status` is `fresh | stale | broken`:
  - `fresh`: the owned items match the source as of `updated`.
  - `stale`: the source changed since; the owned items are the old ones.
  - `broken`: the source is missing, or the service reported it cannot
    produce the items (with `status_detail`).

**Ownership.** Each owned part and owned project parameter carries
`"origin": {"link": "<link id>", "ref": "<service-side id, e.g. U1>"}`.
- Any client may still edit an owned item. That edit marks it
  `"origin": {..., "override": true}`, and `link.update` does not overwrite an
  overridden item. Instead it reports the item in `skipped_overrides`.
  `link.reset_override {link, item}` clears the flag; the next update
  rewrites the item.
- `part.delete` or deleting a parameter that a link owns removes it from the
  link's `parts`/`parameters` and is recorded as an override. A later
  update does not resurrect it.
- Locks (section 23.2) apply to owned items like any other.

**Methods.**

| Method | Reply / behaviour |
|---|---|
| `link.put {link}` | Creates or replaces the record (not the items). Returns `{id}`. One history entry. |
| `link.get {id}` / `link.list` | `{link}` / `{links}` |
| `link.update {id, source: {hash, label?}, parts: [{id, material, features, origin}], parameters: {name: {value, source, origin}}, basis?}` | Replaces the link's owned parts and parameters with the ones given, in **one history entry** labelled `Update link <id>`, and sets `status: fresh` and `updated`. Parts and parameters the link owned before and that are absent now are deleted, unless overridden. Overridden items are left alone and listed. Reply: `{revision, added, changed, removed, skipped_overrides}`. Idempotent: the same payload twice yields no change on the second call. |
| `link.mark_stale {id, source_hash, detail?}` | Sets `status: stale` (or `broken` with `detail`) when the service sees its source change. It is not a history entry, since it changes no geometry, but it is saved with the document. |
| `link.delete {id, keep_items: bool}` | Removes the record. With `keep_items: false` it also deletes owned, non-overridden items. One history entry. |
| `link.reset_override {id, item: "part:<id>" \| "param:<name>"}` | Clears `override`. |

Notification: `link.changed {id, status, revision?}`.

**Staleness propagation.**
- A study whose equations, boundary conditions or interfaces use a parameter
  owned by a `stale` or `broken` link, or whose regions include an owned part
  of such a link, reports `stale_links: [ids]` in `study.get` and its
  result. The results stay visible and are drawn with the stale marking that
  the UI already uses.
- `link.update` changes parameters and geometry through the same paths as
  `param.set` and `feature.*`, so dependent results go stale by the existing
  rules. The link adds nothing new there.
- A performance requirement evaluated on such a result reports
  `status: warn` with `detail: "uses stale link <id>"` instead of `pass`.

**Parameter sources.** A parameter owned by a link may use
`"source": "<service>:<link id>#<ref>"`, e.g. `"anvil-circuits:blinky#U1"`.
This satisfies the rule that every constant with a physical value carries a
source (section 4). The engine does not resolve it; the UI shows it as
a citation and can ask the named service for details.

**Who calls what.**
- The service calls `link.put`, `link.mark_stale` and `link.update` with
  `engine.hello {client: "<service name>"}`, e.g. `anvil-circuits`. History
  shows the service as the source.
- `link.update` is called only when the user presses "Update" on the link's
  layer, or when an agent asks the service to update it. It never runs
  automatically on a file save, because silent geometry changes under a
  model the user is working on are worse than a visible stale badge.
- The app shows links as layers, with a link badge (`fresh`, `stale`,
  `broken`, override count). The layer's actions are Update, Open in
  Electronics, Detach (`link.delete keep_items: true`) and Delete.

**Not in scope.** Importing geometry files (STEP) is a separate, optional
CR. Two-way automatic sync is out of scope: the user decides when a link
updates.

## 41. User context on agent calls (2026-11-24)

`agent.ask` and `agent.advise` accept an optional
`where: {workspace: "model" | "electronics", stage?: "schematic" | "board" | "firmware" | "run" | "case", selection?: [{service: "engine" | "anvil-circuits", kind, id, label?}], link?}`.
- `kind` is one of `part | face | symbol | footprint | net | pin | diagram_part | wire`.
- When `where` is absent, behaviour is as before (model workspace, no
  selection).
- It is named `where`, not `context`, because `agent.advise` already has a
  free-text `context` field (section 37).
- When `where.selection` and `ui.state` both exist, `where` wins for that
  call. A stale link named in `where.link` is mentioned first.
- The app fills it on every call.
- The agent states the context up front, like annotations and locks, and
  routes electronics questions to anvil-circuits tools once they exist.
- Link updates remain proposals only (section 40).

## 42. Agents may name faces (2026-11-24)

**Reverses** the earlier rule that an agent may name only faces the user
marked. Evidence: both blind reviewers never got a single "will it hold"
answer, because every study stalled on a "name these faces → Apply"
handshake.
- Naming a face is metadata, not a model change. An agent connection may
  `region.set` a NEW region name on any face.
- It may never redefine or delete an existing region, and never touch
  locked parts.
- Each such region is recorded in history (undoable, source agent), listed
  in the answer ("I named bracket.wall_face and bracket.load_face"), and
  highlighted on request.
- Everything else that changes the model stays proposal-only.

## 43. Plain mode: audience and parameter labels (2026-11-24)

- `agent.ask` and `agent.advise` accept `audience: "plain" | "engineer"`
  (default `engineer`).
  - With `plain`: the answer starts with the PLAIN line (yes/no, margin,
    weak point) and `final.make`, in shop language.
  - Raw steps, expressions and internal names go behind details.
  - The numbers and checks are identical in both modes; only the wording
    changes.
- Parameters may carry an optional `label` (e.g. `"Arm length"`) and
  `group`. The UI shows "Arm length 200 mm", and agents set labels on
  parameters they create.
- `param.set_label {name, label, group?}` is undoable.

## 44. Holes placed from edges (CR-29, r60)

`hole` gains `at`, an alternative to `c`:

```json
{"op": "hole", "id": "h1", "on": "e1.top", "d": "6 mm", "through": true,
 "at": {"from": [{"edge": "edge:e1.side.0&e1.top", "distance": "edge_off"},
                 {"edge": "edge:e1.side.1&e1.top", "distance": "12 mm"}]}}
```

Edge refs are the existing stable scheme `edge:<faceA>&<faceB>[k]` (the same as fillet and chamfer use).

- The centre is the intersection of the two lines offset by `distance` from the two named edges, toward
  the inside of the face. Distances are expressions and bind to parameters.
- The two edges must be straight, lie on the hole face, and not be parallel; otherwise the feature fails
  with a named error.
- An edge ref that no longer resolves makes the feature fail rebuild with a named error. The hole does
  not move to a guessed position.
- `c` stays valid (measured from the face frame origin, the face centre). When a rebuild moves a
  `c`-positioned hole relative to its face's edges (the sorted distances from the centre to the face's
  straight edges change by more than 1e-7 m), `param.set` returns `warnings: [...]`:
  "hole h1 is placed from the face centre and moved with it; use 'at' to fix it to the edges". The app
  may offer a one-click conversion to `at`.
- `at` and `c` together are an error.

## 45. study.eval (CR-27, r61)

`study.eval {id, expr, region?, time_index?}` -> `{value, unit, kind: "scalar"|"vector", stale?}`.
Read-only, not a history entry.
- `expr` uses the requirement grammar over the study's parameters and constants, the project's
  parameters, geometry (`area`, `volume`, `length`, `mass`) and the result's scalar quantities.
  Examples: `p_shelf`, `p_shelf*area(bracket.shelf)`. A top-level `[a, b, c]` is evaluated per
  component and returned as a vector (a traction for a load glyph).
- **No field reductions** (`max`/`min`/`mean`/`integral`/`flux` over a field). The server keeps no
  solution fields after a solve (they live in the solve child), so these are refused with a pointer to
  requirements, which run inside the solve. (Narrowed at implementation, r61a.)
- `region`, when given, replaces `$region` in `expr`, so one expression serves every load region.
- `unit` is a named SI unit when one matches (Pa, N, J, W, ...), otherwise SI base units.
- A study with no result fails with `validation` ("not solved"). A result older than the project's
  last change is answered with `stale: true`.
- `time_index` selects a step of a transient result (default: the last).

## 46. extrude.on as a list (CR-28, r62)

- `on` may be a list of face refs. Each face moves along its own normal, one operation per input face
  (fusing coplanar neighbours gives the same solid as one joint push, and keeps one ref set per input
  face; r62a).
- One feature id. Result refs are `<fid>.top.<k>` and `<fid>.side.<k>.<j>`, with k the input face's
  position in the list.
- A list mixing sketch profiles and faces is a validation error.
- A single string that matches several faces keeps the joint push and its old refs when the faces are
  coplanar and face the same way. Otherwise each face moves along its own normal, with `.<k>` refs.
  That replaces the interim rule (a clean error).

## 47. time_convergence at about 1x memory (CR-31, r63)
<!-- audience: not-agent -->

The halved-step re-solve no longer keeps a second full transient. It streams, keeping only the series of
the requested outputs and quantities read by requirements, plus the end state, and compares them on the
fly. The reported check is unchanged in shape. Reason: on the rocket wall plastic study, the old method
was killed at its 3.0 GiB cap, against 2.26 GiB for the plain run.

## 48. pattern and mirror (CR-30, r64)

```json
{"op": "pattern", "id": "p1", "of": ["h1"], "kind": "linear", "count": 4,
 "spacing": "15 mm", "direction": [1, 0, 0]}
{"op": "pattern", "id": "p2", "of": ["h1"], "kind": "circular", "count": 6, "angle": "360 deg",
 "axis": {"origin": [0, 0, 0], "direction": [0, 0, 1]}}
{"op": "mirror", "id": "m1", "of": ["e2", "h1"], "plane": "XZ" | "<planar face ref>"}
```

- They re-apply the tool shapes of the listed features (not the whole body) at each copy, in the mode
  each feature had (add or cut). Editing a seed edits every copy.
- Copy 0 is the seed itself. Refs are `<fid>.<k>.<seed ref>` for copy k >= 1. They stay stable while
  `count` does not drop.
- A circular `angle` of 360 deg spaces the copies evenly without duplicating the seed.
- Previewable through the normal feature.add dry run.
- A listed feature that comes after the pattern, or a copy entirely outside the body for a cut, is an
  error. Copies that miss the body for an add are allowed.

## 49. Checks never skip silently; results carry their checks version (r66)

- **not_run, never absent.** An automatic check that cannot apply to a study reports
  `{"status": "not_run", "detail": "<quantity>: not run: <reason>"}` instead of being left out.
  - field_bounds reasons: a vector field, a nonlinear equation, a volume source, terms reading another
    field, a varying boundary value, a prescribed flux, a non-constant initial value, or the check
    itself failing.
  - interp_range: a table missing at solve time.
  - A balance with no balanceable equation (all plastic, topology or eigen) is `not_run`, not `pass`.
  - mesh_convergence and time_convergence with nothing to compare are `not_run`.
  - A failure of the part-contact check at validate is a warning.
  A `not_run` never counts toward "all checks passed".
- **field_bounds** also bounds a Robin term `h(x) (T_ref - T)` with spatially varying h, whenever
  `-g0/g1` is a constant. It sees sources on every part of a multi-part equation, including
  `inside(part)` terms.
- **Stamp.** Every study result carries `checks_version` (an integer, now 2) and `engine_rev` (the
  engine's git short rev, or `v<package version>` outside a checkout). The `engine.hello` reply carries
  the same two keys. A result with an older or missing `checks_version` was checked under rules since
  corrected; clients flag it and offer a re-solve.
- **Contact warning (validate).** A multi-part PDE whose parts form groups that do not touch
  (distance > 1e-7 m) warns, naming the groups, unless the equation sets `"disconnected_ok": true`.
- **Sketch extrusion** follows the sketch plane's normal, independent of the polygon's winding.

## 50. max/min of a field over a region in study equations (CR-32, r67)

Status (r80): shipped in engine 469e5c0.

- In an algebraic equation, `max(f, R)` and `min(f, R)` take the extreme of the field `f` over region
  `R`: a part (`chip`) or a face region (`bar.bottom`).
- The reduction is the requirements' own, one shared function: the extreme over the region's mesh
  vertices. A vector field uses its magnitude. The result has the field's unit.
- In a transient the quantity is a series, the spatial extreme at each saved step. `max_t(...)` of it
  equals the requirement's worst moment.
- `max(a, b)` / `min(a, b)` of two scalars keeps its ordinary meaning. Only the form (field, region) is
  a reduction.
- **Vertex vs field extreme (measured):**
  - Linear (P1) fields, the default for scalar PDEs, peak at vertices, so the vertex extreme is exact:
    0.0000 K on the rocket wall at 5 mm and 4 mm.
  - Quadratic (P2) fields can peak at an edge midpoint or inside an element. On a 0.5 W chip on a
    convectively cooled plate (1.5 mm mesh, order 2), the vertex max is 422.878 K and the max over all
    P2 nodes plus order-8 quadrature points is 422.959 K: 0.080 K below, 0.062% of the rise above ambient.

## 51. Assembly and motion (CR-motion-1, r68)

anvil-motion (BogdanStamenovic/anvil-motion, private) is a peer service like
anvil-circuits: a JSON-RPC server on ws://127.0.0.1:7881 that simulates the
assembly with MuJoCo. The full proposal, the A/B measurement behind the seat
design and the reasoning are in anvil-motion docs/CR-motion-1.md and docs/AB.md.
Owners: **E** engine, **M** motion, **A** app, **C** circuits, **K** agent.

### 51.1 Principles (from Bogdan, verified)

- **No joint tool and no joint names.** The user puts a part into or around
  another. Motion recognises the **seat** from the mating faces and moves the
  parts accordingly (the A/B verdict: a recognised constraint, with pure contact
  as the fallback).
- **No built-in actuator or force models.** Everything that pushes, pulls,
  turns or brakes, friction included, is a **motion study** written in the
  study language (anvil-lang). Motion builds in only rigid bodies, contacts and
  recognised seats.
- SI throughout. Every physical constant carries a `source` (section 4).

### 51.2 Project data (E owns; one history entry per user action)

A new top-level `assembly` in the project document:

```json
"assembly": {
  "revision": 12,
  "instances": [
    {"id": "base", "part": "frame",  "pose": {"pos": [0,0,0], "quat": [1,0,0,0]}, "grounded": true},
    {"id": "arm",  "part": "arm",    "pose": {"pos": [0,0,0.05], "quat": [1,0,0,0]}},
    {"id": "pcb",  "part": "blinky_pcb", "pose": {...}, "link": "blinky"}
  ],
  "surfaces": [
    {"instance": "arm", "face": "<stable face ref>", "condition": "greased",
     "record": "surfaces:lithium-grease#mu", "source": "..."}
  ]
}
```

- An instance is a placed copy of a part. Several instances may share a part.
  The **first instance is grounded** by default; the app shows a ground mark.
- `surfaces` hold the per-face condition (dry, greased, oiled, or a record id).
  The record is a cited row in the materials DB (section 7), `kind: surface`,
  with `mu_static`, `mu_kinetic` and optionally `viscous` coefficients, each with
  a source. "Dry" means the material pair's own `mu`.
- Seats are **not stored**. They are derived from the geometry each time and
  cached by M per assembly revision. A stored seat could go stale silently; a
  derived one cannot.
- Methods (E): `assembly.get`, `assembly.instance_add {part, pose, grounded?}`,
  `assembly.instance_set_pose {id, pose}`, `assembly.instance_delete {id, remove_references?}` (section 57.3),
  `assembly.set_grounded {id, grounded}`, `assembly.surface_set {instance, faces,
  condition | record}`, `assembly.bond_set {instance_a, faces_a, instance_b, faces_b,
  kind}` (r79). Each is one history entry, so Ctrl+Z undoes a placement.
  Notification: `assembly.changed {revision}`.
- **Bonds and threads (r79, exo-trial M20).** Two geometry facts M turns into fixed seats; there is no
  fastener or joint op, because joints come from geometry.
  - `assembly.bond_set`: `kind` is `"bonded"` or `"welded"`, or `null` to remove the bond between exactly
    those faces. Stored in `assembly.bonds` as `{instance_a, faces_a, instance_b, faces_b, kind}`, the
    shape M reads. A bond is a fact about two faces (set like grease), not a friction value, so it is not
    a `surface_set` condition. E checks that the faces exist; M reports a bond whose faces do not touch.
  - A hole feature may name its thread: `"thread": "M4x0.7"` (metric, size x pitch in mm). A hole drawn
    at nominal size cannot otherwise be told from a plain fit. `geometry.faces` carries `"thread"` on that
    hole's wall faces; M treats a shaft in a threaded hole as screwed in, as it does a shaft in a
    tap-drill-size hole (8-25 % smaller than its radius).

### What M needs from E (read-only, cached by part revision)

| Method | Reply |
|---|---|
| `part.mass_properties {part}` | `{mass, com, inertia (3x3 about com, part frame), volume, density_source}`: OCC GProp times density |
| `geometry.faces {part}` | `[{ref, type: plane\|cylinder\|sphere\|cone\|torus\|other, area, ...}]`. Plane: `origin, normal, extent (2D bbox in plane axes)`. Cylinder: `origin, axis, radius, axial_range [lo, hi], inner (true = hole)`. Sphere: `centre, radius, inner`. Cone and torus: their axis and parameters. All in the part frame, metres. |
| `geometry.tessellate {part}` | exists: the collision mesh for the fallback (A2) |

`inner` means the material is outside the surface (a bore or a socket). It is
what tells a shaft from a hole.

#### 51.2a As built in the engine (r70)

Status (r70): shipped in engine 2facf67, motion 44924cc, app bd40ca9. Status (r79, bond_set and the hole's thread tag): shipped in engine a014ade, motion 3bf4b53 and 9b4a110.

- **`assembly.get`** replies `{"assembly": {revision, instances, surfaces}, "warnings"?: [...]}`, the
  wrapped form of every engine getter. The warnings name instances whose part no longer exists. They are
  kept, so an undo can restore the part.
- **Ops.**
  - `instance_add` also takes `id?` and `link?`. The default id is the part id, made unique (`arm`,
    `arm-2`).
  - A pose is `{pos: [x, y, z] m, quat: [w, x, y, z]}`. The quaternion is normalised; a zero quaternion
    or non-finite values are rejected.
  - `surface_set` checks every face ref against the part. Condition `"dry"` removes the entries (the
    material pair's own mu applies). A `record` must exist in the materials database.
  - Each op replies `{..., revision}`. `assembly.changed {revision}` is also sent after a
    `history.undo`/`redo` that moves the assembly.
  - **Revision numbers are never reused**: after an undo, the next op takes one more than the highest
    revision issued in the session, so a cache keyed by revision cannot serve a different state.
- **`geometry.faces {part}`** replies `{part, revision, faces: [...]}`. Each face has `ref, index, type,
  area` plus, per type:
  - plane: `origin, normal, x_dir, extent [umin, vmin, umax, vmax]` (u along x_dir, v along
    normal x x_dir); the extent and a cylinder's or cone's `axial_range` are the exact bounds of the face
    (r95; they were taken from thinned tessellation points and could be short by a few hundredths of a mm);
  - cylinder: `origin, axis, radius, axial_range` (along the axis from origin), `inner`;
  - cone: `origin, axis, ref_radius, half_angle, apex, axial_range, inner`;
  - sphere: `centre, radius, inner`;
  - torus: `origin, axis, major_radius, minor_radius`;
  - `other` (with a `note` when OCC could not classify it).
  `inner` is the sign of the oriented normal against the radial direction (verified on a shaft, a bore,
  a ball and a socket).
- **`part.mass_properties {part}`** replies `{part, revision, volume, mass, com, inertia, material,
  density, density_source}`. The inertia is about the centre of mass, in the part frame, in kg m^2.
- **Surface records** (materials database, `kind: "surface"`, id `<a>-on-<b>-<condition>`), with
  properties `mu_static`, `mu_kinetic`, and `mu_static_low`/`_high` where the source gives a range. Seeded
  from The Engineering ToolBox friction table (read 2026-11-24). Each row quotes its source line, and ET
  cites no test method.
  - Ids: steel-on-steel-dry, -greased, -oiled, -castor-oil; aluminium-on-mild-steel-dry;
    brass-on-steel-dry, -greased, -castor-oil; bronze-on-steel-greased; nylon-on-steel-dry;
    ptfe-on-steel-dry.
  - Absent where the source is silent (most kinetic values for lubricated pairs). Not found at all: PLA
    or ABS on steel, viscous coefficients.
  - A record id is written `surfaces:<id>#<property>`.

### 51.3 Seats (M)

Status (r78, seat ids a~b and the sign rule): shipped in motion c9e1b3e, app bf32194.

M recognises a seat between two instances from their faces at the current poses:

| Faces | Seat | Freedoms |
|---|---|---|
| cylinder (outer) coaxial in a cylinder (inner), radii within the fit tolerance, axial overlap | hinge, or cylindrical if no shoulder/face stops the slide | rotate about the axis (+ slide along it) |
| sphere (outer) concentric in a sphere (inner) | ball | 3 rotations |
| prism faces between two opposed plane pairs, parallel | slider | translate along the common direction |
| planes flush, no other pair | resting contact: left to the contact fallback | |
| anything else | contact fallback (A2: cached CoACD hulls) | |

- Axial stops come from faces too: a shoulder plane perpendicular to the axis
  touching the other part's plane becomes a limit. Rotational limits come from
  contact (fallback), not from a typed range.
- **Seat ids and signs (r78).** A seat's id is its two parts' ids joined by `~`, in sorted order:
  `hip_shaft~thigh_strut`. Its value (`angle(s)`, `pos(s)` and their rates) is the SECOND-named part
  relative to the FIRST, whichever is grounded or moving. A hinge's + axis points toward the second
  part's centre of mass; a slider's + is its direction of more travel. So a + torque on a seat gives a
  + angle whichever part is grounded. For the first part's angle write `-angle(a~b)`.
  - The separator is `~`, not `/`, on purpose: the ids before r78 were `moving/other`, and with `/`
    a new id could equal an old one with the opposite sign, so an old study would flip silently.
  - Old `moving/other` ids still work as exact aliases (old frame and sign: identical numbers) with a
    compile warning; `motion.study_validate` returns `migrated` (the study rewritten, negated where
    the frame runs the other way) and `seat_ids_changed`.
  - Seat records carry `moving`, `other` and `old_id`. A client takes the parts from those fields,
    never by parsing the id. Descriptions still read "hip_link turns in hip_shaft's bore".
- Fit: `clearance = r_hole - r_shaft`. Within 0..0.5 mm it seats. A negative
  clearance (interference) is a **press fit**: reported, and treated as fixed
  unless a study says otherwise.
- Clearance is **reported, not simulated** (docs/AB.md): the reply carries the
  radial play and the tilt it allows.
- **Seat ids** are generated as `"<moving instance>/<other instance>"`, with
  `#2` and so on for multiples. The user never sees them; studies, the agent and
  the checks use them.

### 51.4 Motion studies (M validates and runs; E stores; K writes them)

A motion study is a study document (section 4) with `"kind": "motion"`.
- E stores it with `study.put` and treats it as opaque beyond the shared fields.
- `study.validate` and `study.solve` on a motion study reply `not_supported` and
  name `motion.study_validate` / `run.start` at ws://127.0.0.1:7881.

```json
{
  "id": "servo-arm", "kind": "motion",
  "question": "Does the SG90 hold the arm at 90 deg with 50 g at the tip?",
  "parameters": {"Kp": {"value": "2 N*m/rad", "source": "tuning"}, "Kd": {"value": "0.02 N*m*s/rad", "source": "tuning"}},
  "constants": [{"name": "tau_stall", "value": "0.18 N*m", "source": "datasheet:sg90#stall_torque"}],
  "quantities": [{"name": "theta_t", "kind": "scalar", "unit": "rad"},
                 {"name": "tau", "kind": "scalar", "unit": "N*m"}],
  "equations": [
    {"id": "target", "kind": "algebraic", "expr": "theta_t = (pin(\"D9\").pulse - 544e-6 s) / (1856e-6 s) * pi"},
    {"id": "servo",  "kind": "algebraic", "expr": "tau = clamp(Kp*(theta_t - angle(arm/base)) - Kd*omega(arm/base), -tau_stall, tau_stall)"}
  ],
  "apply": [{"torque": "tau", "on": "arm/base"}],
  "couple": {"service": "anvil-circuits", "firmware": "sweep", "wiring": "main", "pins": ["9"]},
  "time": {"end": "5 s", "dt": "1 ms"},
  "checks": ["units", "energy_balance", "time_convergence"],
  "requirements": [{"name": "no stall", "expr": "max(abs(tau)) < 0.95*tau_stall"}]
}
```

### Symbols provided by motion (anvil-lang provider; per-step inputs)

| Symbol | Unit | Meaning |
|---|---|---|
| `angle(s)`, `omega(s)` | rad, rad/s | rotation of a hinge or cylindrical seat (moving relative to other) |
| `pos(s)`, `vel(s)` | m, m/s | translation of a slider or cylindrical seat |
| `reaction(s)` | N | magnitude of the seat's constraint force normal to its free directions (for friction laws) |
| `pos(i)`, `vel(i)` | m, m/s (vector) | an instance's centre of mass |
| `pos(i@p)` | m (vector) | a point fixed in instance i (p in the part frame, e.g. `arm@[0.1,0,0]`) |
| `length(i@p, j@q)`, `rate(i@p, j@q)` | m, m/s | distance between two points and its rate |
| `pin("D9").pulse`, `.duty`, `.level` | s, 1, 1 | from the coupled circuits run (section 6) |
| `<reactor>.p`, `<reactor>.T`, `<reactor>.V` | Pa, K, m^3 | a reactor block (below) |
| `t` | s | simulated time |

### How a study acts on the mechanism: `apply`

| Entry | Effect |
|---|---|
| `{"torque": "expr", "on": s}` | torque about seat s's axis, equal and opposite on the two instances |
| `{"force": "expr", "on": s}` | force along slider seat s |
| `{"force": "expr", "between": ["i@p", "j@q"]}` | positive pulls the two points together (a band, a spring, a cable); applied at both points |
| `{"force": "vec_expr", "at": "i@p"}` | a world-frame force on a point (wind, thrust); the vector is given by components, as `vec(...)` |
| `{"friction": "expr", "on": s}` | a dissipative **bound**: at most this much torque or force opposes the motion at s, with stiction handled by the solver. This is how a friction law is applied. |
| `{"input": "expr", "to": {"part": "pot1", "control": "position"}}` | drives an emulated part's input in the coupled circuits run (a potentiometer on a shaft, a limit switch) |

**Friction by default.** Bogdan: "friction applies like normal". So when no
study applies friction at a seat, M adds the Coulomb template
`{"friction": "mu*r*reaction(s)", "on": s}` with mu from the surface condition
(or the material pair) and r the seat radius. The run's report says so and cites
the mu record. A study replaces it by applying its own friction at s (viscous,
Stribeck, anything expressible).

### Reactors (stateful Cantera, owned by M)

```json
"reactors": [{"id": "gas", "mechanism": "gri30", "initial": {"T": "293 K", "p": "1 atm", "X": "..."},
              "volume": "V0 + A_piston*pos(piston/cylinder)", "heat_loss": "h*A_wall*(gas.T - T_air)"}]
```

M advances a Cantera reactor network in lockstep with the physics step, with
the volume from the expression. `gas.p` and `gas.T` are then symbols, so a piston
force is `{"force": "(gas.p - p_atm)*A_piston", "on": "piston/cylinder"}`.

### Checks (M; results carry the checks version, as in section 49)

- `units`: anvil-lang at compile.
- `energy_balance`: the work of applied forces minus friction dissipation,
  against the change in kinetic plus potential energy. Fails above 1 % of the
  largest energy term.
- `time_convergence`: rerun at dt/2 and compare the declared outputs. Fails
  above 1 %.
- Always on, never silent (section 49):
  - `loop_gap`: the closure residual of a closed chain, flagged above 0.1 mm;
  - `penetration`: fallback contact deeper than 0.5 mm;
  - `seat_limits`: time spent against an end stop, reported per seat;
  - `realtime`: the achieved real-time factor.
- `clamp(x, lo, hi)` and `sign(x)` come with anvil-lang step 2 (anvil-f8, agreed); until then `max(lo, min(hi, x))`.
- **Requirements over time follow section 36**: `max()`/`min()` range over every saved step, `max_t()`/`min_t()` give the time of the extremum. So `max(abs(tau)) < 0.95*tau_stall` means the worst moment.
- **Stall and other domain limits are requirements, not motion code.** For
  example `max(abs(tau)) < tau_stall` reports "needs 0.31 N·m, rated 0.18 N·m".

### 51.5 Motion service API (M, JSON-RPC 2.0, ws://127.0.0.1:7881)

Status (r77, recorded-run format): shipped in motion 4d1bbee and 27ce185.

The conventions of sections 6 and 9: errors carry `data.kind`, and
notifications go to every client of the session.

| Method | Reply |
|---|---|
| `motion.hello {client}` | `{version, mujoco, anvil_lang}`. State is **per connection**, as in circuitsd: each client calls `assembly.load` after hello and again on reconnect. Connections on the same project share the cached model. |
| `assembly.load {project?, engine?}` | M fetches the assembly, faces, mass properties and meshes from E and builds the model (cached per revision). `{revision, seats, warnings}`. Reloads itself on `assembly.changed`. |
| `seats.list` | `[{id, a, b, kind, frame, freedoms: [{kind: rot\|trans, axis, origin, range?}], clearance, faces, fit: clearance\|press}]` |
| `place.preview {instance, pose, revision}` | `{snapped_pose \| null, seated_on: [{instance, face}], freedoms, revision, stale: bool}`. Read-only. **At most 30 ms.** |
| `drag {instance, target_pose, revision, grab?}` | `{poses: {instance: pose}, residual, grab_pos, at_limit: [seat ids], revision, stale}`. `grab` is the point being pulled, in the instance frame (default: its centre of mass), because an instance origin often lies on its own axis, where pulling does nothing. `target_pose.pos` is where that point should go. Kinematic, within the seats' freedoms, closed loops included. **At most 30 ms.** |
| `motion.study_validate {study}` | `{issues}`: units, symbols, seats, apply targets |
| `run.start {study, overrides?, realtime: true\|false}` | `{run_id, series: [{name, unit, label?}]}`, so plots have units before the first frame. Streams `motion.frame`. Real time is paced to the wall clock; `false` runs as fast as it can. |
| `run.pause / run.resume / run.stop {run_id}` | |
| `run.seek {run_id, t}` | scrubbing a recorded run: one `motion.frame` at t |
| `run.result {run_id}` | `{status, series: {name: {unit, t[], v[]}}, checks, requirements, poses_blob}` |
| `run.list` | the recorded runs for this project: `[{run_id, study, started, duration_s, frames, status}]` |
| `run.delete {run_id}` | deletes a recorded run. The app asks the user to confirm first: recorded runs are user data and are **never deleted automatically**. |
| `surfaces.list` | `[{id, label, mu_static?, mu_kinetic?, viscous?, source}]`: the surface-condition records (dry, greased, oiled, ...) from the shared materials DB, for the picker |

`motion.frame {run_id, frame, t_sim, poses: {instance: {pos, quat}} (only those
that moved), values: {name: v}, events?: ["seat arm/base hit its end stop"]}`
arrives at about 30 Hz. `motion.done {run_id, status, checks, duration_s, frames}` follows at the end.
`run.result` also carries `duration_s` and `frames`.

- `revision` on preview and drag: a call naming an older assembly revision
  still answers, but with `stale: true`, so the app never draws a ghost from
  outdated seats.
- Runs are recorded under `<project dir>/.anvil-motion/<project stem>/runs/<run_id>/` (r77):
  - `result.json`: the run's result without its arrays;
  - `series.bin`: `[u32 header length][JSON header][data]`. The header is
    `{"format": 1, "names", "units", "n", "layout", "dtype": "float64-le"}`; the data is `t`, then
    one column per series. A reader refuses an unknown major `format` with a message naming it;
  - `poses.bin`: little-endian float32 `[t, (pos3, quat4) per instance]` per frame, with a JSON
    header naming the instances.
  Runs recorded before r77 (`series.json`) are still read. **Readers of these files:** anvil-motion
  only (`records.py`). The app and the agent get series through the API (`run.start`,
  `run.result`, `sweep.rerun_point`), never from the files, so a storage change touches motion alone.
- **Speed bars**, measured on archserver and reported in `run.result.checks`:
  - Play on 20 parts with firmware co-simulation: at least 1x real time;
  - preview and drag: at most 30 ms;
  - first motion: at most 1 s with the model cached;
  - from changing a slider to the new run starting: at most 1 s.

### 51.6 Co-simulation with circuits (C; agreed with anvil-circuits-13)

- **M owns the clock.** With `couple` in the study, M starts a circuits run
  (`sim.start`, paused) and calls `sim.step {seconds: dt, pins, inputs}` once
  per physics step. The reply is `{t_sim, pins: {"9": {level, duty, last_pulse_us (µs, wire name; `pin().pulse` is it in seconds),
  edges, edges_truncated?}}}`.
- `inputs` are applied at the start of the step.
- AVR and RP2040 lockstep exactly. **ESP32 cannot**, so M refuses to couple it,
  naming EMULATOR_TIMING.md.
- `pin("D9")` uses Arduino pin names, as in the circuits Run-stage wiring.

### 51.7 App (A)

- The Assembly workspace: place by drag with snapping (`place.preview`), handles
  from `freedoms`, drag (`drag`), a surface-condition picker writing
  `assembly.surface_set`, Play/Pause/scrub on `run.*`, and live plots from
  `values`.
- Commits go to E (`assembly.instance_set_pose` and so on), never to M.

### 51.8 Agent (K)

- Writes motion studies the way it writes FEM studies.
- Gets the seat ids from `seats.list`.
- Datasheet constants come in as cited records: the hobby servo and DC motor
  records follow rev-vscode's constants.json shape (`verified: true|false`).

### 51.10 As built (r68b, 2026-11-24)

Status (r72a): shipped in motion 5d69363, app 35f572e and 6f88235.

What changed between the CR and the running service (anvil-motion 99e11ca and later):

- **run.start** `{study, overrides?, realtime, duration?, couple?, time?}`. `couple`
  and `time` merge into the study's own blocks for this run only. The reply adds
  `t_end`.
- **motion.frame** adds `progress` (0..1) and `eta_s`: a wait is never silent.
- **Firmware coupling modes** (each run's notes say which applies):
  - *One-way* (no `input` entries: pins only flow out of the firmware): 20 ms of
    1-step pin summaries per call (circuits `sim.step sub`), pipelined. It is
    identical to lockstep.
  - *Two-way*: inputs are sampled every `couple.exchange` (default **"5 ms"**) and
    pins come back per step. `"1 ms"` is exact lockstep.
- **Checks added**, each with a detail that names the worst output and the check's
  own cost:
  - `time_convergence`, when the study asks for it: a rerun at dt/2;
  - `exchange_convergence`, on by default for two-way with an exchange of more
    than one step: the first 0.5 s rerun at per-step exchange. Turn it off with
    `couple.exchange_check: false`.

  Both fail above 1 % of the output's range. Both run after the run, so first
  motion is never delayed.
- **remedy.** A failed convergence check carries
  `remedy {label, run_start}`. `run_start` is a parameter set to merge into a new
  `run.start`, e.g. `{"couple": {"exchange": "1 ms"}}`, with the measured speed
  in the label. The app offers it as one action.
- **penetration** fails only on contact depth held for 20 ms, the limit being
  0.5 mm. The impact peak (pair and time) is reported separately as
  `impact_penetration`, status `info`. Reason: at 1 ms a part landing at 6 m/s
  travels 6 mm before its first contact exists. Measured: peak depth does not
  shrink with solimp; it does shrink with dt.
- **Engine replies** as built: `assembly.get` -> `{assembly, warnings?}`.
  `geometry.faces` planes carry `x_dir` and `extent [umin, vmin, umax, vmax]`;
  motion normalises them.

- **Playback** (r72a). If a real-time run cannot keep up (under 0.9x after
  0.2 s), it announces once
  `motion.mode {run_id, mode: "computing", rate, eta_s, detail}` and computes
  ahead; frames and progress keep coming. When it is done,
  `run.play {run_id, speed?, from_t?, frame_hz?}` replays the recording paced to
  the wall clock (speed 1 = true time, 0.01 = 100x slow motion), with frames
  marked `playback: true`, and finishes with `motion.played {run_id, frames}`.
  Chemistry runs this way: demo 4 computes at 0.03x.
- **Declared free parts.** A study's `"free": ["ball"]` lists the parts meant
  to fly. `free_parts` passes them and asks about any other unseated part:
  "pin isn't seated in anything and fell 1.23 m: was it meant to sit in
  something?"
- **Requirements** in results carry `value` (the evaluated left side) and
  `unit` (SI base). A study's `"metrics": [expr, ...]` come back as
  `run.result.metrics`.

### 51.11 Motion features shipped without a section (r82)

Status (r82): shipped in anvil-motion, per item below (all on its main and live on 7881).
These were built and shipped before any section described them (anvil-motion-dd's list,
accepted by manager-18, 2026-11-26). Their full forms, tested as printed, are in
`anvil-motion --help` and anvil-motion's docs/AUTHORING.md; `motion.hello` lists them by
name in `features`.

| Feature | Form | Status |
|---|---|---|
| Clearance over a seat's range | `seat.clearance {seat, from, to, steps}` -> min, first_contact up/down from where the seat is, summary | shipped in anvil-motion 44f5614, direction fix 6459007 |
| Render a recorded run | `run.render {run_id, out \| mp4, frames_dir, fps, size, speed, camera, gl, floor, title, time, show}`, with `motion.progress {op: "render"}` | shipped in anvil-motion 3743b6c, b1f1fb1, f0952f9, 6cb6696 |
| Prescribed motion | study `apply` entry `{"prescribe": EXPR, "on": SEAT, "name": DRIVE}`; the drive series and `result.drives` | shipped in anvil-motion 969c007, exact since 6cb6696 |
| Tables | study `tables [{name, unit, t, v, interp: linear \| step \| minjerk \| pchip \| cubic}]`, read with `table("name")`; a jump warning | shipped in anvil-motion 969c007, 6cb6696 |
| Context bodies | study `context [{id, box \| stl (+unit) \| mesh, pose, keyframes, collide, color}]` | shipped in anvil-motion f0952f9, 6cb6696 |
| Stops per freedom | `checks[seat_limits].stops`: per freedom (turn or slide) and end, value, first reached, duration; contacts with a third part as stops outside the seat | shipped in anvil-motion 6459007 |
| Starting runs counted | `motion.status.starting` | shipped in anvil-motion d5ab594 |
| Recorded shapes | recorded runs gain `shapes.bin` (format 1), so a run renders with no project | shipped in anvil-motion 3743b6c |
| CLI | `anvil-motion spec \| suggest \| runs list \| runs prune \| render` | shipped in anvil-motion fa6bf9e, 4d1bbee, 3743b6c |
| Hello | `motion.hello -> {contract, features, commit}` | shipped in anvil-motion 69a98f4 |

### 51.9 Not in this CR

- ESP32 free-running coupling, labelled approximate.
- Simulating clearance as play (opt-in A1 later).
- Loops closed by a slider, cylindrical or planar seat.
- ESP32 lockstep.
- Flexible bodies.
- Sweeps (M4; a separate CR).

## 52. The study language is a shared package: anvil-lang (r69)

Status (r75): shipped in engine cd002fd (anvil-lang pin 1d8fd1f).
<!-- audience: not-agent -->

- **What.** The study language's units, expressions, chemistry, mechanisms and materials database live in
  the package `anvil-lang` (repo BogdanStamenovic/anvil-lang, private): modules `anvil_lang.units`,
  `.expr`, `.chem`, `.mechanisms`, `.materials`. The engine and anvil-motion both depend on it.
- **Pinned revision.** The engine pins one exact commit in `engine/pyproject.toml` and `engine/uv.lock`:
  currently **1d8fd1f1c774ef0ca2cfe161cd79aa9e8c58897c** (over SSH: `ssh://git@github.com/BogdanStamenovic/anvil-lang.git`). anvil-motion pins the same commit. A grammar
  change is a change to anvil-lang plus a CR here naming the new commit.
- **Runtime truth.** `engine.hello` reports `lang_rev`: the commit of the `anvil_lang` actually imported,
  or `path:<dir>` when it comes from a source tree (an eval snapshot). A harness asserts it.
- **Engine modules are aliases.** `anvil_engine.units|expr|chem|materials|mechanisms` are the same
  module objects as anvil-lang's (`sys.modules` aliases). Imports, private names and exception identity
  are unchanged.
- **What stays in each consumer.** Weak-form lowering (`lower`), meshes, FEM solves and the FEM domain
  checks stay in the engine. Rigid-body stepping and its checks stay in anvil-motion. Each consumer owns
  its clock.
- **Language additions with this section.**
  - `abs(x)` keeps x's dimension (scalars). Before, it demanded a dimensionless argument.
  - `sign(x)` is dimensionless and takes any scalar.
  - `clamp(x, lo, hi) = min(max(x, lo), hi)`, so lo and hi must carry x's dimension.
- **`anvil-lang check STUDY.json [--project P]`.** An offline lint of parse errors, unreadable units,
  undeclared or reserved names, and dimension mismatches on fully declared equations. Names only the
  engine can resolve are info, never errors. Every engine example study lints clean.
- **Verified at the split.** The full engine suite ran before (123 passed) and after (124 passed: the
  added test checks the aliases and lang_rev). Of the 356 recorded result values, 349 were bit-identical.
  The other 7 are the measured run-to-run noise class: eigensolver starts (7.4e-10 relative), a
  near-zero rigid-mode eigenvalue, a process id, and iterative tolerances.
- **Step 2a (done):** `anvil_lang.system` compiles a study's scalar equations into one per-step function. It
  was generalised from anvil-motion's working compiler, and motion runs on it since 824bc92. Measured per
  call (archserver, 2026-11-24): 0.17 us for the servo law, 0.36 us for a 20-equation chain.
- **Step 2b (done for values):** `anvil_lang.symbols` resolves parameters, constants (values, vectors,
  ranges, `materials:`/`species:` lookups), the predefined unit vectors and project parameters, and the
  engine uses it.
  - Oracle: the full engine suite before (129 passed) and after (129 passed). 349/356 recorded values
    are bit-identical; the other 7 are the pre-declared noise fields.
  - Still in the engine: definitions, the per-part material overlay, chemistry symbols, fields, geometry
    and fluxes.

## 53. Long waits announce themselves: engine.progress (r71)

Status (r71): shipped in engine 557dc11, app 2e44bbd.

Bogdan, 2026-11-24 (verified): no wait of more than about 5 s may be silent. Solves already stream
`study.progress`. Other engine operations that can run long send:

`engine.progress {op, phase: "start" | "done", message, typical_s?, elapsed_s?, ...}`

- `start` carries `typical_s`, a measured typical duration. A client shows elapsed time against it and
  never a frozen screen. `done` carries the real `elapsed_s`.
- First user: building a part from a mesh solid (topology.make_part, opening a project with such a part)
  when its expected time is over 2 s, whether or not the sewn solid is cached. The expectation comes
  from archserver (2026-11-24, after the face-claiming speedup): 9.2 s per 5120-triangle part, so
  t ~ 1.63 (n/1280)^1.25. That is one clean point; the exponent is kept from the earlier two-point fit.
  Extra field: `triangles`. A part reused from the build cache does no work and sends nothing.
- The same day, face-ref matching became about 10x faster (32.4 s -> 3.0 s at 1280 triangles), and
  untouched parts stopped being rebuilt on every edit (a per-part build cache). In anvil-19's scenario,
  four 5120-triangle parts with an edit to the fourth, the edit took 60.2 s before and 8.0 s after.

## 54. Conditions and sweeps (CR-motion-2, r72)

Status (r72, r74a): shipped in motion 60d8cb9 and e57b86a, app 5548862.

Accepted by manager-18 with three fixes (several flips per requirement, untrusted
points, measured memory). The full proposal is anvil-motion docs/CR-motion-2.md.
Owners: **M** motion, **A** app, **K** agent.

### 54.1 One idea: a condition is a named change to one run

Conditions change a run without editing the project or the study. Each kind
says what it changes:

| kind | Changes | Example |
|---|---|---|
| `parameter` | a study parameter (sliders already map here) | `{"kind": "parameter", "name": "V_supply", "value": "5 V"}` |
| `constant` | a study constant, keeping its source and adding "(condition)" | `{"kind": "constant", "name": "mu", "value": "0.1"}` |
| `load` | adds a point mass to an instance at a point (instance frame); mass properties via the parallel-axis theorem | `{"kind": "load", "instance": "arm", "at": [0.1, 0, 0], "mass": "200 g"}` |
| `surface` | the surface condition of faces for this run (dry, greased, oiled, or a record id), as `assembly.surface_set` would | `{"kind": "surface", "instance": "pin", "faces": ["e1.side.0"], "condition": "greased"}` |
| `gravity` | gravity as a vector, or a tilt of the whole assembly | `{"kind": "gravity", "vector": [0, -9.81, 0]}` / `{"kind": "gravity", "tilt": {"axis": [1,0,0], "angle": "30 deg"}}` |
| `exchange` | `couple.exchange` | `{"kind": "exchange", "value": "1 ms"}` |
| `time` | `time.end` / `time.dt` | `{"kind": "time", "dt": "0.5 ms"}` |

- **Supply voltage is not a built-in.** It is a parameter that the study's
  motor law uses. The guide shows the pattern: stall torque and free speed
  scale with V / V_rated for a DC motor, and a hobby servo's datasheet lists
  both points (4.8 V, 6 V).
- **Every value carries units** and goes through anvil-lang, so
  `"200 g"`, `"5 V"` and `"30 deg"` work, and a dimension mismatch is a
  validation error that names the condition.
- **The run records the conditions it ran under** (`run.result.conditions`),
  and the app shows them as chips on the result.

### 54.2 Single runs: `run.start {..., conditions: [...]}` (A's sliders)

- Each slider maps to one condition.
- Changing a slider stops the current run and starts a new one with the new
  conditions.
- Bar: **slider change to new run starting at most 1 s**. Measured today, a
  run starts in about 60 ms (model rebuild + compile). A `load` condition adds
  one mass-property computation per changed instance (microseconds).

### 54.3 Sweeps

`sweep.start {study, conditions?: [...], axes: [...], metrics: [...], mode?: "grid" | "boundary", parallel?: n}`

- `conditions`: fixed for every point (like run.start's).
- `axes`: what varies. Each axis is a condition with `values: [...]` or
  `range: {from, to, steps}` in place of `value`, e.g.
  `{"kind": "load", "instance": "arm", "at": [0.1,0,0], "range": {"from": "0 g", "to": "300 g", "steps": 7}}`.
- `metrics`: expressions over the run's series, in section-36 form, e.g.
  `["final(err_deg)", "max(abs(tau))", "max_t(abs(tau))"]`. They are computed per
  point, as requirements are.
- `mode`:
  - `grid` (default): every combination of the axes' values.
  - `boundary`: one axis only. Motion finds where each requirement flips
    between pass and fail: the grid first, then bisection on **every**
    bracketing pair to 1 % of the axis span. That answers "what is the most it
    can lift?" with a number, not a grid cell.
    - **Several flips are normal.** A resonance, a stall window, or an arm
      passing over the top can flip a requirement more than once. Each flip is
      reported (`flips: n`), and the answer text names every one of them ("passes
      below 180 g and again between 240 and 260 g"). One boundary is never
      presented as the only one when the grid shows more.
    - **Untrusted points.** A point whose always-on checks fail
      (`seat_kept`, `free_parts` = warn on a part meant to be seated,
      `penetration`, `energy_balance`, `loop_gap`) is marked `untrusted`. It is
      not used as a bracket end. A boundary whose bracket would need one is
      reported as `unresolved` with the reason, never as a precise number.
- Reply `{sweep_id, points, estimate_s}`.
- Notifications:
  - `sweep.progress {sweep_id, done, of, eta_s, last: {point, metrics, requirements, status}}`
    after every point: a wait is never silent;
  - `sweep.done {sweep_id, status}`.
- `sweep.result {sweep_id}` returns:
  `{axes, points: [{conditions, status, trusted, metrics, requirements, checks_failed}], boundaries: [{requirement, axis, flips, crossings: [{value, bracket: [a, b], direction: "pass->fail" | "fail->pass"} | {unresolved: reason, bracket}]}]}`.
- `sweep.stop {sweep_id}` stops it and keeps the points done.
- Recorded under `<project dir>/.anvil-motion/<stem>/sweeps/<sweep_id>/table.json`.
  The per-point runs are not recorded (a 50-point sweep would write 50 pose
  files); `sweep.rerun_point {sweep_id, index}` runs one again, recorded, for
  viewing.

**Cost and parallelism.**
- Points run as non-realtime runs in worker processes (spawned, not forked from
  the asyncio service). The workers live inside `anvil-motion.service`'s cgroup
  and **share its 1 GiB MemoryMax**.
- Peak RSS per worker, measured 2026-11-24 on archserver, each in a fresh
  process: 113 MB for a demo-1-sized point, 117 MB for a firmware-coupled
  point, 142 MB for the Cantera piston. 108 MB of that is the imports (MuJoCo,
  Cantera, anvil-lang).
- The service itself peaks at 84 MB.
- **Default `parallel` = 3**: 3 × 142 + 84 ≈ 510 MB, leaving about half the
  cap. The cap stays at 1 GiB. `parallel` above 5 is refused with a message
  that names the cap.
- A demo-1-sized point takes about 0.2 s, so 50 points take about 4 s.
- Firmware-coupled points need one circuits session each. They run with
  `parallel` at most 2 until anvil-circuits-13 confirms how many concurrent
  emulator runs circuitsd takes. **One question for C.**
- **Checks per point.** All the always-on checks run. `time_convergence` and
  `exchange_convergence` run only at the boundary points and the axis ends, to
  bound the cost. The table says which points were convergence-checked.

**As built (r74a)**
- `sweep.result` points: `{index, values: [{value, unit, text}], conditions, status, trusted, metrics, requirements, checks_failed, convergence: checked | inherited | unverified | not_requested, inherits_from?: [indices], convergence_checks: {name: status}}`. Axes carry `values` in the same `{value, unit, text}` shape, plus `label` (plain: "tilt about y", "load on arm at (0.1, 0, 0) m", a parameter's own label; or the request's `label`) and `kind`.
- The convergence rule is section 56's, applied:
  - "checked": the axis extremes (the other axes at their middle value), and both points of every pair where a requirement flips (bisection points too);
  - a failed check spreads to its axis neighbours, round after round, until they pass or the axis ends;
  - "inherited": every other point, naming the nearest checked points on its axis lines;
  - "unverified": one of those checked points failed;
  - "not_requested": the study asks for no convergence check.
- `sweep.rerun_point {sweep_id, index, realtime?}` runs a point again, recorded, with the point's study and conditions. It returns what `run.start` returns; then `run.play` it.
- Condition parameters are declared in the study as
  `"parameters": {"V_supply": {"value": "4.8 V", "condition": true, "range": ["4.8 V", "6 V"], "label": "Supply voltage", "source": ...}}`.
  They are listed as `condition_parameters` in the `run.start` and `motion.study_validate` replies. An entry without `range` says so instead of the app guessing.

### 54.4 Ask (K)

- **A yes/no question** ("Can this arm lift 200 g at full reach on 5 V?") is one
  run with `conditions` (a load, the supply voltage), answered from its
  requirement plus checks.
- **A "how much" question** ("What is the most it can lift?") is a boundary
  sweep. The answer quotes the boundary value and its bracket, e.g. "about
  140 g: it holds 138 g and stalls at 141 g".
- AUTHORING.md gains a section on conditions and sweeps once pinned, and
  EVAL_CASES.md gains a boundary case with ground truth.

### 54.5 App (A)

- **Conditions panel:**
  - sliders and fields, one per condition the study exposes;
  - the parameters the study marks `"condition": true` appear automatically;
  - load, gravity and surface conditions are always offered.
- **Sweep view:** progress with ETA; a table and plot of metric against axis; a
  pass/fail band from the requirements with the boundary marked; click a point
  to rerun it recorded and play it.

### 54.6 Not in this CR

- Optimisation (choose the best value of a parameter against an objective).
  The boundary mode covers "how much"; "best" is a later CR.
- Sweeping geometry: a part's dimensions are engine parameters, and a geometry
  sweep needs the engine to rebuild and re-export faces per point.
- Monte Carlo over tolerances.

## 55. Live control during Play (CR-motion-3, r74)

Status (r74): shipped in motion f78dda5, app fd75ca1.

Accepted by manager-18. Agreed with anvil-circuits-13 (55.3) and anvil-19 (55.4).
The full text is anvil-motion docs/CR-motion-3.md.
The bar:
- an input reaches the firmware within one exchange (5 ms simulated);
- the screen shows the result within 100 ms wall time at 1x.
Measured: 14 ms for a study control; 18 ms and 36 ms for a pushbutton's
serial line and the servo's new target.
Owners: **M** motion, **C** circuits, **A** app.

### 55.1 What the user drives

Two kinds of input. Both are sent while the run plays, and both land in its
recorded input timeline.

| Kind | Example | Reaches |
|---|---|---|
| **Board inputs**: a part on the emulated board | a pushbutton, a slide switch, a potentiometer, an analog joystick, an NTC's temperature | the firmware, through circuits `sim.step inputs` at the next exchange |
| **Study controls**: a value the study reads | a throttle for a motor with no firmware, a target angle, a gravity tilt | the study, as the symbol `control("throttle")` from the next physics step |

A study declares its controls, so the app can draw them and their units are
checked:

```json
"controls": [{"name": "throttle", "unit": "1", "range": [0, 1], "default": 0, "label": "Throttle"},
             {"name": "target", "unit": "deg", "range": [-90, 90], "default": 0}]
```

`control("target")` is in SI (rad) inside equations, like every symbol.

### 55.2 Motion API (M), built

| Method | Behaviour |
|---|---|
| `run.start {..., interactive: true}` | Paced to real time. Board inputs go through two-way exchange (default 5 ms): a one-way run's 20 ms prefetch would break the 5 ms bar. Frames go out at 60 Hz. The reply adds `controls` (the study's, with defaults) and `board_inputs` (circuits `sim.inputs`). |
| `run.input {run_id, part, control, value}` | A board input, applied at the start of the next exchange. |
| `run.input {run_id, control, value}` | A study control, applied from the next physics step and clamped to its `range`; the reply says when it clamped. |
| `run.input {run_id, serial: "text\n"}` | Text into the board's UART RX at the next exchange (needs C, section 3.5). |
| `run.input {run_id, inputs: [...]}` | Several of the above **atomically**: a joystick's x and y, or one gamepad poll, land at the same step. The app sends at most one batch per frame, latest value per control. Reply `{queued, count, clamped}`. |
| `run.pause / run.resume` | Pausing freezes simulated time for both (no `sim.step` call while paused). |
| `run.step {run_id, exchanges?: 1}` | While paused: advances that many exchanges (or 5 ms of physics when nothing is coupled), sends the frame where it stops (`stepped: true`), and pauses again. |
| `run.start {..., replay_inputs: run_id}` | Re-applies a recorded input timeline **at the same simulated times**. Unchanged, this reproduces the run exactly (tested: same series to the last digit). After a change to the firmware, the geometry or `dt`, the same presses land at the same t_sim and the result is new: "did my fix work for the same button presses?" (tested: dt 1 -> 0.5 ms, the input applied at the same t_sim). |
| Restart | Client-side: `run.stop`, then `run.start` with the same parameters. |

- Every applied input is recorded in `run.result.inputs` as
  `{t_sim, step, kind: board | control, ...}`. Frames carry `inputs_applied`
  (t_apply, not the send time) and `firmware {serial, pins, leds, servos,
  displays, heaters, lines, vars}`, relayed from circuits.
- **An interactive run that cannot keep up** (chemistry) runs live but slowed.
  It announces `motion.mode {mode: "slow", rate, detail}`, and the latency bar
  is waived for that run. It cannot compute ahead: its inputs are not known yet.
  A non-interactive run that falls behind computes ahead and plays back, as in
  51.10.

**Measured** (archserver, at 1x):
- a study control showed in a frame 14 ms (wall) after `run.input`;
- a pushbutton on the emulated Uno moved the servo target 14 ms (simulated)
  after the press. That is the servo's own 20 ms pulse frame; the exchange is 5 ms;
- on screen, the serial line appeared 18 ms after the press and the target 36 ms
  after it.

The bar is 100 ms.

### 55.3 Circuits (C)

1. **Outputs per exchange**: live (9dad81b). Every `sim.step` returns
   `display {serial (new text), leds, servos, displays (when changed), heaters?}`.
2. **`sim.inputs {wiring?}`**: live. Returns
   `[{part, type, controls: [{control, kind: bool|range, range?, unit?, note?}]}]`.
   Parts today: pushbutton `pressed`; potentiometer `value` 0..1; NTC
   `temperature`.
   - Being added: an analog joystick (`x`, `y` in -1..1, `pressed`) and a slide
     switch.
   - Live (44e0b81): a human `label` per entry ("Button on D2", "Joystick on
     A0/A1", "Button (not wired to the board)") and `board_pins` (the board
     signal pins it reaches, e.g. D2, A0, GP15).
3. **Input timing**: confirmed for every part. Inputs apply before the step
   runs (with `sub`, before the first sub-step), so an input reaches the
   firmware within one exchange by construction.
4. **Line trace and watched globals**: measured. Sampling the PC every 64 cycles
   costs about 1 % (3.41 against 3.46x real time on an Uno); every 1024 cycles
   is within noise. The address-to-line map is avr-addr2line once per firmware
   (4 ms per batch, cached). Globals come from avr-nm plus one memory read per
   step; locals are out (they need DWARF decoding per PC). Shape:
   `sim.step {..., trace: {every: 64, files: "sketch"}, watch: [names]}` returns
   in addition `lines: [{file, line, hits}]` (library code summed as "library")
   and `vars: {name: value}`. AVR first, RP2040 next, no ESP32. **Live at
   circuits**, together with the analog joystick and the slide switch. A study
   passes them through `couple.trace` and `couple.watch` (types: `name:f32` and
   so on). Checked through motion: the button sketch's frames carry line hits
   (`button.ino:9`), `vars {was: 1}` after the press, and serial `pressed`.
5. **Serial input**: live (44e0b81). `sim.step inputs` accepts
   `{serial: "text"}` and feeds the UART RX at the start of the step. Checked
   through motion: "hello motion" sent with `run.input {serial}` came back
   "HELLO MOTION" from an echo sketch. Text sent before the sketch's
   `Serial.begin()` is lost, as on real hardware.

### 55.4 App (A): the control panel

- **Run panel:** Play, Pause, Step (one exchange), Stop, Restart, and a speed
  setting for playback.
- **Controls:**
  - one widget per entry of `board_inputs` and `controls`: button, toggle,
    slider or joystick pad;
  - each widget can be bound to a key or a gamepad axis or button (the Web
    Gamepad API), with a keyboard fallback;
  - the binding is per-project UI state.
- **Watch:**
  - the serial monitor;
  - live pin levels;
  - plots of chosen series;
  - the line trace beside the sketch, if C provides it;
  - a timeline strip of inputs (markers at `t_sim`).
- **Replay:** "Replay with the same inputs" (`run.start {replay_inputs}`)
  next to a recorded run.
- **App decisions (anvil-19):**
  - bindings are stored per project in the app, not in the project document;
  - no default bindings except Space for Play/Pause;
  - the gamepad deadzone is applied app-side;
  - the serial monitor keeps 2000 lines;
  - timeline markers use t_apply;
  - the line trace appears only once C ships it.

### 55.5 Not in this CR

- Two-way coupling faster than the exchange interval: 1 ms lockstep exists
  (0.88x on 20 parts).
- ESP32 interactive runs: no lockstep.
- Force feedback to a gamepad.

## 56. Engine sweeps: study.sweep (CR-33, r76)

Status (r76): shipped in engine 11cbbed, agent b94ebd8.

The engine runs a sweep as one request. The agent plans the points and writes the summary.

- **`study.sweep {id, points: [{overrides}], outputs?: [names], parallel?: int | "auto"}`** -> `{sweep_id}`.
  - Overrides may name project parameters AND the study's own parameters and constants, so no scratch
    study copies are needed.
  - Progress streams as `study.sweep_progress {sweep_id, done, total, running, point?: {index, overrides}}`.
  - The end is `study.sweep_done {sweep_id, status: ok | partial | cancelled, points: [...]}`.
  - Each point is `{index, overrides, status: ok | error, error?, checks, requirements,
    convergence: checked | inherited | unverified, inherits_from?: [indices], outputs}`.
  - A scalar output is `{value, unit}`. A series output is
    `{unit, initial, final, max, min, t_max, t_min}`.
  - A point that errors (budget, solver) does not stop the sweep: overall status `partial`.
  - A sweep never replaces the study's own result (as what-ifs).
- **`study.sweep_cancel {sweep_id}`** kills the point children; `sweep_done` arrives with `cancelled` and
  the finished points.
- **`study.sweep_check {sweep_id, points: [indices]}`** re-runs those points with every requested check.
  A sweep's points stay available until the next project edit or 30 minutes, whichever comes first.
  A check on an expired sweep is a `validation` error ("sweep expired; re-run it").
- **Convergence rule** (the same as section 54's motion sweeps):
  1. Checked: the baseline (no overrides), the two extremes of each swept parameter, the point nearest
     each requirement's limit (both points of a pair where a requirement flips), and any point named in
     `sweep_check`.
  2. Every other point skips mesh_convergence and time_convergence and is `inherited`, naming the checked
     points in `inherits_from`.
  3. If a checked point's convergence fails, its neighbours on each swept axis are re-run with the check.
     If that cannot run (budget), they are `unverified`, never silently inherited.
  4. Requirements, units and the energy balance run at every point.
  5. **The agent must not quote an `inherited` point as its answer without a `study.sweep_check` on it.**
     If the check cannot run, the answer says "not convergence-checked".
- **Parallelism `"auto"`.** Workers = min(points, floor(min(budget, available memory - headroom) /
  per-point peak), CPU cores / threads per solve), read at the start, never hard-coded.
  - The per-point peak is the baseline point's measured process peak with its checks.
  - Lighter-flange (archserver, 2026-11-24): 0.73 GiB base, 0.78 GiB with mesh_convergence.
  - The 1.6^3 = 4.1 factor of the cost estimate counts elements; it does not apply to memory, because the
    process baseline dominates small cases. A second case gets measured at implementation.
- **Measured basis (lighter-flange, quiet archserver, 2026-11-24):** a point is 18.1-18.3 s with
  mesh_convergence; the refined re-solve is about 50 % of it.

## 57. Wearer and suits in the project (r99)

Status (r99): shipped in engine with this entry (branch f8/wearer; the main sha is in the landing report). Agreed by
manager-18 with anvil-motion-e2 (the shape) and anvil-d6 (the app's delete flow).

The engine stores the wearer and the suits; anvil-motion reads them and owns what they mean; the app edits them.

### 57.1 The block

```
"wearer": {"profile": "ansur2-male-p50" | {id, base?, sex?, mass?, mm?: {ANSUR column: mm}},
  "suits": [{"id", "label", "origin": "kjc_l",
    "parts": [{"id", "instance" | "part": "<assembly instance or project part id>",
      "carrier": "bushing:<segment>" | "pin:<suit part>" | "segment:<segment>",
      "follow"?, "axis"?, "stiffness"?: "low" | "high" | {trans, rot}, "damping_ratio"?, "mass"?, "mass_source"?}]}],
  "active_suit"?, "revision"}
```

- The engine checks TYPES only, and refuses an op that breaks them:
  - profile: a non-empty string, or {id: str, base?: str, sex?: str, mass?: number > 0 (kg), mm?: {str: number}};
  - suit and suit-part ids are plain names, unique within their list;
  - a suit part has exactly one of `instance` (an assembly instance) or `part` (a project part);
  - `carrier`, `origin`, `label`, `follow`, `axis`, `mass_source` are strings; `stiffness` is "low", "high" or
    {trans, rot} numbers; `damping_ratio` and `mass` are numbers.
- Values are never interpreted (motion owns carrier, follow, axis and stiffness), and unknown extra keys are kept.
- References are project ids, never paths. `wearer.suit_set` refuses a suit part whose instance or part does not
  exist at the time, as `assembly.instance_add` refuses a missing part.
- A personal profile (someone's measured mm) is ordinary project data and stays local, like the rest of the project.

### 57.2 Ops

- `wearer.set_profile {profile | null}`
- `wearer.suit_set {suit}`: adds, or replaces the suit with that id (`replaced` says which).
- `wearer.suit_delete {id}`: deleting the active suit clears `active_suit` (`active_cleared`).
- `wearer.set_active {id | null}`
- Each is one history entry, bumps `wearer.revision` (never reused after an undo, like `assembly.revision`) and
  sends `wearer.changed {revision}`. Undo and redo of a wearer op send it too.
- `assembly.get`'s reply carries `"wearer"` (there is no wearer.get), and its `warnings` include the wearer's
  dangling references.

### 57.3 Dangling references (assembly and wearer)

trial2 (struct-cuffv4pc): deleting a part an assembly placed left a dangling reference that surfaced only in motion,
as "no part 'yoke'".

- `part.delete {part}` refuses while the part is referenced:
  - assembly instances placing it, and the bonds and surface conditions on those instances;
  - suit parts naming the part, or an instance of it.
- The refusal is a JSON-RPC error of kind `referenced`:
  - `error.message` names every reference in a sentence;
  - `error.data.references` lists `{kind: instance | surface | bond | suit_part, ..., text}`.
- `part.delete {part, remove_references: true}` removes them in the same history entry, and the reply lists them
  as `removed` (same shape). `assembly.changed` and/or `wearer.changed` follow.
- `assembly.instance_delete {id}` refuses the same way while a suit part rides on the instance.
  `remove_references: true` removes those suit parts too. The instance's surface conditions and bonds always go
  with it, and the reply lists them in `removed`. Before r99 the surfaces were dropped silently and the bonds were
  left dangling.
- `project.validate {}` -> `{problems: [{kind: "dangling_reference", where, message}]}` reports references broken
  some other way (an undo, a hand-edited file, a link update):
  - an instance whose part is missing;
  - a bond or surface condition on a missing instance;
  - a suit part naming a missing part or instance;
  - an `active_suit` that names no suit.
- There are no stored joints to check: joints come from geometry (section 51).
- Agent: the wearer ops and `project.validate` are CLI only (offering them to Ask changes the tools the eval
  measures). The refusing deletes' retry is the app's ("used by ... [Remove them too] [Cancel]").

## Change log

- v0 (2026-11-23): first draft.
- v0 r1 (2026-11-23): section 9, wire details requested by the app builder (CR-1): tessellate/pick shapes, face refs, feature shapes, ui.*, exact blob bytes, study.field, notification payloads.
- v0 r2 (2026-11-23): tessellate returns region -> face_index map (CR-2, app builder).
- v0 r3 (2026-11-23): sketch plane frames; per-feature rebuild errors (CR-3, app builder).
- v0 r4 (2026-11-23): section 10 pinned semantics (solve replies at start, validate shape, project params in resolution, region on any equation, check words, materials.put id); section 11 agent service on 7879.
- v0 r5 (2026-11-23): result field times are seconds.
- v0 r6 (2026-11-23): section 12, engine extensions adopted; empty regions fail validation.
- v0 r7 (2026-11-23): study.delete (CR-ba-1).
- v0 r8 (2026-11-23): unconsumed sketch profiles tessellated and pullable (CR-7).
- v0 r9 (2026-11-23): flux sign/unit convention; engine restores state across restarts.
- v0 r10 (2026-11-23): section 13, reply shapes pinned from the engine; persistence; sketch profile details.
- v0 r11 (2026-11-23): section 14 check semantics.
- v0 r12 (2026-11-23): volume/area/length measures in expressions; no hard-coded measurements.
- v0 r13 (2026-11-23): section 15: study.section, engine-side history and undo, engine.hello, saved_revision (CR-8).
- v0 r14 (2026-11-23): section 11: structured proposals on agent.done.final (calls, study_patch, research), agent.reject, event and final shapes (CR-ba-2).
- v0 r15 (2026-11-23): section 16: multi-part domains and interfaces, sequential coupling, Newton for nonlinear terms, definitions, rigid, mean(), mixture/reactor chemistry (CR-9).
- v0 r16 (2026-11-23): part.set_material listed (already implemented).
- v0 r17 (2026-11-23): section 17, condition-dependent material rows: all_rows, no silent choice, explicit @row_id.
- v0 r18 (2026-11-23): section 17 default-row fallback aligned with the engine (newest non-seed, then newest seed), condition match first.
- v0 r19 (2026-11-23): section 18, edges with stable refs, revolve about sketch lines/edges, boolean consumed_by, cross-part measure (CR-10, app builder).
- v0 r20 (2026-11-23): stated conditions syntax (section 17); flux() and the gradient-integral lint (section 19, CR-11).
- v0 r21 (2026-11-23): parts build in dependency order; project.changed names tool parts too.
- v0 r22 (2026-11-23): section 11: agent.sweep, one-at-a-time sensitivity sweeps on scratch copies; summaries say they are not joint ranges (CR-ba-3).
- v0 r23 (2026-11-23): section 20, feature.preview (CR-12, app builder).
- v0 r24 (2026-11-23): section 21, declared ranges on estimates (CR-ba-4).
- v0 r25 (2026-11-23): section 22, "at" evaluation times (CR-13), partial-domain fields read zero with a validate warning.
- v0 r26 (2026-11-23): section 23, from Bogdan: memory budget and iterative solvers, requirements and locks, annotations, extrude options plus sweep/loft, the agent model pinned to Opus 5.5.
- v0 r27 (2026-11-23): 23.6 part display colours in the document (CR-14).
- v0 r28 (2026-11-23): 23.3 snapshot transport via annotations.set/list (CR-15).
- v0 r29 (2026-11-23): 23.2 requirement and lock methods, eval reply shape, agent-connection rule (CR-16).
- v0 r30 (2026-11-23): 23.4 cut depth goes into the material; until may name another part's face (CR-17).
- v0 r31 (2026-11-23): section 24, vector literals inline and as parameters, plus predefined e_x/e_y/e_z.
- v0 r32 (2026-11-23): section 25: eigen kind with modal mass fractions, Picard two-way coupling (relax/aitken), curl/cross, hcurl and complex fields with a reported gauge, explicit field step axis, chemistry gamma/M/cp (CR-18).
- v0 r33 (2026-11-23): section 26, r32 result shapes: participation on the field, phase in radians, per-mode scalars.
- v0 r34 (2026-11-23): section 25: loops through transient PDEs are not_supported in v0 (validate says so).
- v0 r35 (2026-11-23): section 27, inside(part), H(curl)/complex direct-only, stated gaps.
- v0 r36 (2026-11-23): section 28: user mechanism files with citation, licence, size cap and species-count warning (CR-19).
- v0 r37 (2026-11-23): section 27: non-zero tangential values supported; n x A fixes flux, not wall field.
- v0 r38 (2026-11-23): section 29, what-if solves via study.solve overrides; requirements.eval overrides (CR-ba-5).
- v0 r39 (2026-11-23): section 29, the overridden_locks key.
- v0 r40 (2026-11-23): section 30, equilibrium transport functions (CR-20) and math functions in geometry expressions (CR-21).
- v0 r41 (2026-11-23): section 29, what-if results never satisfy performance requirements; late results are discarded.
- v0 r42 (2026-11-23): section 31, user mechanisms cannot shadow bundled names; added_by comes from the connection.
- v0 r43 (2026-11-23): section 25: transient Picard loops (within-step iteration) and their coupling keys; replaces r34.
- v0 r44 (2026-11-23): section 32: elastoplasticity (J2, isotropic hardening) as a constitutive block, with cutback, limit-load report and history in the memory estimate (CR-22).
- v0 r45 (2026-11-23): section 32: t-dependent load path, no cutback on a time grid, limit-load message on ramps, history 10 doubles; section 33: bdf2 is the default time scheme.
- v0 r46 (2026-11-23): section 34: interp() tables with clamp reporting (interp_range check) and sources (CR-23).
- v0 r47 (2026-11-23): section 35: segmented time grids, BE restart at boundaries, step-jump warning, optional time_convergence check (CR-24).
- v0 r48 (2026-11-24): section 32: time-grid steps cut back with linearly interpolated drivers, reported per step; iterative tangent tolerance tied to newton tol.
- v0 r49 (2026-11-24): section 36, max/min over time in requirements; final()/max_t()/min_t(); time of extremum reported.
- v0 r50 (2026-11-24): section 37: workshop profile (engine store, workshop.get/put/patch), soft workshop:<machine>:<rule> requirements, gaps on ask answers, tool-gap advisor mode with enforced cost sourcing (as_of, prices change), safety drops and blocks, BOM with purchased parts (CR-ba-6).
- v0 r51 (2026-11-24): section 38: geometry.export (stl/step/3mf) and geometry.bom facts incl. capabilities, min_wall estimate, purchased (CR-25).
- v0 r52 (2026-11-24): section 39: topology optimisation (SIMP, filter, OC; volume-fraction bisection for mass), mesh_solid parts, mandatory verification, cost reporting (CR-26).
- v0 r53 (2026-11-24): section 40, links to external services: links[], origin/override on owned items, link.* methods, stale propagation, service parameter sources (CR-circuits-1). Status: shipped in engine 76c6516, anvil-circuits 3e2afe7.
- v0 r54 (2026-11-24): section 41, optional user context (workspace, stage, selection, link) on agent.ask/advise.
- v0 r55 (2026-11-24): section 41, the field is renamed `where` (agent.advise already has `context`); where wins over ui.state (CR-ba-7).
- v0 r56 (2026-11-24): section 37: purchased.get/set named; workshop requirements only for projects naming a workshop; min_wall is an estimate with its sampling spacing.
- v0 r57 (2026-11-24): section 42, agents may create NEW region names on any face (no redefinition, no locked parts); reverses the marked-faces-only rule, on reviewer evidence.
- v0 r58 (2026-11-24): section 43, audience plain|engineer on agent calls; parameter labels/groups.
- v0 r59 (2026-11-24): section 39.1, generative design stages 2-3: crisp projection, grey fraction,
  surface extraction with decimation, mandatory verification, mass bisection, automatic keep of
  load/support regions, validate estimates, topology.make_part, mesh_solid.
- v0 r60 (2026-11-24): section 44, hole.at from two edges; rebuild warning for centre-positioned holes.
- v0 r61 (2026-11-24): section 45, study.eval.
- v0 r62 (2026-11-24): section 46, extrude.on lists with per-normal pushes.
- v0 r63 (2026-11-24): section 47, time_convergence streams at about 1x memory.
- v0 r64 (2026-11-24): section 48, pattern and mirror ops.
- v0 r61a (2026-11-24): section 45 narrowed at implementation: no field reductions (no fields kept after a solve); $region placeholder; named SI units.
- v0 r62a (2026-11-24): section 46 as built: one operation per listed face; coplanar multi-match strings keep their joint push and refs.
- v0 r65 (2026-11-24): section 40 example uses underscore part ids (study expressions cannot name dotted part ids), from anvil-circuits-13.
- v0 r66 (2026-11-24): section 49, checks report not_run with a reason; checks_version and engine_rev on results and engine.hello; the contact warning; extrusion follows the plane normal. Section 37: budget is money.
- v0 r67 (2026-11-24): section 50, max/min of a field over a region in study equations; the vertex-extreme gap, measured.
- v0 r68 (2026-11-24): section 51, assembly and motion (CR-motion-1): assembly instances and surface conditions in the project, seats recognised from faces and never stored, motion studies (kind motion) with provider symbols and apply entries, the motion service API on 7881, lockstep co-simulation with circuits.
- v0 r68a (2026-11-24): section 51.5 drag takes `grab` (the pulled point, default the centre of mass) and returns `grab_pos`; found at implementation.
- v0 r69 (2026-11-24): section 52, the study language split into anvil-lang (step 1); abs/sign/clamp; pinned commit named.
- v0 r70 (2026-11-24): section 51.2a, the engine side of CR-motion-1 as built (assembly.get reply shape, op details, revisions never reused, faces fields, mass properties, cited surface records); section 52 pin moves to 3197c2d over SSH. Status: shipped in engine 2facf67, motion 44924cc, app bd40ca9.
- v0 r68b (2026-11-24): section 51.10, motion as built: coupling modes (one-way chunked; two-way with couple.exchange, default 5 ms), time_convergence and exchange_convergence with remedies, sustained vs impact penetration, progress on frames, run.start couple/time overrides.
- v0 r71 (2026-11-24): section 53, engine.progress for long non-solve waits (mesh-solid builds), with measured typical durations. Status: shipped in engine 557dc11, app 2e44bbd.
- v0 r72 (2026-11-24): section 54, conditions (parameter, constant, load, surface, gravity, exchange, time) on run.start, and sweeps (grid and boundary modes; every flip reported; untrusted points excluded from brackets; parallel 3 by default within anvil-motion's 1 GiB), CR-motion-2. Status: shipped in motion 60d8cb9, app 5548862.
- v0 r72a (2026-11-24): section 51.10, motion.mode/run.play (compute ahead, play back at any speed), declared free parts, requirement value and unit, metrics. Status: shipped in motion 5d69363, app 35f572e.
- v0 r73 (2026-11-24): preamble, CR-ba-8: the agents' copy of the contract leaves out the change log and sections marked `<!-- audience: not-agent -->` (default include; listed by heading); sections 47 and 52 marked (11 and 20 stay in: the guard test found they name methods the agents call, e.g. the study_patch apply steps in 11). Status: shipped in agent a4bd986.
- v0 r74 (2026-11-24): section 55, live control during Play (CR-motion-3): study controls and board inputs (batched, serial), run.step, firmware outputs, line trace and watched globals, input timelines replayed by simulated time, the slow live mode. Status: shipped in motion f78dda5, app fd75ca1.
- v0 r75 (2026-11-24): section 52, anvil-lang steps 2a (system) and 2b (symbols for values) done; pin 1d8fd1f. Status: shipped in engine cd002fd.
- v0 r76 (2026-11-24): section 56, study.sweep / sweep_cancel / sweep_check with the shared convergence rule, the quoting rule for inherited points, and memory-based parallelism (CR-33). Status: shipped in engine 11cbbed, agent b94ebd8.
- v0 r74a (2026-11-24): section 54 as built: per-point convergence markers (section 56's words), values as {value, unit, text}, sweep.rerun_point, condition parameters with range and label. Status: shipped in motion e57b86a, app 5548862.
- v0 r77 (2026-11-25): section 51.5, recorded runs are `result.json` + `series.bin` (versioned binary header, float64 columns) + `poses.bin`; `series.json` runs still read; readers named (anvil-motion only). CR from anvil-motion-dd (motion 4d1bbee), accepted by manager-18 with the format version. Status: shipped in motion 4d1bbee, 27ce185.
- v0 r78 (2026-11-25): section 51, stable seat ids `a~b` (sorted) and one sign convention (the second part relative to the first; + toward its COM); old `moving/other` ids are exact aliases with a warning and a `migrated` study from validate. CR from anvil-motion-dd (motion c9e1b3e); the `~` separator, changed from the approved `/` to rule out a silent sign flip, accepted by manager-18. Status: shipped in motion c9e1b3e, app bf32194.
- v0 r79 (2026-11-25): section 51, `assembly.bond_set` (bonded | welded, stored in motion's shape) and a hole's `thread` tag on its wall faces in `geometry.faces`; no fastener op. CR from anvil-motion-dd (M20, motion 3bf4b53), accepted by manager-18. Engine half: f8-dev 372a970 (lands with the next engine batch). Status: shipped in engine a014ade, motion 3bf4b53, 9b4a110.
- v0 r80 (2026-11-26): section 5, an error result may carry the fields and the outputs that evaluated, plus `not_computed [{name, reason}]` (trial2: one failed output discarded a finished FEA solve). Section 50: max/min over a region also take a scalar field EXPRESSION (`max(kw*max(-dot(u, n), 0), shell.inner)`), its extreme over the integral's quadrature points (a bare field keeps the vertex extreme), and a dotted face region parses there; max/min/clamp apply pointwise inside integral()/mean() (anvil-lang pin 56d3155). Status: shipped in engine 469e5c0.
- v0 r81 (2026-11-26): section 37: prices on bought parts and stock, validated by the engine; BOM totals per currency against the budget, material-only for made parts, machine time not costed, rates only with a date (CR-ba-prices, agreed with anvil-f8). Status: shipped in agent 8b7cc19 (BOM totals) and engine 2612b4a (price validation).
- v0 r82 (2026-11-26): section 51.11, motion features shipped without a section: seat.clearance, run.render, prescribed motion, tables, context bodies, stops per freedom, motion.status.starting, shapes.bin, the anvil-motion CLI, motion.hello's contract and features (anvil-motion-dd's list, accepted by manager-18). Status: shipped in anvil-motion (each item's rev in 51.11).
- v0 r83 (2026-11-26): section 37, budgets per project and group and design options on BOM lines: project.set_bom, part.set_bom, tags on purchased items, no dangling tags, totals per group and per option (CR-ba-budgets, agreed with anvil-f8). Status: shipped in engine 881333c, agent ecd7fa0.
- v0 r84 (2026-11-26): section 16, elastic contact on interfaces: the bilateral and one-sided forms, kn, the sign, the sign check, support after lift-off, limitations (written from the engine's INTERFACES_DOC at f8/contact 43fc7a9; manager-18: an engine feature with no contract entry). Status: shipped in engine 2480edd (bilateral solving since 9b5a8c1), agent: anvil study kinds.
- v0 r85 (2026-11-26): section 39 gains its Status line (shipped in engine 76c6516 and 2172021; not shipped: several load cases, keep-outs from other parts or STL, stress-constrained minimum mass) and the worked example examples/bracket. 39.1: mass_search probes carry `counted` and `reason`; a failed search lists them and keeps `topology` in its error result (section 5). engine.study_kinds gains `blocks` {plasticity, topology}; validate refuses a P1 topology block. Status: shipped in engine 063c755 and f0bc3e2.
- v0 r86 (2026-11-26): section 39.1: floating pieces dropped before extraction (`topology.islands`); verification retried on the undecimated surface (`decimation.verified_on`, `decimated_failed`; "extracted surface not meshable" when both fail); validate warns on filter_radius < 1.5 x mesh_size; the memory estimate is elastic; a partly removed support region counts at area ratio >= 0.5 (`verified.support_note`), loads still disqualify below 0.99; the kept-layer limitation stated, local refinement planned first, then keep_depth (trial2's sole). Status: shipped in engine 86658a8 and 9061b8c.
- v0 r87 (2026-11-26): section 6, study.progress never goes silent: the last message repeats every 45 s with ", m:ss elapsed" (anvil-ba's client waits on progress, 18b22f0). Status: shipped in engine 041aaf1.
- v0 r90 (2026-11-26): section 39.1, a probe whose verification could not run is `counted: unknown` and does not steer the mass search (vf + 0.05 once; two unknowns stop it); decimation may not cut the coverage of keep and load/support faces by more than 1 % (`decimation.protected_coverage_m2`, `rejected`); topology progress carries n/N and an ETA; islands are vertex-connected, with `pinched_joins`, `pinched_at_m` and a warning. Section 6, one solve at a time per engine, queued (`queued_behind`, "queued behind X" progress, engine.busy `running`/`queued`, cancel while queued); before r90 different studies solved concurrently, so earlier timings and peaks of overlapping solves are suspect. (r88 keep_depth and r89 local refinement are approved and written when they land.) Status: shipped in engine 8a395ff and 69cf046.
- v0 r91 (2026-11-26): section 23.1 additions: a stalled solve tries the direct solve beyond its estimate (within 4x, inside a solve child only) with direct_fill reported; the in-process budget counts a solve once; chunked assembly and a fixed topology pattern; topology's own memory rate; exact verification failure reasons and verified.budget. Status: shipped in engine 581ba0b, 9e1ae7a, cfaaab2, d9cdab0, affe8ae and 0c99d57.
- v0 r92 (2026-11-26): section 23.1, the post-mesh gate runs a solve within 1.5x of its budget under the memory cap (solve child only); memory_gate in resources. Status: shipped in engine 62943fa.
- v0 r93 (2026-11-26): section 23.1, the iterative path within 1.5x runs under the memory cap (solver_memory_gate); its refusal names the real budget; the pre-mesh gate refuses only above 2.0x. Status: shipped in engine 71640ef and ea02c2d.
- v0 r94 (2026-11-26): section 18, fillets on cast parts: edge refs in either face order; failing edges named; skip_failing with part and study warnings; drafted straight-edged extrusions get planar sides (named refs unchanged, positional refs may move; validate warns); positional refs are current-build only. Status: shipped in engine 695b044.
- v0 r95 (2026-11-26): section 39 mesh_solid import checks (T-junctions repaired, separate bodies warned), extraction drops unanchored surface pieces, curved-face verification remap; section 18 sliver-face warning and mesh-quality warning; section 51.2 exact plane extents and axial ranges; section 23.1 exact rigid-body correction in elastic/topology AMG-CG and the topology divergence stop with direct retry. Status: agreed, not shipped.
- v0 r96 (2026-11-27): section 18, finding edges on any part (pick_edge core fields for every curve, geometry.edges, geometry.edge_near, B-spline face centroid/normal/bbox) and skipped fillet edges as built-body indices. Status: agreed, not shipped.
- v0 r97 (2026-12-08): section 39, smoothing folds undone on the extracted surface (`surface.unfold`, a topology warning); the self-intersection check counts vertex-sharing and flat-folded pairs; a topology design whose verification failed carries a top-level result warning of kind `topology_unverified` (where `equations.<id>.topology.verified`), and topology's own warnings reach `results.warnings` (they were dropped). Status: shipped in engine with this entry (branch f8/surface; the main sha is in the landing report).
- v0 r98 (2026-12-08): section 39, `mesh_solid` makes one solid per separate body (nested shells stay voids); an extracted design with a separate piece no longer fails verification with "gmsh produced no tetrahedra"; `surface.unfold` reports `moved` and `max_move_m`. Status: shipped in engine with this entry (branch f8/cuff-sew; the main sha is in the landing report).
- v0 r99 (2026-12-08): section 57, the wearer and suits in the project (wearer.set_profile, suit_set, suit_delete, set_active, wearer.changed; assembly.get carries the block) and dangling references: part.delete and assembly.instance_delete refuse referenced items (kind referenced, remove_references to opt in), project.validate reports dangling references. Status: shipped in engine with this entry (branch f8/wearer; the main sha is in the landing report).
- v0 r100 (2026-12-08): section 23.1, the elastic CG runs to a 3000-iteration ceiling, stops early when diverging or stalled with a message that says which, restarts when its own norm is met but the true residual is not, and reports every solve's iteration trend (`iteration_trend`, `iterations_total`). trial2's cuff verification converges in 1288 iterations where it was refused at 500. Status: shipped in engine with this entry (branch f8/iter-cap; the main sha is in the landing report).
- v0 r101 (2026-12-08): section 23.1, an elastic CG restart stops at the acceptance and an accepted answer is reported as converged, not stalled. Status: shipped in engine with this entry (branch f8/iter-fix; the main sha is in the landing report).
- v0 r102 (2026-12-08): section 39.1, topology `converged` means the compliance settled at beta_max (it was a max element change the move limit pinned, so never true with projection); beta steps once the design settles (20 to 40 iterations); `convergence {...}`, a settle warning before extraction, and `verified.why` with the over-limit share and locations. Status: shipped in engine with this entry (branch f8/topo-settle; the main sha is in the landing report).
- v0 r103 (2026-12-08): section 39.1, `verified.compliance` is the external work f.u (was the strain energy in the part, understated under an elastic support); `verified.strain_energy_in_part` added. Status: shipped in engine with this entry (branch f8/verify-work; the main sha is in the landing report).
- v0 r104 (2026-12-08): section 39.1, the OC move limit is per element (halved on a reversal, x1.2 otherwise, 0.02-0.2; was a fixed 0.2, `ANVIL_TOPO_MOVE_ADAPT=0` restores it); `grey {...}` splits grey into the cut layer and the interior, with a crossing rate and the expected band grey, and "settled" is interior < 0.02 and crossings < 0.5 % (was total grey < 0.05); `flat_objective {ratio_to_solid, n}` with a warning when n < 0.3 and the design did not settle; a negative verified f.u fails verification (`solve_suspect`). Status: shipped in engine with this entry (branch f8/topo-move; the main sha is in the landing report).
- v0 r105 (2026-12-08): section 39.2, boundary type `foundation` (a Winkler foundation from a wearer export's patch), equation key `structural_report` and `results.structural[]` (rigid motion with named points, deformation, p99 stress, foundation state with d/h, law stiffening and tension-area warnings); topology `verified` gains the same and judges displacement on the deformation when nothing fixes the part (was the raw displacement), flags a stress peak at a pinched join, and reports `grey.cut_layer_churn`. Status: shipped in engine with this entry (branch f8/support-a; the main sha is in the landing report).
- v0 r106 (2026-12-08): section 39.3, boundary type `strap` (a tension-only strap around a wearer limb at a height, anchored on the part's end faces or named regions; one tension per strap, Woodbury on one factorisation, an active set), `results.structural[].straps[]` with anchor area against the band end face (warned under 50 %: add the anchors to topology keep), `foundation[].force_N`; overhang, wrong-frame and topology refusals; the BLOCKS_DOC key docs are zipped strictly (a key without a doc fails at import). Status: shipped in engine with this entry (branch f8/straps; the main sha is in the landing report).
- v0 r89 (2026-12-08; numbered when approved on 2026-11-26): section 23.7, local mesh refinement: `solver.refine [{near, size, within}]` as gmsh distance bands on named faces; validate errors and warnings, a per-band element and memory estimate, budget refusals that name the largest contributor first; `resources.refine`. Status: shipped in engine with this entry (branch f8/refine; the main sha is in the landing report).
