"""Unit parsing. Everything inside the engine is SI magnitudes; pint only at the edges."""

from __future__ import annotations

import re
from typing import Any

import pint

ureg = pint.UnitRegistry()
ureg.formatter.default_format = "~"
Q_ = ureg.Quantity

DIMENSIONLESS = ureg.get_dimensionality("")


class UnitError(ValueError):
    pass


def quantity(value: Any, params: dict[str, pint.Quantity] | None = None) -> pint.Quantity:
    """Parse '45.7 MJ/kg', {'value':..,'unit':..}, a bare number, or an expression
    over parameters such as 'nozzle_d/2 + 2 mm'."""
    if isinstance(value, pint.Quantity):
        return value
    if isinstance(value, dict):
        if "value" not in value:
            raise UnitError(f"quantity object needs 'value': {value!r}")
        return Q_(value["value"], value.get("unit", "") or "")
    if isinstance(value, (int, float)):
        return Q_(value, "")
    if not isinstance(value, str):
        raise UnitError(f"cannot read a quantity from {value!r}")
    s = value.strip()
    params = params or {}
    names = set(re.findall(r"[A-Za-z_][A-Za-z_0-9]*", s))
    used = {n: params[n] for n in names if n in params}
    try:
        if used:
            q = ureg.parse_expression(s, **used)
        else:
            q = ureg.parse_expression(s)
    except Exception as e:  # pint raises many types
        raise UnitError(f"cannot parse quantity {value!r}: {e}") from e
    if not isinstance(q, pint.Quantity):
        q = Q_(q, "")
    return q


def si(value: Any, params: dict[str, pint.Quantity] | None = None, expect: str | None = None) -> float:
    """SI magnitude of a quantity; `expect` is a unit whose dimension it must have."""
    q = quantity(value, params)
    if expect is not None and q.dimensionality != ureg.get_dimensionality(expect):
        raise UnitError(f"{value!r} has dimension {q.dimensionality}, expected {ureg.get_dimensionality(expect)}")
    return float(q.to_base_units().magnitude)


def si_unit(unit: str) -> pint.Unit:
    """The SI base unit with the same dimension as `unit` (degC -> K)."""
    return Q_(1, unit).to_base_units().units


def dim(unit: str):
    return ureg.get_dimensionality(unit or "")


def from_si(values, unit: str):
    """Convert SI magnitudes (scalar or array) to `unit`; handles offset units."""
    base = si_unit(unit)
    return Q_(values, base).to(unit).magnitude


def fmt_dim(d) -> str:
    s = str(d)
    return s if s else "dimensionless"
