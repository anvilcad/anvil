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
ITER_TOL = 1e-10      # what CG is asked for
ITER_ACCEPT = 1e-7    # the relative residual accepted as converged, stated in every result (measured 2026-11-26:
                      # 16 suite solves between 1e-10 and 1e-7 were within 4e-8 of a direct solve, and trial2's
                      # thin-shell lock at 5.0e-8 matched direct to 4 decimals)
CHECK_ITERS = 300     # a solve that needed this many iterations is badly conditioned: confirmed by direct
                      # where that fits, otherwise flagged
ITER_MAX = 3000       # the CG ceiling, not the expected cost: trial2's cuff verification (84,630 dofs, soft foundation)
                      # was 1.70 at the old 500 cap and 1.2e-7 at 1288 iterations (74 s, 2026-12-08)
ITER_DIVERGE = 1e6    # stop when the residual is this x its start (that cuff peaked at 96x and then converged)
ITER_STALL_WINDOW = 500   # ... or when it is not ITER_STALL_GAIN below the highest value of its last window:
ITER_STALL_GAIN = 10.0    # measured against the window's PEAK, not its start, because CG on a soft support first
                          # climbs (the cuff: 1 -> 96) and then converges; "10x below 500 iterations ago" would
                          # have stopped it at iteration 500 (1.70 > 0.1 x 1.0)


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


TRY_GATE_RATIO = 1.5  # the post-mesh gate runs a solve under the memory cap when its estimate is within this x the
# budget (inside a solve child only): the topology estimate is an upper bound (2.79 GiB estimated, 2.28 measured)
TRY_DIRECT_RATIO = 4.0  # a stalled solve tries direct when est_direct is at most this x the memory left: the worst
# measured overestimate is 3.8x (a thin topology part); trial2's thin cuff stood at 6.11 GiB estimated against 1.62 left


def _rlimited() -> bool:
    """True inside a solve child: an address-space limit is set, so an overrun fails here as a MemoryError."""
    import resource

    soft, _hard = resource.getrlimit(resource.RLIMIT_AS)
    return soft != resource.RLIM_INFINITY


def _inactive_file(path: str) -> int:
    try:
        with open(os.path.join(path, "memory.stat")) as f:
            for ln in f:
                if ln.startswith("inactive_file "):
                    return int(ln.split()[1])
    except (OSError, ValueError):
        pass
    return 0


def cgroup_room(root: str = "/sys/fs/cgroup", proc: str = "/proc/self/cgroup") -> int | None:
    """memory.max minus the working set (memory.current - inactive_file, as kubelet counts it) at the tightest
    capped level of this process's cgroup (v2), or None when unlimited/unknown: what can still become resident
    before the OOM killer acts. Inactive page cache (a mesh or STL just read) is reclaimed first, so counting it
    would refuse room that is really there (manager-18)."""
    try:
        with open(proc) as f:
            rel = next((ln.split(":", 2)[2].strip() for ln in f if ln.startswith("0::")), None)
        if rel is None:
            return None
        path, room = root + rel, None
        while path.startswith(root):
            try:
                with open(os.path.join(path, "memory.max")) as f:
                    v = f.read().strip()
                if v != "max":
                    with open(os.path.join(path, "memory.current")) as f:
                        cur = int(f.read().strip())
                    r = int(v) - max(cur - _inactive_file(path), 0)
                    room = r if room is None else min(room, r)
            except (OSError, ValueError):
                pass
            if path == root:
                break
            path = os.path.dirname(path)
        return room
    except Exception:
        return None


def budget() -> int:
    """ANVIL_MEM_BUDGET (e.g. 300M, 6G); without it min(3 GiB, 40 % of physical RAM); inside a capped cgroup,
    never above what the cap leaves (budget_parts). FIXED per machine, so a study passes or fails the same way whatever else is
    running (manager-18, 2026-11-26: a default taken from momentary MemAvailable made results depend on the
    machine's load). The old default was 40 % of RAM alone (6.4 GB on a 16 GB box), and a trial2 Ask solve
    grew to 3.7 GB inside it; 3 GiB caps that. Low free memory at solve time is a warning (low_memory_note),
    not a refusal."""
    return budget_parts()["budget"]


