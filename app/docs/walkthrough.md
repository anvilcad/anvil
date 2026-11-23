# Walkthrough take

A screen recording of the app from an empty project to a swept result,
recorded on a use-computer virtual desktop with `dev/vd-record.py`.
Everything runs on private instances (`dev/take.sh`), so the shared engine and
agent service are untouched.

## Setup (a heavy job: announce it to the team first)

```bash
S=<scratch dir>
app/dev/take.sh start $S/take          # engine in a 3 GiB / no-swap cgroup (budget 2G), agent service, app
app/dev/vd-record.py $S/take/clip1.mp4 --vd anvil &   # SIGINT to stop; one clip per segment
...
app/dev/take.sh stop
```

Before recording: no pending GNOME notifications on the virtual desktop
(they show in the video), and `free -g` leaves 3 GiB above the 3 GiB cap.
Record the engine, agent and app commits in the report.

## Shots

| # | Action | What must be visible |
|---|---|---|
| 1 | Empty project | the three starters |
| 2 | "+ Part" body, al-6061-t6; sketch on XY, circle ⌀40 (typed), Enter; pull 120 | dimension label, pull preview, body in aluminium colour |
| 3 | "+ Part" nozzle, brass-c360; sketch beside the body, ⌀8; pull 30 | brass colour |
| 4 | Nozzle top: sketch ⌀1.2 at the face origin; select it, Options → Cut, 30 | cut preview, history "Cut 30 mm" |
| 5 | M on the nozzle: X and Y "centred on body", Z "min z flush with body max z" | snap notes in the drag label |
| 6 | Click the nozzle's top rim, fillet 0.8 (scrub), Apply | engine preview, then the fillet row |
| 7 | X (x-ray), then Shift+X (section at x = 0), then close both | the bore through the nozzle, hatched caps |
| 8 | A: circle the nozzle tip, pin "hottest here?"; Ask: "How hot does the nozzle tip get after a minute of a 30% butane / 70% propane flame, and how much heat goes into the nozzle?" | marks, Ask chip working |
| 9 | (cut while the agent works) Answer drawer | the snapshot with the marks, the answer, proposal cards |
| 10 | Apply the study proposal if any; Solve (cut while solving) | result row, heatmap, checks named |
| 11 | Section on the result, probe inside the nozzle, scrub time | interior cut, probe label, plot |
| 12 | Details: "What the solve cost"; "Sweep N estimated inputs" (cut while sweeping) | peak memory vs budget; ranges and tornado |

Waits are cut, never sped up: each cut is replaced by a 2 s card stating
how long was cut, and the report lists the cut points.

## Known limits of the take

- The answer comes from a live `claude -p` run; numbers differ between takes.
- The sweep needs the agent to have written `range` on its estimated inputs
  (contract r24); if it did not, step 12 shows "No input in this study
  carries a range" and the report says so.
