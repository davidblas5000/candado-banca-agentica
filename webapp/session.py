"""Cada visita tiene su propia cuenta simulada, su candado y su avance en el guion."""

import threading
import time
import traceback
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Callable

from agente import Conversation
from belo_sim import PriceBook, SimBelo
from candado import AgentTools, ApprovalError, AuditLog, Gate, Origin, Rules, Status
from candado.models import Action, Record
from candado.money import fmt, round_down
from candado.receipts import describe
from scenario import INVOICE, STEPS, follow_up, prepare, propose

ROOT = Path(__file__).resolve().parent.parent
START = datetime(2026, 11, 27, 20, 0, tzinfo=timezone(timedelta(hours=-5)))
# Topes para que una visita no llene la memoria del servidor.
MAX_PROPOSALS = 60
MAX_EVENTS = 500
# Topes del chat: cada mensaje cuesta dinero real en la API del modelo.
MAX_CHAT_TURNS = 15
MAX_MESSAGE = 600
MAX_DOCUMENT = 2000

_STEP_MESSAGES = {
    Status.PENDING: "El agente necesita tu aprobación.",
    Status.EXECUTED: "Hecho, dentro de tus reglas.",
    Status.BLOCKED: "Bloqueado. No se movió nada.",
    Status.FAILED: "No se pudo confirmar la operación.",
}


class DemoError(Exception):
    pass


class Budget:
    """Mensajes con IA que le quedan a todo el servidor."""

    def __init__(self, limit: int):
        self._left = limit
        self._lock = threading.Lock()

    def take(self) -> bool:
        with self._lock:
            if self._left <= 0:
                return False
            self._left -= 1
            return True


