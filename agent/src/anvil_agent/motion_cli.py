"""`anvil motion ...`: make an assembly move from the command line (anvil-motion, motiond).

trial2 (t2-mech, 2026-11-26), a blocker for their videos: nothing in the CLI said
how to make an assembly move. `assembly` had instances and poses only, `seat.suggest`
lived in another service, and `study kinds` named a motion kind with no example.

motiond keeps one session per connection, so every command here loads the assembly
from the engine first (as the MCP server does), then makes its calls.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from .client import EngineClient, EngineError, engine_url

RUN_TIMEOUT_S = 900.0

GUIDE = """\
Joints come from GEOMETRY. There is no joint or hinge command: put a shaft in
a bore and it becomes a hinge (or a cylindrical seat, which can also slide);
a ball in a socket is a ball joint; a prism in a channel is a slider. A seat
needs a real fit (radial play 0 to 0.5 mm). Its limits come from contact
with another part: where they first touch (`anvil motion clearance` finds it). Everything
that pushes or turns (motors, servos, springs, gas) is written in a motion
study, as equations.

A complete worked example (run end to end before it was written here):

  # 1. Two parts: a block with a 10 mm bore, an arm with a 9.9 mm pin
  anvil project new --name hinge
  anvil part add block --material al-6061-t6
  anvil feature add block '{"op":"sketch","id":"s1","plane":"XY",
      "shapes":[{"type":"rect","w":"40 mm","h":"40 mm"}]}'
  anvil feature add block '{"op":"extrude","id":"e1","sketch":"s1","distance":"20 mm"}'
  anvil feature add block '{"op":"hole","id":"h1","on":"e1.top","d":"10 mm","through":true}'
  anvil part add arm --material al-6061-t6
  anvil feature add arm '{"op":"sketch","id":"s1","plane":"XY",
      "shapes":[{"type":"rect","w":"60 mm","h":"10 mm"}]}'
  anvil feature add arm '{"op":"extrude","id":"e1","sketch":"s1","distance":"5 mm"}'
  anvil feature add arm '{"op":"sketch","id":"s2","plane":"e1.bottom",
      "shapes":[{"type":"circle","r":"4.95 mm","c":["25 mm","0 mm"]}]}'
  anvil feature add arm '{"op":"extrude","id":"e2","sketch":"s2","distance":"25 mm"}'

  # 2. A stop post, as its own part: a limit comes from contact with a THIRD part
  #    (the block is the arm's seat partner, so a post on the block would not count)
  anvil part add stop --material al-6061-t6
  anvil feature add stop '{"op":"sketch","id":"s1","plane":"XY",
      "shapes":[{"type":"circle","r":"3 mm"}]}'
  anvil feature add stop '{"op":"extrude","id":"e1","sketch":"s1","distance":"10 mm"}'

  # 3. Place them; grounded parts are fixed to the world.
  #    Poses are {"pos": [x,y,z] in m, "quat": [w,x,y,z]}
  anvil assembly instance-add block --grounded
  anvil assembly instance-add stop --grounded --pose '{"pos":[-0.00126,-0.01796,0.02],"quat":[1,0,0,0]}'
  anvil assembly instance-add arm --pose '{"pos":[0,0,0.04],"quat":[1,0,0,0]}'

  # 4. Seat the arm: motion lists every way it fits; --apply 0 commits the first
  anvil motion suggest arm --onto block
  #   0: cylindrical: arm turns and slides in block's 10 mm bore, 0.05 mm play
  anvil motion suggest arm --onto block --apply 0
  anvil motion seats
  #   arm~block  cylindrical  (seat ids are the two instance ids, sorted, joined by ~)

  # 5. The hinge's limit, from the geometry: sweep the seat and find the first contact
  anvil motion clearance arm~block --from "0 deg" --to "180 deg"
  #   arm touches stop at 59.61 deg

  # 6. A motion study: a PD torque drives the angle toward 90 deg along a 1 s ramp;
  #    the post stops it at about 60 deg
  cat > swing.json <<'EOF'
  {"id": "swing", "kind": "motion",
   "constants": [
    {"name": "theta_end", "value": "90 deg", "source": "the swing we ask for"},
    {"name": "T_ramp", "value": "1 s", "source": "the swing we ask for"},
    {"name": "theta_stop", "value": "59.61 deg",
     "source": "anvil motion clearance arm~block: arm touches stop at 59.61 deg"},
    {"name": "tol", "value": "1 deg", "source": "chosen"},
    {"name": "Kp", "value": "0.05 N*m/rad", "source": "chosen for a 13 g arm"},
    {"name": "Kd", "value": "0.001 N*m*s/rad", "source": "chosen: I/Kd about 10 ms > 2*dt"}],
   "quantities": [{"name": "theta_t", "kind": "scalar", "unit": "rad"},
                  {"name": "theta", "kind": "scalar", "unit": "rad"},
                  {"name": "tau", "kind": "scalar", "unit": "N*m"}],
   "equations": [
    {"id": "target", "kind": "algebraic", "expr": "theta_t = min(t/T_ramp, 1)*theta_end"},
    {"id": "angle", "kind": "algebraic", "expr": "theta = angle(arm~block)"},
    {"id": "drive", "kind": "algebraic",
     "expr": "tau = Kp*(theta_t - theta) - Kd*omega(arm~block)"}],
   "apply": [{"torque": "tau", "on": "arm~block"}],
   "time": {"end": "1.5 s", "dt": "1 ms"},
   "requirements": [{"name": "stops_at_post",
                     "expr": "abs(final(theta) - theta_stop) < tol"}]}
  EOF
  anvil motion validate swing.json
  anvil motion run swing.json --output 'final(theta)' --output 'max_t(theta)' --output 'max(tau)'
  #   final(theta) = 1.04 rad          (59.7 deg: held by the post, not the 90 asked for)
  #   max_t(theta) = 0.68 s            (when it reached the stop)
  #   requirement stops_at_post: pass
  #  (the run's checks agree: impact_penetration says "arm / stop at t = 0.684 s")

  # 7. Video (anvil-motion b1f1fb1+): the run id is printed by `motion run`
  anvil motion status
  anvil motion render RUN --mp4 swing.mp4 --speed 0.5 --camera iso

