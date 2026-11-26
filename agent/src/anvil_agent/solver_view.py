"""One convergence line per equation for a study result (engine 05d8d9a's solver fields).

trial2 (2026-11-26): a result said "tol 1e-10" for a solve that stopped at its iteration cap.
The engine now reports, per equation in resources.per_equation: the method, the ACCEPTED
tolerance (tol), the target (tol_target), the iterations, the worst final residual reached,
and direct checks (a badly conditioned solve re-solved directly, or why not); a plasticity
result adds result.plasticity (Newton per increment, the inner CG). These lines say that in
words for `anvil study result` and for Ask; the fields themselves stay in the JSON.
"""

from __future__ import annotations

from typing import Any


def _g(x: Any) -> str:
    return f"{x:.1e}" if isinstance(x, (int, float)) else "?"


def lines(result: dict[str, Any]) -> list[str]:
    out = []
    for eq in ((result.get("resources") or {}).get("per_equation") or []):
        if not isinstance(eq, dict):
            continue
        name, method = eq.get("equation", "?"), eq.get("method", "?")
        if eq.get("tol") is None:
            out.append(f"{name}: {method}")
            continue
        # max_iterations is absent where a path does not count them (engine 73003cf: never a false 0)
        its = f", {eq['max_iterations']} iterations" if eq.get("max_iterations") is not None else ""
        line = (f"{name}: {method}{its}, final residual {_g(eq.get('final_residual_max'))} "
                f"(accepted below {_g(eq.get('tol'))}, target {_g(eq.get('tol_target'))})")
        ratio = eq.get("worst_residual_over_tol")
        if eq.get("inexact_newton") and isinstance(ratio, (int, float)):
            # inexact Newton: every inner solve had its own tolerance (73003cf)
            line += (f"; inexact Newton: each inner solve met its own tolerance (worst at {ratio:.2f} "
                     "of it)" if ratio <= 1 else
                     f"; inexact Newton: AN INNER SOLVE MISSED ITS TOLERANCE ({ratio:.2f} times it)")
        for c in eq.get("direct_checks") or []:
            if c.get("max_rel_difference") is None:
                line += f"; NOT VERIFIED after {c.get('iterations')} iterations ({c.get('note', 'no direct check')})"
            else:
                line += (f"; checked directly after {c.get('iterations')} iterations: answers differ "
                         f"by {_g(c.get('max_rel_difference'))} at most")
        out.append(line)
    p = result.get("plasticity")
    if isinstance(p, dict):
        res = [r for r in p.get("newton_final_residual") or [] if isinstance(r, (int, float))]
        cg = p.get("inner_cg") or {}
        its = [n for n in p.get("newton_iterations") or [] if isinstance(n, (int, float))]
        newton = (f", Newton {min(its)}-{max(its)} iterations per increment" if its and min(its) != max(its)
                  else f", Newton {its[0]} iterations per increment" if its else "")
        out.append(f"plasticity: {p.get('increments', '?')} increments{newton}, Newton residual at "
                   f"most {_g(max(res) if res else None)} (tol {_g(p.get('newton_tol'))}), inner CG "
                   f"worst {_g(cg.get('worst_residual'))} (accepted below "
                   f"{_g(cg.get('accepted_below'))})")
    return out
