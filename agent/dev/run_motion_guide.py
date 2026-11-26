"""Run the `anvil motion --help` worked example exactly as printed (creates a new project).

Used by tests/test_motion_cli.py::test_guide_runs_verbatim against private services."""
import os, re, subprocess, sys
from anvil_agent.motion_cli import GUIDE
block = GUIDE.split("A complete worked example")[1].split("Writing studies:")[0]
lines, cmds, i = block.splitlines(), [], 0
while i < len(lines):
    ln = lines[i]
    if ln.startswith("  cat > "):
        body = []
        i += 1
        while lines[i].strip() != "EOF":
            body.append(lines[i][2:]); i += 1
        fname = ln.split(">")[1].split("<<")[0].strip()
        open(fname, "w").write("\n".join(body) + "\n")
    elif ln.startswith("  anvil "):
        cmd = ln.strip()
        while i + 1 < len(lines) and lines[i + 1].startswith("      "):
            i += 1; cmd += " " + lines[i].strip()
        cmds.append(cmd)
    i += 1
for cmd in cmds:
    if "render" in cmd:
        continue
    print("$", cmd[:110], flush=True)
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    out = (r.stdout + r.stderr).strip()
    print("  " + out[-300:].replace("\n", "\n  ") if out else "  (no output)", flush=True)
    if r.returncode:
        print(f"FAILED rc={r.returncode}"); sys.exit(1)
print("ALL OK")
