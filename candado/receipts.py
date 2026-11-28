"""Recibos en lenguaje simple. Las cifras salen de la operación, no del modelo."""

from decimal import Decimal

from .models import Action, Outcome, Proposal, Record, Status
from .money import fmt, round_down

_TITLES = {
    Status.EXECUTED: "HECHO",
    Status.PENDING: "NECESITA TU APROBACIÓN (todavía no moví nada)",
    Status.BLOCKED: "BLOQUEADO (no moví nada)",
    Status.REJECTED: "RECHAZADO POR TI (no moví nada)",
    Status.EXPIRED: "VENCIDO (no moví nada)",
    Status.FAILED: "SIN CONFIRMAR (revisa tus movimientos antes de reintentar)",
}
_LEVELS = {Outcome.ALLOW: "ok", Outcome.ASK: "ojo", Outcome.DENY: "no"}


def clean(text: object, limit: int = 200) -> str:
    """El texto del agente no puede inventar líneas nuevas dentro del recibo."""
    printable = "".join(ch if ch.isprintable() else " " for ch in str(text))
    return " ".join(printable.split())[:limit]


def describe(p: Proposal) -> str:
    if p.action is Action.PAY:
        return f"Pagar {fmt(p.amount, p.currency)} a {p.payee}"
    if p.action is Action.CONVERT:
        return f"Cambiar {fmt(p.amount, p.currency)} a {p.to_currency}"
    if p.action is Action.SAVE:
        return f"Apartar {fmt(p.amount, p.currency)} en la alcancía {p.goal}"
    verb = "Congelar" if p.action is Action.FREEZE_CARD else "Descongelar"
    return f"{verb} la tarjeta {p.card_id}"


def render(record: Record, show_token: bool = False) -> str:
    p = record.proposal
    balances = record.balances_after
    lines = [f"[{p.id}] {_TITLES[record.status]}", f"  Qué: {describe(p)}"]
    if p.action is Action.CONVERT:
        if record.received is not None:
            lines.append(f"  Recibiste: {fmt(record.received, p.to_currency)}")
        elif record.status is Status.PENDING and p.quoted_rate is not None:
            estimate = round_down(p.amount * p.quoted_rate, p.to_currency)
            lines.append(f"  Recibirías cerca de: {fmt(estimate, p.to_currency)}")
    if record.status is Status.EXECUTED:
        how = "tu aprobación" if record.authorized_by == "persona" else "automática, dentro de tus reglas"
        lines.append(f"  Autorización: {how}")
    if p.agent_reason:
        lines.append(f'  Motivo que dio el agente (sin verificar): "{p.agent_reason}"')
    lines.append("  Revisión de tus reglas:")
    ordered = sorted(record.decision.findings, key=lambda f: f.outcome, reverse=True)
    lines += [f"    [{_LEVELS[f.outcome]}] {f.message}" for f in ordered]  # bloqueos primero
    if record.note:
        lines.append(f"  Nota: {record.note}")
    if balances and record.status is Status.EXECUTED and p.currency:
        shown = [p.currency] + ([p.to_currency] if p.to_currency else [])
        lines.append(
            "  Saldo después: "
            + " | ".join(fmt(balances.get(c, Decimal(0)), c) for c in shown)
        )
    if show_token and record.status is Status.PENDING:
        lines.append(
            f"  Código de aprobación: {record.approval_token()} "
            f"(vence {record.expires_at:%H:%M})"
        )
    return "\n".join(lines)
