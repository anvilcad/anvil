import copy
from anvil_engine.project import Project
from anvil_engine.materials import MaterialsDB
from anvil_engine.study import StudyRun

def box_project(tmp, w="10 mm", h="10 mm", L="100 mm", material="steel-304"):
    p = Project(MaterialsDB(tmp / "materials.db"))
    p.doc = {"contract_version": 0, "name": "t", "parameters": {"L": L, "w": w, "h": h},
             "parts": [{"id": "bar", "material": material, "features": [
                 {"op": "sketch", "id": "s1", "plane": "XY", "shapes": [{"type": "rect", "w": "w", "h": "h"}]},
                 {"op": "extrude", "id": "e1", "sketch": "s1", "distance": "L"}]}],
             "regions": {"bar.bottom": {"part": "bar", "select": "faces_of:e1.bottom"},
                         "bar.top": {"part": "bar", "select": "faces_of:e1.top"},
                         "bar.sides": {"part": "bar", "select": "faces_of:e1.side"}},
             "studies": []}
    p._invalidate()
    return p

def run(p, study):
    r = StudyRun(p, copy.deepcopy(study))
    v = r.validate()
    if not v["valid"]:
        raise AssertionError(v["errors"])
    r = StudyRun(p, copy.deepcopy(study))
    res = r.solve()
    return r, res

def pde(r, name):
    return next(i for i in r.last_run["pde"] if i["eq"].unknown == name)


def residual_violations(result) -> list[str]:
    """Every residual a result reports against the tolerance it reports beside it: the worst reached never
    exceeds what was accepted (manager-18, 2026-11-26, after plasticity.inner_cg read 9.95e-4 against a
    stale 1e-8 while each solve met its own 1e-2). Checked on every solve in the suite (conftest)."""
    bad = []
    if not isinstance(result, dict):
        return bad
    res = result.get("resources") or {}
    for pe in res.get("per_equation") or []:
        if pe.get("final_residual_max") is not None and pe.get("tol") is not None \
                and pe["final_residual_max"] > pe["tol"] * (1 + 1e-12):
            bad.append(f"{pe.get('equation')}: final_residual_max {pe['final_residual_max']:g} > tol {pe['tol']:g}")
        if pe.get("worst_residual_over_tol") is not None and pe["worst_residual_over_tol"] > 1 + 1e-12:
            bad.append(f"{pe.get('equation')}: worst_residual_over_tol {pe['worst_residual_over_tol']:g} > 1")
    plas = result.get("plasticity")
    for k, p in enumerate(plas if isinstance(plas, list) else [plas] if isinstance(plas, dict) else []):
        nt, nr = (p or {}).get("newton_tol"), [r for r in (p or {}).get("newton_final_residual") or [] if r is not None]
        if nt is not None and nr and max(nr) > nt * (1 + 1e-12):
            bad.append(f"plasticity[{k}]: newton_final_residual {max(nr):g} > newton_tol {nt:g}")
        cg = (p or {}).get("inner_cg") or {}
        if cg.get("worst_residual") is not None:
            if cg.get("accepted_below") is None:
                bad.append(f"plasticity[{k}].inner_cg: worst_residual {cg['worst_residual']:g} with no accepted_below")
            elif cg["worst_residual"] > cg["accepted_below"] * (1 + 1e-12):
                bad.append(f"plasticity[{k}].inner_cg: worst_residual {cg['worst_residual']:g} > "
                           f"accepted_below {cg['accepted_below']:g}")
        if cg.get("worst_residual_over_tol") is not None and cg["worst_residual_over_tol"] > 1 + 1e-12:
            bad.append(f"plasticity[{k}].inner_cg: worst_residual_over_tol {cg['worst_residual_over_tol']:g} > 1")
    return bad
