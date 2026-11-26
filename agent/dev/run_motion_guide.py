"""Run the `anvil motion --help` worked example exactly as printed (creates a new project).

Used by tests/test_motion_cli.py::test_guide_runs_verbatim against private services.
Every command runs as printed (RUN becomes the run id `motion run` printed). Every claim
comment under a command ("#   " + text) is checked against that command's output: a
"NAME = NUMBER" claim within 2 %, anything else as text (whitespace-normalised, a
parenthetical aside ignored). Comments with two spaces ("#  ...") are prose.
"""
import re
import subprocess
import sys

from anvil_agent.motion_cli import GUIDE

block = GUIDE.split("A complete worked example")[1].split("Writing studies:")[0]
lines, steps, i = block.splitlines(), [], 0
while i < len(lines):
    ln = lines[i]
    if ln.startswith("  cat > "):
        body = []
        i += 1
        while lines[i].strip() != "EOF":
            body.append(lines[i][2:])
            i += 1
        fname = ln.split(">")[1].split("<<")[0].strip()
        open(fname, "w").write("\n".join(body) + "\n")
    elif ln.startswith("  anvil "):
        cmd = ln.strip()
        while i + 1 < len(lines) and lines[i + 1].startswith("      "):
            i += 1
            cmd += " " + lines[i].strip()
        claims = []
        while i + 1 < len(lines) and lines[i + 1].startswith("  #   "):
            i += 1
            claims.append(lines[i][6:])
        steps.append((cmd, claims))
    i += 1

norm = lambda t: " ".join(t.split())
run_id, failed = None, 0
for cmd, claims in steps:
    if " RUN " in cmd:
        cmd = cmd.replace(" RUN ", f" {run_id} ")
    print("$", cmd[:110], flush=True)
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True)
    out = r.stdout + r.stderr
    m = re.search(r"anvil motion: running (\S+)", out)
    run_id = m.group(1) if m else run_id
    print("  " + out.strip()[-300:].replace("\n", "\n  "), flush=True)
    if r.returncode:
        print(f"FAILED rc={r.returncode}")
        sys.exit(1)
    for c in claims:
        text = re.split(r"\s{2,}\(", c)[0].strip()
        num = re.match(r"^(.+?) = ([-\d.eE+]+)", text)
        if num:
            name, want = num.group(1).strip(), float(num.group(2))
            got = re.search(re.escape(name) + r" = ([-\d.eE+]+)", out)
            ok = bool(got) and abs(float(got.group(1)) - want) <= 0.02 * abs(want)
        else:
            ok = norm(text) in norm(out)
        print(f"  claim {'ok ' if ok else 'BAD'}: {text}")
        failed += not ok
if failed:
    print(f"FAILED: {failed} claim(s) not in the output")
    sys.exit(1)
print("ALL OK")
