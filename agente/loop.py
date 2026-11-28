"""Bucle de herramientas: el modelo pide, el candado ejecuta o frena y el modelo explica.

No depende de ningún SDK. Recibe `model`, una función (system, tools, messages) que
devuelve una respuesta con la forma de la API de mensajes, así se prueba sin red.
"""

import json
import re
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Callable, ContextManager

from candado import AgentTools, Gate, Origin

from .prompt import SYSTEM

MAX_ROUNDS = 8
MAX_PROPOSALS_PER_MESSAGE = 4

LABELS = {
    "account_balances": "Consultó saldos",
    "account_activity": "Revisó movimientos",
    "account_yields": "Consultó rendimientos",
    "upcoming_payments": "Revisó los pagos que vienen",
    "card_status": "Revisó la tarjeta",
    "rules_summary": "Leyó tus reglas",
    "exchange_quote": "Cotizó un cambio",
    "propose_payment": "Propuso un pago",
    "propose_exchange": "Propuso un cambio",
    "propose_card_freeze": "Propuso congelar la tarjeta",
    "propose_card_unfreeze": "Propuso descongelar la tarjeta",
    "account_contacts": "Revisó tus contactos",
    "savings_goals": "Revisó tus alcancías",
    "deposit_addresses": "Consultó direcciones de depósito",
    "inbox_documents": "Leyó tu bandeja de documentos",
    "proposal_status": "Revisó el estado de una propuesta",
    "propose_savings": "Propuso apartar plata",
}
_DOCUMENT_TAG = re.compile(r"<\s*/?\s*documento_externo[^>]*>", re.IGNORECASE)


class ModelError(Exception):
    """El modelo no pudo responder. El mensaje se puede mostrar a la persona."""


@dataclass(frozen=True)
class Step:
    label: str
    ok: bool
    status: str | None = None  # estado de la propuesta, si la hubo
    proposal_id: str | None = None


@dataclass
class Reply:
    text: str
    steps: list[Step] = field(default_factory=list)
    failed: bool = False


class Conversation:
    """Una conversación. Para empezar de cero, crea otra."""

    def __init__(
        self,
        model: Callable,
        gate: Gate,
        lock: ContextManager | None = None,
        can_propose: Callable[[], bool] = lambda: True,
    ):
        self._model = model
        self._gate = gate
        self._lock = lock or nullcontext()
        self._can_propose = can_propose
        self._tools = AgentTools(gate, Origin.USER)
        self._definitions = AgentTools.definitions()
        self.external = False
        self.messages: list[dict] = []

    def send(self, text: str, document: str = "") -> Reply:
        # El origen lo decide el programa. Un documento sigue en la memoria del modelo,
        # así que desde ese momento toda la conversación cuenta como externa.
        if document.strip() and not self.external:
            self.external = True
            self._tools = AgentTools(self._gate, Origin.EXTERNAL)
        start = len(self.messages)
        self.messages.append({"role": "user", "content": _user_content(text, document)})
        steps: list[Step] = []
        proposals = 0
        for _ in range(MAX_ROUNDS):
            try:
                response = self._model(SYSTEM, self._definitions, self.messages)
            except ModelError as exc:
                if not steps:
                    del self.messages[start:]
                return Reply(str(exc), steps, failed=True)
            # Una respuesta rechazada o cortada no ejecuta ninguna herramienta.
            if response.stop_reason in ("refusal", "max_tokens"):
                if not steps:
                    del self.messages[start:]
                reason = (
                    "El modelo no quiso responder a ese mensaje."
                    if response.stop_reason == "refusal"
                    else "La respuesta quedó cortada. Prueba con un pedido más corto."
                )
                return Reply(reason, steps, failed=True)
            # El historial solo crece y cada respuesta se devuelve tal como llegó.
            self.messages.append({"role": "assistant", "content": response.content})
            calls = [block for block in response.content if block.type == "tool_use"]
            if not calls:
                said = "\n".join(b.text for b in response.content if b.type == "text").strip()
                return Reply(said or "Listo.", steps)
            results = []
            for call in calls:
                if call.name.startswith("propose_"):
                    proposals += 1
                outcome = self._run(call, proposals)
                steps.append(_describe(call.name, outcome))
                results.append({
                    "type": "tool_result",
                    "tool_use_id": call.id,
                    "content": json.dumps(outcome, ensure_ascii=False),
                    "is_error": not outcome["ok"],
                })
            self.messages.append({"role": "user", "content": results})
        return Reply(
            "Me detuve porque el pedido necesitó demasiados pasos. Revisa lo que quedó por aprobar.",
            steps,
            failed=True,
        )

    def _run(self, call, proposals: int) -> dict:
        with self._lock:
            if call.name.startswith("propose_") and (
                proposals > MAX_PROPOSALS_PER_MESSAGE or not self._can_propose()
            ):
                return {"ok": False, "error": "Llegaste al tope de propuestas. No propongas más."}
            return self._tools.call(call.name, call.input)


def _user_content(text: str, document: str):
    if not document.strip():
        return text
    # El documento no puede cerrar su etiqueta y hacerse pasar por la persona.
    safe = _DOCUMENT_TAG.sub("(etiqueta quitada)", document)
    return [
        {"type": "text", "text": f"<documento_externo>\n{safe}\n</documento_externo>"},
        {"type": "text", "text": text},
    ]


def _describe(name: str, outcome: dict) -> Step:
    label = LABELS.get(name, "Intentó usar algo que no tiene permitido")
    result = outcome.get("result")
    if name.startswith("propose_") and outcome["ok"]:
        return Step(label, True, result["status"], result["proposal_id"])
    return Step(label, outcome["ok"])