CGROUP_MARGIN = 256 * 2 ** 20


def _vmrss(pid) -> int:
    try:
        with open(f"/proc/{pid}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def budget_parts() -> dict:
    """The budget and what it is made of. Inside a cgroup with memory.max (an engine in a capped scope), the
    solve gets what the cap leaves: cap - the engine server's resident memory - the solve process's own start
    (a spawned child's libraries, outside the budget like everything set_baseline excludes) - 256 MiB margin.
    manager-18 (2026-11-26): the server's 0.5-0.9 GB sat in the same cgroup but outside the budget, so a
    3 GiB scope with a 2.4 GiB budget had no room. Read at every call (each gate)."""
    s = os.environ.get("ANVIL_MEM_BUDGET")
    base = _parse_bytes(s) if s else min(DEFAULT_BUDGET_MAX, int(0.4 * total_ram()))
    out = {"budget": base, "source": "ANVIL_MEM_BUDGET" if s else "default", "cap": None}
    lim = cgroup_limit()
    if not lim:
        return out
    spid = os.environ.get("ANVIL_SERVER_PID")
    if spid and spid.isdigit() and int(spid) != os.getpid():
        server = _vmrss(int(spid))           # in a solve child: the parent server's memory
        own = _BASELINE[0] or rss()          # and this child's own start
    else:
        # an in-process solve: the process as it was when this solve started (its baseline). Not the current RSS:
        # that already holds this solve's own growth, which Factor subtracts again as used() (2026-11-26: an
        # in-process topology verification was budgeted at cap - 2 x rss + baseline)
        server, own = (_BASELINE[0] or rss()), 0
    room = lim - server - own - CGROUP_MARGIN
    out.update(cap=lim, server=server, own=own, margin=CGROUP_MARGIN, room=room)
    if room < base:
        out["budget"] = max(room, 64 * 2 ** 20)
        out["source"] = "cgroup"
    return out


def budget_text() -> str:
    """"budget 1.90 GiB" plus, when the cgroup sets it, how: "= 3.00 cap - 0.85 server - 0.25 margin"."""
    p = budget_parts()
    g = 2 ** 30
    t = f"budget {p['budget'] / g:.2f} GiB"
    if p["source"] == "cgroup":
        own = f" - {p['own'] / g:.2f} solve process" if p.get("own") else ""
        t += f" = {p['cap'] / g:.2f} cap - {p['server'] / g:.2f} server{own} - {p['margin'] / g:.2f} margin"
    return t


def release_memory() -> int:
    """Return freed memory to the OS before a later phase is budgeted (bytes released, measured by RSS): a gc pass,
    then glibc's malloc_trim. After a large free glibc raises its mmap threshold, so later mid-size arrays come from
    the heap and stay resident when freed; a topology run's verification was then budgeted with the optimiser's
    freed memory still counted (2026-11-26: "1.15 server" in a 3 GiB scope). Where malloc_trim is absent (not glibc),
    only the gc pass runs."""
    import ctypes
    import gc

    before = rss()
    gc.collect()
    try:
        ctypes.CDLL("libc.so.6").malloc_trim(0)
    except (OSError, AttributeError):
        pass
    return max(0, before - rss())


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


# Whole-solve peak memory (meshing, assembly, the linear solver, post-processing), as bytes per mesh element
# by element type, over a fixed part. Calibrated 2026-11-26 on 20 measured solves (cgroup memory.peak and the
# in-process sampler, whichever is higher; /mnt/anvil/f8-tools/memcal): measured bytes per element were
#   P1 scalar 1.77-1.86 k | P1 vector 11.3-11.7 k | P2 scalar 6.9-7.6 k | P2 vector 46-53 k |
#   P2 vector plasticity 80-100 k (trial2's 3.5 mm greave tube at 8/6/5/4.5 mm: 99.8/95.9/95.4/97.8 k;
#   at 4.5 mm 20,407 elements, 122k unknowns, 1.86 GiB)
# above ~100 MiB of fixed cost. The constants sit 10-15 % above the largest measured value per type.
# The old estimate counted the linear solver only and was 1.4-12x LOW (trial2: 0.42 GB estimated, out of
# memory in 3 GB). Rough: one machine, box and tube geometries, AMG and small direct solves.
PEAK_FIXED = 100 * 2 ** 20
PEAK_PER_ELEMENT = {(1, False): 2.0e3, (1, True): 12.5e3, (2, False): 8.5e3, (2, True): 60.0e3}
PEAK_PLASTIC = {(2, True): 115.0e3}   # plasticity: tangent re-assembly and the history at quadrature points
PLASTIC_FACTOR = 1.9                  # other element types with plasticity: the P2-vector ratio, unmeasured
# topology (SIMP) on P2 vector, scaled-AMG CG path, measured on the fixed code (2026-11-26, bracket at 1.2 mm,
# 15,243 elements: 1,092 MiB above the solve's start = 72 kB/element; it was 80.5-89.5 before the chunked
# assembly and the fixed-pattern iterations). ~10 % above, like the other constants. Re-measured on trial2's half-sole.
PEAK_TOPOLOGY = {(2, True): 80.0e3}
DOFS_PER_ELEMENT = {(1, False): 0.19, (1, True): 0.57, (2, False): 1.45, (2, True): 4.35}
NNZ_PER_DOF = {(1, False): 15, (1, True): 45, (2, False): 30, (2, True): 210}
PEAK_NOTE = "rough: calibrated on 22 measured solves, box, tube and coil geometries"


# Lowest-order Nedelec (one dof per edge), always direct. ONE measured mesh (the solenoid example at 12 mm,
# 32,745 tets, 35,679 unknowns): 944 MiB peak, of which ~710 MiB the LU, 0.45x est_direct's P1/P2 fit;
# 0.6x is used. Rough: a different coil or mesh may fill differently.
HCURL_PER_ELEMENT = 4.0e3
HCURL_DOFS_PER_ELEMENT = 1.25
HCURL_NNZ_PER_DOF = 20
HCURL_LU_FACTOR = 0.6


def peak_estimate(elements: int, order: int, vector: bool, plastic: bool = False,
                  dofs: int | None = None, hcurl: bool = False, topology: bool = False) -> dict:
    """Expected peak memory of one field solve with this many tets: {bytes, dofs, nnz, method}. The linear
    solver is the one Factor would choose (direct when its estimate fits the budget and direct_max, which
    adds its fill), never the cheaper of the two. H(curl) fields are lowest-order Nedelec and always solved
    direct (no curl-curl AMG), so their fill is always added."""
    if hcurl:
        n = int(dofs if dofs is not None else elements * HCURL_DOFS_PER_ELEMENT)
        nnz = n * HCURL_NNZ_PER_DOF
        ed = HCURL_LU_FACTOR * est_direct(n, nnz)
        return {"bytes": int(PEAK_FIXED + HCURL_PER_ELEMENT * elements + ed), "dofs": n, "nnz": int(nnz),
                "method": "direct"}
    key = (int(order), bool(vector))
    per = PEAK_PLASTIC.get(key, PEAK_PER_ELEMENT[key] * PLASTIC_FACTOR) if plastic else PEAK_PER_ELEMENT[key]
    if topology:  # the measured SIMP rate (an AMG-path figure; on the direct path the fill is added on top)
        per = PEAK_TOPOLOGY.get(key, PEAK_PER_ELEMENT[key] * 1.35)
    n = int(dofs if dofs is not None else elements * DOFS_PER_ELEMENT[key])
    nnz = n * NNZ_PER_DOF[key]
    ed = est_direct(n, nnz)
    direct = ed <= min(budget(), direct_max())
    total = PEAK_FIXED + per * elements + (ed if direct else 0.0)
    return {"bytes": int(total), "dofs": n, "nnz": int(nnz), "method": "direct" if direct else "amg"}


# SuperLU fill, measured exactly (L.nnz + U.nnz) on 9 factorisations, 2026-11-26 (/mnt/anvil/f8-tools/memcal,
# lufill.py): LU_nnz = C n^1.67 with C 1.47-1.50 for P1 scalar solids, 1.75 for the H(curl) solenoid (both
# < 25 nonzeros per row), 0.70-0.81 for P1 vector and 1.18 for P2 vector solids, and 0.59-0.67 for P2 vector
# THIN shells (trial2's greave). The old single C = 1.8 overestimated thin shells 3x: trial2's lock was
# estimated at 4.58 GB for a direct solve that peaked at 1.14 GiB, and was sent to an iterative path that
# stalled. Every measured case stays at or above its fill (1.03-1.78x).
LU_FILL_C_SCALAR, LU_FILL_C_VECTOR, LU_FILL_THIN = 1.8, 1.25, 0.65
# set per field solve by the study (like METHOD): the geometry is thinner than the mesh size
THIN_HINT = False


def lu_fill_c(n: int, nnz: int) -> float:
    c = LU_FILL_C_SCALAR if nnz < 25 * max(n, 1) else LU_FILL_C_VECTOR
    return c * (LU_FILL_THIN if THIN_HINT else 1.0)


def est_direct(n: int, nnz: int) -> float:
    return LU_BYTES_PER_NZ * lu_fill_c(n, nnz) * float(n) ** LU_FILL_P + A_BYTES_PER_NZ * nnz


def est_amg(n: int, nnz: int) -> float:
    return AMG_BYTES_PER_NZ * nnz + 64.0 * n


class _CGStop(Exception):
    def __init__(self, why: str, x):
        super().__init__(why)
        self.why, self.x = why, x


def _cg_watch(history, accept_abs: float | None = None):
    """A per-iteration callback for CG; history() returns every residual so far (across restarts: pyamg's own CG
    resets its residuals list on each call). Raises _CGStop("converged" | "diverging" | "stalled"). "converged"
    once the residual is at accept_abs: after a restart CG otherwise kept iterating toward its own preconditioned
    tolerance with the answer already accepted, until the stall rule cut it and called it stalled (trial2's cuff,
    2026-12-08: 1626 iterations, 6.9e-8, "stalled"; 1288 were enough)."""
    def watch(xk):
        res = history()
        if accept_abs is not None and res and res[-1] <= accept_abs:
            raise _CGStop("converged", np.array(xk, copy=True))
        if len(res) < 3:
            return
        if not np.isfinite(res[-1]) or res[-1] > ITER_DIVERGE * res[0]:
            raise _CGStop("diverging", np.array(xk, copy=True))
        if len(res) > ITER_STALL_WINDOW and res[-1] * ITER_STALL_GAIN > max(res[-ITER_STALL_WINDOW:]):
            raise _CGStop("stalled", np.array(xk, copy=True))
    return watch


def _trend(res: list, bn: float, rel: float, stop: str) -> dict:
    """What one iterative solve did, for results and calibration: iterations, its peak and final residual
    (relative to the right-hand side) and why it stopped."""
    r = [v / bn for v in res] if bn else []
    return {"iterations": len(res), "start": float(r[0]) if r else None, "peak": float(max(r)) if r else None,
            "final": float(rel), "stop": stop}


def _trend_text(t: dict) -> str:
    if t["stop"] == "diverging":
        return (f"diverging: the residual rose to {t['peak']:.3g}, {t['peak'] / max(t['start'] or 1, 1e-300):.3g}x its "
                f"start, by iteration {t['iterations']}")
    if t["stop"] == "stalled":
        return (f"stalled: the residual stayed at {t['final']:.2e} without falling {ITER_STALL_GAIN:g}x in "
                f"{ITER_STALL_WINDOW} iterations (iteration {t['iterations']})")
    if t["stop"] == "cap":
        return (f"stopped at the {ITER_MAX}-iteration ceiling while still converging (residual {t['final']:.2e}, "
                f"down from a peak of {t['peak']:.3g})")
    return f"relative residual {t['final']:.2e} after {t['iterations']} iterations"


@dataclass
class SolveLog:
    """What the linear solves of one PDE did (reported in results.resources)."""
    method: str = ""
    dofs: int = 0
    nnz: int = 0
    iterations: list = field(default_factory=list)
    tol: float | None = None
    estimate: float = 0.0
    residuals: list = field(default_factory=list)  # final relative residual of each iterative solve
    accept: float | None = None                      # the relative residual accepted as converged
    checks: list = field(default_factory=list)       # badly conditioned solves re-solved directly
    # per solve (target, accepted): plasticity's inexact Newton gives every inner solve its own tolerance
    per_solve: list = field(default_factory=list)
    direct_fill: dict | None = None                  # a stalled solve's direct fallback: measured L+U fill
    memory_gate: dict | None = None                  # the iterative path ran under the memory cap (r93)
    trends: list = field(default_factory=list)       # per iterative solve: iterations, start, peak, final, stop

    def as_dict(self) -> dict:
        d = {"method": self.method, "dofs": self.dofs, "estimate_bytes": int(self.estimate)}
        if self.tol is not None:
            # the tolerance actually ACCEPTED, and the target CG was asked for (trial2: "tol 1e-10" was shown
            # for a solve accepted at 5e-8)
            d["tol"] = self.accept if self.accept is not None else self.tol
            d["tol_target"] = self.tol
            if self.per_solve and self.residuals and len(self.per_solve) == len(self.residuals):
                # inexact Newton: each inner solve had its own tolerance. tol is the loosest ACCEPTED one and
                # tol_target the loosest asked, so final_residual_max <= tol holds as on the elastic path;
                # worst_residual_over_tol (<= 1) says each solve met its own (t2-struct, 2026-11-26: the old
                # fields mixed the first solve's target, the last one's acceptance and the worst residual)
                d["tol"] = float(max(a_ for _t, a_ in self.per_solve))
                d["tol_target"] = float(max(t_ for t_, _a in self.per_solve))
                d["worst_residual_over_tol"] = float(max(r_ / a_ for r_, (_t, a_) in zip(self.residuals, self.per_solve)))
                d["inexact_newton"] = True
            if self.iterations:  # absent where a path does not count them (plasticity's CG): never a false 0
                d["max_iterations"] = max(self.iterations)
            if self.checks:
                d["direct_checks"] = self.checks
            if self.direct_fill:
                d["direct_fill"] = self.direct_fill
            if self.residuals:
                # what was reached, not only what was asked (trial2: "tol 1e-10" was reported for a solve that
                # stopped at the 500-iteration cap, its residual unrecorded)
                d["final_residual_max"] = float(max(self.residuals))
            if self.trends:
                # every solve, not only failures (manager-18: ETA and calibration need the iteration counts):
                # the longest solve's trend, and the total
                d["iteration_trend"] = max(self.trends, key=lambda t: t["iterations"])
                d["iterations_total"] = int(sum(t["iterations"] for t in self.trends))
        if self.memory_gate:
            d["solver_memory_gate"] = self.memory_gate
        return d


# The study's solver.method for the solve running in this process: "auto" | "direct" | "iterative".
# StudyRun.solve sets and resets it; ANVIL_SOLVER (direct | amg) still forces one for tests and benchmarks.
METHOD = "auto"
METHODS = ("auto", "direct", "iterative")


SOFT_MODE_RQ = 1e-4  # Rayleigh quotient b'Ab / b'Db of a near-null mode below which it gets the exact correction.
# Measured 2026-11-26: a slab's rigid modes on a soft (Robin) support 1.1e-6..7.4e-6 (elastic and topology); with a
# fixed support 8.7e-4..1.9e-2; shrink-fit's two coupled parts 5.5e-4..0.69. More than an order on either side.


def amg_cg(A, ml, B, b, x0, tol: float, maxiter: int, residuals: list, callback=None):
    """CG preconditioned by the AMG V-cycle with an exact correction on the near-null space B (the rigid-body
    modes), in the symmetric balancing form z = Q r + (I - Q A) M (I - A Q) r, Q = B (B'AB)^-1 B'.
    Why: a body held only by soft (Robin) supports has six rigid-body modes about 1e-9 of the material stiffness
    (|A b| / (|A| |b|) 4e-9 on a slab). SA with those modes in B is a positive preconditioner, but the V-cycle does
    not resolve them exactly and CG lost them: elastic slab 1501 iterations stuck at 3.7e-1, topology 5.4e7x its
    start (trial2's cuff: 8.6e11). With the correction: 198 and 184 iterations. A fixed support is unchanged
    (186 -> 185). A B = A B is kept, so the correction costs no extra sparse product."""
    import scipy.sparse.linalg as sla

    if B is None or B.shape[1] == 0:
        return ml.solve(b, x0=x0, tol=tol, accel="cg", maxiter=maxiter, residuals=residuals, callback=callback)
    # only the SOFT modes get the exact correction: Rayleigh quotient b'Ab / b'Db (D = diag A, scale-free) under
    # SOFT_MODE_RQ. Correcting every given mode broke a case that worked: shrink-fit's two coupled parts (per-part
    # modes, not soft) went from 7.8e-11 to a 1.1e-3 stall. Without soft modes this is main's path exactly
    AB = np.asarray(A @ B)
    dg = np.asarray(A.diagonal()).ravel()
    rq = np.einsum("ij,ij->j", B, AB) / np.maximum(np.einsum("ij,i,ij->j", B, dg, B), 1e-300)
    soft = rq < SOFT_MODE_RQ
    if not soft.any():
        return ml.solve(b, x0=x0, tol=tol, accel="cg", maxiter=maxiter, residuals=residuals, callback=callback)
    B, AB = np.ascontiguousarray(B[:, soft]), np.ascontiguousarray(AB[:, soft])
    G = B.T @ AB
    try:
        Gi = np.linalg.inv(G)
    except np.linalg.LinAlgError:
        return ml.solve(b, x0=x0, tol=tol, accel="cg", maxiter=maxiter, residuals=residuals, callback=callback)
    M = ml.aspreconditioner(cycle="V")

    def mv(r):
        r = np.asarray(r).ravel()
        c = Gi @ (B.T @ r)
        z1 = M.matvec(r - AB @ c)
        return B @ c + z1 - B @ (Gi @ (AB.T @ z1))

    Mop = sla.LinearOperator(A.shape, matvec=mv, dtype=A.dtype)
    bn = float(np.linalg.norm(b))
    residuals.append(float(np.linalg.norm(b - A @ x0)) if x0 is not None else bn)

    def cb(xk):
        # the TRUE residual, one sparse product per iteration: the history the callers' guards read
        residuals.append(float(np.linalg.norm(b - A @ xk)))
        if callback is not None:
            callback(xk)

    # scipy's CG, not pyamg.krylov.cg: with this same preconditioner on the soft-support slab, scipy converged in
    # 182 iterations (1.2e-8) and pyamg's cg reached 9.7e-3 after 1501 (pyamg 5.4.1, 2026-11-26)
    x, _info = sla.cg(A, b, x0=x0, rtol=tol, atol=0.0, maxiter=maxiter, M=Mop, callback=cb)
    return x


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
        # the iterative path gets the r92 rule too: within TRY_GATE_RATIO of what is left and inside a solve child
        # (RLIMIT_AS), it runs under the memory cap; an overrun is a clean "hit the memory cap" in the child
        # (trial2's cuff at 5 mm: 1.09 GiB iterative against 0.84 left, refused although r92 meant it to run)
        self.under_cap = bool(not cplx and avail < ea <= TRY_GATE_RATIO * avail and _rlimited())
        if (ea > avail and not self.under_cap) or cplx:
            raise StudyError(_budget_message(n, ed, ea, avail, mesh_h) +
                             ("; complex problems need the direct solver" if cplx else ""), "budget")
        import pyamg

        self.kind = "amg"
        if self.under_cap:
            log.memory_gate = {"estimate_bytes": int(ea), "left_bytes": int(avail), "decision": "run under the memory cap"}
        sym = abs(A - A.T).max() <= 1e-10 * abs(A).max()
        self.accel = "cg" if sym else "gmres"
        log.method = f"pyamg smoothed aggregation + {self.accel.upper()}"
        log.tol = ITER_TOL
        log.estimate = max(log.estimate, ea)
        B = None
        if near_null is not None and near_null.shape[0] == n:
            B = near_null
        self.ml = pyamg.smoothed_aggregation_solver(A, B=B, symmetry="symmetric" if sym else "nonsymmetric")
        self.B = B if sym else None  # the exact near-null correction (amg_cg) is for the symmetric CG path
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
        stop, restarts = "converged", 0
        if self.accel == "cg":
            # up to ITER_MAX, stopped early when diverging or stalled (_cg_watch). CG measures its tolerance in
            # the preconditioned norm, so it can end with the TRUE residual just above ITER_ACCEPT (the cuff:
            # 1.18e-7 at 1288): it then restarts from where it stopped, within the same ceiling
            x = self.x0
            part: list = []
            restarts = 0
            # only the restarts stop at the acceptance: the first pass keeps CG's own, tighter tolerance (1e-10),
            # which most solves reach (the suite's residuals, and the direct comparisons, are measured on it)
            watch = _cg_watch(lambda: res + part)
            while True:
                part = []
                try:
                    x = amg_cg(self.A, self.ml, getattr(self, "B", None), b, x, ITER_TOL, ITER_MAX - len(res), part,
                               callback=watch)
                except _CGStop as st:
                    x, stop = st.x, st.why
                    res += part
                    break
                res += part
                if len(res) >= ITER_MAX:
                    stop = "cap"
                    break
                if float(np.linalg.norm(b - self.A @ x)) / bn <= ITER_ACCEPT or restarts >= 3:
                    break  # converged, or restarts that do not get there: the acceptance check below reports it
                restarts += 1
                watch = _cg_watch(lambda: res + part, ITER_ACCEPT * bn)
        else:
            x = self.ml.solve(b, x0=self.x0, tol=ITER_TOL, accel=self.accel, maxiter=500, residuals=res)
        rel = float(np.linalg.norm(b - self.A @ x)) / bn
        if stop == "stalled" and rel <= ITER_ACCEPT:
            stop = "converged"  # the answer is accepted: a stall below the acceptance is not a failure
        if stop == "converged" and rel > ITER_ACCEPT and len(res) >= (ITER_MAX if self.accel == "cg" else 500):
            stop = "cap"
        trend = _trend(res, bn, rel, stop)
        if self.accel == "cg" and restarts:
            trend["restarts"] = restarts
        self.log.trends.append(trend)
        self.log.iterations.append(len(res))
        self.log.residuals.append(rel)
        audit = os.environ.get("ANVIL_RESIDUAL_AUDIT")
        if audit and rel > ITER_TOL:
            _audit_solve(audit, self, b, x, rel, len(res))
        self.log.accept = ITER_ACCEPT
        if not np.isfinite(rel) or rel > ITER_ACCEPT:
            stalled = f"{_trend_text(trend)}, method {self.log.method}"
            # exo-trial M27: a small elastic plate stalled at 3.39e-06; under "auto", solve it directly when
            # the factorisation fits the memory budget (direct_max is a speed preference, not a limit)
            freed = 0
            if self.method_asked == "auto":
                # the headroom is measured with the AMG hierarchy and CG's vectors released: the direct solve
                # replaces them (manager-18 / trial2's C40, 2026-11-26: refused at 1.23 GiB left for a 2.02 GiB
                # factorisation while AMG still held its share of the 3 GiB cap)
                held = rss()
                self.ml, x, res = None, None, None
                import gc
                gc.collect()
                freed = max(0, held - rss())
                left = budget() - used()
                # beyond the estimate, but within TRY_DIRECT_RATIO of what is left and under the child's
                # RLIMIT_AS: try it. est_direct ran 3.8x high on a topology verification (2.60 GiB estimated,
                # 0.69 GiB real fill) and refused work that fitted. An overrun fails inside the child as a
                # MemoryError (SuperLU raises it cleanly; RLIMIT_AS = start VSZ + budget, budget <= the cgroup's
                # room), never as a cgroup OOM kill. Never in-process, where there is no RLIMIT_AS.
                trial = self.ed > left and self.ed <= TRY_DIRECT_RATIO * left and _rlimited()
                if self.ed <= left or trial:
                    try:
                        self.lu = sla.splu(self.A.tocsc())
                    except MemoryError:
                        g = 2 ** 30
                        raise StudyError(f"iterative solve did not converge ({stalled}); a direct solve was tried "
                                         f"beyond its estimate (~{self.ed / g:.2f} GiB, {max(left, 0) / g:.2f} GiB "
                                         "left) and hit the memory cap: coarsen mesh_size", "budget") from None
                    self.kind = "direct"
                    # SuperLU's own count: lu.L / lu.U would build both factors as new matrices, a full extra
                    # copy of the factorisation (it pushed a tried-beyond-estimate solve over its limit)
                    fill = int(self.lu.nnz)
                    self.log.direct_fill = {"lu_nnz": fill, "lu_bytes": fill * 12, "estimate_bytes": int(self.ed),
                                            "tried_beyond_estimate": bool(trial)}
                    self.log.method = (f"direct (SuperLU) after the iterative solve stalled ({stalled})"
                                       + (f"; tried beyond its estimate ({self.ed / 2 ** 30:.2f} GiB with "
                                          f"{left / 2 ** 30:.2f} left), measured fill {fill * 12 / 2 ** 30:.2f} GiB"
                                          if trial else ""))
                    return self.lu.solve(b)
            g = 2 ** 30
            raise StudyError(f"iterative solve did not converge ({stalled})"
                             + ("" if self.method_asked == "iterative" else
                                f"; a direct solve needs ~{self.ed / g:.2f} GiB, over the "
                                f"{max(budget() - used(), 0) / g:.2f} GiB left ({budget_text()}; this solve holds "
                                f"{used() / g:.2f} GiB for its mesh, matrices and fields"
                                + (f", after releasing {freed / g:.2f} GiB of AMG" if freed else "")
                                + "): coarsen mesh_size"),
                             "solver")
        if len(res) >= CHECK_ITERS and self.ed <= budget() - used():
            # converged, but only after many iterations: a badly conditioned system, where a small residual
            # need not mean a small error. Where the direct solve fits, use it and record the difference
            # (trial2's lock: 501 iterations, 5.0e-8, identical to direct to 4 decimals)
            if getattr(self, "lu", None) is None:
                self.lu = sla.splu(self.A.tocsc())
            xd = self.lu.solve(b)
            dn = float(np.abs(xd).max()) or 1.0
            self.log.checks.append({"iterations": len(res), "residual": rel,
                                    "max_rel_difference": float(np.abs(x - xd).max() / dn)})
            x = xd
        elif len(res) >= CHECK_ITERS:
            self.log.checks.append({"iterations": len(res), "residual": rel,
                                    "max_rel_difference": None,
                                    "note": "not checked: the direct solve does not fit the memory budget"})
        self.x0 = x  # warm start for the next time step
        return x


def _audit_solve(path, fac, b, x, rel, its):
    """Measurement only (ANVIL_RESIDUAL_AUDIT=<jsonl>, never set in use): an iterative solve that ended above
    ITER_TOL, re-solved directly where that fits in memory now, and the solution's relative error against
    the direct answer recorded. manager-18 (2026-11-26): is the 1e-7 acceptance ever harmful?"""
    import json as _json
    import time as _time

    rec = {"n": int(fac.n), "nnz": int(fac.A.nnz), "iterations": int(its), "residual": rel,
           "method": fac.log.method, "test": os.environ.get("PYTEST_CURRENT_TEST", "").split(" ")[0]}
    try:
        if fac.ed > max(budget() - used(), 0):
            rec["direct"] = "skipped: over the memory budget"
        else:
            t0 = _time.time()
            xd = sla.splu(fac.A.tocsc()).solve(b)
            rec["direct_s"] = round(_time.time() - t0, 2)
            dn = float(np.linalg.norm(xd))
            rec["x_rel_err"] = float(np.linalg.norm(x - xd)) / dn if dn else 0.0
            rec["x_max_rel_err"] = float(np.abs(x - xd).max() / max(float(np.abs(xd).max()), 1e-300))
    except MemoryError:
        rec["direct"] = "skipped: out of memory"
    with open(path, "a") as f:
        f.write(_json.dumps(rec) + "\n")


def _budget_message(n, ed, ea, avail, h) -> str:
    gib = 2 ** 30
    msg = (f"this solve needs about {ed / gib:.2f} GiB direct or {ea / gib:.2f} GiB iterative "
           f"({n} unknowns), over the {max(avail, 0) / gib:.2f} GiB left in the memory {budget_text()}")
    if h:
        # AMG memory ~ linear in unknowns ~ h^-3
        h_fit = h * (ea / max(avail, 0.05 * budget(), 1.0)) ** (1 / 3) * 1.05
        msg += f"; a mesh_size of {h_fit * 1000:.3g} mm or coarser would fit"
    return msg


def solve(A, b, log: SolveLog, mesh_h: float | None = None, near_null=None) -> np.ndarray:
    return Factor(A, log, mesh_h, near_null).solve(b)
