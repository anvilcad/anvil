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
