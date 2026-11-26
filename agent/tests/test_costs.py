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
