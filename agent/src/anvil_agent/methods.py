"""The engine API from CONTRACT.md section 6, as data.

One table drives both the CLI subcommands and the MCP tools, so the two
cannot drift apart. Adding a method to the contract means adding one entry
here.

Each argument has a kind:
  str    plain string
  int    integer
  any    a JSON value if it parses as one, else the string (param values like "6 mm")
  json   a JSON object/array: a literal, '@file' / a path to a .json file, or '-' for stdin
  bool   a flag (--name on the CLI)
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Arg:
    name: str
    kind: str = "str"
    help: str = ""
    required: bool = True


# trial2 (2026-11-26): skills written as plain strings crashed workshop.put, and the
# help gave no shape. The shape is contract section 37's, checked against the engine's
# workshop.validate (which reads every field below).
WORKSHOP_DOC = """\
The profile describes what you HAVE; Ask designs for it and says when a build
needs something you lack. Every list is optional. A complete example:

  {"currency": "EUR", "budget": "300 EUR",
   "machines": [{"id": "mk4", "kind": "printer_fdm", "name": "Prusa MK4",
                 "envelope": ["250 mm", "210 mm", "220 mm"],
                 "materials": ["PLA", "PETG"],
                 "params": {"nozzle_d": "0.4 mm", "min_wall": "0.8 mm",
                            "max_overhang_deg": 45}},
                {"id": "bench", "kind": "hand", "name": "hacksaw, files, drill"}],
   "stock": [{"material_id": "al-6061-t6", "form": "bar",
              "size": "20 mm x 20 mm x 1 m", "qty": 2, "unit": "pcs"}],
   "parts": [{"name": "608 bearing", "spec": "8x22x7 mm", "qty": 4}],
   "skills": [{"skill": "soldering", "level": "competent"},
              {"skill": "welding_mig", "level": "basic"}],
   "safety": [{"rule": "no_mains_hv", "text": "no work on mains or high voltage"}]}

Fields:
  currency     ISO 4217 code (EUR, USD, ...)
  budget       a number (in currency), "<amount> <CODE>" or {amount, currency}
  machines     id (unique), kind, name?, envelope? (three positive lengths),
               materials?, params? (unit strings, kind-specific)
    kind       printer_fdm | printer_resin | cnc_mill | lathe | laser | welder |
               soldering | furnace | hand   (hand tools are a "hand" machine)
  stock        material_id (an id from `anvil materials search`), form, size,
               qty (a number), unit
  parts        bought parts on hand: name, spec, qty (a number)
  skills       {skill, level}. A plain string ("soldering") is stored as
               {"skill": "soldering", "level": "competent"}, with a note
               saying so; "name" is read as "skill" (deprecated)
    level      none | basic | competent | expert
  safety       {rule, text}: Ask never proposes a route that breaks one