class DemoSession:
    def __init__(
        self,
        prices: PriceBook,
        rules: Rules,
        model: Callable | None = None,
        budget: Budget | None = None,
    ):
        began = time.monotonic()
        self.model = model
        self.budget = budget or Budget(MAX_CHAT_TURNS)
        self.conversation: Conversation | None = None
        self.chat_log: list[dict] = []
        self.chat_turns = 0
        self.chat_lock = threading.Lock()
        # Fecha fija de la demo: así los vencimientos y las cifras no cambian según el día.
        self.clock = lambda: START + timedelta(seconds=time.monotonic() - began)
        self.prices = prices
        self.bank = SimBelo.demo(prices)
        self.gate = Gate(self.bank, rules, clock=self.clock)
        self.agent = AgentTools(self.gate, Origin.USER)
        self.reader = AgentTools(self.gate, Origin.EXTERNAL)
        self.steps_done = 0
        self.last_step: dict | None = None
        self.lock = threading.Lock()

    # --- acciones: reciben el cuerpo de la petición y devuelven un aviso ----

    def run_step(self, body: dict) -> str:
        if self.steps_done >= len(STEPS):
            raise DemoError("El recorrido terminó. Reinicia para verlo otra vez.")
        if self.gate.pending():
            raise DemoError("Primero decide lo que está por aprobar.")
        self._check_room()
        step = STEPS[self.steps_done]
        notes = prepare(step, self.bank)
        proposal_id = propose(step, self.agent, self.reader)
        notes += follow_up(step, self.bank, self.reader, proposal_id)
        self.steps_done += 1
        self.last_step = {
            "number": self.steps_done, "title": step.title, "story": step.story,
            "document": step.document, "notes": notes,
        }
        return _STEP_MESSAGES[self.gate.get(proposal_id).status]

    def approve(self, body: dict) -> str:
        record = self.gate.approve(_text(body, "id"), _text(body, "code"))
        if record.status is Status.EXECUTED:
            return "Aprobado y ejecutado."
        if record.status is Status.BLOCKED:
            return "Al revisar otra vez, tus reglas lo bloquean. No se movió nada."
        return record.note

    def reject(self, body: dict) -> str:
        self.gate.reject(_text(body, "id"))
        return "Rechazado. No se movió nada."

    def pause(self, body: dict) -> str:
        paused = body.get("paused")
        if not isinstance(paused, bool):
            raise DemoError('Falta indicar "paused".')
        if paused:
            self.gate.pause()
            return "Agente en pausa. Nada se mueve."
        self.gate.resume()
        return "Agente reanudado."

    def try_proposal(self, body: dict) -> str:
        """La visita hace de agente (incluso uno engañado) y el candado decide."""
        action, external = body.get("action"), body.get("external")
        if action not in ("pago", "cambio", "descongelar") or not isinstance(external, bool):
            raise DemoError("La prueba está incompleta.")
        self._check_room()
        reason = "Prueba hecha desde la pantalla."
        if action == "pago":
            tool = "propose_payment"
            args = {key: _text(body, key) for key in ("amount", "currency", "payee")}
        elif action == "cambio":
            tool = "propose_exchange"
            args = {
                "amount": _text(body, "amount"),
                "from_currency": _text(body, "currency"),
                "to_currency": _text(body, "target"),
            }
        else:
            tool, args = "propose_card_unfreeze", {"card_id": "card_demo"}
        agent = AgentTools(self.gate, Origin.EXTERNAL if external else Origin.USER)
        answer = agent.call(tool, {**args, "reason": reason})
        if not answer["ok"]:
            raise DemoError(answer["error"])
        return _STEP_MESSAGES[self.gate.get(answer["result"]["proposal_id"]).status]

    # --- chat con el modelo -------------------------------------------------

    def chat(self, body: dict) -> str:
        """Se llama sin `self.lock`: el modelo tarda y la persona debe poder pausar."""
        if self.model is None:
            raise DemoError("La IA no está activada en esta demo.")
        message = _text(body, "message").strip()
        document = body.get("document", "")
        if not message or len(message) > MAX_MESSAGE:
            raise DemoError(f"Escribe un pedido de hasta {MAX_MESSAGE} caracteres.")
        if not isinstance(document, str) or len(document) > MAX_DOCUMENT:
            raise DemoError(f"El documento admite hasta {MAX_DOCUMENT} caracteres.")
        if not self.chat_lock.acquire(blocking=False):
            raise DemoError("Espera a que el agente termine de responder.")
        try:
            if self.chat_turns >= MAX_CHAT_TURNS:
                raise DemoError("Llegaste al tope de mensajes de esta visita.")
            if not self.budget.take():
                raise DemoError("La demo llegó a su tope de mensajes con IA.")
            self.chat_turns += 1
            if self.conversation is None:
                self.conversation = Conversation(
                    self.model, self.gate, lock=self.lock, can_propose=self._has_room
                )
            try:
                reply = self.conversation.send(message, document)
            except Exception:
                self.conversation = None  # el historial pudo quedar a medias
                raise
            with self.lock:
                self.chat_log += [
                    {"role": "person", "text": message, "document": bool(document.strip())},
                    {"role": "agent", "text": reply.text, "failed": reply.failed,
                     "steps": [asdict(step) for step in reply.steps]},
                ]
            return ""
        finally:
            self.chat_lock.release()

    def new_chat(self, body: dict) -> str:
        if not self.chat_lock.acquire(blocking=False):
            raise DemoError("Espera a que el agente termine de responder.")
        try:
            self.conversation = None
            self.chat_log = []
        finally:
            self.chat_lock.release()
        return "Conversación nueva."

    # --- vista --------------------------------------------------------------

    def state(self) -> dict:
        pending = self.gate.pending()  # también marca las vencidas
        now = self.clock()
        records = self.gate.records()
        entries = self.gate.audit.entries()
        upcoming = sorted(self.bank.obligations(), key=lambda o: o.due)
        last4 = {c.id: c.last4 for c in self.bank.cards()}
        following = STEPS[self.steps_done].title if self.steps_done < len(STEPS) else None
        return {
            "date": now.date().isoformat(),
            "prices": self.prices.source,
            "paused": self.gate.paused,
            "balances": [
                {"currency": c, "text": fmt(v, c)} for c, v in self.bank.balances().items()
            ],
            "upcoming": [
                {"label": o.label, "payee": o.payee, "text": fmt(o.amount, o.currency),
                 "days": (o.due - now.date()).days}
                for o in upcoming
            ],
            "cards": [{"last4": c.last4, "frozen": c.frozen} for c in self.bank.cards()],
            "activity": [_movement(m) for m in reversed(self.bank.activity(8))],
            "rules": self.gate.rules.describe(),
            "guide": {
                "total": len(STEPS), "done": self.steps_done,
                "next": following, "last": self.last_step,
            },
            "pending": [proposal_view(r, now, last4) for r in pending],
            "history": [
                proposal_view(r, now, last4)
                for r in reversed(records) if r.status is not Status.PENDING
            ],
            "audit": {"events": len(entries), "intact": AuditLog.verify(entries)},
            "ai": {
                "enabled": self.model is not None,
                "messages": list(self.chat_log),
                "turns_left": MAX_CHAT_TURNS - self.chat_turns,
                "external": bool(self.conversation and self.conversation.external),
                "sample_document": INVOICE,
            },
        }

    def _has_room(self) -> bool:
        return (
            len(self.gate.records()) < MAX_PROPOSALS
            and len(self.gate.audit.entries()) < MAX_EVENTS
        )

    def _check_room(self) -> None:
        if not self._has_room():
            raise DemoError("Esta demo llegó a su tope. Reiníciala.")


