"""Shrink bulky engine results for humans and for an LLM's context window.

Tessellations and field blobs are megabytes of numbers that say nothing to a
reader; what matters is their size, bounding box and which regions they
contain. `--json` on the CLI (and `full: true` on MCP tools) bypasses this.
"""

from __future__ import annotations

import base64
import json
import struct
from typing import Any

_ARRAYS = ("positions", "normals", "indices", "face_ids", "edges")


def field_header(data_b64: str) -> dict[str, Any]:
    """Decode only the JSON header of a field blob (CONTRACT.md section 9)."""
    # Decode only a prefix (a multiple of 4 chars); the header is far smaller than 64 KiB.
    raw = base64.b64decode(data_b64[: 4 * 21845])
    (json_len,) = struct.unpack_from("<I", raw, 0)
    return json.loads(raw[4 : 4 + json_len].decode())


EDGES_SHOWN = 120


def summarize(method: str, result: Any) -> Any:
    if not isinstance(result, dict):
        return result
    if method == "geometry.edges" and len(result.get("edges") or []) > EDGES_SHOWN:
        # a lofted part can have 1,042 edges (trial2): the full list floods an agent's context
        edges = result["edges"]
        return {**result, "edges": edges[:EDGES_SHOWN], "edge_count": len(edges),
                "note": f"first {EDGES_SHOWN} of {len(edges)} edges; use geometry.edge_near with a point "
                        "(and face) to find one, or full=true for all"}
    if method == "geometry.tessellate":
        out = {k: v for k, v in result.items() if k not in _ARRAYS}
        pos = result.get("positions") or []
        out["vertex_count"] = len(pos) // 3
        out["triangle_count"] = len(result.get("indices") or []) // 3
        out["edge_segment_count"] = len(result.get("edges") or []) // 6
        regions = result.get("regions")
        if isinstance(regions, dict):
            out["regions"] = {name: {"face_count": len(faces), "faces": faces[:50]}
                              for name, faces in regions.items()}
        out["note"] = "arrays omitted; use --json / full=true for the raw mesh"
        return out
    if method in ("study.field", "study.section") and isinstance(result.get("data_b64"), str):
        b64 = result["data_b64"]
        out = {k: v for k, v in result.items() if k != "data_b64"}
        out["bytes"] = len(base64.b64decode(b64))
        try:
            out["header"] = field_header(b64)
        except (ValueError, struct.error, UnicodeDecodeError) as exc:
            out["header_error"] = f"could not decode blob header: {exc}"
        out["note"] = "blob omitted; use --json / full=true for data_b64"
        return out
    if method == "annotations.list" and isinstance(result.get("snapshot"), dict):
        snap = dict(result["snapshot"])
        data = snap.pop("data_b64", "") or ""
        snap["bytes"] = len(data) * 3 // 4
        snap["note"] = "image omitted; view_snapshot shows it"
        return {**result, "snapshot": snap}
    return result
