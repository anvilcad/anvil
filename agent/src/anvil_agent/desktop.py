"""`anvil desktop`: start what the desktop app needs, run it, clean up after.

1. Engine on 7878, unless an anvil engine already answers there.
2. Agent service on 7879, unless one already answers there.
3. The app via app/bin/anvil-app (owned by the app builder), which picks the
   display: the current one, or a use-computer virtual desktop when there is
   none (this box boots headless) or when --vd is given.
4. When the window closes (or on Ctrl-C), stop only what step 1-2 started.
   Something already running belongs to someone else and is left alone.

A port held by something that does not speak the expected API is an error,
not something to kill.
"""

from __future__ import annotations

import json
import os
import re
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


class DesktopError(Exception):
    pass


def repo_root() -> Path:
    explicit = os.environ.get("ANVIL_ROOT")
    if explicit:
        return Path(explicit)
    for parent in Path(__file__).resolve().parents:
        if (parent / "engine").is_dir() and (parent / "app").is_dir():
            return parent
    raise DesktopError("cannot find the anvil checkout (engine/ and app/); set ANVIL_ROOT")


def _port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def _probe(port: int, method: str) -> bool | None:
    """True: speaks our API. False: something else holds the port. None: nothing there."""
    if not _port_open(port):
        return None
    try:
        from websockets.sync.client import connect

        with connect(f"ws://127.0.0.1:{port}", open_timeout=3) as ws:
            ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": {}}))
            reply = json.loads(ws.recv(timeout=5))
        return "result" in reply
    except Exception:  # noqa: BLE001 - anything that is not our API is "someone else"
        return False


@dataclass
class Plan:
    root: Path
    start_engine: bool
    start_agent: bool
    launcher: Path
    vd: str | None
    engine_port: int = 7878
    agent_port: int = 7879
    steps: list[str] = field(default_factory=list)


def _listener(port: int) -> int | None:
    """PID of the process listening on 127.0.0.1:port, if this user can see it."""
    try:
        out = subprocess.run(["ss", "-ltnpH", f"sport = :{port}"], capture_output=True,
                             text=True, timeout=5, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"pid=(\d+)", out)
    return int(m.group(1)) if m else None


def owner(port: int) -> tuple[int | None, list[str]]:
    """(pid, the absolute paths on its command line: the venv interpreter, the script).

    Not its working directory: that is wherever it was launched from (a test launched
    the installed engine from a dev tree and the dev tree "owned" it)."""
    pid = _listener(port)
    if pid is None:
        return None, []
    paths: list[str] = []
    try:
        argv = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        paths += [a.decode(errors="ignore") for a in argv if a.startswith(b"/")]
    except OSError:
        pass
    return pid, paths


def _place(path: str) -> str:
    """Resolve directory symlinks (~/data/anvil -> /mnt/anvil/anvil) but not the file itself:
    a venv's bin/python is a symlink to a shared interpreter outside every install."""
    return os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))


def check_owner(port: int, what: str, root: Path) -> None:
    """Refuse to attach to a service that is not this install's (manager, 2026-11-24: dev
    services on 7878/7879 would silently stand in for the installed anvil in a user trial)."""
    pid, paths = owner(port)
    mine = str(root.resolve())
    if pid is not None and any(_place(x).startswith(mine + os.sep) for x in paths):
        return
    who = (f"process {pid} running from {', '.join(paths[:2]) or 'an unknown path'}"
           if pid is not None else "a process this user cannot inspect")
    raise DesktopError(f"port {port} already has an anvil {what}, but it is {who}, not this "
                       f"install ({mine}). Stop it, use another port, "
                       "or pass --attach-any to use it anyway.")


def plan(vd: str | None, engine_port: int = 7878,
         agent_port: int = 7879, attach_any: bool = False) -> Plan:
    root = repo_root()
    eng = _probe(engine_port, "engine.info")
    if eng is False:
        raise DesktopError(f"port {engine_port} is in use by something that is not an anvil engine")
    agt = _probe(agent_port, "agent.runs")
    if agt is False:
        raise DesktopError(f"port {agent_port} is in use by something that is not the anvil "
                           "agent service")
    if not attach_any:
        if eng is not None:
            check_owner(engine_port, "engine", root)
        if agt is not None:
            check_owner(agent_port, "agent service", root)
    launcher = root / "app" / "bin" / "anvil-app"
    if not launcher.exists():
        raise DesktopError(f"{launcher} missing; this checkout has no app launcher")
    p = Plan(root, eng is None, agt is None, launcher, vd, engine_port, agent_port)
    p.steps.append(f"engine: start on {engine_port}" if p.start_engine else
                   f"engine: ATTACHING to the engine already running on {engine_port} (shared "
                   "with whoever started it; its project and data are not private)")
    p.steps.append(f"agent service: {'start' if p.start_agent else 'already up'} on {agent_port}")
    p.steps.append(f"app: {launcher}" + (f" on use-computer virtual desktop '{vd}'" if vd
                                         else " (display chosen by anvil-app)"))
    return p


