"""What counts as a verified source URL.

Ask runs have no web tools, so a URL typed into a constant's source was never
fetched in that session; it is only trusted if a materials DB row cites it.
Research runs may only write rows whose URL they really fetched: the MCP
server checks materials.put against a ledger of WebFetch calls that ask.py
appends to as claude's stream arrives.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_URL = re.compile(r"https?://\S+")


def first_url(text: str) -> str | None:
    m = _URL.search(text or "")
    return m.group(0).rstrip(").,;]") if m else None


def norm(url: str) -> str:
    u = url.split("#")[0].strip().rstrip("/")
    for p in ("https://", "http://", "www."):
        u = u.removeprefix(p)
    return u


def ledger_has(path: str | None, url: str) -> bool:
    if not path:
        return False
    try:
        fetched = Path(path).read_text().split()
    except OSError:
        return False
    return norm(url) in set(fetched)


def db_source_urls(client: Any) -> set[str]:
    """Normalised URLs cited by any row in the engine's materials DB."""
    urls: set[str] = set()
    found = client.call("materials.search", {"q": ""})
    for m in (found or {}).get("results", []):
        mid = m.get("id")
        if not mid or str(mid).startswith("species:"):
            continue
        rec = client.call("materials.get", {"id": mid})
        props = rec.get("properties") or {}
        rows = rec.get("rows") or []
        cands = [v for v in props.values() if isinstance(v, dict)] + list(rows)
        for row in cands:
            u = first_url(str(row.get("source", "")))
            if u:
                urls.add(norm(u))
    return urls
