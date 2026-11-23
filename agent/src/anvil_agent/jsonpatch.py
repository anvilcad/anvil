"""Minimal RFC 6902 JSON Patch (add, remove, replace, move, copy, test).

Used to accept a research proposal: the agent returns a patch against a study,
the user (or the UI) applies it with `anvil study patch`. Rejecting is doing nothing.
"""

from __future__ import annotations

import copy
from typing import Any


class PatchError(Exception):
    pass


def _tokens(path: str) -> list[str]:
    if path == "":
        return []
    if not path.startswith("/"):
        raise PatchError(f"bad JSON pointer {path!r}")
    return [t.replace("~1", "/").replace("~0", "~") for t in path[1:].split("/")]


def _parent(doc: Any, path: str) -> tuple[Any, str]:
    toks = _tokens(path)
    if not toks:
        raise PatchError("cannot target the document root")
    cur = doc
    for t in toks[:-1]:
        try:
            cur = cur[int(t)] if isinstance(cur, list) else cur[t]
        except (KeyError, IndexError, ValueError) as exc:
            raise PatchError(f"path {path!r} does not exist") from exc
    return cur, toks[-1]


def _get(doc: Any, path: str) -> Any:
    cur = doc
    for t in _tokens(path):
        try:
            cur = cur[int(t)] if isinstance(cur, list) else cur[t]
        except (KeyError, IndexError, ValueError) as exc:
            raise PatchError(f"path {path!r} does not exist") from exc
    return cur


def _add(doc: Any, path: str, value: Any) -> None:
    parent, key = _parent(doc, path)
    if isinstance(parent, list):
        idx = len(parent) if key == "-" else int(key)
        if not 0 <= idx <= len(parent):
            raise PatchError(f"index out of range in {path!r}")
        parent.insert(idx, value)
    else:
        parent[key] = value


def _remove(doc: Any, path: str) -> Any:
    parent, key = _parent(doc, path)
    try:
        return parent.pop(int(key)) if isinstance(parent, list) else parent.pop(key)
    except (KeyError, IndexError, ValueError) as exc:
        raise PatchError(f"path {path!r} does not exist") from exc


def apply_patch(doc: Any, ops: list[dict[str, Any]]) -> Any:
    out = copy.deepcopy(doc)
    for op in ops:
        kind, path = op.get("op"), op.get("path", "")
        if kind == "add":
            _add(out, path, copy.deepcopy(op["value"]))
        elif kind == "remove":
            _remove(out, path)
        elif kind == "replace":
            _remove(out, path)
            _add(out, path, copy.deepcopy(op["value"]))
        elif kind == "move":
            _add(out, path, _remove(out, op["from"]))
        elif kind == "copy":
            _add(out, path, copy.deepcopy(_get(out, op["from"])))
        elif kind == "test":
            if _get(out, path) != op["value"]:
                raise PatchError(f"test failed at {path!r}")
        else:
            raise PatchError(f"unknown op {kind!r}")
    return out
