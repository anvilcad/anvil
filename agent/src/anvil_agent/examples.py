"""The worked examples anvil ships (engine/examples/<name>/), for the CLI and for Ask.

trial2 (2026-11-26): asked to compare a study with the shipped eddy-disc example, Ask
answered "could not be found". It had no way to know examples exist: it guessed study ids
in the user's open project ("eddy-disc", "examples/eddy-disc.json") and every guess was
correctly refused. Now `anvil examples` lists them, `anvil examples open` opens a COPY in
a user directory (never the install tree), and Ask has `examples` and `example_study`,
which read a shipped study without touching the user's project.
"""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any


class ExampleError(Exception):
    pass


def examples_dir() -> Path:
    explicit = os.environ.get("ANVIL_EXAMPLES")
    if explicit:
        return Path(explicit)
    from .desktop import repo_root

    return repo_root() / "engine" / "examples"


def _studies(d: Path) -> list[dict[str, Any]]:
    out = []
    for f in sorted((d / "studies").glob("*.json")):
        try:
            doc = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        st = doc.get("study", doc) if isinstance(doc, dict) else {}
        out.append({"id": st.get("id") or f.stem, "kind": st.get("kind"),
                    "question": st.get("question"), "file": f"studies/{f.name}",
                    # measured cost of a real run (anvil-f8, agreed 2026-11-26):
                    # {wall_s, peak_mib, measured_at, machine}; absent until measured
                    "expected": st.get("expected")})
    return out


def _summary(d: Path, studies: list[dict[str, Any]]) -> str:
    readme = d / "README.md"
    if readme.is_file():
        for line in readme.read_text().splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                return title.split(":", 1)[1].strip() if ":" in title else title
    q = next((s["question"] for s in studies if s.get("question")), None)
    return q or "(no description)"


def list_examples() -> list[dict[str, Any]]:
    root = examples_dir()
    out = []
    for d in sorted(p for p in root.glob("*") if p.is_dir()):
        project = d / f"{d.name}.anvil.json"
        if not project.is_file():
            continue
        studies = _studies(d)
        out.append({"name": d.name, "summary": _summary(d, studies), "studies": studies,
                    "readme": (d / "README.md").is_file()})
    return out


def _find(name: str) -> Path:
    d = examples_dir() / name
    if not (d / f"{name}.anvil.json").is_file():
        names = ", ".join(e["name"] for e in list_examples()) or "none"
        raise ExampleError(f"no example {name!r}; the examples are: {names}")
    return d


def example_study(name: str, study: str | None = None) -> dict[str, Any]:
    """A shipped example's study document (read-only), and its README if there is one."""
    d = _find(name)
    studies = _studies(d)
    pick = next((s for s in studies if s["id"] == study), None) if study else \
        (studies[0] if len(studies) == 1 else None)
    if pick is None:
        raise ExampleError(f"example {name!r} has studies {', '.join(s['id'] for s in studies)}; "
                           "name one")
    doc = json.loads((d / pick["file"]).read_text())
    out: dict[str, Any] = {"example": name, "study": doc.get("study", doc)}
    if (d / "README.md").is_file():
        out["readme"] = (d / "README.md").read_text()
    return out


def _wall(w: float) -> str:
    # "about 0 s" read wrongly for rocket-perf's 0.5 s (2026-11-26)
    return "<1 s" if w < 1 else f"{w:.0f} s" if w < 120 else f"{w / 60:.0f} min"


def expected_short(exp: Any) -> str:
    """For the list: '30 min, 2146 MiB*' (* = a note, printed once below the list)."""
    if not isinstance(exp, dict) or exp.get("wall_s") is None:
        return ""
    peak = f", {exp['peak_mib']:.0f} MiB" if isinstance(exp.get("peak_mib"), (int, float)) else ""
    return f"{_wall(float(exp['wall_s']))}{peak}{'*' if exp.get('note') else ''}"


def expected_text(exp: Any) -> str:
    """'about 12 s, peak 480 MiB (measured at 05d8d9a)', or '' when not measured yet."""
    if not isinstance(exp, dict) or exp.get("wall_s") is None:
        return ""
    wall = _wall(float(exp["wall_s"]))
    peak = f", peak {exp['peak_mib']:.0f} MiB" if isinstance(exp.get("peak_mib"), (int, float)) else ""
    at = f" (measured at {exp['measured_at']})" if exp.get("measured_at") else ""
    # a free-text note, e.g. how a figure was obtained ("peak derived: ..."; anvil-f8, agreed
    # 2026-11-26), so a derived number never reads as a measured one
    note = f"; {exp['note']}" if isinstance(exp.get("note"), str) and exp["note"].strip() else ""
    return f"about {wall}{peak}{at}{note}"


def copy_to(name: str, dest_root: Path) -> Path:
    """Copy the example directory under dest_root; never overwrite (a numbered suffix)."""
    src = _find(name)
    dest_root.mkdir(parents=True, exist_ok=True)
    dest, n = dest_root / name, 2
    while dest.exists():
        dest, n = dest_root / f"{name}-{n}", n + 1
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    return dest


def unsaved_changes(project_get: dict[str, Any]) -> bool:
    """The engine's open project has edits not saved to a file (project.open would drop them)."""
    doc = project_get.get("document") or {}
    has_content = bool(doc.get("parts") or doc.get("studies") or doc.get("parameters"))
    return has_content and project_get.get("revision") != project_get.get("saved_revision")
