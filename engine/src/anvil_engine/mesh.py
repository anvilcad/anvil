"""Volume meshing with gmsh and the face-index <-> mesh-facet mapping."""

from __future__ import annotations

import os
import tempfile
import threading
from dataclasses import dataclass

import numpy as np
from skfem import MeshTet

from .geometry import Built, export_brep

_GMSH_LOCK = threading.Lock()  # gmsh is a process-global singleton


@dataclass
class VolMesh:
    mesh: MeshTet
    face_facets: dict[int, np.ndarray]  # part face index -> skfem facet indices
    size: float


def mesh_part(built: Built, size: float | None = None, refine: float = 1.0) -> VolMesh:
    import gmsh
    from build123d import CenterOf

    if built.shape is None:
        raise RuntimeError(f"part {built.part!r} has no geometry")
    bb = built.shape.bounding_box()
    diag = (bb.max - bb.min).length
    h0 = size if size else diag / 15.0
    h = h0 / refine
    with _GMSH_LOCK, tempfile.TemporaryDirectory() as td:
        path = os.path.join(td, "part.brep")
        export_brep(built, path)
        gmsh.initialize(interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.option.setNumber("General.Verbosity", 1)
            gmsh.model.add("anvil")
            gmsh.model.occ.importShapes(path)
            gmsh.model.occ.synchronize()
            # MeshSizeFactor scales every size, including the curvature-driven
            # ones; scaling only MeshSizeMax barely refines curved parts (a
            # "1.6x refine" of the torch nozzle went 24k -> 28k tets)
            gmsh.option.setNumber("Mesh.MeshSizeMax", h0)
            gmsh.option.setNumber("Mesh.MeshSizeMin", h0 / 20)
            gmsh.option.setNumber("Mesh.MeshSizeFactor", 1.0 / refine)
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 16)
            gmsh.option.setNumber("Mesh.Optimize", 1)
            gmsh.model.mesh.generate(3)
            # face matching (uses part face centroids)
            faces = built.faces
            fc = np.array([[c.X, c.Y, c.Z] for c in (f.center(CenterOf.MASS) for f in faces)])
            fa = np.array([f.area for f in faces])
            scale = max(diag, 1e-9)
            tag2face: dict[int, int] = {}
            for _, tag in gmsh.model.getEntities(2):
                c = np.array(gmsh.model.occ.getCenterOfMass(2, tag))
                a = gmsh.model.occ.getMass(2, tag)
                score = np.linalg.norm(fc - c, axis=1) / scale + np.abs(fa - a) / np.maximum(fa, 1e-30)
                i = int(np.argmin(score))
                if score[i] > 1e-4:
                    raise RuntimeError(f"gmsh surface {tag} matches no part face (score {score[i]:.3g})")
                tag2face[tag] = i
            ntags, coords, _ = gmsh.model.mesh.getNodes()
            coords = coords.reshape(-1, 3)
            idx = np.full(int(ntags.max()) + 1, -1, dtype=np.int64)
            idx[ntags.astype(np.int64)] = np.arange(len(ntags))
            et, _, en = gmsh.model.mesh.getElements(3)
            tets = None
            for t_, nodes in zip(et, en):
                if t_ == 4:
                    tets = idx[nodes.astype(np.int64)].reshape(-1, 4)
            if tets is None or len(tets) == 0:
                raise RuntimeError("gmsh produced no tetrahedra")
            surf_tris: dict[int, np.ndarray] = {}
            for tag, fi in tag2face.items():
                et, _, en = gmsh.model.mesh.getElements(2, tag)
                tris = [idx[n.astype(np.int64)].reshape(-1, 3) for t_, n in zip(et, en) if t_ == 2]
                surf_tris[fi] = np.vstack(tris) if tris else np.zeros((0, 3), dtype=np.int64)
        finally:
            gmsh.finalize()
    # drop nodes not used by tets (geometry vertices on edges are, but be safe)
    used = np.unique(tets)
    remap = np.full(len(coords), -1, dtype=np.int64)
    remap[used] = np.arange(len(used))
    p = coords[used].T.copy()
    t = remap[tets].T.copy()
    m = MeshTet(p, t)
    # facet lookup by sorted vertex triple
    fac = np.sort(m.facets, axis=0)
    key = {tuple(c): i for i, c in enumerate(fac.T)}
    face_facets: dict[int, np.ndarray] = {}
    for fi, tris in surf_tris.items():
        tr = np.sort(remap[tris], axis=1)
        ids = [key.get(tuple(r), -1) for r in tr]
        ids = np.array([i for i in ids if i >= 0], dtype=np.int64)
        if len(ids) != len(tr):
            raise RuntimeError(f"face {fi}: {len(tr) - len(ids)} surface triangles not found among mesh facets")
        face_facets[fi] = ids
    return VolMesh(m, face_facets, h)
