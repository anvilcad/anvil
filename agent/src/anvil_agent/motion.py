"""anvil-motion tools for the ask agent (anvil-motion docs/AUTHORING.md, contract 51).

motiond (ws://127.0.0.1:7881) keeps one session per connection: its own
loaded assembly and runs. The MCP server loads the assembly on its first
motion call: from the agent's own engine (the app's case), or from a spec
file ($ANVIL_MOTION_SPEC, eval cases), with any embedded reference studies
stripped first so the agent cannot read an answer key.

The guide is a tool, not prompt text: 9 KB the agent reads only when it
writes a motion study.
"""

from __future__ import annotations

import json
import os
import socket
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from .client import EngineClient, EngineError

POINTS = 30
CALL_TIMEOUT_S = 60.0  # one request's reply; a run's wait is wait_run, which has no wall cap
# run.start replies only after motiond has decomposed concave parts for collision, which it bounds
# at 180 s (typically 5-10 s, cached after; anvil-motion-dd, 2026-11-26): wait past that bound.
RUN_START_TIMEOUT_S = 240.0
# No step cap here (anvil-motion-dd, manager-18, 2026-11-26): motiond refuses a run whose full-rate
# arrays would pass its memory budget, naming what to change, and every run is its own process
# under a cap. A step count was a stale proxy that refused a valid 100 s run at 0.25 ms.


def url() -> str:
    return os.environ.get("ANVIL_MOTION_URL", "ws://127.0.0.1:7881")


def available(timeout: float = 0.3) -> bool:
    u = urlparse(url())
    try:
        with socket.create_connection((u.hostname or "127.0.0.1", u.port or 7881),
                                      timeout=timeout):
            return True
    except OSError:
        return False


def guide_path() -> Path | None:
    env = os.environ.get("ANVIL_MOTION_GUIDE")
    cands = [Path(env)] if env else []
    cands += [Path("/mnt/anvil/anvil-motion/docs/AUTHORING.md"),
              Path.home() / "data" / "anvil-motion" / "docs" / "AUTHORING.md"]
    return next((c for c in cands if c.is_file()), None)


def client() -> EngineClient:
    return EngineClient(url(), client_name="agent", hello="motion.hello", timeout=CALL_TIMEOUT_S)


def load_assembly(c: EngineClient, engine_url: str) -> dict[str, Any]:
    spec = os.environ.get("ANVIL_MOTION_SPEC")
    if spec:
        doc = json.loads(Path(spec).read_text())
        doc.pop("studies", None)  # reference studies stay out of the agent's session
        fd, tmp = tempfile.mkstemp(prefix="anvil-motion-spec-", suffix=".json")
        with os.fdopen(fd, "w") as fh:
            json.dump(doc, fh)
        try:
            return c.call("assembly.load", {"spec_file": tmp}) or {}
        finally:
            os.unlink(tmp)
    return c.call("assembly.load", {"engine": engine_url}) or {}


def downsample(vals: list[Any], n: int = POINTS) -> list[Any]:
    if len(vals) <= n:
        return vals
    step = (len(vals) - 1) / (n - 1)
    return [vals[round(i * step)] for i in range(n)]


def trim_result(res: dict[str, Any]) -> dict[str, Any]:
    """run.result is ~500 kB of series; keep what the agent reports from."""
    out = {k: v for k, v in res.items() if k != "series"}
    series = {}
    for name, s in (res.get("series") or {}).items():
        t, v = (s or {}).get("t") or [], (s or {}).get("v") or (s or {}).get("values") or []
        nums = [x for x in v if isinstance(x, (int, float))]
        if not nums or len(nums) != len(v):
            series[name] = {"unit": (s or {}).get("unit"), "points": len(v)}
            continue
        i_max, i_min = nums.index(max(nums)), nums.index(min(nums))
        row: dict[str, Any] = {"unit": s.get("unit"), "initial": nums[0], "final": nums[-1],
                               "max": nums[i_max], "min": nums[i_min], "points": len(nums)}
        if len(t) == len(nums):
            row |= {"t_max": t[i_max], "t_min": t[i_min], "t_end": t[-1]}
            # Every series shares the run's time base: send it once, at the top level.
            out.setdefault("t", downsample(t))
        row["v"] = downsample(nums)
        series[name] = row
    out["series"] = series
    return out


