# anvil agent

The agent layer of anvil: the `anvil` CLI, an MCP server, `anvil ask` (Claude
writes and solves a study) and `anvil research` (Claude finds cited material
properties). All of it is a client of the engine's JSON-RPC API
(`docs/CONTRACT.md`); none of it holds state.

## How it works

| Piece | What it does |
|---|---|
| `methods.py` | The contract's 30 methods as data. CLI subcommands and MCP tools are both generated from it, so they cannot drift. |
| `client.py` | JSON-RPC 2.0 over WebSocket (`$ANVIL_ENGINE_URL`, default `ws://127.0.0.1:7878`). `solve()` waits for `study.done` if `study.solve` replies before solving finishes. |
| `cli.py` | `anvil <group> <verb> ...`, `anvil call METHOD JSON`. |
| `mcp_server.py` | `anvil mcp`: stdio MCP server, one tool per method (`study.validate` → `study_validate`). |
| `ask.py` | `anvil ask` / `anvil research`: run `claude -p` with the MCP server, parse its stream-json into progress events. |
| `service.py` | `anvil serve`: WebSocket JSON-RPC on `127.0.0.1:7879` for the UI's Ask box (`agent.ask`, `agent.research`, `agent.cancel`, `agent.runs`; notifications `agent.progress`, `agent.done`). |
| `dev/mock_engine.py` | A stand-in engine for testing. Its validation is real (sympy parsing, pint dimension checks), it solves algebraic systems only. |
| `dev/measure_research.py` | Runs `anvil research` on 5 reference properties and scores it. |

### Why these choices

- **The MCP server is hand-rolled** (~150 lines of stdio JSON-RPC). The `mcp`
  SDK is at 2.x, renamed its main API, and depends on starlette, uvicorn and
  pydantic. A thin client does not need any of that.
- **`anvil ask` cannot edit results.** claude runs with `--tools ""` (no
  built-in tools: no shell, no file writes), `--strict-mcp-config` with only the
  anvil server, and `--allowedTools mcp__anvil`. The init event of every run
  lists its tools; on the test runs that list held the 30 anvil tools and
  nothing else. The contract also has no method that writes results.
- **No house rules leak in.** `--setting-sources ""`, a fresh temp cwd and
  `--system-prompt` replace the default prompt, so the CLAUDE.md of whoever
  runs it is not loaded. Keyless: it uses the logged-in `claude` CLI.
- **The agent service is separate from the engine**, so the engine never
  spawns claude or inherits LLM failure modes. The UI opens two sockets.
- **Research audits its own citations.** After each run, every row it wrote is
  checked against the URLs it actually opened with WebFetch in that session.
  A row whose cited page was never opened is printed as `UNVERIFIED` and listed
  in `source_audit`. This catches a citation made up from memory. It does not
  prove the value is on the page.

## Install

Part of the anvil repo; see the root ownbox manifest (draft:
`ownbox.draft.yaml`). Manual:

```bash
uv sync --project agent            # runtime: websockets only
uv sync --project agent --extra dev  # + pytest, ruff, mypy, pint, sympy (mock engine)
```

## Usage

```bash
anvil project open torch.anvil.json
anvil param set nozzle_d "7 mm"
anvil study put study.json        # file, JSON literal, @file, or - for stdin
anvil study validate torch-heat
anvil study solve torch-heat      # streams study.progress, prints study.result
anvil --json study result torch-heat
anvil geometry tessellate nozzle  # summary (counts, bbox, regions); --json for the arrays
anvil materials search brass
anvil call ui.highlight '{"regions": ["nozzle.bore"]}'

anvil ask --project torch.anvil.json "How much heat at 0.05 g/s butane?"
anvil research "thermal conductivity of C360 brass"
anvil research "brass for the nozzle" --study torch-heat   # + substitute/model proposal
anvil serve                       # for the UI
anvil desktop                     # engine + agent service if not up, the app, cleanup on close
anvil desktop --dry-run           # what it would start
```

`anvil desktop` probes 7878 and 7879 with a real API call. It starts only
what is missing and stops only what it started; a port held by something
else is an error, never killed. The window comes from `app/bin/anvil-app`
(app builder), which uses the current display, or a use-computer virtual
desktop when there is none (this box boots headless) or with `--vd NAME`.
Logs go to `$ANVIL_DATA` or `~/.local/state/anvil` (engine.log, agent.log,
app.log).

Global flags: `--url`, `--json`, `-v`, `-q` (before or after the subcommand).
stdout is only the result; progress and errors go to stderr. Exit codes: 0 ok,
1 engine/claude error or engine unreachable, 2 usage error.

### Testing against the mock

```bash
uv run --project agent --extra dev python agent/dev/mock_engine.py --port 17878 &
ANVIL_ENGINE_URL=ws://127.0.0.1:17878 agent/.venv/bin/anvil ask "..."
uv run --project agent --extra dev pytest     # starts its own mock
```

