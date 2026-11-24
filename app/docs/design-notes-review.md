# Design notes: loads and supports, multi-select, hole positions and patterns

Three features asked for by the 2026-11-24 UX reviews (loads and supports was
the experienced hobbyist's request #1). Each note says what the user sees,
how it maps onto today's contract, and what needs an engine change (CR).
Nothing here is built.

## 1. Loads and supports on the model, editable

**Today.** A study's loads and supports are `boundary_conditions` entries:
`{equation, on: <region>, type: dirichlet | flux | natural, expr, components?}`
(sections 4 and 12). Regions are named face sets (section 3); agents may now
name faces themselves (section 42). The app shows none of this: the reviewer
could not see what was held or pushed, or change it.

**What the user sees.**

- With a study selected, every boundary condition is drawn on its faces:

  | Condition | Glyph | Plain words |
  |---|---|---|
  | dirichlet on a displacement (all components) | small anchor triangles, hatched face | Held fixed here |
  | dirichlet, some components | triangles on the constrained axes only | Held in x and z |
  | flux on elasticity, expr along n | arrows normal to the face, scaled by magnitude | Pressed here |
  | flux on elasticity, vector expr | arrows along the vector | Pushed here |
  | flux on heat | wavy arrows in or out | Heat in / heat out |
  | dirichlet on temperature | a thermometer tag | Kept at 80 °C |
  | natural | nothing (it is the default) | |

  Each glyph carries its value as a label ("98 N down", "h = 10 W/m²K").
- Clicking a glyph opens an inline editor: what it is (held / pushed /
  heat), the amount with units, and the direction. Delete removes it.
- "Add load" and "Add support" in the results bar: pick faces (multi-select,
  note 2), pick the kind, type the amount. The app names a region for the
  faces if they have none (`region.set`, the same as agents do under
  section 42), then appends the condition.
- **Force, not pressure.** People think "10 kg on this face", not N/m².
  A total force F on region R is written as the traction `F / area(R)`
  along the direction: `area()` is a live expression (section 4), so it
  stays right when the face changes size. "10 kg" becomes `10 kg * g0`.

**How it maps.**

- Reading: `study.get` plus the region→face map the tessellation already
  returns (r2). No engine change.
- Editing: `study.put` with the changed `boundary_conditions`, then
  `study.validate`, the same path the agent's `study_patch` proposals use.
  Undo is the study's own history. **No contract change needed.**
- The magnitude for arrow scaling comes from evaluating `expr`. That needs
  the engine for anything beyond a number with units (parameters,
  `area()`). Option: a small CR, `study.eval {id, expr, region?}` →
  `{value, unit}`. Without it, arrows are drawn at one length with the
  expression as the label.

**Open question.** Which equation a new condition attaches to, when a study
has several: the app offers the equations whose region includes the faces,
and picks the only one when there is one.

## 2. Multi-select (Shift / Ctrl click)

**Today.** One selection: a face, an edge, or a whole part (Tab cycles).

**What the user sees.**

- Shift-click adds to the selection, Ctrl-click toggles an item, a plain
  click replaces it, Esc clears. A count chip shows "3 faces".
- One kind at a time: faces, or edges, or parts. Adding the other kind
  starts a new selection (and says so), because no operation takes mixed
  kinds.
- What accepts several:

  | With | Action |
  |---|---|
  | edges | fillet / chamfer them together (one feature, `edges: [...]`) |
  | faces | name them as one region; add a load or support; push/pull coplanar faces together |
  | faces of holes | make them a pattern (note 3) |
  | two items | measure between them |
  | parts | colour, material, hide, isolate, export |

**How it maps.** The store's `selection` becomes a list. Fillet and chamfer
already take edge lists, and regions are face lists. Push/pull on several
faces depends on `extrude.on` accepting a list. The engine log suggests
it does ("2 face(s) to extrude"), and I will confirm it with anvil-f8
before relying on it. No contract change otherwise.

**Box select** (drag a rectangle) is left out of v1: it is easy to grab
hidden faces with it, and click selection covers the review's cases.

## 3. Hole positions, patterns, mirror

**Today.** `hole {on: <planar face>, c: [x, y], d, depth? | through}`. `c`
is in the face's own frame (origin, x_dir, normal from `face_frame`). The app
shows the diameter only, so the reviewer could not place a hole "20 mm from
the edge".

**Positions (app only, v1).**

- When a hole is selected, show its distance to the two nearest straight
  edges of its face, and to the nearest other hole, as editable dimension
  labels ("20 mm to the edge"), like sketch dimensions.
- Editing one moves `c` (a `feature.update`). The app computes the new `c`
  from the face's boundary in the face frame (from the tessellation's
  edges).
- Limit: `c` is stored as numbers in the face frame. If the face later
  grows, the hole keeps its distance from the frame origin, not from the
  edge. Fixing that needs the next part.

**Positions from edges (CR, engine).** `hole.at: {from: [{edge: <ref>,
distance}, {edge: <ref>, distance}]}` as an alternative to `c`, so the
position follows the edges on rebuild and can bind to parameters ("hole
inset = 20 mm").

**Patterns and mirror (CR, engine).** No such ops exist.

- `pattern {of: [feature ids], linear: {dir: <edge ref or vector>, count, pitch}}`
  or `circular: {axis: <edge ref or axis>, count, angle}`. The copies are one
  feature, so changing `count` from 4 to 6 is one edit.
- `mirror {of: [feature ids] | part, plane: <face ref or XY/XZ/YZ>}`.
- Both are previewable (section 20) and give their faces stable refs
  (`p1.copy[2].wall`), so regions and loads can name them.
- UI: select holes (note 2), then "Repeat in a row", "Repeat around" or
  "Mirror", with the count and spacing typed or dragged.

## Order I suggest

1. Loads and supports: read-only glyphs first (they explain every study),
   then editing. No contract change; `study.eval` is optional.
2. Multi-select, which loads and supports and patterns need.
3. Hole position dimensions (app only), then the two engine CRs
   (`hole.at`, `pattern`/`mirror`) for anvil-f8.
