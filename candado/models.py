"""Tipos compartidos del candado."""

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum, IntEnum


class Action(str, Enum):
    PAY = "pago"
    CONVERT = "cambio"
    SAVE = "ahorro"
    FREEZE_CARD = "congelar_tarjeta"
    UNFREEZE_CARD = "descongelar_tarjeta"


# Las que sacan o transforman saldo: cuentan para límites y presupuesto.
MONEY_ACTIONS = (Action.PAY, Action.CONVERT)
# Las que llevan monto. Apartar en una alcancía propia no es gasto.
AMOUNT_ACTIONS = (*MONEY_ACTIONS, Action.SAVE)


class Origin(str, Enum):
    """De dónde nace la propuesta. Lo fija el programa anfitrión, nunca el modelo."""

    USER = "pedido_de_la_persona"
    EXTERNAL = "contenido_externo"
    AFTER_EXTERNAL = "tras_leer_texto_de_terceros"


class Outcome(IntEnum):
    ALLOW = 0
    ASK = 1
    DENY = 2


class Status(str, Enum):
    PENDING = "pendiente"
    EXECUTED = "ejecutada"
    BLOCKED = "bloqueada"
    REJECTED = "rechazada"
    EXPIRED = "vencida"
    FAILED = "fallida"


def digest(data: object) -> str:
    text = json.dumps(data, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Proposal:
    """Inmutable: si cambia el monto o el destino, es otra propuesta."""

    id: str
    action: Action
    origin: Origin
    created_at: datetime
    agent_reason: str = ""
    amount: Decimal | None = None
    currency: str | None = None
    to_currency: str | None = None
    payee: str | None = None
    goal: str | None = None
    card_id: str | None = None
    quoted_rate: Decimal | None = None

    def fingerprint(self) -> str:
        return digest(asdict(self))


@dataclass(frozen=True)
class Finding:
    code: str
    outcome: Outcome
    message: str


@dataclass(frozen=True)
class Decision:
    findings: tuple[Finding, ...]
    breakeven: object | None = None  # candado.breakeven.BreakEven en los cambios

    @property
    def outcome(self) -> Outcome:
        # Sin hallazgos no hay permiso: ante la duda se bloquea.
        return max((f.outcome for f in self.findings), default=Outcome.DENY)

    def codes(self, outcome: Outcome | None = None) -> set[str]:
        return {f.code for f in self.findings if outcome is None or f.outcome == outcome}


@dataclass
class Record:
    proposal: Proposal
    decision: Decision
    status: Status
    expires_at: datetime | None = None
    authorized_by: str | None = None  # "regla" o "persona"
    executed_at: datetime | None = None
    base_value: Decimal | None = None
    received: Decimal | None = None
    balances_after: dict | None = None
    tx_id: str | None = None
    note: str = ""

    def approval_token(self) -> str:
        """Ata la aprobación a la propuesta exacta y a las advertencias que se mostraron."""
        warnings = sorted(self.decision.codes(Outcome.ASK))
        return digest([self.proposal.fingerprint(), warnings])[:16]
