# Plain mode: proposal (not built)

A second way to show the same app, for someone who makes things but does not
do CAD or simulation. It comes from the 2026-11-24 beginner review: the
reviewer (building a 10 kg shelf bracket) was lost on Sketch, Extrude, XY
plane, Study, Solve, Requirements, expressions, raw parameter names and the
raw list of agent steps.

Status: proposal for manager-18-c4. Nothing here is built.

## What changes, and what does not

Plain mode changes **words and what is shown first**. It does not hide
capability, change the model, or invent numbers. Every plain label maps to
one engineering control, so switching modes never changes a project, and a
plain user can open "details" or switch to Engineering at any time.

| Where | Engineering (today) | Plain |
|---|---|---|
| Tool strip | Select, Move, Sketch, Measure | Pick, Move, Draw, Measure |
| Sketch | Sketch on XY / on face e1.top | Draw on the floor / on this face |
| Planes | XY, XZ, YZ | Floor (top view), Front wall, Side wall |
| Pull | Extrude 30 mm / Cut | Pull up 30 mm / Cut away |
| Fillet / chamfer | Fillet 2 mm / Chamfer | Round the edge 2 mm / Bevel the edge |
| Parameters | `L = 200 mm`, `t = 3 mm` | Arm length 200 mm, Thickness 3 mm (the parameter's description, or a label the agent wrote; the name stays in a tooltip) |
| Study / Solve | Study `bracket-static`, Solve | Check: "Will it hold?", Run the check |
| Result pill | 2 checks passed (units, mesh_convergence) | Holds 10 kg about 4 times over (from the agent's PLAIN line, or the requirement margins) |
| Requirements | Requirement, expression `max(vonmises) <= 0.5*sigma_y` | "Must not bend more than 2 mm" in words; the expression is under details |
| Answer | ANSWER / STUDY / CHECKS / ASSUMPTIONS ... | The PLAIN line first, then the make list, then "details" with the rest |
| Agent steps | → study_put {...} (raw) | "Working: built the check, ran it, read the result" counts only; raw steps under details |
| Make | Export, Bill of materials | Make it: what to buy, what to cut, steps, print |

## Default

New users start in plain mode; the first launch asks one question, "Have
you used CAD before?", and the answer picks the mode. A toggle in the
project menu switches it at any time, remembered per computer. Tests and
screenshots for the walkthrough use Engineering.

## Agent side (anvil-ba's proposal, 2026-11-24)

- The final text starts with one line `PLAIN: ...`: yes or no, the margin,
  the weak point, no jargon. Also sent as `final.plain`.
- An optional `final.make`: `{buy: [{item, spec, qty, why, stock_standard,
  source}], cut: [{part, from, length, qty}], steps: [...], notes: [...]}`.
  The app renders it as a buy list, a cut list and numbered steps, with
  Print.
- No parameter names or method calls in `plain` or `make.steps`.
- Open question for the manager: should the app send the mode, so the
  agent writes everything plainly? I suggest a separate optional field,
  `agent.ask {audience: "plain" | "engineer"}`, rather than putting it in
  `where` (which says where the user is, not who they are).

## Labels for parameters

Plain mode needs a human label per parameter ("Arm length"). Proposal:
parameters may carry an optional `label` (the engine stores it like
`source`); the agent sets it when it creates a parameter; the app falls back
to the name with underscores turned into spaces. This needs a small engine
CR.

## Limitations

- Labels are only as good as what the agent writes; a missing label shows
  the raw name.
- The PLAIN verdict is the agent's summary of checked numbers. The app
  shows the checks behind it under details, and marks the verdict
  "unchecked" when the result's checks did not pass.
- Printable dimensioned drawings are a separate engine CR (item 9 of the
  review); plain mode's Make page shows the cut list until then.