def wait_run(c: EngineClient, rid: str) -> None:
    """Wait for motion.done while the run sends frames (motiond sends one per 1/frame_hz of wall
    time, each with its run_id); a wall-clock cap would drop a long run that is progressing, as
    the solve wait once did (trial2). Gives up only after the stall time with no frame."""
    from .client import solve_stall_s

    def alive(m: str, p: dict[str, Any]) -> bool:
        return m in ("motion.frame", "motion.progress") and p.get("run_id", rid) == rid

    try:
        c.wait_for("motion.done", lambda p: p.get("run_id") == rid, alive=alive, stall=solve_stall_s())
    except EngineError as exc:
        if exc.kind != "stalled":
            raise
        raise EngineError(f"{exc}. Run {rid!r} may still be going on motiond: check `anvil motion "
                          f"status`, and fetch it with `anvil motion result {rid}` when it is done.",
                          kind="stalled") from exc


TOOLS: list[dict[str, Any]] = [
    {"name": "motion_guide", "inputSchema": {"type": "object", "properties": {}},
     "description": "How to write a motion study (kind: motion): seats, the provider symbols, "
                    "apply entries, reactors, firmware coupling, checks, the patterns that are "
                    "right and every trap already hit. READ THIS before writing one."},
    {"name": "motion_seats", "inputSchema": {"type": "object", "properties": {}},
     "description": "The assembly's seats (joints): id, kind, frame (z = free axis), radius, "
                    "clearance, limits. Studies name seats by id; never show ids to the user."},
    {"name": "motion_validate",
     "inputSchema": {"type": "object", "properties": {"study": {"type": "object"}},
                     "required": ["study"]},
     "description": "Validate a motion study document: issues with `where`, and the series it "
                    "would record. Fix what it names, then motion_run."},
    {"name": "motion_run",
     "inputSchema": {"type": "object", "properties": {"study": {"type": "object"}},
                     "required": ["study"]},
     "description": "Run a motion study (not real time) and wait: status, checks with their "
                    "detail (quote the numbers), requirements, notes, and per series "
                    "initial/final/max/min with times plus 30 points on the shared time base `t`. A failed check is a "
                    "result: report it with its number, never retune until it passes."},
    {"name": "motion_clearance",
     "inputSchema": {"type": "object", "properties": {
         "seat": {"type": "string"}, "from": {"type": "string"}, "to": {"type": "string"},
         "steps": {"type": "integer"}}, "required": ["seat"]},
     "description": "Sweep one seat through a range (default: its limits), every other joint "
                    "held, and report the smallest gap between the parts it moves and "
                    "everything else: min {mm, value, pair}, first_contact (exact, bisected) "
                    "and a summary like 'arm touches roof at 6.10 deg'. Use it for 'does X "
                    "clear Y from 0 to 120 deg?' before writing any study. Under about 1 mm "
                    "means touching or nearly (the collision shapes' accuracy), not a margin. "
                    "A seat that closes a loop cannot be swept alone."},
]


def call_tool(c: EngineClient | None, name: str, a: dict[str, Any]) -> Any:
    if name == "motion_guide":
        p = guide_path()
        if p is None:
            raise EngineError("the motion authoring guide is not installed here",
                              kind="not_supported")
        return {"guide": p.read_text()}
    if c is None:
        raise EngineError("no motion session", kind="transport")
    if name == "motion_seats":
        return c.call("seats.list")
    if name == "motion_clearance":
        try:
            return c.call("seat.clearance", {k: a[k] for k in ("seat", "from", "to", "steps")
                                             if k in a})
        except EngineError as exc:
            if exc.code == -32601 or "not found" in str(exc).lower():
                raise EngineError("this anvil-motion has no clearance sweep yet (seat.clearance); "
                                  "measure the gap at single poses instead", kind="not_supported"
                                  ) from exc
            raise
    if name == "motion_validate":
        return c.call("motion.study_validate", {"study": a["study"]})
    if name == "motion_run":
        started = c.call("run.start", {"study": a["study"], "realtime": False},
                         timeout=RUN_START_TIMEOUT_S) or {}
        rid = started.get("run_id")
        if not rid:
            raise EngineError(f"motiond's run.start gave no run_id: {started!r:.200}", kind="transport")
        wait_run(c, rid)
        return trim_result(c.call("run.result", {"run_id": rid}) or {})
    raise EngineError(f"unknown motion tool {name}", kind="validation")