Writing studies: the full guide (symbols, apply entries, servo/motor/band/gas
patterns, pitfalls) is anvil-motion's docs/AUTHORING.md.
Rules worth knowing: no units inside expressions (cite a constant); `x y z t n I`
are reserved names; a torque on seat s drives angle(s) positive.
"""


def example_study() -> dict[str, Any]:
    """The worked example's study, from GUIDE itself, so the two never drift."""
    body = GUIDE.split("cat > swing.json <<'EOF'\n")[1].split("\n  EOF")[0]
    return json.loads("\n".join(ln[2:] for ln in body.splitlines()))


def url() -> str:
    return os.environ.get("ANVIL_MOTION_URL", "ws://127.0.0.1:7881")


def add_parser(sub: Any, leaf: list[argparse.ArgumentParser]) -> None:
    mp = sub.add_parser("motion", help="make an assembly move: seats, studies, runs (anvil-motion)",
                        description="Make an assembly move, through the motion service "
                                    "($ANVIL_MOTION_URL, default ws://127.0.0.1:7881).",
                        epilog=GUIDE, formatter_class=argparse.RawDescriptionHelpFormatter)
    ms = mp.add_subparsers(dest="motion_cmd", required=True)

    def verb(name: str, hlp: str) -> argparse.ArgumentParser:
        return ms.add_parser(name, help=hlp, description=hlp, parents=leaf)

    verb("seats", "the seats (joints) motion recognised from the geometry")
    p = verb("suggest", "every way a part fits into or onto the others (best first)")
    p.add_argument("instance")
    p.add_argument("--onto", help="only seats on this instance")
    p.add_argument("--apply", type=int, metavar="N",
                   help="commit suggestion N's pose through the engine (an undoable edit)")
    p = verb("place", "preview a pose: what would touch or seat, without moving anything")
    p.add_argument("instance")
    p.add_argument("pose", help='{"pos": [x, y, z] m, "quat": [w, x, y, z]}')
    p = verb("clearance", "sweep one seat over a range: the smallest gap and the first contact")
    p.add_argument("seat", help="a seat id, e.g. arm~block")
    p.add_argument("--from", dest="from_", metavar="FROM", help='e.g. "0 deg" (default: limits)')
    p.add_argument("--to", help='e.g. "120 deg"')
    p.add_argument("--steps", type=int)
    p = verb("validate", "check a motion study: issues with where, and the series it records")
    p.add_argument("study", help="a stored study id, or a file (FILE.json, @FILE, - for stdin)")
    p = verb("run", "run a motion study (faster than real time) and print its result")
    p.add_argument("study", help="a stored study id, or a file (FILE.json, @FILE, - for stdin)")
    p.add_argument("--no-wait", action="store_true", help="print the run id and return")
    _result_args(p)
    p = verb("status", "runs recorded for this project (a saved project keeps them), with state")
    p.add_argument("run", nargs="?")
    p = verb("result", "a finished run's result")
    p.add_argument("run")
    _result_args(p)
    p = verb("render", "render a recorded run to video (anvil-motion 3743b6c+)")
    p.add_argument("run")
    p.add_argument("--mp4", required=True, metavar="FILE")
    p.add_argument("--fps", type=float, help="frames per second (default 30)")
    p.add_argument("--size", help="WIDTHxHEIGHT (default 1280x720)")
    p.add_argument("--speed", type=float, help="playback speed, 0.25 = 4x slow motion (default 1)")
    p.add_argument("--camera", help="iso | front | side | top | az=..,el=..,dist=..")


