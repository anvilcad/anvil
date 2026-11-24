# anvil app

The desktop UI for anvil: Electron + React + three.js (react-three-fiber). It
draws what the engine says and sends every action to the engine as a
JSON-RPC call (`docs/CONTRACT.md`); it holds no model state of its own.

## Using it

Start it with `bin/anvil-app` (see Install). An empty project offers three
starts: sketch on the XY plane, open a copy of the example torch, or describe
what you want to the agent in the Ask box. `?` shows every shortcut.

The screen: the model fills the window; tools are on the left, the project
(requirements, parameters, parts and their history) on the right, the result
of the selected study and the Ask box along the bottom.

What each tool does:

- **Push/pull**: click a flat face, then drag it (or its arrow), or type a
  distance into the box next to it. A blue ghost shows the solid being added
  (orange when cutting). Release emits `feature.add {op:"extrude", on:<face ref>, distance}`.
  Snap 0.5 mm, 0.1 mm with Shift.
- **Sketch**: `S` or the pencil. On a selected flat face it sketches on that
  face; otherwise pick XY/XZ/YZ (build123d frames). Rect (drag), circle
  (drag from centre), line (click points; double-click or right-click ends).
  1 mm grid snap. Enter finishes (`feature.add {op:"sketch", ...}`), Esc cancels.
- **Sketch dimensions**: each shape shows its size (width × height, ⌀,
  length). Click one to type a number, a parameter name or an expression
  (`body_d - 2*wall`); "+ parameter" turns the value into a new parameter,
  so the sketch stays parametric in the engine.
- **Live previews**: while you drag or type a pull, a fillet size or a
  revolve angle, the engine computes the result (`feature.preview`) and it is
  drawn as a translucent blue solid; nothing is committed until you release
  or Apply. A refused value (a fillet too large for its edge) is named before
  Apply.
- **Edges: fillet and chamfer**: hover an edge (it highlights within 8 px),
  click it, Shift+click for more. A small box offers fillet or chamfer and a
  size; drag the knob or type, then Apply. `Tab` cycles what a click picks
  under the pointer: edge, face, whole part.
- **Move and rotate** (`M`): arrows move the active part, rings rotate it.
  Moves snap to the other parts (flush faces, centred on each other, the
  snap is named in the drag label); Shift for fine steps, Alt for none.
  Double-click an arrow or ring to type a value. Each move is a `transform`
  feature, so it is in the history and undoable.