Live tests against a real engine use a private instance, never the user's
shared session on 7878 (they refuse it), because even put-then-delete edits
land in the user's undo history:

```bash
cd engine && ANVIL_DATA=/tmp/anvil-live uv run anvil-engine serve --port 17881 \
    --project examples/torch/torch.anvil.json &
ANVIL_LIVE_URL=ws://127.0.0.1:17881 uv run --project agent --extra dev pytest agent/tests/test_live.py
```

The separate `ANVIL_DATA` matters: the engine autosaves its session there,
and sharing it would overwrite the user's session.

## Measured

**`anvil ask` against the mock, 2026-11-23** (default model, claude-fable-5-2):

| Question | Engine result | Hand check | Turns / time |
|---|---|---|---|
| heat at 0.05 g/s butane; mdot for 3 kW | 2.285 kW; 0.0656 g/s | 5e-5 kg/s × 45.7 MJ/kg = 2285 W | 6 / 10 s |
| volume flow of 0.05 g/s butane, 20 °C, 1 atm, ideal gas | 1.2417 L/min | nRT/p = 1.2417 L/min | 6 / 12 s |
| nozzle outer temperature after 60 s (needs a PDE) | mock rejected the PDE (`not_supported`); claude switched to a lumped model and said so in its first sentence | n/a | 12 calls |

**`anvil research`, 5 reference properties, 2026-11-23** (`dev/measure_research.py`,
empty DB, 5 sessions in parallel, 27–63 s each):

| Property | Reference | Agent row(s) | Error | Source the agent cited |
|---|---|---|---|---|
| Cu k, 300 K | 401 W/(m·K) (Incropera A.1) | 401 W/(m·K) | 0.0% | Wikipedia data page (citing Lange's) |
| 304 SS E | 193 GPa (AK Steel datasheet) | 193 GPa | 0.0% | azom.com |
| C360 brass rho | 8.50 g/cm³ (CDA) | 8490 kg/m³ | −0.1% | ezlok.com datasheet |
| air cp, 300 K | 1.007 kJ/(kg·K) (Incropera A.4) | 1005, 1004.9 J/(kg·K) | −0.2% | ohio.edu table; Engineering ToolBox |
| n-butane LHV | 45.72 MJ/kg (NIST ΔcH − latent heat) | 10930 kcal/kg | +0.0% | Engineering ToolBox |

All 6 rows are within tolerance, and every cited URL was opened in-session.
What makes that look better than it is: these are properties the model
already knows, so agreement mostly shows it does not garble them. It does not
show it would find an obscure value. And 5 of 6 sources are aggregators. It
tried NIST, AK Steel, CDA and ATI first (the transcripts show the fetches),
then settled for pages it could read.

**Research proposal, accepted end to end (mock), 2026-11-23**: asked to replace
the unverified butane LHV and consider a propane/butane mix for study
`torch-heat-release`. It recorded 11 rows (NIST WebBook for HHV and molar mass;
Wikipedia and Engineering ToolBox for LHV, since no primary source states an LHV
directly), all 11 cited URLs opened in-session. It proposed an
isobutane/propane 80/20 mix as a 7-op patch. `anvil study patch` applied it,
validate passed, solve gave 2.288 kW at 0.05 g/s (was 2.285 kW). 36 turns, 147 s.
It also put its own estimate of the result in the proposal text. The prompt now
forbids that, because numbers come from the engine.

## Limitations

- **BOM costs are material-only.** A made part costs its material at the stock's
  price (mass x per-kg, or one piece), not the stock it is cut from and not
  machine time, which nothing estimates. `anvil bom` says so under the totals.
  Currencies are never converted without a dated `--rate`.

- The mock does no geometry, fields, ODEs or PDEs. Until the real engine
  serves, `ask` is tested only on algebraic studies. Nothing has run against the
  real engine yet.
- The `ask` checks are the engine's checks. An answer that is consistent and
  dimensionally right can still use the wrong physics. The prompt makes claude
  list every assumption; it cannot make the assumptions right.
- When the engine rejects a model as out of scope, claude may reformulate it
  as something simpler (a lumped model instead of the PDE). It discloses this,
  but the user gets a different model than the one they asked for.
- Research proposals are an RFC 6902 patch in the final JSON; accepting one
  is `anvil study patch ID FILE` (or the UI doing the same). Nothing tracks
  which proposals were rejected.
- `agent.cancel` kills the claude process; any `materials.put` it already made
  stays in the DB.
- `anvil desktop` was exercised end to end on a use-computer virtual desktop
  (spare ports, scratch data): start, connected window, close, clean stop.
  Not yet on a real GNOME session.
- Linux only, and only tested there.
