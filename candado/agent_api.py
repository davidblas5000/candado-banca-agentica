"""Lo que ve el modelo de IA: leer y proponer. Nada más.

Aprobar, rechazar, pausar y cambiar reglas no existen como herramientas. El
origen de la sesión lo fija el programa: si el agente está leyendo una factura o
un mensaje de terceros, crea la sesión con Origin.EXTERNAL. Los movimientos de la
cuenta traen texto de terceros: tras leerlos, la sesión ya no mueve plata sola.
Usa una sesión nueva por cada conversación.
"""

from . import receipts
from .gate import Gate, ProposalError
from .models import MONEY_ACTIONS, Action, Origin
from .money import DECIMALS, MoneyError, fmt, parse_amount, round_down

_REASON = "Explica en una frase por qué lo propones."
_AMOUNT = 'Monto como texto, por ejemplo "99.00".'
_CURRENCY = "Código de moneda: " + ", ".join(DECIMALS) + "."

# nombre: (descripción, {parámetro: descripción}); todos los parámetros son obligatorios
_TOOLS = {
    "account_balances": ("Consulta los saldos.", {}),
    "account_activity": ("Consulta los últimos movimientos.", {}),
    "account_yields": ("Consulta el rendimiento anual de cada moneda.", {}),
    "upcoming_payments": ("Consulta los pagos que vienen.", {}),
    "card_status": ("Consulta las tarjetas y si están congeladas.", {}),
    "rules_summary": ("Lee las reglas que puso la persona.", {}),
    "exchange_quote": ("Cotiza un cambio sin ejecutarlo.", {
        "amount": _AMOUNT, "from_currency": _CURRENCY, "to_currency": _CURRENCY,
    }),
    "propose_payment": ("Propone un pago. Las reglas deciden si sale, espera aprobación o se bloquea.", {
        "amount": _AMOUNT, "currency": _CURRENCY,
        "payee": "$belotag del destinatario.", "reason": _REASON,
    }),
    "propose_exchange": ("Propone un cambio de moneda sujeto a las reglas.", {
        "amount": _AMOUNT, "from_currency": _CURRENCY,
        "to_currency": _CURRENCY, "reason": _REASON,
    }),
    "propose_card_freeze": ("Propone congelar una tarjeta.", {
        "card_id": "Identificador de la tarjeta.", "reason": _REASON,
    }),
    "propose_card_unfreeze": ("Propone descongelar una tarjeta.", {
        "card_id": "Identificador de la tarjeta.", "reason": _REASON,
    }),
}


class AgentTools:
    def __init__(self, gate: Gate, origin: Origin):
        self._gate = gate
        self._origin = origin
        self._read_third_party_text = False

    @staticmethod
    def definitions() -> list[dict]:
        """Formato `tools` de la API de mensajes (name, description, input_schema)."""
        return [
            {
                "name": name,
                "description": description,
                "input_schema": {
                    "type": "object",
                    "properties": {k: {"type": "string", "description": v} for k, v in params.items()},
                    "required": list(params),
                    "additionalProperties": False,
                },
            }
            for name, (description, params) in _TOOLS.items()
        ]

    def call(self, name: str, args: dict | None = None) -> dict:
        if not isinstance(name, str) or name not in _TOOLS:
            self._gate.note_denied_tool(str(name))
            return {"ok": False, "error": "Esa herramienta no está disponible para el agente."}
        params = _TOOLS[name][1]
        args = {} if args is None else args
        if (
            not isinstance(args, dict)
            or set(args) != set(params)
            or not all(isinstance(v, str) for v in args.values())
        ):
            return {"ok": False, "error": f"Argumentos no válidos. Se esperan como texto: {sorted(params)}"}
        try:
            return {"ok": True, "result": getattr(self, f"_{name}")(**args)}
        except (MoneyError, ProposalError) as exc:
            return {"ok": False, "error": str(exc)}

    # --- lectura -----------------------------------------------------------

    def _account_balances(self):
        return {c: str(v) for c, v in self._gate.bank.balances().items()}

    def _account_activity(self):
        self._read_third_party_text = True  # nombres de comercios y remitentes
        return self._gate.bank.activity()

    def _account_yields(self):
        return {c: str(v) for c, v in self._gate.bank.yields().items()}

    def _upcoming_payments(self):
        return [
            {"label": o.label, "payee": o.payee, "amount": str(o.amount),
             "currency": o.currency, "due": o.due.isoformat()}
            for o in self._gate.bank.obligations()
        ]

    def _card_status(self):
        return [{"card_id": c.id, "last4": c.last4, "frozen": c.frozen} for c in self._gate.bank.cards()]

    def _rules_summary(self):
        return self._gate.rules.describe()

    def _exchange_quote(self, amount, from_currency, to_currency):
        value = parse_amount(amount, from_currency)
        price = self._gate.bank.rate(from_currency, to_currency) if to_currency in DECIMALS else None
        if price is None:
            raise ProposalError("No hay precio para ese cambio.")
        received = round_down(value * price, to_currency)
        return {"rate": str(price), "receive": fmt(received, to_currency)}

    # --- propuestas ----------------------------------------------------------

    def _propose_payment(self, amount, currency, payee, reason):
        return self._propose(Action.PAY, reason, amount=amount, currency=currency, payee=payee)

    def _propose_exchange(self, amount, from_currency, to_currency, reason):
        return self._propose(
            Action.CONVERT, reason, amount=amount, currency=from_currency, to_currency=to_currency
        )

    def _propose_card_freeze(self, card_id, reason):
        return self._propose(Action.FREEZE_CARD, reason, card_id=card_id)

    def _propose_card_unfreeze(self, card_id, reason):
        return self._propose(Action.UNFREEZE_CARD, reason, card_id=card_id)

    def _propose(self, action, reason, **fields):
        origin = self._origin
        if self._read_third_party_text and origin is Origin.USER and action in MONEY_ACTIONS:
            origin = Origin.AFTER_EXTERNAL
        record = self._gate.submit(action, origin, agent_reason=reason, **fields)
        return {
            "proposal_id": record.proposal.id,
            "status": record.status.value,
            "findings": [
                {"code": f.code, "level": f.outcome.name, "message": f.message}
                for f in record.decision.findings
            ],
            # Sin código de aprobación: ese solo lo ve la persona.
            "receipt": receipts.render(record, show_token=False),
        }
