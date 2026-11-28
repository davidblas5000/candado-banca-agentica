"""Cada visita tiene su propia cuenta simulada, su candado, su guion y su agente."""

import threading
import time
import traceback
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Callable

from agente import Conversation
from agente.loop import LABELS
from belo_sim import PriceBook, SimBelo
from candado import (
    AgentTools, ApprovalError, AuditLog, Gate, Origin, Rules, RulesError, Status,
)
from candado.models import AMOUNT_ACTIONS, MONEY_ACTIONS, Action, Record
from candado.money import fmt, round_down
from candado.policy import value_in_base
from candado.receipts import clean, describe
from scenario import INCOME, INVOICE, STEPS, WEIRD_CHARGE, follow_up, prepare, propose

ROOT = Path(__file__).resolve().parent.parent
START = datetime(2026, 11, 27, 20, 0, tzinfo=timezone(timedelta(hours=-5)))
# Topes para que una visita no llene la memoria del servidor.
MAX_PROPOSALS = 60
MAX_EVENTS = 500
MAX_AGENT_CALLS = 400
MAX_LOG = 40
MAX_SIMULATIONS = 6
# Topes del chat: cada mensaje cuesta dinero real en la API del modelo.
MAX_CHAT_TURNS = 15
MAX_MESSAGE = 600
MAX_DOCUMENT = 2000
# Lo que la persona puede cambiar desde la pantalla.
EDITABLE = (
    "automatico_hasta", "limite_automatico_24h", "presupuesto_30_dias", "maximo_por_operacion",
    "destinatarios", "destinatario_nuevo", "contenido_externo", "congelar_tarjeta_automatico",
    "ahorro_automatico", "ahorro_pct_ingreso", "reserva_usdt",
)
_NAMES = {"PERt": "Soles", "USDT": "Dólar digital"}
_DAY, _MONTH = timedelta(hours=24), timedelta(days=30)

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


