"""Montos exactos: todo se calcula con Decimal, nunca con float."""

import re
from decimal import ROUND_DOWN, Decimal

DECIMALS = {
    "PERt": 2, "ARGt": 2, "BRAt": 2, "COLt": 2, "MEXt": 2, "CHLt": 2, "BOLt": 2,
    "USDT": 2, "USDC": 2, "BTC": 8, "ETH": 8, "SOL": 8, "XAUT": 6,
}
SYMBOLS = {"PERt": "S/"}
MAX_AMOUNT = Decimal("1000000000000")
_AMOUNT = re.compile(r"[0-9]{1,13}(\.[0-9]{1,8})?")


class MoneyError(ValueError):
    pass


def round_down(amount: Decimal, currency: str) -> Decimal:
    return amount.quantize(Decimal(1).scaleb(-DECIMALS[currency]), rounding=ROUND_DOWN)


def parse_amount(value: object, currency: str) -> Decimal:
    """Acepta texto o Decimal. Rechaza float, negativos, cero y decimales de más."""
    if not isinstance(currency, str) or currency not in DECIMALS:
        raise MoneyError(f"Moneda desconocida: {currency!r}")
    if isinstance(value, Decimal):
        value = format(value, "f")
    if not isinstance(value, str) or not _AMOUNT.fullmatch(value):
        raise MoneyError('El monto debe ser texto con formato "123.45"')
    amount = Decimal(value)
    if amount <= 0 or amount > MAX_AMOUNT:
        raise MoneyError("El monto debe ser mayor que cero y razonable")
    if amount != round_down(amount, currency):
        raise MoneyError(f"{currency} admite como máximo {DECIMALS[currency]} decimales")
    return amount


def fmt(amount: Decimal, currency: str) -> str:
    number = f"{amount:,.{DECIMALS.get(currency, 2)}f}"
    if currency in SYMBOLS:
        return f"{SYMBOLS[currency]} {number}"
    return f"{number} {currency}"
