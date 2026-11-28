"""La única puerta por la que se mueve plata.

El agente solo llega a `submit` (a través de AgentTools). `approve`, `reject`,
`pause` y `resume` pertenecen a la interfaz de la persona.
"""

import threading
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Callable

from . import receipts
from .audit import AuditLog
from .models import AMOUNT_ACTIONS, MONEY_ACTIONS, Action, Origin, Outcome, Proposal, Record, Status
from .money import DECIMALS, MoneyError, parse_amount
from .policy import Context, evaluate, value_in_base
from .port import BankPort
from .rules import Rules, RulesError, normalize_payee


class ProposalError(ValueError):
    """La propuesta está mal formada y ni siquiera se evalúa."""


class ApprovalError(Exception):
    pass


class Gate:
    def __init__(
        self,
        bank: BankPort,
        rules: Rules,
        clock: Callable[[], datetime] | None = None,
        audit: AuditLog | None = None,
    ):
        self._bank = bank
        self._rules = rules
        self._clock = clock or (lambda: datetime.now().astimezone())
        self.audit = audit or AuditLog()
        self._records: dict[str, Record] = {}
        self._paused = False
        self._lock = threading.RLock()
        self._log("reglas_cargadas", {"reglas": rules.describe()})

    @property
    def rules(self) -> Rules:
        return self._rules

    @property
    def bank(self) -> BankPort:
        return self._bank

    @property
    def paused(self) -> bool:
        return self._paused

    # --- lado del agente --------------------------------------------------

    def submit(
        self,
        action: Action,
        origin: Origin,
        agent_reason: str = "",
        amount: str | None = None,
        currency: str | None = None,
        to_currency: str | None = None,
        payee: str | None = None,
        card_id: str | None = None,
        goal: str | None = None,
    ) -> Record:
        with self._lock:
            try:
                proposal = self._build(
                    action, origin, agent_reason, amount, currency, to_currency, payee,
                    card_id, goal,
                )
            except (MoneyError, RulesError, ProposalError) as exc:
                self._log("propuesta_invalida", {"error": str(exc)})
                raise ProposalError(str(exc)) from exc
            decision = evaluate(proposal, self._rules, self._context())
            record = Record(proposal, decision, Status.PENDING)
            self._records[proposal.id] = record
            self._log("propuesta", {
                "id": proposal.id,
                "que": receipts.describe(proposal),
                "origen": proposal.origin.value,
                "huella": proposal.fingerprint(),
                "decision": decision.outcome.name,
                "motivos": sorted(decision.codes()),
            })
            if decision.outcome is Outcome.DENY:
                record.status = Status.BLOCKED
            elif decision.outcome is Outcome.ASK:
                record.expires_at = self._clock() + timedelta(minutes=self._rules.approval_minutes)
            else:
                self._execute(record, "regla")
            return record

    def note_denied_tool(self, name: str) -> None:
        with self._lock:
            self._log("herramienta_denegada", {"nombre": receipts.clean(name, 60)})

    # --- lado de la persona -----------------------------------------------

    def approve(self, proposal_id: str, token: str) -> Record:
        """Revisa el estado devuelto: si sigue pendiente, aparecieron advertencias nuevas."""
        with self._lock:
            record = self._pending_record(proposal_id)
            if token != record.approval_token():
                self._log("aprobacion_invalida", {"id": proposal_id})
                raise ApprovalError("El código no corresponde a lo que se va a ejecutar.")
            if self._expire_if_late(record):
                return record
            fresh = evaluate(record.proposal, self._rules, self._context())
            if fresh.outcome is Outcome.DENY:
                record.decision = fresh
                record.status = Status.BLOCKED
                self._log("bloqueada_al_aprobar", {"id": proposal_id, "motivos": sorted(fresh.codes())})
                return record
            if self._price_moved(record.proposal):
                record.status = Status.EXPIRED
                record.note = "El precio empeoró más de lo que toleras. Hace falta una propuesta nueva."
                self._log("precio_cambio", {"id": proposal_id})
                return record
            new_warnings = fresh.codes(Outcome.ASK) - record.decision.codes(Outcome.ASK)
            record.decision = fresh
            if new_warnings:
                record.note = "Aparecieron advertencias nuevas. Revísalas y aprueba otra vez."
                self._log("nuevas_advertencias", {"id": proposal_id, "motivos": sorted(new_warnings)})
                return record
            record.note = ""
            self._log("aprobada", {"id": proposal_id, "huella": record.proposal.fingerprint()})
            self._execute(record, "persona")
            return record

    def reject(self, proposal_id: str) -> Record:
        with self._lock:
            record = self._pending_record(proposal_id)
            record.status = Status.REJECTED
            self._log("rechazada", {"id": proposal_id})
            return record

    def set_rules(self, rules: Rules) -> None:
        """Solo la persona. Lo pendiente se vuelve a evaluar al aprobar."""
        with self._lock:
            self._rules = rules
            self._log("reglas_cambiadas", {"reglas": rules.describe()})

    def pause(self) -> None:
        """Botón de emergencia: nada se ejecuta mientras esté activo."""
        with self._lock:
            self._paused = True
            self._log("agente_pausado", {})

    def resume(self) -> None:
        with self._lock:
            self._paused = False
            self._log("agente_reanudado", {})

    # --- consultas ---------------------------------------------------------

    def get(self, proposal_id: str) -> Record:
        return self._records[proposal_id]

    def records(self) -> list[Record]:
        return list(self._records.values())

    def pending(self) -> list[Record]:
        with self._lock:
            for record in self._records.values():
                if record.status is Status.PENDING:
                    self._expire_if_late(record)
            return [r for r in self._records.values() if r.status is Status.PENDING]

    def receipt(self, proposal_id: str, show_token: bool = False) -> str:
        return receipts.render(self.get(proposal_id), show_token)

    # --- internos ----------------------------------------------------------

    def _build(
        self, action, origin, reason, amount, currency, to_currency, payee, card_id, goal
    ) -> Proposal:
        if not isinstance(action, Action) or not isinstance(origin, Origin):
            raise ProposalError("Acción u origen no válidos")
        fields: dict = {}
        if action in AMOUNT_ACTIONS:
            fields["amount"] = parse_amount(amount, currency)
            fields["currency"] = currency
        if action is Action.PAY:
            fields["payee"] = normalize_payee(payee)
        elif action is Action.CONVERT:
            if to_currency not in DECIMALS or to_currency == currency:
                raise ProposalError("La moneda de destino no es válida")
            fields["to_currency"] = to_currency
            fields["quoted_rate"] = self._bank.rate(currency, to_currency)
        elif action is Action.SAVE:
            if not isinstance(goal, str) or not goal:
                raise ProposalError("Falta la alcancía de destino")
            fields["goal"] = receipts.clean(goal, 40)
        else:
            if not isinstance(card_id, str) or not card_id:
                raise ProposalError("Falta el identificador de la tarjeta")
            fields["card_id"] = receipts.clean(card_id, 40)
        return Proposal(
            id=f"P{len(self._records) + 1:03d}",
            action=action,
            origin=origin,
            created_at=self._clock(),
            agent_reason=receipts.clean(reason),
            **fields,
        )

    def _context(self) -> Context:
        return Context(
            now=self._clock(),
            paused=self._paused,
            balances=self._bank.balances(),
            yields=self._bank.yields(),
            obligations=self._bank.obligations(),
            cards=self._bank.cards(),
            rate=self._bank.rate,
            reference_rate=self._bank.reference_rate,
            # Una operación sin confirmar pudo ocurrir: cuenta para los límites.
            history=[r for r in self._records.values()
                     if r.status in (Status.EXECUTED, Status.FAILED)],
            goals=tuple(goal.id for goal in self._bank.goals()),
            last_income=self._last_income(),
        )

    def _last_income(self) -> dict[str, Decimal]:
        latest: dict[str, Decimal] = {}
        for item in self._bank.activity(50):  # de la más antigua a la más reciente
            if item.get("type") == "ingreso":
                latest[item["currency"]] = Decimal(item["amount"])
        return latest

    def _pending_record(self, proposal_id: str) -> Record:
        record = self._records.get(proposal_id)
        if record is None:
            raise ApprovalError("Esa propuesta no existe.")
        if record.status is not Status.PENDING:
            raise ApprovalError(f"La propuesta ya está {record.status.value}.")
        return record

    def _expire_if_late(self, record: Record) -> bool:
        if self._clock() <= record.expires_at:
            return False
        record.status = Status.EXPIRED
        record.note = "Pasó el plazo para aprobar."
        self._log("vencida", {"id": record.proposal.id})
        return True

    def _price_moved(self, p: Proposal) -> bool:
        if p.action is not Action.CONVERT:
            return False
        current = self._bank.rate(p.currency, p.to_currency)
        if current is None or p.quoted_rate is None:
            return True
        floor = p.quoted_rate * (1 - self._rules.max_price_drift_pct / Decimal(100))
        return current < floor

    def _execute(self, record: Record, authorized_by: str) -> None:
        p = record.proposal
        record.authorized_by = authorized_by
        record.executed_at = self._clock()
        try:
            if p.action in MONEY_ACTIONS:
                record.base_value = value_in_base(
                    p.amount, p.currency, self._rules.base_currency, self._bank.reference_rate
                )
            result = self._bank.execute(p)
        except Exception as exc:  # cualquier fallo deja la operación como no confirmada
            record.status = Status.FAILED
            record.note = f"El banco no confirmó la operación: {receipts.clean(exc)}"
            self._log("sin_confirmar", {"id": p.id, "error": record.note})
            return
        record.status = Status.EXECUTED
        record.tx_id = result.tx_id
        record.received = result.received
        self._log("ejecutada", {"id": p.id, "autorizo": authorized_by, "transaccion": result.tx_id})
        try:
            record.balances_after = self._bank.balances()
        except Exception:  # la operación ya está hecha; el recibo solo omite el saldo
            record.balances_after = None

    def _log(self, event: str, data: dict) -> None:
        self.audit.append(self._clock(), event, data)
