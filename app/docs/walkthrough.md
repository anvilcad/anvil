# Walkthrough take (A4.3)

A 2–4 minute screen recording of the app from an empty project to a swept
result, recorded on a use-computer virtual desktop with `dev/vd-record.py`.
Everything runs on private instances so the shared engine and agent service
are untouched.

## Setup (heavy job: announce it to the team first)

```bash
S=<scratch>; mkdir -p $S/walk/data; cp <engine data>/materials.db $S/walk/data/
ANVIL_DATA=$S/walk/data engine/.venv/bin/python -m anvil_engine.server serve --port 17880 &
agent/.venv/bin/anvil serve --url ws://127.0.0.1:17880 --port 17879 &   # private agent service
ANVIL_AGENT_URL=ws://127.0.0.1:17879 app/dev/run-on-vd.sh anvil ws://127.0.0.1:17880 &
app/dev/vd-record.py $S/walk/take.mp4 --vd anvil &                        # SIGINT to stop
```

Before recording: no pending GNOME notifications on the virtual desktop
(they appear in the video), `free -g` at least 3 GiB above ~2 GiB.

## Shots

| # | Action | What must be visible |
|---|---|---|
| 1 | Ctrl+N; "+ Part" body / al-6061-t6 | empty viewport, part row |
| 2 | Sketch on XY, circle from origin, type diameter 40, Enter | dimension label "⌀ 40", "Sketching on XY" pill |
| 3 | Select profile, type 120 in the pull box | pull ghost, then "Pull 120 mm" in history |
| 4 | "+ Part" nozzle / brass-c360; sketch XY beside the body, diameter 8; pull 30 | nozzle standing beside the body |
| 5 | Select nozzle top, S, circle at the face origin, diameter 1.2, Enter; select it, pull −30 | hole cut through (history: Pull −30 mm) |
| 6 | M on the nozzle: drag X to "centred on body in x", Y likewise, Z to "min z flush with body max z" | snap notes in the drag label |
| 7 | Hover the nozzle top rim, click it, fillet r 0.8 (scrub the knob), Apply | fillet preview ghost, then "Fillet 0.8 mm on 1 edge" |
| 8 | Materials already set; show the brass picker with sources for a second | property rows with sources |
| 9 | Ask: "How hot does the nozzle tip get after a minute of a 30% butane / 70% propane flame, and how much heat goes into the nozzle?" | Ask chip "Working, N steps", then the Answer drawer with sections and proposal cards |
| 10 | Result row: section X, probe inside the nozzle, scrub time | interior cut, probe label, plot in the drawer |
| 11 | Drawer: "Sweep N estimated inputs" | progress, then "max(T) … (min–max)" and the tornado with the one-at-a-time sentence |

Stop the recorder, then stop agent service, engine and app (and say so).

## Known limits of the take

- The answer depends on a live `claude -p` run; numbers differ between takes.
- Step 11 needs the engine to accept `range` on constants (contract r24) and
  the agent to write ranges; until then the sweep button reads "No input in
  this study carries a range".