Other top-level keys are refused (there is no "tools": a hand tool is a
machine of kind "hand").
put REPLACES the whole profile (`anvil workshop get` first to keep what is
there); `anvil workshop patch` changes one field.
"""


@dataclass(frozen=True)
class Method:
    name: str  # JSON-RPC method, e.g. "study.validate"
    help: str
    args: tuple[Arg, ...] = field(default_factory=tuple)
    # A free-form params object (contract leaves the shape open, e.g. geometry.measure, ui.*).
    open_params: bool = False
    # Offered to agents over MCP. Undo/redo are not: an agent rewinding the
    # user's edits is a silent change to their model (same rule as regions).
    mcp: bool = True
    # Longer CLI help (shape, a complete example). CLI only: the MCP tool description is
    # `help`, and what the agent reads is measured by the eval.
    doc: str = ""

    @property
    def group(self) -> str:
        return self.name.split(".", 1)[0]

    @property
    def verb(self) -> str:
        return self.name.split(".", 1)[1]

    @property
    def tool_name(self) -> str:
        # MCP / Claude tool names allow [A-Za-z0-9_-] only.
        return self.name.replace(".", "_")


METHODS: tuple[Method, ...] = (
    Method("project.new", "Create an empty project", (Arg("name", required=False),)),
    Method("project.open", "Open a *.anvil.json project", (Arg("path", help="project file"),)),
    Method("project.save", "Save the open project", (Arg("path", required=False),)),
    Method("project.get", "Return the full project document"),
    Method(
        "param.set",
        "Change a project parameter and rebuild geometry",
        (Arg("name"), Arg("value", "any", "e.g. '6 mm'")),
    ),
    Method(
        "feature.add",
        "Append a feature to a part's history",
        (
            Arg("part"),
            Arg("feature", "json", "feature object as JSON, e.g. {\"op\": \"extrude\", \"sketch\": \"s1\", \"distance\": \"10 mm\"}; `anvil feature ops` lists every op"),
            Arg("after", help="insert after this feature id", required=False),
        ),
    ),
    Method(
        "feature.update",
        "Merge a patch into a feature in a part's history",
        (Arg("part"), Arg("id"), Arg("patch", "json", "fields to merge")),
    ),
    Method("feature.delete", "Delete a feature", (Arg("part"), Arg("id"))),
    Method("part.add", "Add a part", (Arg("part", help="part id"), Arg("material", required=False))),
    Method("part.delete", "Delete a part", (Arg("part", help="part id"),)),
    Method("part.set_material", "Set a part's material (a materials database id)",
           (Arg("part", help="part id"), Arg("material", help="material id, e.g. al-6061-t6"))),
    Method("part.set_color", "Set a part's display colour",
           (Arg("part", help="part id"), Arg("color", help="e.g. #4a90d9", required=False))),
    Method("part.mass_properties", "Mass, centre of mass and inertia of one part",
           (Arg("part", help="part id"),)),
    Method(
        "region.set",
        "Define or redefine a named region",
        (Arg("name"), Arg("part"), Arg("select", help="selector, e.g. faces_of:h1")),
    ),
    Method("region.list", "List named regions"),
    Method(
        "geometry.tessellate",
        "Display mesh for a part",
        (Arg("part"), Arg("upto", help="feature id: geometry as of that feature", required=False)),
    ),
    Method(
        "geometry.pick",
        "What a face index is, and which regions contain it",
        (Arg("part"), Arg("face_index", "int")),
    ),
    # Finding an edge to fillet (trial2, 2026-11-27: on a lofted part edges came back as curve
    # "other" with no position, and t2-mech brute-forced 56 refs; engine r96, anvil-f8).
    Method("geometry.edges",
           "Every edge of a part: index, ref (use it in a fillet's edges), its two face refs, "
           "curve kind, length and midpoint (metres). For one edge near a point use edge_near",
           (Arg("part"),)),
    Method("geometry.edge_near",
           "The edges nearest a point, closest first, with distance, ref, faces, start, end, "
           "midpoint and bounding box (metres); optionally only edges bordering one face",
           (Arg("part"), Arg("point", "json", "[x, y, z] in metres, e.g. [0.01, 0, 0.02]"),
            Arg("n", "int", "how many (default 5)", required=False),
            Arg("face", help="only edges bordering this face ref, e.g. l1.side.0", required=False))),
    Method("geometry.pick_edge", "What an edge index is: its ref, faces, curve, start, end, "
           "midpoint, bounding box and length", (Arg("part"), Arg("edge_index", "int"))),
    Method("geometry.measure",
           "Volume, area, mass and bounding box of a part, or the distance between two: "
           "{\"part\": \"plate\"} | {\"part\": \"plate\", \"faces\": [3]} | "
           "{\"region\": \"plate.top\"} | {\"a\": {\"part\": \"plate\"}, \"b\": {\"part\": \"pin\"}}",
           open_params=True),
    Method("geometry.bom",
           "Bill-of-materials facts per part: material, mass, oriented bounding box (stock size), "
           "features with the capability each needs, min_wall_estimate; plus purchased parts"),
    Method("geometry.export",
           "Export parts as STL/STEP/3MF: {target, format, tolerance?, units?, split?, inline?}",
           open_params=True),
    Method("study.put", "Store (create or replace) a study document. An elasticity pde may carry "
           "a `plasticity` block (yield, residual stress) or a `topology` block (organic, "
           "lighter parts: SIMP, filter_radius = minimum member, verified result as a new part)",
           (Arg("study", "json"),)),
    # Contract 45, shipped at r61 but never exposed (audit 2026-11-26): Ask was pointed at it.
    Method("study.eval", "Evaluate an expression against a SOLVED study's stored result without "
           "re-solving (scalars, parameters, geometry: `p_shelf*area(bracket.shelf)`); field "
           "reductions (max/min over a field) are refused: use a requirement in the study",
           (Arg("id"), Arg("expr"), Arg("region", required=False),
            Arg("time_index", "int", required=False))),
    Method("study.list", "List studies"),
    Method("study.get", "Return a study document", (Arg("id"),)),
    Method(
        "study.section",
        "Plane cut of a result field through the volume mesh, base64 blob",
        (Arg("id"), Arg("quantity"), Arg("plane", "json", "{origin, normal}"),
         Arg("time_index", "int", required=False)),
    ),
    Method("study.delete", "Delete a study and its results", (Arg("id"),)),
    Method("study.validate", "Check units, symbols and scope without solving. Takes a stored "
           "study id, or a study document (a .json file, @file, - for stdin, or inline JSON)",
           (Arg("id", help="stored study id, or a study document: FILE.json, @FILE, -, or "
                           "inline JSON"),)),
    Method("study.solve", "Solve a study (streams study.progress)", (Arg("id"),)),
    Method("study.result", "Return a study's results document", (Arg("id"),)),
    Method(
        "study.field",
        "Field mesh blob of one result quantity, base64",
        (Arg("id"), Arg("quantity")),
    ),
    Method(
        "materials.get",
        "Properties of one material; all_rows=true lists every row per property",
        (Arg("id"), Arg("all_rows", "bool", "every row per property, with row_id and conditions",
                        required=False)),
    ),
    Method("materials.search", "Search the materials database", (Arg("q"),)),
    Method(
        "materials.put",
        "Write one cited property row to the materials database",
        (Arg("record", "json", "material_id, kind, property, value, unit, conditions, source"),),
    ),
    Method(
        "materials.set_class",
        "Set a material's class (metal, polymer, elastomer, composite, ceramic, semiconductor, "
        "fluid), which routes it in the BOM. Research only, and only when the document states "
        "the family: source quotes that phrase",
        (Arg("id"), Arg("class", help="metal | polymer | elastomer | composite | ceramic | "
                        "semiconductor | fluid"),
         Arg("source", help="URL and the document's own phrase, e.g. "
                            "'<url>#page=1 (\"a carbon fiber reinforced PA6 filament\")'")),
    ),
    Method(
        "ui.camera",
        "Move the UI camera: {position?, target?, up?, fit?: part id or region}",
        open_params=True,
    ),
    Method(
        "ui.highlight",
        "Highlight in the UI: {regions?, faces?:[{part, face_index}], color?, label?, clear?}",
        open_params=True,
    ),
    Method("ui.select", "Set the UI selection: {regions? | faces?}", open_params=True),
    Method(
        "ui.show_result",
        "Show a study result in the UI",
        (Arg("study"), Arg("time", "any", "time in s or a unit string", required=False)),
    ),
    Method("ui.state", "Last selection and camera the UI reported"),
    Method("annotations.list",
           "What the user drew on the model: items {id, kind, points, faces [{part, ref}], note} "
           "and the viewport snapshot (use view_snapshot to see the image)"),
    Method("annotations.set", "Replace the annotations: {items, snapshot?: base64 PNG}",
           open_params=True, mcp=False),
    Method("annotations.clear", "Remove all annotations", mcp=False),
    Method("requirements.list",
           "Project requirements {id, text, expr?, kind: geometry|performance, hard}"),
    Method("requirements.eval", "Current pass/fail of every requirement"),
    Method("requirements.put", "Add or replace a requirement", (Arg("requirement", "json"),),
           mcp=False),
    Method("requirements.delete", "Delete a requirement", (Arg("id"),), mcp=False),
    Method("locks.list", "What the user locked: {locks: [{target, by}]}; never change these"),
    Method("locks.set", "Lock or unlock a target", (Arg("target"), Arg("locked", "bool")),
           mcp=False),
    Method("mechanisms.list", "Cantera mechanisms: bundled and user-stored, with source/licence"),
    Method("mechanisms.get", "A mechanism's metadata (and YAML for user files)", (Arg("name"),)),
    Method("mechanisms.put", "Store a mechanism YAML with its source and licence",
           (Arg("record", "json", "{name, yaml, source, licence?, url?, citation?}"),),
           open_params=False, mcp=False),
    Method("mechanisms.delete", "Delete a user mechanism", (Arg("name"),), mcp=False),
    Method("workshop.get",
           "The user's workshop profile: machines with envelopes and params, "
           "stock, parts on hand, skills, budget, safety rules"),
    # Agent tools since exo-trial M22: when a user describes their printer, writing the
    # profile is what they asked for (same "only when asked" rule as model edits).
    Method("workshop.put", "Replace the workshop profile (machines with envelopes and params, "
           "stock, parts, skills, budget, safety rules)",
           (Arg("profile", "json", "the profile: JSON, @file.json or - for stdin"),),
           doc=WORKSHOP_DOC),
    Method("workshop.patch", "One RFC 6902 edit to the workshop profile", open_params=True),
    Method("purchased.get", "The project's bought parts: {items: [{name, spec, qty, url?}]}"),
    Method("purchased.set", "Replace the project's bought parts list", (Arg("items", "json"),),
           mcp=False),
    # Links to external services (contract 40). Agents may read them and PROPOSE an
    # update (a calls proposal the user applies); every write is CLI/service-only, so an
    # agent can never update, re-point or detach a link silently.
    Method("link.list", "Links to external services (e.g. anvil-circuits) and their status"),
    Method("link.get", "One link: source, owned items, status fresh|stale|broken", (Arg("id"),)),
    Method("link.put", "Create or replace a link record", (Arg("link", "json"),), mcp=False),
    Method("link.update", "Apply a link's new source state (user's Update)", open_params=True,
           mcp=False),
    Method("link.mark_stale", "Mark a link stale/broken", open_params=True, mcp=False),
    Method("link.delete", "Remove a link (keep_items to detach)",
           (Arg("id"), Arg("keep_items", "bool")), mcp=False),
    Method("link.reset_override", "Clear an item's override flag", (Arg("id"), Arg("item")),
           mcp=False),
    Method("param.set_label",
           "Give a parameter a human label and group, e.g. 'Arm length'",
           (Arg("name"), Arg("label"), Arg("group", required=False))),
    Method("study.sweep_check",
           "Re-run sweep points with every check: REQUIRED before quoting a point "
           "marked inherited. {sweep_id, points: [indices]}", open_params=True),
    # Assembly (placing parts so anvil-motion recognises seats). Ordinary undoable edits,
    # like feature.add: an exo-trial Ask could not place parts because these were missing
    # here and its placement proposal was refused as "unknown method" (2026-11-25).
    Method("assembly.get", "The assembly: instances (part, pose, grounded) and revision"),
    # Typed, not open JSON: an exo-trial Ask sent grounded as the STRING "false", which
    # the engine read as true, and told the user the part was not grounded (M17).
    Method("assembly.instance_add", "Place a part in the assembly (ground the first part)",
           (Arg("part", help="part id"), Arg("id", help="instance id", required=False),
            Arg("pose", "json", "{\"pos\": [x, y, z] in m, \"quat\": [w, x, y, z]}",
                required=False),
            Arg("grounded", "bool", "fixed to the world", required=False))),
    Method("assembly.instance_set_pose", "Move a placed instance",
           (Arg("id", help="instance id"),
            Arg("pose", "json", "{\"pos\": [x, y, z] in m, \"quat\": [w, x, y, z]}"))),
    Method("assembly.instance_delete", "Remove a placed instance", (Arg("id"),)),
    Method("assembly.set_grounded", "Fix an instance to the world (or free it)",
           (Arg("id"), Arg("grounded", "bool"))),
    Method("assembly.surface_set", "Surface condition of faces (friction): {instance, faces, "
           "condition? | record?, source?}", open_params=True),
    # CLI only for now (trial2: engine info listed it, nothing exposed it). Offering it to
    # Ask changes the agent's tools, which the eval measures: that is a v10 decision.
    Method("assembly.bond_set", "Bond two instances' faces so they move as one (glue, a "
           "weld). Faces are named refs like \"e1.top\" (stable across rebuilds); \"face:3\" is "
           "positional, valid for the current build only (a boolean or a drafted extrude can reorder "
           "faces), so prefer the named form. Leave out --kind to remove the bond",
           (Arg("instance_a"), Arg("faces_a", "json", "face refs on instance_a, a JSON list"),
            Arg("instance_b"), Arg("faces_b", "json", "face refs on instance_b, a JSON list"),
            Arg("kind", help="bonded | welded (omit to remove the bond)", required=False)),
           mcp=False),
    # Section 57 (r99): the wearer and suits, and the dangling-reference report. CLI only, like
    # bond_set: offering them to Ask changes the agent's tools, which the eval measures. The
    # refusing deletes' remove_references is the app's retry, not an Ask argument.
    Method("wearer.set_profile", "Set the wearer's body profile: a name like ansur2-male-p50, or "
           "{id, base?, sex?, mass?, mm?}; null clears it",
           (Arg("profile", "json", "a profile name (JSON string) or object, or null"),), mcp=False),
    Method("wearer.suit_set", "Add a suit, or replace the suit with the same id: {id, label, origin, "
           "parts: [{id, instance | part, carrier, ...}]}",
           (Arg("suit", "json", "the suit object"),), mcp=False),
    Method("wearer.suit_delete", "Remove a suit", (Arg("id", help="suit id"),), mcp=False),
    Method("wearer.set_active", "Choose the active suit (omit id for none)",
           (Arg("id", help="suit id", required=False),), mcp=False),
    Method("project.validate", "Dangling references in the assembly and the suits: instances of "
           "deleted parts, bonds and surfaces on missing instances, suit parts naming either",
           mcp=False),
    Method("history.list", "Edit history: entries {revision, label, source} and cursor"),
    Method("history.undo", "Undo the last edit", mcp=False),
    Method("history.redo", "Redo the last undone edit", mcp=False),
    Method("engine.info", "Engine name, API version and served methods"),
    # `anvil study status` (the engine's docstring names it); also what a stalled solve wait
    # points to, so a running job is checked before anyone stops the engine (trial2).
    Method("engine.busy", "The solves and sweeps running now (also: anvil study status)"),
)

BY_NAME: dict[str, Method] = {m.name: m for m in METHODS}
BY_TOOL: dict[str, Method] = {m.tool_name: m for m in METHODS}


def json_schema(method: Method) -> dict[str, object]:
    """JSON Schema for a method's params, used as the MCP tool input schema."""
    if method.open_params:
        return {"type": "object", "additionalProperties": True}
    props: dict[str, object] = {}
    for a in method.args:
        if a.kind == "int":
            props[a.name] = {"type": "integer", "description": a.help}
        elif a.kind == "bool":
            props[a.name] = {"type": "boolean", "description": a.help}
        elif a.kind == "json":
            props[a.name] = {"type": "object", "description": a.help}
        elif a.kind == "any":
            props[a.name] = {"description": a.help}
        else:
            props[a.name] = {"type": "string", "description": a.help}
    return {
        "type": "object",
        "properties": props,
        "required": [a.name for a in method.args if a.required],
        "additionalProperties": False,
    }
