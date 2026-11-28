"""¿Compensa cambiar de moneda? Costo de ida y vuelta, días para recuperarlo y
cuándo volverá a hacer falta la plata. Es una estimación: supone precios y
rendimiento constantes."""

import math
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Sequence

from .money import DECIMALS
from .port import Obligation


@dataclass(frozen=True)
class Need:
    label: str
    days: int
    shortfall: Decimal


@dataclass(frozen=True)
class BreakEven:
    round_trip_cost_pct: Decimal
    days_to_recover: int | None  # None: con estos rendimientos no se recupera
    need: Need | None
    net_at_need: Decimal | None  # en la moneda de origen; negativo = pierdes


def find_need(
    available: Decimal,
    obligations: Sequence[Obligation],
    today: date,
    within_days: int | None = None,
) -> Need | None:
    """Primer pago que `available` ya no alcanza a cubrir, en orden de vencimiento."""
    committed = Decimal(0)
    for item in sorted(obligations, key=lambda o: o.due):
        days = (item.due - today).days
        if within_days is not None and days > within_days:
            break
        committed += item.amount
        if committed > available:
            return Need(item.label, max(days, 0), committed - available)
    return None


def analyze(
    amount: Decimal,
    currency: str,
    rate_there: Decimal,
    rate_back: Decimal,
    apy_from: Decimal,
    apy_to: Decimal,
    need: Need | None,
) -> BreakEven:
    factor = float(rate_there * rate_back)
    cost = Decimal(f"{(1 - factor) * 100:.2f}")
    days = None
    if apy_to > apy_from and factor > 0:
        growth = math.log((1 + float(apy_to)) / (1 + float(apy_from)))
        days = max(round(math.log(1 / factor) / growth * 365), 0)
    net = None
    if need is not None:
        years = need.days / 365
        moved = factor * (1 + float(apy_to)) ** years
        stayed = (1 + float(apy_from)) ** years
        net = Decimal(f"{float(amount) * (moved - stayed):.{DECIMALS[currency]}f}")
    return BreakEven(cost, days, need, net)
