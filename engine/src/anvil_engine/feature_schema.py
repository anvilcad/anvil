"""The feature-op schema: one source for validation (feature.add / feature.update) and the user-facing
reference (engine.feature_ops, `anvil feature ops`). A test reads every geometry op's source and fails if
an op reads a field this schema does not declare, or the schema declares one no op reads, so the two
cannot drift.

Field kinds:
  length       a length: "12 mm", a parameter name ("wall"), or an expression of parameters ("2*wall")
  angle        an angle: "30 deg" (or a parameter/expression); a bare number is degrees
  number, int, bool, string
  point2       [x, y], two lengths, in the sketch plane
  vector3      [x, y, z], three plain numbers (a direction)
  lengths3     [x, y, z], three lengths
  face_ref     a face reference. Named refs ("e1.top", "e1.side.0", "<sketch>.profile[k]") are stable across
               rebuilds; "face:3" is POSITIONAL, valid for the current build only (a boolean or a drafted extrude
               can reorder faces), so prefer the named form
  face_refs    a list of face refs
  edge_refs    "all", or a list of edge refs ("edge:e1.side.0&e1.top", the two face refs in either order);
               "edge:12" is positional, like "face:3"
  feature_ids  a list of earlier feature ids
  part_id      another part's id
  enum         one of `values`
  object       a structured value; its shape is given in `doc` and the example
"""

from __future__ import annotations

MODES = ["add", "cut", "intersect", "union"]
GENERIC = {"id", "op"}  # every feature: id (optional on add; generated) and op

