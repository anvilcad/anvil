"""Run a help text's worked example exactly as printed (it creates a new project).

    python dev/run_help_example.py anvil_agent.motion_cli:GUIDE
    python dev/run_help_example.py anvil_agent.cli:BOM_HELP

The example is the block after the line that says "worked example", up to the first
line that is not indented. Used by the tests against private services.
Every command runs as printed (RUN becomes the run id `motion run` printed). Every claim
comment under a command ("#   " + text) is checked against that command's output: a
"NAME = NUMBER" claim within 2 %, anything else as text (whitespace-normalised, a
parenthetical aside ignored). Comments with two spaces ("#  ...") are prose.
"""
import importlib
import re
import subprocess
import sys

mod_name, attr = (sys.argv[1] if len(sys.argv) > 1 else "anvil_agent.motion_cli:GUIDE").split(":")
text = getattr(importlib.import_module(mod_name), attr)
after = text.split("worked example", 1)[1].split("\n", 1)[1]
block_lines = []
for ln in after.splitlines():
    if ln.strip() and not ln.startswith(" "):
        break
    block_lines.append(ln)
lines, steps, i = block_lines, [], 0
while i < len(lines):
    ln = lines[i]
    if ln.startswith("  cat > "):
        body = []
        i += 1
        while lines[i].strip() != "EOF":
            body.append(lines[i][2:])
            i += 1
        fname = ln.split(">")[1].split("<<")[0].strip()
        with open(fname, "w") as fh:
            fh.write("\n".join(body) + "\n")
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

if not steps:
    # A block that ends before its first command passes vacuously; that happened
    # (EXAMPLES_HELP's intro wrapped onto an unindented line), so it is an error now.
    print("FAILED: no commands found in the worked example block")
    sys.exit(1)
norm = lambda t: " ".join(t.split())
run_id, failed = None, 0
for cmd, claims in steps:
    if " RUN " in cmd:
        cmd = cmd.replace(" RUN ", f" {run_id} ")
    print("$", cmd[:110], flush=True)
    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, check=False)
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
