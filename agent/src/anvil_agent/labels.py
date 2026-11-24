"""Plain step labels for the UI's step list (hobbyist review, 2026-11-24).

The step list showed raw JSON-RPC ("study_put {...}"). Each tool_call event now
carries a short human label; the raw input stays in the event for a details view.
"""

from __future__ import annotations

from typing import Any

_VERBS = {
    "project_get": "Reading the project",
    "region_list": "Looking at the named faces",
    "geometry_tessellate": "Looking at the shape",
    "geometry_pick": "Finding a face",
    "geometry_measure": "Measuring",
    "geometry_bom": "Listing parts and materials",
    "materials_search": "Searching the materials database",
    "materials_get": "Looking up a material",
    "study_list": "Listing studies",
    "study_get": "Reading a study",
    "study_result": "Reading results",
    "requirements_list": "Reading the requirements",
    "requirements_eval": "Checking the requirements",
    "workshop_get": "Reading your workshop",
    "annotations_list": "Reading your marks",
    "ui_state": "Seeing what you selected",
    "view_snapshot": "Looking at your view",
    "proposal_check": "Trying the suggestions on a copy",
    "bom": "Matching parts to your workshop",
    "mechanism_fetch": "Downloading and converting a reaction mechanism",
    "study_sweep": "Trying several values",
    "WebSearch": "Searching the web",
    "WebFetch": "Reading a web page",
}


def label(tool: str, inp: Any) -> str:
    a = inp if isinstance(inp, dict) else {}
    st: dict[str, Any] = a["study"] if isinstance(a.get("study"), dict) else {}
    sid = a.get("id") or st.get("id") or (a.get("study") if isinstance(a.get("study"), str)
                                          else None)
    if tool == "study_put":
        return f"Writing the study {sid}" if sid else "Writing a study"
    if tool == "study_validate":
        return f"Checking the study {sid}"
    if tool == "study_solve":
        return f"Solving {sid}" + (" (what-if)" if a.get("overrides") else "")
    if tool == "study_sweep":
        return f"Trying several values in {sid}" if sid else "Trying several values"
    if tool == "study_delete":
        return f"Removing the scratch study {sid}"
    if tool == "region_set":
        return f"Naming a face: {a.get('name')}"
    if tool == "materials_put":
        return f"Saving a sourced value for {a.get('record', {}).get('material_id', 'a material')}"
    if tool == "WebFetch" and a.get("url"):
        return f"Reading {str(a['url']).split('/')[2] if '//' in str(a['url']) else a['url']}"
    if tool == "WebSearch" and a.get("query"):
        return f"Searching the web: {a['query']}"
    if tool.startswith("ui_"):
        return "Showing it in the viewport"
    return _VERBS.get(tool, tool.replace("_", " ").capitalize())