OPS: dict[str, dict] = {
    "sketch": {
        "doc": "2D shapes on a plane; closed shapes become profiles that extrude/revolve/sweep/loft consume.",
        "fields": {
            "plane": {"kind": "object", "required": False, "default": "XY",
                      "doc": '"XY", "YZ", "XZ", a planar face ref, or {origin, x_dir, normal} (vectors)'},
            "shapes": {"kind": "object", "required": True,
                       "doc": "list of shapes. circle {r, c?}; rect {w, h, c?}; polygon {points: [point2, ...]}; "
                              "line {a, b} (open); arc {r, start?, end?, c?} (open). Any shape may set "
                              "subtract: true. c is the centre, a point2, default [0, 0]. Nested closed shapes "
                              "alternate solid/hole (even-odd)."},
        },
        "example": {"op": "sketch", "id": "s1", "plane": "XY",
                    "shapes": [{"type": "rect", "w": "40 mm", "h": "20 mm"},
                               {"type": "circle", "r": "3 mm", "c": ["10 mm", "0 mm"]}]},
    },
    "extrude": {
        "doc": "Push a sketch's profiles, or existing faces, along their normal.",
        "fields": {
            "sketch": {"kind": "string", "required": False, "doc": "the sketch to extrude (or give `on`)"},
            "profile": {"kind": "object", "required": False, "default": "all",
                        "doc": "with sketch: which profile(s), an index or a list of indices "
                               "(<sketch>.profile[k] numbering)"},
            "new_part_id": {"kind": "string", "required": False,
                            "doc": "with mode new_part: the new part's id (default <part>-<sketch>, made unique)"},
            "on": {"kind": "object", "required": False,
                   "doc": "a face ref or a list of face refs to push/pull instead of a sketch; each face "
                          "moves along its own normal"},
            "distance": {"kind": "length", "required": False,
                         "doc": "how far; negative cuts (legacy). Not with through_all or until"},
            "distance2": {"kind": "length", "required": False, "doc": "the second side for direction both"},
            "direction": {"kind": "enum", "values": ["one", "both", "symmetric"], "required": False,
                          "default": "one"},
            "both": {"kind": "bool", "required": False, "doc": "legacy for direction both"},
            "draft": {"kind": "angle", "required": False, "default": "0 deg"},
            "through_all": {"kind": "bool", "required": False},
            "until": {"kind": "object", "required": False,
                      "doc": 'a planar face ref of this part, or {part, ref} of another part'},
            "mode": {"kind": "enum", "values": MODES + ["new", "new_part"], "required": False,
                     "doc": "default: add for a positive distance, cut for a negative one"},
        },
        "one_of": [["sketch", "on"]],
        "example": {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "5 mm"},
        "example_new_part": {"op": "extrude", "sketch": "s1", "profile": 1, "distance": "5 mm",
                             "mode": "new_part"},
    },
    "revolve": {
        "doc": "Revolve a sketch's profiles about an axis.",
        "fields": {
            "sketch": {"kind": "string", "required": True},
            "axis": {"kind": "object", "required": False, "default": "Z",
                     "doc": '"X", "Y", "Z", a sketch line "<sketch>.line[k]", or an edge ref'},
            "angle": {"kind": "angle", "required": False, "default": "360 deg"},
            "mode": {"kind": "enum", "values": MODES + ["new"], "required": False, "default": "add"},
        },
        "example": {"op": "revolve", "id": "r1", "sketch": "s1", "axis": "Z", "angle": "360 deg"},
    },
    "sweep": {
        "doc": "Sweep one profile along a path.",
        "fields": {
            "profile": {"kind": "face_ref", "required": True, "doc": 'a sketch profile, e.g. "s1.profile[0]"'},
            "path": {"kind": "object", "required": True,
                     "doc": "an open sketch's id (its lines/arcs), or an edge ref or list of edge refs"},
            "mode": {"kind": "enum", "values": MODES + ["new"], "required": False, "default": "add"},
        },
        "example": {"op": "sweep", "id": "w1", "profile": "s1.profile[0]", "path": "s2"},
    },
    "loft": {
        "doc": "Loft through two or more profiles.",
        "fields": {
            "profiles": {"kind": "face_refs", "required": True},
            "ruled": {"kind": "bool", "required": False, "default": False},
            "mode": {"kind": "enum", "values": MODES + ["new"], "required": False, "default": "add"},
        },
        "example": {"op": "loft", "id": "l1", "profiles": ["s1.profile[0]", "s2.profile[0]"]},
    },
    "hole": {
        "doc": "A round hole into a planar face.",
        "fields": {
            "on": {"kind": "face_ref", "required": True},
            "d": {"kind": "length", "required": True, "doc": "diameter"},
            "c": {"kind": "point2", "required": False,
                  "doc": "centre from the face's centre; moves when the face grows (prefer `at`)"},
            "at": {"kind": "object", "required": False,
                   "doc": "{from: [{edge, distance}, {edge, distance}]}: the centre is the given distances "
                          "inward from two straight edges of the face, so it follows them"},
            "depth": {"kind": "length", "required": False, "doc": "omit (or through: true) for through"},
            "through": {"kind": "bool", "required": False},
            "thread": {"kind": "string", "required": False,
                       "doc": "a metric thread, e.g. \"M4x0.7\": the hole is tapped (motion screws a shaft in it)"},
        },
        "example": {"op": "hole", "id": "h1", "on": "e1.top", "d": "3 mm", "through": True,
                    "at": {"from": [{"edge": "edge:e1.side.0&e1.top", "distance": "8 mm"},
                                    {"edge": "edge:e1.side.1&e1.top", "distance": "5 mm"}]}},
    },
    "fillet": {
        "doc": "Round edges.",
        "fields": {"r": {"kind": "length", "required": True, "doc": "radius"},
                   "edges": {"kind": "edge_refs", "required": False, "default": "all"},
                   "skip_failing": {"kind": "bool", "required": False, "default": False,
                                    "doc": "fillet the edges that take r, skip the rest and list them as a warning "
                                           "on the part (a casting fillet set rarely fits every edge)"}},
        "example": {"op": "fillet", "id": "f1", "r": "1 mm", "edges": ["edge:e1.side.0&e1.top"]},
    },
    "chamfer": {
        "doc": "Bevel edges.",
        "fields": {"d": {"kind": "length", "required": True, "doc": "distance"},
                   "edges": {"kind": "edge_refs", "required": False, "default": "all"}},
        "example": {"op": "chamfer", "id": "c1", "d": "0.5 mm", "edges": "all"},
    },
    "shell": {
        "doc": "Hollow the body to a wall thickness, optionally opening faces.",
        "fields": {"thickness": {"kind": "length", "required": True},
                   "open": {"kind": "face_refs", "required": False, "default": []}},
        "example": {"op": "shell", "id": "sh1", "thickness": "1.5 mm", "open": ["e1.top"]},
    },
    "boolean": {
        "doc": "Combine this part with another part (the tool part is consumed).",
        "fields": {"tool": {"kind": "part_id", "required": True},
                   "mode": {"kind": "enum", "values": MODES, "required": False, "default": "union"}},
        "example": {"op": "boolean", "id": "b1", "tool": "pin", "mode": "cut"},
    },
    "transform": {
        "doc": "Move the body.",
        "fields": {"translate": {"kind": "lengths3", "required": False},
                   "rotate": {"kind": "object", "required": False,
                              "doc": "{angle, axis: vector3 (default [0, 0, 1]), origin?: lengths3}"}},
        "example": {"op": "transform", "id": "t1", "translate": ["0 mm", "0 mm", "10 mm"]},
    },
    "pattern": {
        "doc": "Repeat earlier features in a row or around an axis.",
        "fields": {"of": {"kind": "feature_ids", "required": True},
                   "kind": {"kind": "enum", "values": ["linear", "circular"], "required": False,
                            "default": "linear"},
                   "count": {"kind": "int", "required": True, "doc": "copies including the seed (>= 2)"},
                   "spacing": {"kind": "length", "required": False, "doc": "linear: the step"},
                   "direction": {"kind": "vector3", "required": False, "default": [1, 0, 0]},
                   "angle": {"kind": "angle", "required": False, "default": "360 deg",
                             "doc": "circular: the total sweep (360 deg spaces copies evenly)"},
                   "axis": {"kind": "object", "required": False,
                            "doc": "circular: {origin: lengths3 or numbers, direction: vector3}"}},
        "example": {"op": "pattern", "id": "p1", "of": ["h1"], "kind": "linear", "count": 4,
                    "spacing": "10 mm", "direction": [1, 0, 0]},
    },
    "mirror": {
        "doc": "Mirror earlier features across a plane.",
        "fields": {"of": {"kind": "feature_ids", "required": True},
                   "plane": {"kind": "object", "required": True, "doc": '"XY", "YZ", "XZ" or a planar face ref'}},
        "example": {"op": "mirror", "id": "m1", "of": ["h1"], "plane": "XZ"},
    },
    "mesh_solid": {
        "doc": "A solid from a closed triangle mesh file (binary STL, mm); topology results become parts.",
        "fields": {"file": {"kind": "string", "required": True,
                            "doc": "absolute, or relative to the saved project file"},
                   "mode": {"kind": "enum", "values": MODES + ["new"], "required": False, "default": "add"}},
        "example": {"op": "mesh_solid", "id": "m1", "file": "exports/bracket-topo.stl"},
    },
}


