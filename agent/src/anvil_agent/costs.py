"""Costs for `anvil bom`: priced bought parts and stock, totals per currency, the budget.

trial2 (t2-act, 2026-11-26): purchased items had no price, so the BOM could not be
held against the workshop budget. Contract r81 (CR-ba-prices) gives bought parts and
stock an optional price {amount, currency, per, pack_qty?, breaks?, source, as_of};
the engine validates it, this module only does arithmetic on it.

Scope, stated in every report: a manufactured part costs its MATERIAL only (the
part's mass at the stock's per-kg price, or one piece of priced stock), not the
stock used (offcuts) and not machine time, which nothing estimates yet. Currencies
are never converted unless the caller gives a rate with its date.
"""

from __future__ import annotations

import math
import re
from typing import Any

SCOPE = ("material in the part only (not the stock used); machine time not costed")
_RATE = re.compile(r"^([A-Z]{3}):([A-Z]{3})=([0-9.]+)@(\d{4}-\d{2}-\d{2})$")


class CostError(ValueError):
    pass


def parse_rate(text: str) -> dict[str, Any]:
    """'USD:EUR=0.92@2026-11-26' -> {from, to, rate, as_of}."""
    m = _RATE.match(text.strip())
    if not m:
        raise CostError(f"--rate {text!r}: write FROM:TO=RATE@YYYY-MM-DD, e.g. "
                        "USD:EUR=0.92@2026-11-26 (a rate is used only with its date)")
    return {"from": m.group(1), "to": m.group(2), "rate": float(m.group(3)), "as_of": m.group(4)}


def money(v: Any, default: str | None) -> tuple[float, str | None] | None:
    """A budget: a number (in the profile currency), '300 EUR' or {amount, currency}."""
    if v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v), default
    if isinstance(v, dict):
        return float(v["amount"]), v.get("currency") or default
    m = re.match(r"^\s*([0-9.]+)\s*([A-Za-z]{3})?\s*$", str(v))
    if not m:
        return None
    return float(m.group(1)), (m.group(2) or default or "").upper() or None


def unit_amount(price: dict[str, Any], qty: float) -> float:
    """The per-unit amount for this quantity: the largest break whose min_qty <= qty."""
    amount = float(price["amount"])
    for b in sorted(price.get("breaks") or [], key=lambda b: b.get("min_qty", 0)):
        if qty >= float(b.get("min_qty", 0)):
            amount = float(b["amount"])
    return amount


def bought_cost(price: dict[str, Any], qty: float) -> tuple[float, str]:
    per = price.get("per", "each")
    if per == "pack":
        pack = float(price.get("pack_qty") or 1)
        packs = math.ceil(qty / pack) if qty > 0 else 0
        return packs * unit_amount(price, packs), f"{packs} pack(s) of {pack:g}"
    if per in ("each", "piece"):
        return qty * unit_amount(price, qty), f"{qty:g} x {unit_amount(price, qty):g}"
    if per in ("kg", "m"):  # bulk: filament, wire; qty is in that unit (anvil-f8, r81)
        return qty * unit_amount(price, qty), f"{qty:g} {per} x {unit_amount(price, qty):g}"
    raise CostError(f"a bought part priced per {per!r}: each, pack, kg or m")


def material_cost(price: dict[str, Any], mass_kg: float | None,
                  long_mm: float | None) -> tuple[float, str] | None:
    per = price.get("per", "each")
    if per == "kg" and mass_kg is not None:
        return float(mass_kg) * float(price["amount"]), f"{float(mass_kg):.3g} kg in the part"
    if per == "m" and long_mm is not None:
        return long_mm / 1000 * float(price["amount"]), f"{long_mm:g} mm of bar"
    if per in ("piece", "each"):
        return float(price["amount"]), "one piece of the stock"
    return None


def source_label(src: Any) -> str:
    """A source is a URL, or text like "receipt, local shop" (a quote has no page)."""
    s = str(src or "")
    return s if s.startswith(("http://", "https://")) else f"{s} (not a web page)"


