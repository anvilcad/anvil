"""BOM costs (contract r81, CR-ba-prices; trial2 t2-act 2026-11-26)."""
from __future__ import annotations

import pytest

from anvil_agent.costs import SCOPE, CostError, bought_cost, parse_rate, totals

SRC = {"source": "https://shop.example/608", "as_of": "2026-11-26"}


def test_breaks_packs_and_bulk() -> None:
    each = {"amount": 1.0, "currency": "EUR", "per": "each",
            "breaks": [{"min_qty": 10, "amount": 0.8}, {"min_qty": 50, "amount": 0.5}], **SRC}
    assert bought_cost(each, 4)[0] == 4.0
    assert bought_cost(each, 10)[0] == 8.0       # the 10+ break
    assert bought_cost(each, 60)[0] == 30.0      # the 50+ break
    pack = {"amount": 3.0, "currency": "EUR", "per": "pack", "pack_qty": 10, **SRC}
    assert bought_cost(pack, 12) == (6.0, "2 pack(s) of 10")   # whole packs, rounded up
    bulk = {"amount": 22.0, "currency": "EUR", "per": "kg", **SRC}
    assert bought_cost(bulk, 0.5)[0] == 11.0     # filament by the kg: qty in kg


def _rep() -> tuple[dict, dict]:
    stock = {"material_id": "al-6061-t6", "size": "25 mm x 25 mm x 1 m", "qty": 1,
             "price": {"amount": 12.0, "currency": "EUR", "per": "kg", **SRC}}
    rep = {"parts": [{"part": "bracket", "material": "al-6061-t6", "mass_kg": 0.25,
                      "stock": "have", "stock_match": stock, "stock_needed_mm": [102, 27, 12]},
                     {"part": "cover", "material": "petg-fdm", "mass_kg": 0.05, "stock": "buy",
                      "stock_match": None, "stock_needed_mm": [60, 40, 5]}],
           "purchased": [{"name": "608 bearing", "qty": 4, "on_hand": 2,
                          "price": {"amount": 1.5, "currency": "EUR", "per": "each",
                                    "source": "receipt, local shop", "as_of": "2026-11-20"}},
                         {"name": "servo", "qty": 1, "on_hand": 0,
                          "price": {"amount": 10.0, "currency": "USD", "per": "each", **SRC}}]}
    return rep, {"budget": "50 EUR", "currency": "EUR", "stock": [stock]}


def test_totals_per_currency_scope_and_unpriced() -> None:
    rep, prof = _rep()
    c = totals(rep, prof)
    assert c["scope"] == SCOPE and "machine time not costed" in SCOPE
    # bracket: 0.25 kg x 12 = 3 EUR, stock on hand so nothing to spend;
    # bearings: 4 x 1.5 = 6 EUR, 2 still to buy = 3 EUR
    assert c["by_currency"]["EUR"] == {"total": 9.0, "to_spend": 3.0}
    assert c["by_currency"]["USD"] == {"total": 10.0, "to_spend": 10.0}
    assert c["unpriced"] == ["material: cover (petg-fdm)"] and c["at_least"]
    assert rep["purchased"][0]["cost"]["source"] == "receipt, local shop (not a web page)"
    # A USD line and no rate: never converted, so the budget is not compared.
    assert c["budget"]["compared"] is False and "--rate USD:EUR" in c["budget"]["why"]


def test_budget_with_a_dated_rate() -> None:
    rep, prof = _rep()
    c = totals(rep, prof, [parse_rate("USD:EUR=0.92@2026-11-26")])
    b = c["budget"]
    assert b["compared"] and b["to_spend"] == pytest.approx(3.0 + 9.2)
    assert b["left"] == pytest.approx(50 - 12.2) and b["verdict"].startswith("under")
    assert b["rates"] == [{"from": "USD", "to": "EUR", "rate": 0.92, "as_of": "2026-11-26"}]
    rep, prof = _rep()
    prof["budget"] = "10 EUR"
    assert totals(rep, prof, [parse_rate("USD:EUR=0.92@2026-11-26")])["budget"]["verdict"] \
        .startswith("over")


def test_a_rate_needs_its_date() -> None:
    with pytest.raises(CostError, match="only with its date"):
        parse_rate("USD:EUR=0.92")


def test_no_prices_at_all_is_not_zero() -> None:
    rep = {"parts": [], "purchased": [{"name": "m3 screw", "qty": 8, "on_hand": 0}]}
    c = totals(rep, {"budget": "20 EUR"})
    assert c["by_currency"] == {} and c["unpriced"] == ["bought: m3 screw"] and c["at_least"]
    assert c["budget"]["compared"] is False and "nothing is priced" in c["budget"]["why"]


