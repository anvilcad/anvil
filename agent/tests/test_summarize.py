from __future__ import annotations

import base64
import json
import struct
from typing import Any

from anvil_agent.summarize import field_header, summarize


def blob(header: dict[str, Any]) -> str:
    h = json.dumps(header).encode()
    h += b" " * ((-(4 + len(h))) % 4)
    raw = struct.pack("<I", len(h)) + h
    n, t, s = header["vertex_count"], header["triangle_count"], header["time_steps"]
    raw += struct.pack(f"<{3 * n}f", *([0.0] * 3 * n))
    raw += struct.pack(f"<{3 * t}I", *([0] * 3 * t))
    raw += struct.pack(f"<{s * n}f", *([1.0] * s * n))
    return base64.b64encode(raw).decode()


def test_field_header_round_trip() -> None:
    hdr = {"vertex_count": 3, "triangle_count": 1, "time_steps": 2, "components": 1}
    assert field_header(blob(hdr)) == hdr
    s = summarize("study.field", {"data_b64": blob(hdr)})
    assert s["header"] == hdr and "data_b64" not in s


def test_tessellate_summary_keeps_regions_and_errors() -> None:
    res = {"part": "p", "unit": "m", "positions": [0.0] * 9, "normals": [0.0] * 9,
           "indices": [0, 1, 2], "face_ids": [0], "edges": [0.0] * 6,
           "bbox": [[0, 0, 0], [1, 1, 1]], "regions": {"p.top": [0]},
           "errors": {"f3": {"kind": "geometry", "message": "fillet failed"}}}
    s = summarize("geometry.tessellate", res)
    assert s["vertex_count"] == 3 and s["triangle_count"] == 1
    assert s["regions"]["p.top"]["face_count"] == 1
    assert s["errors"]["f3"]["kind"] == "geometry"
    assert "positions" not in s