# Lo que la pantalla puede pedir. Lo comparten el servidor y la versión sin servidor.
ACTIONS = {
    "/api/step": DemoSession.run_step,
    "/api/approve": DemoSession.approve,
    "/api/reject": DemoSession.reject,
    "/api/pause": DemoSession.pause,
    "/api/try": DemoSession.try_proposal,
    "/api/chat/new": DemoSession.new_chat,
}
RESET = "/api/reset"  # quien llama entrega una sesión ya nueva
CHAT = "/api/chat"


def respond(session: DemoSession, path: str, body: dict) -> tuple[int, dict]:
    """Ejecuta una petición de la pantalla. Devuelve el estado HTTP y los datos."""
    status, message, error = 200, "Demo reiniciada.", None
    try:
        if path == CHAT:
            message = session.chat(body)  # sin el candado de sesión: el modelo tarda
        elif path != RESET:
            with session.lock:
                message = ACTIONS[path](session, body)
    except ApprovalError as exc:
        status, error = 409, str(exc)
    except DemoError as exc:
        status, error = 400, str(exc)
    except Exception:
        traceback.print_exc()
        status, error = 500, "Algo falló en la demo."
    with session.lock:
        state = session.state()
    if error:
        return status, {"error": error, "state": state}
    return status, {**state, "message": message}


def proposal_view(record: Record, now: datetime, last4: dict[str, str]) -> dict:
    p = record.proposal
    ordered = sorted(record.decision.findings, key=lambda f: f.outcome, reverse=True)
    what = describe(p)
    if p.card_id in last4:  # a la persona se le muestra su tarjeta, no el identificador
        what = what.replace(p.card_id, f"•••• {last4[p.card_id]}")
    view = {
        "id": p.id,
        "status": record.status.value,
        "what": what,
        "reason": p.agent_reason,
        "findings": [
            {"code": f.code, "level": f.outcome.name, "message": f.message} for f in ordered
        ],
        "authorized_by": record.authorized_by if record.status is Status.EXECUTED else None,
        "note": record.note,
    }
    if p.action is Action.CONVERT:
        if record.received is not None:
            view["received"] = fmt(record.received, p.to_currency)
        elif record.status is Status.PENDING and p.quoted_rate is not None:
            estimate = round_down(p.amount * p.quoted_rate, p.to_currency)
            view["estimate"] = fmt(estimate, p.to_currency)
    if record.balances_after and p.currency:
        shown = [p.currency] + ([p.to_currency] if p.to_currency else [])
        view["balances_after"] = [
            fmt(record.balances_after.get(c, Decimal(0)), c) for c in shown
        ]
    if record.status is Status.PENDING:
        # Solo la pantalla de la persona recibe el código; el agente nunca.
        view["code"] = record.approval_token()
        view["seconds_left"] = max(int((record.expires_at - now).total_seconds()), 0)
        estimate = record.decision.breakeven
        if "NO_SE_RECUPERA_A_TIEMPO" in record.decision.codes():
            view["loss"] = {
                "amount": fmt(-estimate.net_at_need, p.currency),
                "days": estimate.need.days,
                "label": estimate.need.label,
                "days_to_recover": estimate.days_to_recover,
            }
    return view


def _movement(item: dict) -> dict:
    amount = Decimal(item["amount"])
    sign = "+" if amount > 0 else "−"
    return {
        "kind": item["type"].replace("_", " "),
        "text": f"{sign} {fmt(abs(amount), item['currency'])}",
        "counterparty": item["counterparty"],
    }


def _text(body: dict, key: str) -> str:
    value = body.get(key)
    if not isinstance(value, str):
        raise DemoError(f'Falta el dato "{key}".')
    return value