- **Revolve, sweep, loft**: select a sketch profile. "Revolve…" takes an axis
  (X, Y, Z or one of the sketch's own lines) and an angle; "Sweep…" a path,
  the open strokes of another sketch in the part; "Loft…" a second profile
  in another sketch, optionally ruled. Each is previewed by the engine.
- **Combine**: the link icon on a part row unions, cuts or intersects another
  part into it (`boolean`). The tool part stays editable and is drawn as a
  ghost.
- **Measure** (`D`): click two things (faces, edges, points, whole parts with
  `Tab`, on the same or different parts). The engine reports the minimum
  distance and, for faces, the angle. One pick alone shows a face's area or
  an edge's length (diameter for a circle), and the part's volume and mass.
- **History**: each feature row opens an inline editor (distance, sketch
  shape values, delete). The dot column rolls the view back to that step
  (`geometry.tessellate {upto}`), without changing the model.
- **Parameters**: edit inline; Enter sends `param.set`. A rejected value
  stays red.
- **Results**: drawn only from the results document. Scalars become cards,
  fields a viridis heatmap on the part with legend and unit, time series a
  scrubber with play. Checks are badges. A result with any failing check (or
  status other than `ok`) is hatched red on the model, the legend and the
  cards, with the failing check named in a banner.
- **Mode shapes** (contract r32/r33): a result whose field steps over modes
  shows a mode picker instead of the time scrubber, with the mode's
  frequency; play animates the shape (a sine at a size that reads, 5% of the
  part, since mass-normalised shapes have no physical amplitude, and the
  legend says "relative"). The details list every per-mode scalar and the
  modal mass fraction per direction as bars.
- **Complex results**: `X.re`, `X.im`, `X.abs` show as one field with an
  |x| / re / im / phase toggle; phase is computed in the app from re and im
  and drawn with a cyclic colour map, so -180 and +180 degrees look the same.
  Complex scalars read as magnitude ∠ phase (hover for re + j im). Picard
  coupling reports show iterations and the residual history.
- **Reading results**: click the heatmap to drop a probe (value and unit at
  that point, interpolated from the blob; updates with the scrubber; click
  the label to remove it). The section button cuts the model with an X/Y/Z
  plane (slider, flip); parts are clipped locally and the interior of the
  field comes from `study.section`, so probes on the cut read values inside.
  Vector fields (`components: 3`) add arrows (about 300 area-weighted
  samples) and a deformed shape with a scale factor (auto: largest
  displacement drawn as 5% of the part size). Expanded results plot every
  probe over time, and every scalar that carries a `series`.
- **Ask and proposals**: a question runs `agent.ask` on `anvil serve`; while it
  works, a chip in the Ask input shows the step count and Stop. The answer
  opens in the right-hand drawer (never over the model), split into its
  sections, markdown tables rendered. Proposals from the agent become cards
  that say in plain words what they would change ("nozzle.base: insulated ->
  held at T_air"), raw ops behind Details. Apply runs calls in order (stops at
  the first failure and says which), or study.get -> RFC 6902 patch ->
  study.put -> study.validate; then every study is re-validated and the
  outcome shows on the card. Research cards start `agent.research`. Dismiss
  logs `agent.reject`.
- **Materials**: click a part's material to search the materials DB, read
  each property with its conditions and source, assign it
  (`part.set_material`), or research it: the question names the properties
  other materials of the same kind have and this one lacks.
- **Undo/redo**: engine-side history (`history.undo/redo`), buttons top-left
  whose tooltips name the step and who made it, Ctrl+Z / Ctrl+Shift+Z.
- **Files**: the project name opens New / Open / Save / Save as (native
  dialogs, Ctrl+N/O/S/Shift+S); unsaved changes show as a dot and in the
  window title, and replacing an unsaved project asks Save / Don't save /
  Cancel. The engine opens the path, so app and engine must share a machine
  (they do under `anvil desktop`).
- **Agents drive it**: `ui.camera` (position/target/up or `fit` a part or
  region), `ui.highlight` (faces or regions, colour, label, clear), `ui.select`,
  `ui.show_result`. The UI sends `ui.report` (selection + camera, metres) on change.
- **Look inside**: each part row cycles shown / x-ray / hidden; X x-rays
  every part, I isolates the active part (the rest become faint ghosts that
  cannot be picked), Shift+X opens a modelling section with a hatched cap on
  every cut solid (stencil method). All of it is display only.
- **Shortcuts**: one table (`src/lib/keymap.ts`) drives the key handler, the
  tooltips and the `?` sheet. Click a key in the sheet and press another to
  remap; a colliding action in the same context loses that key and the sheet
  says so. Remaps are per machine (localStorage).
- **Colours**: parts are drawn in their material's colour, matched on the
  material id and name (`src/lib/colors.ts`), or by part with the toggle in
  the history header. A swatch per part sets its own colour through
  `part.set_color` (contract r27); an engine without it keeps the colour in
  localStorage.
- **Mark up for the agent** (contract 23.3): A, or the pen in the Ask bar,
  opens circle / arrow / stroke / pin tools. Every point is cast onto the
  model and stored in metres with the faces it touches (`geometry.pick` gives
  the refs); a miss lands on a camera-facing plane through the model's
  centre. Asking with marks sends `annotations.set {items, snapshot}` and then
  `agent.ask {question, snapshot: true}`. The snapshot is the WebGL canvas
  itself, cropped to the part no panel covers, so the picture cannot drift
  from what was drawn. The Answer drawer shows it next to the question.
- **Requirements and locks** (contract 23.2): the Requirements section lists
  each requirement with live status from `requirements.eval` (re-run on every
  document change and every new result); text alone is guidance for the
  agent, an expression is checked. A padlock on part, feature and parameter
  rows locks them against agent connections; the engine refuses those edits
  with kind `locked`, the app raises a toast when an agent run hits one, and
  proposal cards that would change a locked item say so before Apply.
- **Extrude options** (contract 23.4): "Options" beside the pull box opens
  direction (one side, both with a second distance, symmetric), extent
  (distance, up to a face you click on the same part, through all), draft,
  and result (add, cut, new part). The engine previews the exact feature, so
  a refusal shows before Apply and Apply stays disabled until it is fixed.
  History names cuts "Cut" and lists the options.

### Shortcuts

Generated from `src/lib/keymap.ts`, the table the app itself uses
(`node dev/gen-keys.mjs`; a test fails if this copy goes stale). Remap any of
them in the `?` sheet; remaps are stored on that computer only.

<!-- keys:start -->
| Group | Action | Keys | When |
|---|---|---|---|
| Tools | Select and push/pull | `V` | modelling |
| Tools | Move or rotate the active part | `M` | modelling |
| Tools | Sketch on the selected face, or on XY | `S` | modelling |
| Tools | Measure | `D` | modelling |
| Tools | Cycle what a click picks: edge, face, whole part | `Tab` | modelling |
| Tools | Clear the selection, leave the tool | `Escape` | modelling |
| Tools | Mark up the model for the agent | `A` | modelling |
| Tools | Type a question to the agent | `/` | modelling |
| Sketch | Rectangle | `R` | while sketching |
| Sketch | Circle | `C` | while sketching |
| Sketch | Line | `L` | while sketching |
| Sketch | Undo the last shape | `Ctrl+Z` | while sketching |
| Sketch | Finish the sketch | `Enter` | while sketching |
| Sketch | Cancel the sketch | `Escape` | while sketching |
| View | Fit everything in view | `F` | modelling |
| View | Front view | `1` | modelling |
| View | Right view | `2` | modelling |
| View | Top view | `3` | modelling |
| View | Isometric view | `0` | modelling |
| View | X-ray every part | `X` | modelling |
| View | Section the model | `Shift+X` | modelling |
| View | Isolate the active part / show all | `I` | modelling |
| Project | Undo | `Ctrl+Z` | modelling |
| Project | Redo | `Ctrl+Shift+Z` or `Ctrl+Y` | modelling |
| Project | New project | `Ctrl+N` | always |
| Project | Open project | `Ctrl+O` | always |
| Project | Save | `Ctrl+S` | always |
| Project | Save as | `Ctrl+Shift+S` | always |
| Project | Next workspace (Model, Electronics) | `Ctrl+Tab` | always |
| Project | Export parts (STL, 3MF, STEP) and the bill of materials | `Ctrl+E` | always |
| Project | Workshop: your machines, stock, skills and safety rules | `W` | modelling |
| Project | Show these shortcuts | `?` | always |
<!-- keys:end -->

## How it works

| Piece | What |
|---|---|
| `src/rpc/` | JSON-RPC 2.0 WebSocket client (reconnects; calls fail fast while offline) and the contract's types |
| `src/state/store.ts` | zustand store: cached engine state plus purely visual state (selection, tool, camera wishes). Engine notifications and `ui.command` land here |
| `src/viewport/` | three.js scene in **millimetres** (the wire is SI metres): parts, face picking, push/pull gizmo, sketch layer, heatmap shader, camera rig |
| `src/panels/` | tool strip, parameters + history sheet, results strip, Ask box |
| `src/ask/transport.ts` | the one function the Ask box uses: JSON-RPC to `anvil serve` (ws://127.0.0.1:7879) |
| `dev/mock-engine/` | **MOCK engine, test fixture only**: prism kernel, FAKE results |
| `test/` | vitest: the app's client code against the mock over a real socket |
| `dev/drive-ui.mjs` | call engine methods (e.g. `ui.camera`, `ui.highlight`) the way an agent would |
| `dev/roundtrip-refs.mjs` | integration probe: pick every face, push/pull each planar ref 5 mm, delete it. Destructive; point it at a private engine |

The field heatmap uses viridis because it is perceptually uniform and reads
under the common colour-vision deficiencies. The accent is "layout-dye blue",
after the marking fluid machinists brush on metal.

## Install and run

Needs node 26. Keep caches off the root disk:

```bash
export npm_config_cache=/mnt/anvil/cache/npm ELECTRON_CACHE=/mnt/anvil/cache/electron
npm run setup           # npm ci, fetch the Electron binary, build dist/
npm test                # client vs mock engine, real socket
bin/anvil-app           # foreground; returns when the window closes. --engine/--agent URL, --vd NAME
                        # no display -> use-computer virtual desktop 'anvil' (watch: use-computer watch anvil)
npm start               # plain electron, needs a display
dev/run-on-vd.sh anvil  # headless box: run inside a use-computer virtual desktop, against the mock
dev/run-on-vd.sh anvil ws://127.0.0.1:7878   # same, against the real engine
dev/stop-app.sh anvil     # stops only the window launched with --vd anvil (pid recorded at launch)
```

`npm run setup` installs Electron's binary by hand because npm 12 does not
run dependency install scripts by default, so `npm ci` alone leaves Electron
without it. It goes through `dev/install-electron.mjs`, which shows percent,
MB/s and ETA from the first second (Electron's own installer stays silent for
30 s), then lets `electron/install.js` unpack the cached file. Measured on
archserver: 118 MB in 8.8 s, unpacked in 1.8 s.

Environment: `ANVIL_ENGINE_URL`, `ANVIL_AGENT_URL`, `ANVIL_CAPTURE=out.png`
(screenshot the window after load; with `ANVIL_CAPTURE_QUIT=1` then quit),
`ANVIL_NO_MAXIMIZE`. In a plain browser (`npm run dev`) pass `?engine=` and
`?agent=` instead.

### Launch time, measured

`dev/measure-launch.sh N` launches the built app N times and prints
`[timing]` marks (ms after the Electron process starts). On archserver
(Ryzen 5 5600, RTX 4060, use-computer virtual desktop, mock engine),
2026-11-23, 6 alternating launches per build:

| Mark | Without the lazy chunks (1,359.8 kB) | With them (1,331.7 kB) |
|---|---|---|
| page starts loading (`nav-start`) | ~95 ms | ~95 ms |
| app script running (`script`) | 204.5 ms | 210.5 ms |
| WebGL canvas created (`canvas-created`) | 513 ms | 497 ms |
| model on screen (`model-frame`) | 531.5 ms | 509 ms |

Medians; the spread within one build is about 70 ms, so the split makes no
measurable difference. About 280 ms of every launch is between React mounting
and the WebGL context existing (GPU process start); turning antialiasing off
did not change it. three.js and react-three-fiber are needed for the first
frame and Electron reads them from local disk, so moving them to their own
chunk would not help either. The lazy chunks stay because they cost nothing
and keep rarely used code (result view, plots, sweep, markdown, material
picker, shortcut sheet) out of the start path.

## Limitations

Exercised against the mock (screenshots `docs/screens/01`–`15`) and against
the real engine and agent service (`20`–`34`): connect, pick, push/pull
through `on: <ref>`, generic history rows, sketch on a face then pull its
profile, `ui.camera` / `ui.highlight` / `ui.show_result` sent by a script
through the engine, a solved conduction study drawn as a heatmap with its
failing `mesh_convergence` check named and hatched, and a live Ask run
(steps, then the answer split into its sections).

Other limits:

- Push/pull needs a **flat** face. Curved faces are selectable and pickable,
  but there is no gizmo for them.
- Sketch tools are rect, circle and line only. Dimensions can be typed or
  bound to parameters, but there are no arcs, geometric constraints,
  trimming, or editing a shape by dragging it.
- Lines form a closed profile only if their endpoints coincide exactly
  (the 1 mm snap makes that easy; typed values must match).
- One field is shown at a time.
- Field time values are assumed to be seconds; the contract does not carry a
  time unit.
- Face refs for history "on face" links are resolved by picking every face
  (`geometry.pick` per face), which is slow on large parts.
- Highlight labels sit at a face's area centroid, which for a cylinder is on
  its axis, so the label floats inside the part.
- Sections of parts without a field are not capped: the cut shows the part's
  inner surface, not a solid face.
- Arrows are sampled on the surface mesh only, not through the volume.
- `ANVIL_INJECT_ASK=file.json` (dev only) loads a recorded agent answer, shown
  as "[recorded, dev fixture]", to exercise proposal cards without a live run.
- Research runs cannot be scoped to a private engine: the agent service talks
  to the engine it was started with.
- The mock's kernel has no booleans: a pull draws an overlapping prism, and a
  push only works on a prism's top cap. These are mock limits, not app ones.
- **Markup has not been through a real agent run.** The engine's
  `annotations.*` (r28) is checked against the app; an Ask with marks has run
  only against `dev/mock-agent` (a service with no model that reports what it
  received), because a real run costs a claude run and possibly a solve. The snapshot travels as
  `annotations.set {snapshot: <base64 PNG>}`, capped at 2 MB (contract r28);
  the app shrinks the picture until it fits.
- Marks are session state: not saved with the project and not undoable.
- **Electronics is a shell plus the Run stage, against a mock.** Schematic,
  Board, Firmware and Case are placeholders until the anvil-circuits service
  runs. The Run stage (wiring diagram, live LEDs, button and pot input, servo,
  serial in and out) has run only against `dev/mock-circuits` (port 17881): a
  fixed fake "firmware" (blink on 13, pot-dimmed PWM on 9, button on 2 lights
  12, servo on 6 follows the pot), not an emulator. Its field shapes were
  agreed with anvil-circuits-13 and are not yet in that service's contract.
  Displays (OLED framebuffers) are not drawn yet.
- Workspace Update on a link layer is disabled: under contract section 40 only
  the service writes linked items, and it does not exist yet.
- The model section is axis-aligned only (X, Y, Z), with a slider; there is
  no drag handle in the viewport. The cap is the solid's back faces painted
  flat, so it lies on the far wall, not on the cut plane: anything coplanar
  with that wall (the floor grid under a part's bottom face) can show as a
  faint line through it. An open sheet has no inside and shows no cap.
- Material colours are matched on names; an unfamiliar material is drawn
  neutral grey until it gets a colour of its own.
- The mock engine evaluates requirements only of the form
  `volume(<part>) <op> <number> <unit>`; the real engine (r29) evaluates the
  study grammar.
- Extrude options, sweep and loft run on the engine (20f45f7). "New part"
  is offered only on sketch profiles: the engine starts a part only from a
  sketch extrude. The engine previews the would-be part. Sweep paths are whole sketches (their
  open strokes); edge-ref paths have no UI. Loft takes two profiles, each the
  first profile of its sketch.
- Mode shapes, complex fields and coupling reports (r32/r33) have only been
  seen on the mock engine's invented results (2026-11-23); the engine does
  not produce them yet. Probes on a mode field read relative values.
