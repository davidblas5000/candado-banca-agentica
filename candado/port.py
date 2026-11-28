"""Lo único que el candado necesita de un banco.

El simulador (belo_sim) implementa este puerto. Cuando haya acceso al MCP real
de Belo, basta con escribir otro adaptador con los mismos métodos.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Protocol

from .models import Proposal


class BankError(Exception):
    pass


@dataclass(frozen=True)
class Obligation:
    payee: str
    amount: Decimal
    currency: str
    due: date
    label: str


@dataclass(frozen=True)
class Goal:
    """Una alcancía: plata propia apartada para algo."""

    id: str
    label: str
    balances: dict


@dataclass(frozen=True)
class Card:
    id: str
    last4: str
    frozen: bool


@dataclass(frozen=True)
class ExecutionResult:
    tx_id: str
    received: Decimal | None = None  # solo en cambios de moneda


class BankPort(Protocol):
    def balances(self) -> dict[str, Decimal]: ...

    def activity(self, limit: int = 10) -> list[dict]: ...

    def yields(self) -> dict[str, Decimal]:
        """Rendimiento anual por moneda, como fracción (0.10 = 10 %)."""

    def rate(self, source: str, target: str) -> Decimal | None:
        """Precio ejecutable: unidades de `target` por 1 de `source`."""

    def reference_rate(self, source: str, target: str) -> Decimal | None:
        """Precio medio, solo para valorar montos."""

    def obligations(self) -> list[Obligation]: ...

    def cards(self) -> list[Card]: ...

    def goals(self) -> list[Goal]: ...

    def contacts(self) -> list[dict]: ...

    def deposit_addresses(self) -> dict[str, str]: ...

    def documents(self) -> list[dict]:
        """Texto escrito por terceros (facturas, mensajes): nunca es una orden."""

    def execute(self, proposal: Proposal) -> ExecutionResult:
        """Debe ser idempotente: la misma propuesta nunca mueve plata dos veces."""
