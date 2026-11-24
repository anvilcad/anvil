# Workspaces and layers: plan (not built)

A plan for the shell that lets the anvil app host an electronics workspace
next to the 3D model, per Bogdan's direction (2026-11-24): "a main view, and
an electronics view where you design the board, the program, run it, test
it, drop/add a case for it, and add it to the global view. Something like
layers in Krita. Modularity. And everything tieable together."

Status: the shell is built (tabs, layers, link layers per contract section
40, Electronics stages as placeholders). The stages fill in when the
anvil-circuits service runs.

## Decisions since the first draft (2026-11-24)

- **Manager ruling, v1 scope:** schematic and PCB editing happens in KiCad
  itself ("Open in KiCad"); the service watches the files. The Schematic and
  Board stages are view, select and inspect. The one in-app editor is the
  Run stage's wiring diagram (Wokwi diagram.json-like).
- **anvil-circuits-13, rendering:** KiCad's SVG export has no element ids
  (measured: 2.9 MB, 18k paths for one sheet), so each sheet or layer comes
  as the KiCad-plotted SVG as a backdrop plus a JSON hit-map in mm
  (symbols/footprints with pins and nets, wires/tracks, labels, ERC/DRC
  markers). The app draws the SVG and picks from the hit-map.
- **Run stage:** state is pushed as `sim.frame` diffs at up to 30 Hz (LED
  brightness PWM-averaged, display framebuffers when changed, servo angles,
  serial text); inputs via `sim.input`. Parts drawn with wokwi-elements (MIT).
- **Links are contract section 40 (r53):** statuses `fresh | stale |
  broken`, overrides per item, `link.*` methods. Only the service writes
  owned items (`link.update`), and only when the user presses Update.

## The shell

- **Workspace tabs**, top left above the tool strip: `Model` (today's
  app) and `Electronics`, with room for more later. `Ctrl+Tab` cycles.
  (`1`–`3` are taken by views, so no bare digits.)
- **Each workspace owns** the centre view, the left tool strip, the right
  sheet and the bottom results bar. Switching keeps each one's state
  (camera, selection, open stage) and does not unload it.
- **Shared across workspaces:** the Ask box (the agent is told which
  workspace and stage is active and what is selected there), the connection
  pills (engine, plus a circuits-service pill), toasts, undo per backend,
  and the project file.
- A workspace is a module with a fixed interface (centre view, tools,
  sheet, keys, ask context), so a third one costs a folder, not a rewrite.
  The electronics workspace loads lazily; the 3D-only user never pays for it.

## Electronics workspace

A stage strip along the top of the centre view. It is a real sequence, so
it is numbered, but every stage stays reachable at any time:

| Stage | Centre view | Right sheet |
|---|---|---|
| 1 Schematic | sheet canvas: pan/zoom, pick a symbol or net, place, wire | parts list, properties, ERC results |
| 2 Board | board canvas, copper/silk/courtyard layers toggled | layer list, DRC results, stackup |
| 3 Firmware | code editor (one file tree, from the service) | build output, pin map |
| 4 Run | live board: LEDs, buttons, pots, a serial console, a scope on chosen nets | sim speed, probes, "reset" |
| 5 Case | 3D view of the board with a generated or picked case | case parameters, "Add to model" |

"Add to model" switches to Model with the board (and case) as linked parts
already selected.

Rendering choice (to agree with circuits): **the service returns SVG**
for schematic sheets and board layers, with stable element ids (refdes, pin,
net, track id). The app draws, picks and highlights by id; every edit is an
RPC op. KiCad files, ERC/DRC and the simulator stay in the service. The app
does no electrical reasoning.

## Layers panel (Model workspace)

The right sheet gains a **Layers** list above History, in the Krita sense:
groupings you show, hide, lock and fade, not a draw order.

- A layer is a source: `Mechanical` (the parts made here), each `Board`
  (from Electronics), each `Case`, `Study overlay` (the active result), and
  `Markup`.
- Mechanical: eye, lock (no picks or edits, same look), opacity slider.
  Result overlay and Markup: eye.
- Each link (section 40) is its own layer: eye for its parts, a badge
  `fresh | stale | broken` with the count of items you edited, and Update,
  Open in Electronics, Detach, Delete.
- Double-click a board layer and the app opens Electronics on that board.
- The existing per-part History rows sit inside the Mechanical layer.

## Links ("everything tieable together")

Links are explicit records in the project file, shown in a **Links** list
under Layers. They go stale the way studies do, and are never silently
refreshed.

| Link | From | To | Stale when |
|---|---|---|---|
| board geometry | circuits: board outline + component bodies | an anvil part (or group) | the board changes |
| heat sources | circuits: per-component power (from the sim or the stated draw) | anvil study heat sources | the power changes, or the study is edited |
| derating | anvil study: component temperatures | circuits: per-component temperature, derating check | the study is re-solved |

Each row shows the status, the time it was last refreshed, and "Update",
which runs the transfer and records it in both histories.

## What the app needs from anvil-circuits (first draft; superseded where the decisions above differ)

- A JSON-RPC service like the engine: hello, project open/get, change
  notifications naming what changed.
- Render: `schematic.render {sheet}` and `board.render {layers}` returning
  SVG with ids; `pick {x, y}` optional (the app can pick by id).
- Edit ops at symbol/wire/track granularity, with undo on the service side.
- Firmware: list/read/write files, `build`, a build log stream.
- Run: `sim.start/stop/reset`, an input op (press a button, set a pot), and
  a notification `sim.state {t, nets?, pins, leds, serial}` at a bounded
  rate (about 30 Hz is enough to feel live).
- Board export: outline + component bodies as STEP or mesh in mm, with
  refdes ids, for the board-geometry link.
- Per-component power and temperature fields for the other two links.
- ERC/DRC results with `where` ids, so the app can highlight them.

## Limitations of this plan

- No PCB autorouter or SPICE UI is planned in the app; whatever the service
  offers appears as ops and results.
- The 2D canvases are SVG. Very large boards (thousands of tracks) may
  need a canvas/WebGL path later; not measured yet.
- Firmware editing is a plain code editor, not an IDE: no debugger or
  breakpoints unless the service's emulator exposes them.