def _sum(lines: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    by: dict[str, dict[str, float]] = {}
    for c in lines:
        t = by.setdefault(c["currency"], {"total": 0.0, "to_spend": 0.0})
        t["total"] += c["amount"]
        t["to_spend"] += c["to_spend"]
    return {k: {n: round(v, 2) for n, v in t.items()} for k, t in by.items()}


def _compare(by: dict[str, dict[str, float]], budget: tuple[float, str | None] | None,
             rates: list[dict[str, Any]] | None, unpriced: bool) -> dict[str, Any] | None:
    """r81's rules: compared only if something is priced and every line is in the budget's
    currency or converted with a dated rate."""
    if budget is None:
        return None
    b_amount, b_cur = budget
    if not by:
        return {"amount": b_amount, "currency": b_cur, "compared": False,
                "why": "nothing is priced yet: add prices to bought parts and stock"}
    used = {r["from"]: r for r in rates or [] if r["to"] == b_cur}
    spend = 0.0
    missing: list[str] = []  # currencies with no rate to the budget's
    for cur, t in by.items():
        if cur == b_cur:
            spend += t["to_spend"]
        elif cur in used:
            spend += t["to_spend"] * used[cur]["rate"]
        else:
            missing.append(cur)
    if missing:
        return {"amount": b_amount, "currency": b_cur, "compared": False,
                "why": f"lines in {', '.join(missing)} and no rate to {b_cur}: give "
                       f"--rate {missing[0]}:{b_cur}=RATE@DATE"}
    left = b_amount - spend
    return {"amount": b_amount, "currency": b_cur, "compared": True,
            "to_spend": round(spend, 2), "left": round(left, 2),
            "verdict": ("under" if left >= 0 else "over") +
                       (" (at most: some lines are unpriced)" if unpriced else ""),
            "rates": [used[c] for c in by if c in used]}


def _convert(by: dict[str, dict[str, float]], target: str | None,
             rates: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """A per-currency sum in one currency, when every currency is that one or has a dated rate
    to it (trial2: group and option subtotals stayed per currency under --rate). None when
    nothing needs converting or something cannot be."""
    if not target or not by or set(by) == {target}:
        return None
    used = {r["from"]: r for r in rates or [] if r["to"] == target}
    if any(cur != target and cur not in used for cur in by):
        return None
    f = {cur: 1.0 if cur == target else used[cur]["rate"] for cur in by}
    return {"currency": target,
            "total": round(sum(t["total"] * f[c] for c, t in by.items()), 2),
            "to_spend": round(sum(t["to_spend"] * f[c] for c, t in by.items()), 2)}


def _in(line: dict[str, Any], option: str | None) -> bool:
    """A line with no options is common to every option."""
    return option is None or not line.get("options") or option in line["options"]


def totals(rep: dict[str, Any], profile: dict[str, Any] | None,
           rates: list[dict[str, Any]] | None = None, *,
           project_bom: dict[str, Any] | None = None,
           part_tags: dict[str, dict[str, Any]] | None = None,
           option: str | None = None) -> dict[str, Any]:
    """Cost every priced line of a bom.match report, in place, and total it.

    r83: the project's `bom` block (project.get document.bom) gives the budget (over the
    workshop's), groups with budgets and declared options; part tags come from project.get's
    parts[].bom, purchased tags are on the items. `option` keeps the common lines and that
    option's; without it, each declared option is totalled side by side.
    """
    profile = profile or {}
    pbom = project_bom or {}
    declared = pbom.get("options") or {}
    if option is not None and option not in declared:
        raise CostError(f"--option {option!r}: this project declares "
                        f"{', '.join(sorted(declared)) or 'no options'} (project.set_bom)")
    lines: list[dict[str, Any]] = []
    unpriced: list[dict[str, Any]] = []
    for p in rep.get("purchased") or []:
        tags = {"group": p.get("group"), "options": p.get("options")}
        price = p.get("price")
        need = float(p.get("qty") or 1)
        if not isinstance(price, dict):
            unpriced.append({"label": f"bought: {p.get('name')}", **tags})
            continue
        short = max(0.0, need - float(p.get("on_hand") or 0))
        amount, how = bought_cost(price, need)
        spend, _ = bought_cost(price, short)
        p["cost"] = {"amount": round(amount, 2), "currency": price["currency"], "how": how,
                     "to_spend": round(spend, 2), "source": source_label(price.get("source")),
                     "as_of": price.get("as_of")}
        lines.append({**p["cost"], **tags})
    for r in rep.get("parts") or []:
        tags = {k: ((part_tags or {}).get(str(r.get("part"))) or {}).get(k)
                for k in ("group", "options")}
        r.update({k: v for k, v in tags.items() if v})
        st = r.get("stock_match") or next(
            (s for s in profile.get("stock") or [] if s.get("material_id") == r.get("material")
             and isinstance(s.get("price"), dict)), None)
        price = (st or {}).get("price")
        got = material_cost(price, r.get("mass_kg"), max(r.get("stock_needed_mm") or [0]) or None) \
            if isinstance(price, dict) else None
        if got is None or not isinstance(price, dict):
            unpriced.append({"label": f"material: {r.get('part')} ({r.get('material')})", **tags})
            continue
        amount, how = got
        # Stock on hand is already paid for: it counts in the total, not in what is left to spend.
        r["cost"] = {"amount": round(amount, 2), "currency": price["currency"], "how": how,
                     "to_spend": 0.0 if r.get("stock") == "have" else round(amount, 2),
                     "source": source_label(price.get("source")), "as_of": price.get("as_of"),
                     "scope": SCOPE}
        lines.append({**r["cost"], **tags})
    sel = [c for c in lines if _in(c, option)]
    sel_unpriced = [u for u in unpriced if _in(u, option)]
    if pbom.get("budget") is not None:
        budget, budget_from = money(pbom["budget"], profile.get("currency")), "project"
    else:
        budget, budget_from = money(profile.get("budget"), profile.get("currency")), "workshop"
    target = (budget[1] if budget else None) or (rates[0]["to"] if rates else None)
    out: dict[str, Any] = {"by_currency": _sum(sel), "converted": _convert(_sum(sel), target, rates),
                           "unpriced": [u["label"] for u in sel_unpriced], "scope": SCOPE,
                           "at_least": bool(sel_unpriced), "option": option,
                           "budget_from": budget_from if budget is not None else None,
                           "budget": _compare(_sum(sel), budget, rates, bool(sel_unpriced))}
    groups = pbom.get("groups") or {}
    if groups:
        out["groups"] = {}
        for gid in [*groups, None]:
            g_lines = [c for c in sel if c.get("group") == gid]
            g_unp = [u for u in sel_unpriced if u.get("group") == gid]
            if gid is None and not g_lines and not g_unp:
                continue
            g = groups.get(gid) or {}
            g_budget = money(g["budget"], profile.get("currency")) if g.get("budget") else None
            g_cmp = _compare(_sum(g_lines), g_budget, rates, bool(g_unp))
            if g_cmp and declared and option is None and any(
                    x.get("options") for x in g_lines + g_unp):
                g_cmp = {**{k: g_cmp[k] for k in ("amount", "currency")}, "compared": False,
                         "why": "it holds lines of different options: use --option ID"}
            out["groups"][gid or "(no group)"] = {
                "label": g.get("label"), "by_currency": _sum(g_lines),
                "converted": _convert(_sum(g_lines), target, rates),
                "at_least": bool(g_unp), "budget": g_cmp}
    if declared and option is None:
        # Options are alternatives: every option's lines added together is no real design,
        # so that sum is labelled as such and only each option is held against the budget.
        out["every_option_together"] = True
        out["budget"] = None
        out["options"] = {}
        common = [c for c in lines if not c.get("options")]
        out["common"] = {"by_currency": _sum(common),
                         "converted": _convert(_sum(common), target, rates)}
        for oid, o in declared.items():
            o_lines = [c for c in lines if _in(c, oid)]
            o_unp = [u for u in unpriced if _in(u, oid)]
            out["options"][oid] = {"label": (o or {}).get("label"),
                                   "by_currency": _sum(o_lines), "at_least": bool(o_unp),
                                   "converted": _convert(_sum(o_lines), target, rates),
                                   "budget": _compare(_sum(o_lines), budget, rates, bool(o_unp))}
    return out