def _result_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--output", action="append", metavar="EXPR",
                   help="one value: NAME or FUNC(NAME), FUNC one of initial, final, max, min, "
                        "maxabs, mean, max_t, min_t; repeatable")
    p.add_argument("--series", action="store_true", help="every point (default: a summary)")


def _load_study(arg: str, eng: str) -> dict[str, Any]:
    text = None
    if arg == "-":
        text = sys.stdin.read()
    elif arg.startswith("@"):
        text = Path(arg[1:]).read_text()
    elif arg.lstrip().startswith("{"):
        text = arg
    elif Path(arg).is_file():
        text = Path(arg).read_text()
    if text is not None:
        doc = json.loads(text)
        return doc.get("study", doc) if isinstance(doc, dict) else doc
    with EngineClient(eng, client_name="cli") as c:  # a stored study
        got = c.call("study.get", {"id": arg})
    return got.get("study", got) if isinstance(got, dict) else got


def _as_study_result(res: dict[str, Any]) -> dict[str, Any]:
    """motiond's run.result in study.result's shape, so result_view applies to both."""
    scalars = {}
    for name, s in (res.get("series") or {}).items():
        vals = (s or {}).get("v") or (s or {}).get("values") or []
        t = (s or {}).get("t") or res.get("t") or []
        if not vals or not all(isinstance(v, (int, float)) for v in vals):
            continue
        scalars[name] = {"value": vals[-1], "unit": (s or {}).get("unit") or "",
                         "series": {"times": t, "values": vals}}
    return {**{k: v for k, v in res.items() if k != "series"}, "scalars": scalars}


