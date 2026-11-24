"""Independent 2D reference for the topology-optimisation tests: the published top88 algorithm
(Andreassen, Clausen, Schevenels, Lazarov, Sigmund, Struct Multidisc Optim 43 (2011) 1-16),
reimplemented in numpy: bilinear plane-stress quads, density filter (ft = 2), OC update with
move 0.2. Used only as a reference; the engine shares no code with it."""

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve


def top88(nelx, nely, volfrac, penal, rmin, load="cantilever_edge", iters=200, tol=0.01, nu=0.3):
    E0, Emin = 1.0, 1e-9
    A11 = np.array([[12, 3, -6, -3], [3, 12, 3, 0], [-6, 3, 12, -3], [-3, 0, -3, 12]])
    A12 = np.array([[-6, -3, 0, 3], [-3, -6, -3, -6], [0, -3, -6, 3], [3, -6, 3, -6]])
    B11 = np.array([[-4, 3, -2, 9], [3, -4, -9, 4], [-2, -9, -4, -3], [9, 4, -3, -4]])
    B12 = np.array([[2, -3, 4, -9], [-3, 2, 9, -2], [4, 9, 2, 3], [-9, -2, 3, 2]])
    KE = 1 / (1 - nu ** 2) / 24 * (np.block([[A11, A12], [A12.T, A11]]) + nu * np.block([[B11, B12], [B12.T, B11]]))
    nodenrs = np.arange((1 + nelx) * (1 + nely)).reshape(1 + nelx, 1 + nely).T
    edofVec = (2 * nodenrs[:-1, :-1] + 2).T.ravel()
    edofMat = edofVec[:, None] + np.array([0, 1, 2 * nely + 2, 2 * nely + 3, 2 * nely, 2 * nely + 1, -2, -1])
    iK = np.kron(edofMat, np.ones((8, 1))).ravel().astype(int)
    jK = np.kron(edofMat, np.ones((1, 8))).ravel().astype(int)
    ndof = 2 * (nelx + 1) * (nely + 1)
    F = np.zeros(ndof)
    if load == "cantilever_edge":
        # uniform downward shear on the right edge (consistent nodal loads, total 1)
        right = 2 * nodenrs[:, -1] + 1
        w = np.full(nely + 1, 1.0 / nely)
        w[0] = w[-1] = 0.5 / nely
        F[right] = -w
        fixed = np.concatenate([2 * nodenrs[:, 0], 2 * nodenrs[:, 0] + 1])
    else:
        raise ValueError(load)
    free = np.setdiff1d(np.arange(ndof), fixed)
    # density filter
    iH, jH, sH = [], [], []
    rr = int(np.ceil(rmin)) - 1
    for i1 in range(nelx):
        for j1 in range(nely):
            e1 = i1 * nely + j1
            for i2 in range(max(i1 - rr, 0), min(i1 + rr + 1, nelx)):
                for j2 in range(max(j1 - rr, 0), min(j1 + rr + 1, nely)):
                    iH.append(e1)
                    jH.append(i2 * nely + j2)
                    sH.append(max(0.0, rmin - np.hypot(i1 - i2, j1 - j2)))
    H = coo_matrix((sH, (iH, jH)), shape=(nelx * nely, nelx * nely)).tocsc()
    Hs = np.asarray(H.sum(axis=1)).ravel()
    x = np.full(nely * nelx, volfrac)
    xPhys = x.copy()

    def compliance(xp):
        sK = (KE.ravel()[None, :] * (Emin + xp[:, None] ** penal * (E0 - Emin))).ravel()
        K = coo_matrix((sK, (iK, jK)), shape=(ndof, ndof)).tocsc()
        U = np.zeros(ndof)
        U[free] = spsolve(K[free][:, free], F[free])
        ce = np.einsum("ij,jk,ik->i", U[edofMat], KE, U[edofMat])
        return float(((Emin + xp ** penal * (E0 - Emin)) * ce).sum()), ce

    c_solid, _ = compliance(np.ones(nely * nelx))
    hist = []
    for it in range(iters):
        c, ce = compliance(xPhys)
        dc = -penal * (E0 - Emin) * xPhys ** (penal - 1) * ce
        dv = np.ones(nely * nelx)
        dc = np.asarray(H @ (dc / Hs)).ravel()
        dv = np.asarray(H @ (dv / Hs)).ravel()
        l1, l2, move = 0.0, 1e9, 0.2
        while (l2 - l1) / (l1 + l2) > 1e-3:
            lmid = 0.5 * (l2 + l1)
            xnew = np.maximum(0, np.maximum(x - move, np.minimum(1, np.minimum(x + move, x * np.sqrt(-dc / dv / lmid)))))
            xPhys = np.asarray(H @ xnew).ravel() / Hs
            if xPhys.sum() > volfrac * nelx * nely:
                l1 = lmid
            else:
                l2 = lmid
        change = float(np.abs(xnew - x).max())
        x = xnew
        hist.append(c)
        if change < tol:
            break
    c_final, _ = compliance(xPhys)
    return {"c": c_final, "c_solid": c_solid, "ratio": c_final / c_solid, "iterations": len(hist),
            "volume": float(xPhys.mean()), "x": xPhys.reshape(nelx, nely).T}


if __name__ == "__main__":
    import time
    for nelx, nely, rmin in ((60, 30, 2.0), (40, 20, 1.5)):
        t = time.time()
        r = top88(nelx, nely, 0.5, 3.0, rmin)
        print(nelx, nely, rmin, {k: (round(v, 5) if isinstance(v, float) else v) for k, v in r.items() if k != "x"},
              round(time.time() - t, 1), "s")
