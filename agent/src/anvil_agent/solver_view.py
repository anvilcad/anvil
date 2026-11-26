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


def _gated(line: str, eq: dict[str, Any], peak: Any = None) -> str:
    """r92/r93: a solve whose estimate was over its budget (within 1.5x) ran under the memory cap
    instead of being refused. Two records say so: memory_gate (the post-mesh gate: estimate vs
    budget_bytes, engine 62943fa) and solver_memory_gate (the iterative path: estimate vs
    left_bytes, engine 71640ef). Say so with the study's peak, so an answer from a near-limit solve
    is not read as a comfortable one; a plain "run" adds nothing."""
    gib = 2 ** 30
    def num(v: Any) -> str:
        return f"{v / gib:.2f} GiB" if isinstance(v, (int, float)) else "?"
    notes = []
    for key, room, word in (("memory_gate", "budget_bytes", "budget"),
                            ("solver_memory_gate", "left_bytes", "left")):
        g = eq.get(key) or {}
        if g.get("decision") == "run under the memory cap":
            notes.append(f"estimate {num(g.get('estimate_bytes'))} over the {num(g.get(room))} {word}")
    if not notes:
        return line
    # peak_rss is the study's (resources.peak_rss), not this equation's own (r92 text, 4d5be87)
    return (line + "; ran under the memory cap (" + "; ".join(notes)
            + (f", study peak {num(peak)}" if isinstance(peak, (int, float)) else "") + ")")


def lines(result: dict[str, Any]) -> list[str]:
    out = []
    peak = (result.get("resources") or {}).get("peak_rss")
    for eq in ((result.get("resources") or {}).get("per_equation") or []):
        if not isinstance(eq, dict):
            continue
        name, method = eq.get("equation", "?"), eq.get("method", "?")
        if eq.get("tol") is None:
            out.append(_gated(f"{name}: {method}", eq, peak))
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
        out.append(_gated(line, eq, peak))
    # result.plasticity is a LIST, one report per equation (anvil-19 on 3db2f80); a dict is read too.
    # The inner CG's own figures are not printed: under inexact Newton its accepted_below is stale
    # (it said 1e-8 against a real 0.01); the equation's line carries worst_residual_over_tol.
    reports = result.get("plasticity")
    reports = [reports] if isinstance(reports, dict) else reports if isinstance(reports, list) else []
    for p in reports:
        if not isinstance(p, dict):
            continue
        res = [r for r in p.get("newton_final_residual") or [] if isinstance(r, (int, float))]
        nits = [n for n in p.get("newton_iterations") or [] if isinstance(n, (int, float))]
        newton = (f", Newton {min(nits)}-{max(nits)} iterations per increment" if nits and min(nits) != max(nits)
                  else f", Newton {nits[0]} iterations per increment" if nits else "")
        who = f" ({p['equation']})" if p.get("equation") else ""
        out.append(f"plasticity{who}: {p.get('increments', '?')} increments{newton}, Newton residual "
                   f"at most {_g(max(res) if res else None)} (tol {_g(p.get('newton_tol'))})")
    out += topology_lines(result)
    return out


def _mm(m: Any) -> str:
    return f"{m * 1e3:.3g} mm" if isinstance(m, (int, float)) else "?"


def _mpa(pa: Any) -> str:
    return f"{pa / 1e6:.3g} MPa" if isinstance(pa, (int, float)) else "?"


def topology_lines(result: dict[str, Any]) -> list[str]:
    """What a topology run did beyond its numbers (contract 39.1, r85/r86): floating pieces
    dropped, which surface the verification ran on, and every mass-search probe with the
    verdict the search counted. A failed mass search keeps these on its error result
    (trial2, 2026-11-26: the error said only that nothing passed)."""
    out = []
    reps = result.get("topology")
    reps = [reps] if isinstance(reps, dict) else reps if isinstance(reps, list) else []
    for t in reps:
        if not isinstance(t, dict):
            continue
        who = f"topology ({t['equation']})" if t.get("equation") else "topology"
        isl = t.get("islands") or {}
        if isl.get("dropped_pieces"):
            vol = isl.get("dropped_volume_m3")
            out.append(f"{who}: dropped {isl['dropped_pieces']} floating piece(s) touching no keep, load or "
                       f"support ({isl.get('dropped_elements', '?')} elements"
                       + (f", {vol * 1e6:.3g} cm^3" if isinstance(vol, (int, float)) else "") + ")")
        dec = (t.get("surface") or {}).get("decimation") or {}
        if dec.get("verified_on") == "undecimated":
            out.append(f"{who}: verified on the undecimated surface; the decimated one failed "
                       f"({dec.get('decimated_failed', '?')})")
        ver = t.get("verified") or {}
        if ver.get("error"):
            # r91 (cfaaab2): the error names the exact reason; when it is a memory refusal, the budget
            # it was refused against says how far off it was (a refusal once read as a meshing bug)
            budget = (ver.get("budget") or {}).get("text")
            refused = "solve refused" in ver["error"] or "memory" in ver["error"].lower()
            out.append(f"{who}: VERIFICATION DID NOT RUN: {ver['error']}"
                       + (f" ({budget})" if budget and refused else ""))
        elif ver.get("limits"):
            # the result is always re-solved on the extracted part (section 39); say so, and what it found
            lim = ver["limits"]
            each = ", ".join(f"{k} {v}" for k, v in lim.items() if k != "overall")
            out.append(f"{who}: verified on the extracted part: limits {lim.get('overall', '?')}"
                       + (f" ({each})" if each else "") + f"; von Mises {_mpa(ver.get('max_von_mises_Pa'))}, "
                       f"displacement {_mm(ver.get('max_displacement_m'))}")
        ms = t.get("mass_search") or {}
        if ms:
            vf = ms.get("volume_fraction")
            out.append(f"{who}: mass search: {ms.get('label', '')}"
                       + (f", volume fraction {vf:.3f}" if isinstance(vf, (int, float)) else ""))
            for p in ms.get("probes") or []:
                if not isinstance(p, dict):
                    continue
                pf = p.get("volume_fraction")
                pfs = f"{pf:.3f}" if isinstance(pf, (int, float)) else "?"
                out.append(f"  probe {pfs}: {p.get('counted', '?')}, {p.get('reason', '')} (von Mises "
                           f"{_mpa(p.get('max_von_mises_Pa'))}, displacement {_mm(p.get('max_displacement_m'))})")
    return out