# r83: shapes as the engine on f8/bom-groups (3dcc097) returns them: purchased items carry
# group/options inline; part tags and the bom block come from project.get's document.
P = {"source": "https://shop.example/x", "as_of": "2026-11-26"}
BOM = {"budget": "90 USD",
       "groups": {"wheels": {"budget": "40 USD", "label": "Wheel module"},
                  "frame": {"label": "Frame"}},
       "options": {"o1": {"label": "3D-printed hub"}, "o2": {"label": "Machined hub"}}}


def _tagged() -> dict:
    return {"parts": [{"part": "hub", "material": "al-6061-t6", "mass_kg": 0.03, "stock": "buy",
                       "stock_match": None, "stock_needed_mm": [42, 42, 12]}],
            "purchased": [
                {"name": "608 bearing", "qty": 4, "on_hand": 0, "group": "wheels",
                 "price": {"amount": 1.2, "currency": "USD", "per": "each", **P}},
                {"name": "PLA hub print", "qty": 0.05, "on_hand": 0, "group": "wheels",
                 "options": ["o1"], "price": {"amount": 20, "currency": "USD", "per": "kg", **P}},
                {"name": "M4 screws", "qty": 20, "on_hand": 0, "group": "frame",
                 "price": {"amount": 5, "currency": "USD", "per": "pack", "pack_qty": 50, **P}},
                {"name": "zip ties", "qty": 10, "on_hand": 0,
                 "price": {"amount": 0.05, "currency": "USD", "per": "each", **P}}]}


TAGS = {"hub": {"group": "wheels", "options": ["o2"]}}


def test_options_side_by_side_and_project_budget() -> None:
    c = totals(_tagged(), {"budget": "3000 USD"}, project_bom=BOM, part_tags=TAGS)
    assert c["budget_from"] == "project" and c["every_option_together"] and c["budget"] is None
    assert c["common"]["by_currency"]["USD"]["total"] == 10.30      # bearings, screws, ties
    o1, o2 = c["options"]["o1"], c["options"]["o2"]
    assert o1["by_currency"]["USD"]["total"] == 11.30 and not o1["at_least"]
    assert o1["budget"]["left"] == pytest.approx(78.70)            # the project's 90, not 3000
    assert o2["by_currency"]["USD"]["total"] == 10.30 and o2["at_least"]   # the hub is unpriced
    wheels = c["groups"]["wheels"]
    assert wheels["by_currency"]["USD"]["total"] == 5.80
    assert wheels["budget"]["compared"] is False and "--option" in wheels["budget"]["why"]
    assert c["groups"]["(no group)"]["by_currency"]["USD"]["total"] == 0.50


def test_one_option() -> None:
    c = totals(_tagged(), {}, project_bom=BOM, part_tags=TAGS, option="o2")
    assert c["by_currency"]["USD"]["total"] == 10.30 and c["at_least"]
    w = c["groups"]["wheels"]
    assert w["by_currency"]["USD"]["total"] == 4.80 and w["budget"]["left"] == pytest.approx(35.20)
    assert "options" not in c and c["budget"]["left"] == pytest.approx(79.70)
    with pytest.raises(CostError, match="declares o1, o2"):
        totals(_tagged(), {}, project_bom=BOM, part_tags=TAGS, option="o9")


def test_no_bom_block_is_r81_exactly() -> None:
    c = totals(_tagged(), {"budget": "50 USD"})
    assert c["budget_from"] == "workshop" and "groups" not in c and "options" not in c
    assert c["by_currency"]["USD"]["total"] == 11.30 and c["budget"]["compared"]


def test_rate_converts_group_and_option_subtotals() -> None:
    """trial2 on 4918dc8: --rate converted the budget compare but not the subtotals shown."""
    rep = _tagged()
    rep["purchased"].append({"name": "magnet", "qty": 1, "on_hand": 0, "group": "wheels",
                             "price": {"amount": 10, "currency": "EUR", "per": "each", **P}})
    c = totals(rep, {}, [parse_rate("EUR:USD=1.10@2026-11-26")], project_bom=BOM,
               part_tags=TAGS)
    w = c["groups"]["wheels"]
    assert w["by_currency"] == {"USD": {"total": 5.8, "to_spend": 5.8},
                                "EUR": {"total": 10.0, "to_spend": 10.0}}
    assert w["converted"] == {"currency": "USD", "total": 16.8, "to_spend": 16.8}  # 5.80 + 11.00
    assert c["options"]["o1"]["converted"]["total"] == pytest.approx(22.3)        # 11.30 + 11.00
    assert c["groups"]["frame"]["converted"] is None       # one currency: nothing to convert
    no_rate = totals(_tagged(), {}, project_bom=BOM, part_tags=TAGS)
    assert no_rate["groups"]["wheels"]["converted"] is None