def unknown_fields(feat: dict) -> list[str]:
    """Keys this op does not read (an unknown op reports nothing here; the build reports it)."""
    spec = OPS.get(feat.get("op")) if isinstance(feat, dict) else None
    return sorted(set(feat) - set(spec["fields"]) - GENERIC) if spec else []


def open_warnings(doc: dict) -> list[dict]:
    """A saved project always opens: unknown fields in it are kept and reported, never fatal (manager-18,
    exo-trial). Strictness applies only to new edits."""
    out = []
    for part in doc.get("parts", []) or []:
        for f in part.get("features", []) or []:
            for k in unknown_fields(f):
                out.append({"where": f"{part.get('id')}.{f.get('id')}",
                            "message": f"{f.get('op')} {f.get('id')}: unknown field {k!r}, ignored"})
    return out


def validate(feat: dict, tolerate: set | frozenset = frozenset()) -> None:
    """Structural checks for feature.add / feature.update input; values are checked by the build itself.
    `tolerate`: unknown keys already in a saved feature (an update must not fail on keys it did not add)."""
    from .geometry import GeometryError

    if not isinstance(feat, dict):
        raise GeometryError("a feature is an object with an op")
    op = feat.get("op")
    if op not in OPS:
        raise GeometryError(f"unknown feature op {op!r}; ops: {', '.join(sorted(OPS))} "
                            "(engine.feature_ops lists their fields)")
    spec = OPS[op]
    known = set(spec["fields"]) | GENERIC
    unknown = sorted(set(feat) - known - set(tolerate))
    if unknown:
        raise GeometryError(f"{op}: unknown field(s) {', '.join(unknown)}; {op} takes "
                            f"{', '.join(sorted(spec['fields']))}")
    missing = sorted(n for n, f in spec["fields"].items() if f.get("required") and n not in feat)
    if missing:
        raise GeometryError(f"{op}: missing required field(s) {', '.join(missing)}")
    for group in spec.get("one_of", []):
        if sum(1 for g in group if g in feat) != 1:
            raise GeometryError(f"{op}: give exactly one of {', '.join(group)}")
    for n, f in spec["fields"].items():
        if n in feat and f["kind"] == "enum" and feat[n] not in f["values"]:
            raise GeometryError(f"{op}.{n}: {feat[n]!r} is not one of {', '.join(map(str, f['values']))}")
        if n in feat and f["kind"] == "bool" and not isinstance(feat[n], bool):
            raise GeometryError(f"{op}.{n}: true or false")
        if n in feat and f["kind"] == "int" and (not isinstance(feat[n], int) or isinstance(feat[n], bool)):
            raise GeometryError(f"{op}.{n}: an integer")


def reference() -> dict:
    """engine.feature_ops: the schema as a user reference (the same object validation reads)."""
    import copy

    return {"ops": copy.deepcopy(OPS), "generic_fields": sorted(GENERIC),
            "kinds": __doc__.split("Field kinds:", 1)[1].strip()}