def resolve_ports(engine_flag: int | None, agent_flag: int | None,
                  env: dict[str, str] | None = None) -> tuple[int, int]:
    """Ports from --engine-port/--agent-port, else ANVIL_ENGINE_PORT/ANVIL_AGENT_PORT, else
    7878/7879. A flag and an env var that disagree is refused: the reviewer launch that
    set only the env vars would silently have attached to the shared 7878 engine."""
    env = dict(os.environ if env is None else env)
    out = []
    for flag, var, default in ((engine_flag, "ANVIL_ENGINE_PORT", 7878),
                               (agent_flag, "ANVIL_AGENT_PORT", 7879)):
        raw = env.get(var)
        try:
            from_env = int(raw) if raw else None
        except ValueError:
            raise DesktopError(f"{var}={raw!r} is not a port number") from None
        if flag is not None and from_env is not None and flag != from_env:
            raise DesktopError(f"--{var.removeprefix('ANVIL_').lower().replace('_', '-')} {flag} "
                               f"conflicts with {var}={from_env}; set one of them")
        out.append(flag if flag is not None else from_env if from_env is not None else default)
    return out[0], out[1]


# Measured warm start to listening (2026-11-24, 3 runs): engine 1.8 s, agent 0.1 s.
# The first start after a boot imports OCP/gmsh cold and takes longer.
TYPICAL_START_S = {"engine": 1.8, "agent service": 0.1}


def _wait_port(port: int, proc: subprocess.Popen[bytes], what: str, timeout: float,
               log: Callable[[str], None] | None = None) -> None:
    t0 = time.monotonic()
    deadline = t0 + timeout
    said = t0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise DesktopError(f"{what} exited with {proc.returncode} before listening on {port}")
        if _port_open(port):
            return
        if log and time.monotonic() - said >= 5:
            said = time.monotonic()
            typ = TYPICAL_START_S.get(what)
            log(f"anvil desktop: waiting for the {what} on {port}: {said - t0:.0f} s "
                + (f"(usually {typ} s warm; the first start after a boot is slower; "
                   if typ else "(")
                + f"gives up at {timeout:.0f} s)")
        time.sleep(0.3)
    raise DesktopError(f"{what} did not listen on {port} within {timeout:.0f} s")


def _stop(proc: subprocess.Popen[bytes], what: str, log: Callable[[str], None]) -> None:
    if proc.poll() is not None:
        return
    log(f"anvil desktop: stopping {what}")
    proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def run(*, vd: str | None, dry_run: bool, log: Callable[[str], None],
        engine_port: int = 7878, agent_port: int = 7879, attach_any: bool = False) -> int:
    p = plan(vd, engine_port, agent_port, attach_any)
    for s in p.steps:
        log(f"anvil desktop: {s}")
    if dry_run:
        return 0
    logs = Path(os.environ.get("ANVIL_DATA") or
                Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "anvil")
    logs.mkdir(parents=True, exist_ok=True)
    from . import services

    # Stop what this launch started on ANY exit: the window closed, Ctrl-C, and also
    # SIGTERM / SIGHUP (a killed launcher or a closed terminal). Python's default for
    # those two exits without running `finally`, and the services, in their own
    # sessions, were left running (exo-trial report, reproduced 2026-11-25).
    def on_signal(signum: int, _frame: Any) -> None:
        raise KeyboardInterrupt

    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, on_signal)
    started: list[tuple[str, int]] = []

    def waiting(what: str, port: int) -> Callable[[float], None]:
        typ = TYPICAL_START_S.get(what)
        return lambda el: log(f"anvil desktop: waiting for the {what} on {port}: {el:.0f} s"
                              + (f" (usually {typ} s warm; slower on the first start after "
                                 "a boot)" if typ else ""))

    try:
        if p.start_engine:
            eng_bin = p.root / "engine" / ".venv" / "bin" / "anvil-engine"
            if not eng_bin.exists():
                raise DesktopError(f"{eng_bin} missing; run uv sync --project engine")
            services.start("engine", [str(eng_bin), "serve", "--port", str(p.engine_port)],
                           p.engine_port, root=p.root, log=logs / "engine.log",
                           cwd=p.root / "engine", on_wait=waiting("engine", p.engine_port))
            started.append(("engine", p.engine_port))
            log(f"anvil desktop: engine up (log {logs / 'engine.log'})")
        if p.start_agent:
            services.start("agent", [sys.executable, "-m", "anvil_agent",
                                     "--url", f"ws://127.0.0.1:{p.engine_port}",
                                     "serve", "--port", str(p.agent_port)],
                           p.agent_port, root=p.root, log=logs / "agent.log", timeout=30,
                           on_wait=waiting("agent service", p.agent_port))
            started.append(("agent", p.agent_port))
            log(f"anvil desktop: agent service up (log {logs / 'agent.log'})")
        args = [str(p.launcher), "--engine", f"ws://127.0.0.1:{p.engine_port}",
                "--agent", f"ws://127.0.0.1:{p.agent_port}"]
        if p.vd:
            args += ["--vd", p.vd]
        # Electron is noisy on stderr (GPU/Vulkan warnings); keep it in the log.
        app = subprocess.Popen(args, stdout=open(logs / "app.log", "ab"),  # noqa: SIM115
                               stderr=subprocess.STDOUT)
        if p.vd or not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
            log(f"anvil desktop: on a virtual desktop; watch with `use-computer watch "
                f"{p.vd or 'anvil'}` (app log {logs / 'app.log'})")
        log("anvil desktop: app running; close the window to stop")
        try:
            code = app.wait()
        except KeyboardInterrupt:
            _stop(app, "app", log)
            code = 130
        log(f"anvil desktop: app exited ({code})")
        return 0 if code in (0, 130) else 1
    except services.ServiceError as exc:
        raise DesktopError(str(exc)) from exc
    finally:
        for kind, port in reversed(started):
            log(f"anvil desktop: {services.stop(kind, port)}")