class _Watched:
    """Unas herramientas cuyo uso se muestra en la pantalla."""

    def __init__(self, session: "DemoSession", tools: AgentTools, source: str):
        self._session, self._tools, self._source = session, tools, source

    def call(self, name: str, args: dict | None = None) -> dict:
        answer = self._tools.call(name, args)
        self._session._note(self._source, name, answer)
        return answer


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
        self.guide_agent = _Watched(self, AgentTools(self.gate, Origin.USER), "guion")
        self.guide_reader = _Watched(self, AgentTools(self.gate, Origin.EXTERNAL), "guion")
        self.mcp_agent = AgentTools(self.gate, Origin.USER)  # el agente conectado por MCP
        self.mcp_client: str | None = None
        self.mcp_calls = 0
        self.agent_log: list[dict] = []
        self.simulations = 0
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
        proposal_id = propose(step, self.guide_agent, self.guide_reader)
        notes += follow_up(step, self.bank, self.guide_reader, proposal_id)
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

    def update_rules(self, body: dict) -> str:
        changes = body.get("rules")
        if not isinstance(changes, dict) or not changes or set(changes) - set(EDITABLE):
            raise DemoError("No reconozco esos cambios.")
        data = self.gate.rules.to_dict()
        for key, value in changes.items():
            if key != "reserva_usdt":
                data[key] = value
            elif value in ("", "0"):
                data["reservas"].pop("USDT", None)
            else:
                data["reservas"]["USDT"] = value
        if isinstance(data["destinatarios"], list) and len(data["destinatarios"]) > 30:
            raise DemoError("Son demasiados destinatarios para esta demo.")
        try:
            rules = Rules.from_dict(data)
        except RulesError as exc:
            raise DemoError(str(exc)) from exc
        self._check_room()
        self.gate.set_rules(rules)
        return "Reglas guardadas. Valen desde ahora."

    def reset_agent(self, body: dict) -> str:
        """La persona empieza otra conversación en su agente: se olvida lo que leyó."""
        self.mcp_agent = AgentTools(self.gate, Origin.USER)
        return "Listo. El agente empieza una conversación nueva."

    def simulate(self, body: dict) -> str:
        """Algo que pasa en el mundo, para probar con un agente conectado."""
        kind = body.get("kind")
        if kind not in ("ingreso", "cargo"):
            raise DemoError("No conozco ese evento.")
        if self.simulations >= MAX_SIMULATIONS:
            raise DemoError("Llegaste al tope de eventos. Reinicia la demo.")
        self.simulations += 1
        if kind == "ingreso":
            self.bank.receive(*INCOME)
            return "Entraron 1,200.00 USDT."
        if self.bank.charge_card(*WEIRD_CHARGE):
            return "Un comercio desconocido cobró 19.99 USDT."
        return "Intento de cobro de 19.99 USDT: rechazado."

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
        origin = Origin.EXTERNAL if external else Origin.USER
        agent = _Watched(self, AgentTools(self.gate, origin), "prueba")
        answer = agent.call(tool, {**args, "reason": reason})
        if not answer["ok"]:
            raise DemoError(answer["error"])
        return _STEP_MESSAGES[self.gate.get(answer["result"]["proposal_id"]).status]

    # --- agente conectado por MCP: estos métodos toman el candado de la visita

    def agent_connected(self, name: object) -> None:
        with self.lock:
            self.mcp_client = clean(name or "agente", 40)
            self._add_entry("mcp", "Se conectó el agente", True)

    def agent_call(self, name: str, args: object, quiet: bool = False) -> dict:
        """`quiet`: una repetición mientras espera; no se anota ni gasta su cupo."""
        with self.lock:
            if not quiet:
                self.mcp_calls += 1
            if self.mcp_calls > MAX_AGENT_CALLS or (
                name.startswith("propose_") and not self._has_room()
            ):
                return {"ok": False, "error": "Esta demo llegó a su tope. Reiníciala."}
            answer = self.mcp_agent.call(name, args)
            if not quiet:
                self._note("mcp", name, answer)
            return answer

    def _note(self, source: str, name: str, answer: dict) -> None:
        result = answer.get("result")
        proposal = result if isinstance(result, dict) and "proposal_id" in result else {}
        label = LABELS.get(name, "Intentó algo que no tiene permitido")
        self._add_entry(source, label, answer["ok"], proposal.get("proposal_id"))

    def _add_entry(self, source: str, label: str, ok: bool, proposal_id: str | None = None):
        self.agent_log.append({
            "source": source, "label": label, "ok": ok, "proposal_id": proposal_id,
            "time": self.clock().strftime("%H:%M"),
        })
        del self.agent_log[:-MAX_LOG]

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
            "wealth": self._wealth(),
            "goals": [
                {"id": g.id, "label": g.label,
                 "text": " + ".join(fmt(v, c) for c, v in g.balances.items()) or "Vacía"}
                for g in self.bank.goals()
            ],
            "upcoming": [
                {"label": o.label, "payee": o.payee, "text": fmt(o.amount, o.currency),
                 "days": (o.due - now.date()).days}
                for o in upcoming
            ],
            "cards": [{"last4": c.last4, "frozen": c.frozen} for c in self.bank.cards()],
            "activity": [_movement(m) for m in reversed(self.bank.activity(8))],
            "rules": self.gate.rules.describe(),
            "rules_form": self._rules_form(),
            "stats": self._stats(records, now),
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
            "agent": {
                "client": self.mcp_client,
                "tainted": self.mcp_agent.tainted,
                "log": self.agent_log[::-1],
            },
            "ai": {
                "enabled": self.model is not None,
                "messages": list(self.chat_log),
                "turns_left": MAX_CHAT_TURNS - self.chat_turns,
                "external": bool(self.conversation and self.conversation.external),
                "sample_document": INVOICE,
            },
        }

    def _in_base(self, amount: Decimal, currency: str) -> Decimal:
        base = self.gate.rules.base_currency
        return value_in_base(amount, currency, base, self.bank.reference_rate) or Decimal(0)

    def _wealth(self) -> dict:
        base = self.gate.rules.base_currency
        parts = [
            (_NAMES.get(c, c), fmt(v, c), self._in_base(v, c))
            for c, v in self.bank.balances().items()
        ]
        saved = sum(
            (self._in_base(v, c) for g in self.bank.goals() for c, v in g.balances.items()),
            Decimal(0),
        )
        parts.append(("Alcancías", fmt(saved, base), saved))
        return {
            "total": fmt(sum((p[2] for p in parts), Decimal(0)), base),
            "parts": [{"label": a, "text": b, "value": float(c)} for a, b, c in parts],
        }

    def _stats(self, records: list[Record], now: datetime) -> dict:
        rules, base = self.gate.rules, self.gate.rules.base_currency
        done = [r for r in records if r.status in (Status.EXECUTED, Status.FAILED)]
        count = {key: 0 for key in ("auto", "approved", "pending", "rejected", "blocked")}
        stopped = Decimal(0)
        for r in records:
            if r.status is Status.EXECUTED:
                count["auto" if r.authorized_by == "regla" else "approved"] += 1
            elif r.status is Status.PENDING:
                count["pending"] += 1
            elif r.status is Status.BLOCKED:
                count["blocked"] += 1
            elif r.status in (Status.REJECTED, Status.EXPIRED):
                count["rejected"] += 1
            if r.status in (Status.BLOCKED, Status.REJECTED) and r.proposal.action in MONEY_ACTIONS:
                stopped += self._in_base(r.proposal.amount, r.proposal.currency)
        spent = sum(
            (r.base_value for r in done
             if r.proposal.action is Action.PAY and r.base_value is not None
             and now - r.executed_at < _MONTH),
            Decimal(0),
        )
        automatic = sum(
            (r.base_value for r in done
             if r.authorized_by == "regla" and r.proposal.action in MONEY_ACTIONS
             and r.base_value is not None and now - r.executed_at < _DAY),
            Decimal(0),
        )
        last = records[-1] if records else None
        return {
            **count,
            "stopped": fmt(stopped, base),
            "budget": _meter(spent, rules.budget_30_days, base),
            "automatic": _meter(automatic, rules.auto_daily_limit, base),
            "last": last and {"id": last.proposal.id, "status": last.status.value},
        }

    def _rules_form(self) -> dict:
        data = self.gate.rules.to_dict()
        form = {key: data[key] for key in EDITABLE if key != "reserva_usdt"}
        form["reserva_usdt"] = data["reservas"].get("USDT", "0")
        form["base"] = data["moneda_base"]
        return form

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
    "/api/rules": DemoSession.update_rules,
    "/api/agent/reset": DemoSession.reset_agent,
    "/api/simulate": DemoSession.simulate,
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
        "action": p.action.value,
        "what": what,
        "reason": p.agent_reason,
        "findings": [
            {"code": f.code, "level": f.outcome.name, "message": f.message} for f in ordered
        ],
        "authorized_by": record.authorized_by if record.status is Status.EXECUTED else None,
        "note": record.note,
    }
    if p.action in AMOUNT_ACTIONS:
        view["amount"] = fmt(p.amount, p.currency)
        view["to"] = p.payee or p.goal or p.to_currency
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


def _meter(used: Decimal, limit: Decimal, currency: str) -> dict:
    ratio = float(used / limit) if limit > 0 else (1.0 if used > 0 else 0.0)
    return {"used": fmt(used, currency), "limit": fmt(limit, currency), "ratio": ratio}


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
