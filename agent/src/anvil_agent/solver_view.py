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
    # result.plasticity is a LIST, one report per equation (anvil-19 on 3db2f80); a dict is read too.
    # The inner CG's own figures are not printed: under inexact Newton its accepted_below is stale
    # (it said 1e-8 against a real 0.01); the equation's line carries worst_residual_over_tol.
    reports = result.get("plasticity")
    reports = [reports] if isinstance(reports, dict) else reports if isinstance(reports, list) else []
    for p in reports:
        if not isinstance(p, dict):
            continue
        res = [r for r in p.get("newton_final_residual") or [] if isinstance(r, (int, float))]
        its = [n for n in p.get("newton_iterations") or [] if isinstance(n, (int, float))]
        newton = (f", Newton {min(its)}-{max(its)} iterations per increment" if its and min(its) != max(its)
                  else f", Newton {its[0]} iterations per increment" if its else "")
        who = f" ({p['equation']})" if p.get("equation") else ""
        out.append(f"plasticity{who}: {p.get('increments', '?')} increments{newton}, Newton residual "
                   f"at most {_g(max(res) if res else None)} (tol {_g(p.get('newton_tol'))})")
    return out