def _print_result(args: argparse.Namespace, res: dict[str, Any]) -> int:
    from .result_view import OutputError, evaluate, line, summarize_result

    as_study = _as_study_result(res)
    if args.output:
        try:
            picked = [evaluate(e, as_study) for e in args.output]
        except OutputError as exc:
            print(f"anvil: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(picked) if args.json else "\n".join(map(line, picked)))
    elif args.series or args.json:
        print(json.dumps(res) if args.json else json.dumps(res, indent=2))
    else:
        print(json.dumps(summarize_result(as_study), indent=2, ensure_ascii=False))
    for r in res.get("requirements") or []:
        print(f"requirement {r.get('name')}: {r.get('status')} ({r.get('detail')})",
              file=sys.stderr)
    if res.get("status") == "error":
        # motiond's own words (e.g. its memory refusal, which names what to change), and a
        # failing exit code: a refused run used to exit 0 with the message only inside the JSON
        err = res.get("error") or {}
        print(f"anvil motion: run {res.get('run_id', '')} failed: "
              f"{err.get('message', err) if isinstance(err, dict) else err}", file=sys.stderr)
        return 1
    return 0


def _client() -> EngineClient:
    return EngineClient(url(), client_name=None, hello="motion.hello", timeout=RUN_TIMEOUT_S)


def main(args: argparse.Namespace) -> int:
    eng = engine_url(args.url)
    cmd = args.motion_cmd
    try:
        study = _load_study(args.study, eng) if cmd in ("validate", "run") else None
        with _client() as c:
            # status and render need the load: they find runs recorded for this assembly's
            # project; result finds any run by id.
            if cmd != "result":  # render too: run.render finds the run in the loaded project's runs
                c.call("assembly.load", {"engine": eng})
            if cmd == "seats":
                out: Any = c.call("seats.list")
                if not args.json:
                    for s in out or []:
                        print(f"{s.get('id'):<24} {s.get('kind'):<12} {s.get('description', '')}")
                    if not out:
                        print("no seats: place parts with `anvil assembly instance-add`, then "
                              "`anvil motion suggest INSTANCE`")
                    return 0
            elif cmd == "suggest":
                out = c.call("seat.suggest", {"instance": args.instance,
                                              **({"onto": args.onto} if args.onto else {})})
                sug = out.get("suggestions") or []
                if args.apply is not None:
                    if not 0 <= args.apply < len(sug):
                        print(f"anvil: motion suggest: no suggestion {args.apply} "
                              f"({len(sug)} found)", file=sys.stderr)
                        return 2
                    with EngineClient(eng, client_name="cli") as e:
                        e.call("assembly.instance_set_pose",
                               {"id": args.instance, "pose": sug[args.apply]["pose"]})
                    print(f"seated {args.instance}: {sug[args.apply].get('description')}")
                    return 0
                if not args.json:
                    for i, s in enumerate(sug):
                        print(f"{i}: {s.get('kind')}: {s.get('description')}")
                    if not sug:
                        print(out.get("detail") or "no way to seat it")
                    else:
                        print(f"commit one with: anvil motion suggest {args.instance}"
                              f"{' --onto ' + args.onto if args.onto else ''} --apply N")
                    return 0
            elif cmd == "place":
                out = c.call("place.preview", {"instance": args.instance,
                                               "pose": json.loads(args.pose)})
            elif cmd == "clearance":
                p = {"seat": args.seat, **({"from": args.from_} if args.from_ else {}),
                     **({"to": args.to} if args.to else {}),
                     **({"steps": args.steps} if args.steps else {})}
                out = c.call("seat.clearance", p)
                if not args.json and out.get("summary"):
                    print(out["summary"])
                    return 0
            elif cmd == "validate":
                out = c.call("motion.study_validate", {"study": study})
            elif cmd == "run":
                rid = (c.call("run.start", {"study": study, "realtime": False}) or {})["run_id"]
                if args.no_wait:
                    print(rid)
                    return 0
                print(f"anvil motion: running {rid}", file=sys.stderr)
                from .motion import wait_run

                wait_run(c, rid)
                return _print_result(args, c.call("run.result", {"run_id": rid}) or {})
            elif cmd == "status":
                runs = c.call("run.list") or []
                out = [r for r in runs if not args.run or r.get("run_id") == args.run]
            elif cmd == "result":
                return _print_result(args, c.call("run.result", {"run_id": args.run}) or {})
            elif cmd == "render":
                try:
                    opts = {k: getattr(args, k) for k in ("fps", "size", "speed", "camera")
                            if getattr(args, k) is not None}
                    print(f"anvil motion: rendering {args.run}", file=sys.stderr)
                    out = c.call("run.render", {"run_id": args.run,
                                                "out": str(Path(args.mp4).resolve()), **opts})
                except EngineError as exc:
                    if exc.code == -32601 or "not found" in str(exc).lower():
                        print("anvil: motion render: this anvil-motion cannot render yet "
                              "(no run.render); it has been asked for. Until then, `anvil "
                              f"motion result {args.run} --series` gives each seat's angle or "
                              "position over time (angle(SEAT), pos(SEAT)), not part poses.",
                              file=sys.stderr)
                        return 3
                    raise
    except EngineError as exc:
        where = "the motion service" if "7881" in str(exc) or url() in str(exc) else "it"
        print(f"anvil: motion {cmd}: {exc.kind} error: {exc}", file=sys.stderr)
        if exc.kind == "transport":
            print(f"  ({where} at {url()} is not running? anvil-motion serves it; "
                  "set ANVIL_MOTION_URL for another port)", file=sys.stderr)
        if args.json:
            print(json.dumps({"error": {"method": f"motion {cmd}", "kind": exc.kind,
                                        "message": str(exc)}}))
        return 1
    except (OSError, json.JSONDecodeError) as exc:
        print(f"anvil: motion {cmd}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(out) if args.json else json.dumps(out, indent=2, ensure_ascii=False))
    return 0
