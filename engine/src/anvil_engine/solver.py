"""Linear solves under a memory budget (contract section 23.1).

Direct sparse factorisation (SuperLU) on 3D meshes fills in badly. Measured
on this box (skfem MeshTet, COLAMD ordering, 2026-11-23):

| case                     | unknowns | LU nonzeros / A nonzeros | extra memory |
|--------------------------|----------|--------------------------|--------------|
| P1 scalar                |   24 335 | 77x                      | 555 MiB      |
| P2 vector (elasticity)   |    8 085 | 11x                      | 123 MiB      |
| same, AMG-CG (pyamg)     |          | hierarchy ~1.0x A        | 10-17 MiB    |

LU nonzeros grow like N^1.67 in both families, at ~22 bytes each. A P2
elasticity problem of 114k unknowns therefore wants ~11 GB direct, which is
what took a 16 GB machine into swap. So: estimate first, solve directly only
when that fits the budget, else algebraic multigrid with CG (symmetric) or
GMRES, else refuse with kind 'budget' and the mesh size that would fit.
The estimates are a screen, not a promise; the hard cap is RLIMIT_AS in the
solve's child process (server.py).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

import numpy as np
import scipy.sparse as spa
import scipy.sparse.linalg as sla

from .expr import StudyError

LU_BYTES_PER_NZ = 22.0       # measured: 555 MiB for 26.1 M LU nonzeros
LU_FILL_C, LU_FILL_P = 1.8, 1.67  # LU nnz ~ C * N^P (conservative over P1 and P2-vector fits)
A_BYTES_PER_NZ = 40.0        # CSR/CSC copies, slicing, rhs and work vectors
AMG_BYTES_PER_NZ = 60.0      # hierarchy (~1x A) + smoother + Krylov vectors, with margin
ITER_TOL = 1e-10


def direct_max() -> int:
    """Direct LU only below this estimate even when the budget would allow
    more: past ~0.5 GiB the factorisation dominates memory and time, while
    AMG-CG needs ~60 bytes per nonzero (measured: 10-17 MiB where LU took
    123-555 MiB). ANVIL_DIRECT_MAX overrides."""
    s = os.environ.get("ANVIL_DIRECT_MAX")
    return _parse_bytes(s) if s else 512 * 2 ** 20


def _parse_bytes(s: str) -> int:
    m = re.fullmatch(r"\s*([\d.]+)\s*([kKmMgGtT]?)i?[bB]?\s*", s)
    if not m:
        raise ValueError(f"cannot read a memory size from {s!r} (e.g. 300M, 6G)")
    mult = {"": 1, "k": 2 ** 10, "m": 2 ** 20, "g": 2 ** 30, "t": 2 ** 40}[m.group(2).lower()]
    return int(float(m.group(1)) * mult)


def total_ram() -> int:
    with open("/proc/meminfo") as f:
        for line in f:
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
    return 8 * 2 ** 30


def cgroup_limit() -> int | None:
    """memory.max of this process's cgroup (v2), or None when unlimited/unknown. An engine running in a
    capped scope (the team's eval engines run in 3 GiB cgroups) must size its solves to the cap, not to
    40 % of the machine: a refined plastic re-solve chose an elastic LU that fit 6.2 GiB of 'budget' and
    was OOM-killed at its 1.5 GiB scope."""
    try:
        with open("/proc/self/cgroup") as f:
            rel = next((ln.split(":", 2)[2].strip() for ln in f if ln.startswith("0::")), None)
        if rel is None:
            return None
        path = "/sys/fs/cgroup" + rel
        lim = None
        while path.startswith("/sys/fs/cgroup"):
            try:
                with open(os.path.join(path, "memory.max")) as f:
                    v = f.read().strip()
                if v != "max":
                    lim = int(v) if lim is None else min(lim, int(v))
            except OSError:
                pass
            if path == "/sys/fs/cgroup":
                break
            path = os.path.dirname(path)
        return lim
    except Exception:
        return None


DEFAULT_BUDGET_MAX = 3 * 2 ** 30
DEFAULT_BUDGET_MIN = 2 ** 29  # 0.5 GiB: below that no FEM solve is useful; the pre-mesh check then refuses


def low_memory_note(need: int) -> str | None:
    """A warning when the machine has less free memory right now than a solve is expected to need."""
    avail = mem_available()
    if avail is not None and need > avail:
        return (f"~{avail / 2**30:.2f} GiB free right now, below this solve's ~{need / 2**30:.2f} GiB estimate; "
                "it may swap or be stopped at the budget")
    return None


def mem_available() -> int | None:
    try:
        with open("/proc/meminfo") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    return None


def budget() -> int:
    """ANVIL_MEM_BUDGET (e.g. 300M, 6G); without it min(3 GiB, 40 % of physical RAM); never above 80 % of this
    process's cgroup memory.max. FIXED per machine, so a study passes or fails the same way whatever else is
    running (manager-18, 2026-11-26: a default taken from momentary MemAvailable made results depend on the
    machine's load). The old default was 40 % of RAM alone (6.4 GB on a 16 GB box), and a trial2 Ask solve
    grew to 3.7 GB inside it; 3 GiB caps that. Low free memory at solve time is a warning (low_memory_note),
    not a refusal."""
    s = os.environ.get("ANVIL_MEM_BUDGET")
    b = _parse_bytes(s) if s else min(DEFAULT_BUDGET_MAX, int(0.4 * total_ram()))
    lim = cgroup_limit()
    return min(b, int(0.8 * lim)) if lim else b


def rss() -> int:
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    return 0


_BASELINE = [0]


def set_baseline():
    """The budget covers what a solve adds, not the libraries already loaded
    (a forked child starts with the server's ~0.4 GB resident)."""
    _BASELINE[0] = rss()


def used() -> int:
    return max(0, rss() - _BASELINE[0])


def est_direct(n: int, nnz: int) -> float:
    return LU_BYTES_PER_NZ * LU_FILL_C * float(n) ** LU_FILL_P + A_BYTES_PER_NZ * nnz


def est_amg(n: int, nnz: int) -> float:
    return AMG_BYTES_PER_NZ * nnz + 64.0 * n


@dataclass
class SolveLog:
    """What the linear solves of one PDE did (reported in results.resources)."""
    method: str = ""
    dofs: int = 0
    nnz: int = 0
    iterations: list = field(default_factory=list)
    tol: float | None = None
    estimate: float = 0.0

    def as_dict(self) -> dict:
        d = {"method": self.method, "dofs": self.dofs, "estimate_bytes": int(self.estimate)}
        if self.tol is not None:
            d["tol"] = self.tol
            d["max_iterations"] = max(self.iterations) if self.iterations else 0
        return d


# The study's solver.method for the solve running in this process: "auto" | "direct" | "iterative".
# StudyRun.solve sets and resets it; ANVIL_SOLVER (direct | amg) still forces one for tests and benchmarks.
METHOD = "auto"
METHODS = ("auto", "direct", "iterative")


class Factor:
    """solve(b) for one matrix, direct or AMG-preconditioned Krylov."""

    def __init__(self, A, log: SolveLog, mesh_h: float | None = None, near_null: np.ndarray | None = None,
                 hcurl: bool = False):
        A = spa.csr_matrix(A)
        n, nnz = A.shape[0], A.nnz
        self.n = n
        log.dofs, log.nnz = max(log.dofs, n), max(log.nnz, nnz)
        if n == 0:
            self.kind = "empty"
            return
        avail = budget() - used()
        ed, ea = est_direct(n, nnz), est_amg(n, nnz)
        forced = os.environ.get("ANVIL_SOLVER", "").lower()  # direct | amg (tests, benchmarks)
        if not forced and METHOD != "auto":
            # exo-trial M27: "solver": {"method": "direct"} validated and was ignored
            forced = "direct" if METHOD == "direct" else "amg"
        self.method_asked = METHOD
        self.ed, self.avail = ed, avail
        cplx = np.iscomplexobj(A.data)
        if hcurl:
            # plain AMG does not handle the curl-curl null space (gradients): it
            # stalled at 3e-3 after 500 CG iterations on a solenoid. Direct when
            # it fits the budget; an auxiliary-space (Hiptmair-Xu) AMG is not built.
            if ed > avail:
                raise StudyError(_budget_message(n, ed, ed, avail, mesh_h) +
                                 "; H(curl) fields need the direct solver (no curl-curl AMG yet)", "budget")
            forced = "direct"
        if cplx and ed <= avail:
            # complex systems: direct only for now (pyamg's complex path is not validated here)
            forced = "direct"
        if (ed <= min(avail, direct_max()) and forced != "amg") or forced == "direct":
            self.kind = "direct"
            log.method = log.method or "direct (SuperLU)"
            log.estimate = max(log.estimate, ed)
            self.lu = sla.splu(A.tocsc())
            return
        if ea > avail or cplx:
            raise StudyError(_budget_message(n, ed, ea, avail, mesh_h) +
                             ("; complex problems need the direct solver" if cplx else ""), "budget")
        import pyamg

        self.kind = "amg"
        sym = abs(A - A.T).max() <= 1e-10 * abs(A).max()
        self.accel = "cg" if sym else "gmres"
        log.method = f"pyamg smoothed aggregation + {self.accel.upper()}"
        log.tol = ITER_TOL
        log.estimate = max(log.estimate, ea)
        B = None
        if near_null is not None and near_null.shape[0] == n:
            B = near_null
        self.ml = pyamg.smoothed_aggregation_solver(A, B=B, symmetry="symmetric" if sym else "nonsymmetric")
        self.A = A
        self.log = log
        self.x0 = None

    def solve(self, b: np.ndarray) -> np.ndarray:
        if self.kind == "empty":
            return np.zeros(0)
        if self.kind == "direct":
            return self.lu.solve(b)
        res: list = []
        bn = float(np.linalg.norm(b))
        if bn == 0.0:
            return np.zeros_like(b)
        x = self.ml.solve(b, x0=self.x0, tol=ITER_TOL, accel=self.accel, maxiter=500, residuals=res)
        rel = float(np.linalg.norm(b - self.A @ x)) / bn
        self.log.iterations.append(len(res))
        if not np.isfinite(rel) or rel > 1e3 * ITER_TOL:
            stalled = f"relative residual {rel:.2e} after {len(res)} iterations, method {self.log.method}"
            # exo-trial M27: a small elastic plate stalled at 3.39e-06; under "auto", solve it directly when
            # the factorisation fits the memory budget (direct_max is a speed preference, not a limit)
            if self.method_asked == "auto" and self.ed <= budget() - used():
                self.kind = "direct"
                self.lu = sla.splu(self.A.tocsc())
                self.log.method = f"direct (SuperLU) after the iterative solve stalled ({stalled})"
                return self.lu.solve(b)
            raise StudyError(f"iterative solve did not converge ({stalled})"
                             + ("" if self.method_asked == "iterative" else
                                f"; a direct solve needs ~{self.ed / 2**30:.2f} GiB, over the "
                                f"{max(budget() - used(), 0) / 2**30:.2f} GiB left: coarsen mesh_size"),
                             "solver")
        self.x0 = x  # warm start for the next time step
        return x


def _budget_message(n, ed, ea, avail, h) -> str:
    gib = 2 ** 30
    msg = (f"this solve needs about {ed / gib:.2f} GiB direct or {ea / gib:.2f} GiB iterative "
           f"({n} unknowns), over the {max(avail, 0) / gib:.2f} GiB left in the memory budget "
           f"(ANVIL_MEM_BUDGET {budget() / gib:.2f} GiB)")
    if h:
        # AMG memory ~ linear in unknowns ~ h^-3
        h_fit = h * (ea / max(avail, 0.05 * budget(), 1.0)) ** (1 / 3) * 1.05
        msg += f"; a mesh_size of {h_fit * 1000:.3g} mm or coarser would fit"
    return msg


def solve(A, b, log: SolveLog, mesh_h: float | None = None, near_null=None) -> np.ndarray:
    return Factor(A, log, mesh_h, near_null).solve(b)
