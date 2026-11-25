"""Vertex max vs dense P2 max (quadrature order 8 inside every element) for a field over a part."""
import sys, json, tempfile, pathlib, resource
import numpy as np
sys.path.insert(0, "tests")
from skfem import Basis
from anvil_engine.study import StudyRun
from anvil_engine.requirements import field_extreme

def gap(project, run, part, label):
    info = run.last_run["fields"]["T"] if "fields" in run.last_run else None
    info = info or next(i for i in run.last_run["pde"] if i["eq"].unknown == "T")
    S, vm = info["sol"], info["vm"]
    per = field_extreme(project, info, "max", part)
    k = int(np.argmax(per))
    tets = vm.part_tets[project.region_part(part)]
    act = np.asarray(S.asm.active_tets)
    pos = {int(t): i for i, t in enumerate(act)}
    loc = np.array([pos[int(t)] for t in tets if int(t) in pos])
    b8 = Basis(vm.mesh, S.asm.basis.elem, elements=act, intorder=8)
    vals = np.asarray(b8.interpolate(S.U[k]).value)
    edofs = np.unique(S.asm.basis.element_dofs[:, loc])  # vertex AND edge-midpoint nodes of P2
    dense = max(float(vals[loc].max()), float(np.asarray(S.U[k])[edofs].max()))
    print(f"{label}: step {k}, vertex max {per[k]:.4f} K, dense P2 max {dense:.4f} K, gap {dense - per[k]:.4f} K "
          f"({100 * (dense - per[k]) / max(per[k] - 293.15, 1e-9):.3f}% of the rise above 293.15 K); "
          f"P2 order {getattr(S.asm, 'order', '?')}, elements {vm.mesh.nelements}")

which = sys.argv[1]
if which == "board":
    import test_e4 as T
    p, s = T._chip_on_plate(pathlib.Path(tempfile.mkdtemp()), [], [])
    s["solver"]["order"] = 2
    r = StudyRun(p, s); r.solve()
    gap(p, r, "chip", "heater board (1.5 mm mesh, steady)")
else:
    from anvil_engine.project import Project
    from anvil_engine.materials import MaterialsDB
    p = Project(MaterialsDB(tempfile.mktemp())); p.open(str(pathlib.Path(__file__).resolve().parents[1] / "examples/rocket/rocket.anvil.json"))
    s = json.loads(json.dumps(p.studies["rocket-wall"]))
    s["solver"]["mesh_size"] = sys.argv[2] + " mm"
    r = StudyRun(p, s); r.solve()
    gap(p, r, "nozzle", f"rocket wall ({sys.argv[2]} mm mesh, max over the burn)")
print("peak", round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20, 2), "GiB")
