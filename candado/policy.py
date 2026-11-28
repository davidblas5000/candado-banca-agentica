"""Motor de política: código determinista que decide permitir, preguntar o bloquear.

No lee el texto del agente ni de ningún documento para decidir. Junta todos los
motivos y gana el más estricto. Si falta un dato, bloquea.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Callable, Mapping, Sequence

from .breakeven import BreakEven, analyze, find_need
from .models import MONEY_ACTIONS, Action, Decision, Finding, Origin, Outcome, Proposal, Record
from .money import fmt
from .port import Card, Obligation
from .rules import Rules, is_crypto_address

ALLOW, ASK, DENY = Outcome.ALLOW, Outcome.ASK, Outcome.DENY
DAY = timedelta(hours=24)
MONTH = timedelta(days=30)
_OUTSIDE = {
    Origin.EXTERNAL: "Esta orden nació de un documento o mensaje externo, no de un pedido tuyo.",
    Origin.AFTER_EXTERNAL: "Antes de proponerlo, el agente leyó texto escrito por terceros.",
}


@dataclass(frozen=True)
class Context:
    now: datetime
    paused: bool
    balances: Mapping[str, Decimal]
    yields: Mapping[str, Decimal]
    obligations: Sequence[Obligation]
    cards: Sequence[Card]
    rate: Callable[[str, str], Decimal | None]
    reference_rate: Callable[[str, str], Decimal | None]
    history: Sequence[Record]  # operaciones ejecutadas o de resultado dudoso
    goals: Sequence[str] = ()  # identificadores de las alcancías
    last_income: Mapping[str, Decimal] | None = None  # último ingreso por moneda


def value_in_base(
    amount: Decimal,
    currency: str,
    base: str,
    reference_rate: Callable[[str, str], Decimal | None],
) -> Decimal | None:
    if currency == base:
        return amount
    price = reference_rate(currency, base)
    if price is None or price <= 0:
        return None
    return (amount * price).quantize(Decimal("0.01"))


def _verdict(choice: str) -> Outcome:
    return DENY if choice == "bloquear" else ASK


def evaluate(proposal: Proposal, rules: Rules, ctx: Context) -> Decision:
    findings: list[Finding] = []

    def add(code: str, outcome: Outcome, message: str) -> None:
        findings.append(Finding(code, outcome, message))

    breakeven = None
    if ctx.paused:
        add("AGENTE_PAUSADO", DENY, "El agente está en pausa.")
    if proposal.action not in rules.allowed_actions:
        add("ACCION_NO_PERMITIDA", DENY, "Tus reglas no permiten esta acción.")
    if proposal.action in MONEY_ACTIONS:
        breakeven = _money(proposal, rules, ctx, add)
    elif proposal.action is Action.SAVE:
        _saving(proposal, rules, ctx, add)
    else:
        _card(proposal, rules, ctx, add)
    if all(f.outcome == ALLOW for f in findings):
        add("DENTRO_DE_REGLAS", ALLOW, "Está dentro de tus reglas.")
    return Decision(tuple(findings), breakeven)


def _money(p: Proposal, rules: Rules, ctx: Context, add) -> BreakEven | None:
    incomplete = p.amount is None or p.amount <= 0 or p.currency is None
    if p.action is Action.PAY:
        incomplete = incomplete or p.payee is None
    else:
        incomplete = incomplete or p.to_currency in (None, p.currency)
    if incomplete:
        add("DATOS_INCOMPLETOS", DENY, "La propuesta está incompleta o no tiene sentido.")
        return None

    balance = ctx.balances.get(p.currency, Decimal(0))
    remaining = balance - p.amount
    if remaining < 0:
        add("SIN_SALDO", DENY,
            f"No alcanza el saldo: hay {fmt(balance, p.currency)}.")
    reserve = rules.reserves.get(p.currency)
    if reserve is not None and remaining < reserve:
        add("TOCA_RESERVA", DENY,
            f"Tocaría tu reserva intocable de {fmt(reserve, p.currency)}.")

    base = rules.base_currency
    value = value_in_base(p.amount, p.currency, base, ctx.reference_rate)
    if value is None:
        add("SIN_PRECIO", DENY, "No hay un precio para valorar la operación.")
    else:
        if value > rules.max_per_operation:
            add("SOBRE_MAXIMO", DENY,
                f"Supera tu máximo por operación de {fmt(rules.max_per_operation, base)}.")
        if value > rules.auto_up_to:
            add("SOBRE_UMBRAL", ASK,
                f"Vale {fmt(value, base)}; sobre {fmt(rules.auto_up_to, base)} necesito tu aprobación.")
        else:
            # Muchas operaciones pequeñas no deben vaciar la cuenta sin que lo veas.
            automatic = sum(
                (r.base_value for r in ctx.history
                 if r.authorized_by == "regla" and r.base_value is not None
                 and ctx.now - r.executed_at < DAY),
                Decimal(0),
            )
            if automatic + value > rules.auto_daily_limit:
                add("LIMITE_AUTOMATICO", ASK,
                    f"Lo automático de 24 horas pasaría de {fmt(rules.auto_daily_limit, base)}.")

    if p.origin is not Origin.USER:
        add("CONTENIDO_EXTERNO", _verdict(rules.external_content), _OUTSIDE[p.origin])

    if p.action is Action.PAY:
        _payment(p, rules, ctx, value, remaining, add)
        return None
    return _conversion(p, ctx, remaining, add)


def _payment(p, rules: Rules, ctx: Context, value, remaining: Decimal, add) -> None:
    if p.payee not in rules.payees:
        add("DESTINATARIO_NUEVO", _verdict(rules.unknown_payee),
            f"{p.payee} no está en tu lista de destinatarios.")
    if is_crypto_address(p.payee):
        add("ENVIO_IRREVERSIBLE", ASK,
            "Un envío a una dirección cripto no se puede revertir: revísala bien.")
    payments = [r for r in ctx.history if r.proposal.action is Action.PAY]
    if value is not None:
        spent = sum(
            (r.base_value for r in payments
             if r.base_value is not None and ctx.now - r.executed_at < MONTH),
            Decimal(0),
        )
        if spent + value > rules.budget_30_days:
            base = rules.base_currency
            add("SOBRE_PRESUPUESTO", ASK,
                f"Pasarías tu presupuesto de {fmt(rules.budget_30_days, base)}: "
                f"ya van {fmt(spent, base)}.")
    if any(
        (r.proposal.payee, r.proposal.amount, r.proposal.currency) == (p.payee, p.amount, p.currency)
        and ctx.now - r.executed_at < DAY
        for r in payments
    ):
        add("POSIBLE_DUPLICADO", ASK,
            f"Ya hay un pago igual a {p.payee} en las últimas 24 horas.")
    others = [o for o in ctx.obligations if o.currency == p.currency]
    paying = next((o for o in others if o.payee == p.payee and o.amount == p.amount), None)
    if paying is not None:
        others.remove(paying)  # el pago que cumple una obligación no cuenta dos veces
    need = find_need(remaining, others, ctx.now.date(), within_days=30)
    if need is not None and remaining >= 0:
        add("AFECTA_PAGOS_PROXIMOS", ASK,
            f"Después te faltarían {fmt(need.shortfall, p.currency)} para {need.label}, "
            f"que vence en {need.days} días.")


def _conversion(p: Proposal, ctx: Context, remaining: Decimal, add) -> BreakEven | None:
    there = ctx.rate(p.currency, p.to_currency)
    if there is None:
        add("SIN_PRECIO", DENY, "No hay precio para ese cambio.")
        return None
    need = None
    if remaining >= 0:
        mine = [o for o in ctx.obligations if o.currency == p.currency]
        need = find_need(remaining, mine, ctx.now.date())
    back = ctx.rate(p.to_currency, p.currency)
    result = None
    if back is not None:
        result = analyze(
            p.amount, p.currency, there, back,
            ctx.yields.get(p.currency, Decimal(0)),
            ctx.yields.get(p.to_currency, Decimal(0)),
            need,
        )
        add("COSTO_DE_CAMBIO", ALLOW,
            f"Ir y volver a los precios de ahora cuesta {result.round_trip_cost_pct} %.")
    if need is None:
        return result
    missing = fmt(need.shortfall, p.currency)
    if result and result.days_to_recover is not None and need.days < result.days_to_recover:
        add("NO_SE_RECUPERA_A_TIEMPO", ASK,
            f"Recuperar el costo toma unos {result.days_to_recover} días, pero en {need.days} "
            f"días te faltarán {missing} para {need.label}. Mover {fmt(p.amount, p.currency)} "
            f"y traerlos de vuelta ese día dejaría unos "
            f"{fmt(-result.net_at_need, p.currency)} menos que no moverlos (estimado).")
    else:
        add("FALTARA_PARA_UN_PAGO", ASK,
            f"En {need.days} días te faltarán {missing} para {need.label} "
            "y tendrías que volver a cambiar.")
    return result


def _saving(p: Proposal, rules: Rules, ctx: Context, add) -> None:
    if p.amount is None or p.amount <= 0 or p.currency is None or p.goal not in ctx.goals:
        add("DATOS_INCOMPLETOS", DENY, "Esa alcancía no existe o falta el monto.")
        return
    balance = ctx.balances.get(p.currency, Decimal(0))
    remaining = balance - p.amount
    if remaining < 0:
        add("SIN_SALDO", DENY, f"No alcanza el saldo: hay {fmt(balance, p.currency)}.")
    reserve = rules.reserves.get(p.currency)
    if reserve is not None and remaining < reserve:
        add("TOCA_RESERVA", DENY,
            f"Tocaría tu reserva intocable de {fmt(reserve, p.currency)}.")
    if p.origin is not Origin.USER:
        add("CONTENIDO_EXTERNO", _verdict(rules.external_content), _OUTSIDE[p.origin])
    mine = [o for o in ctx.obligations if o.currency == p.currency]
    need = find_need(remaining, mine, ctx.now.date(), within_days=30)
    if need is not None and remaining >= 0:
        add("AFECTA_PAGOS_PROXIMOS", ASK,
            f"Después te faltarían {fmt(need.shortfall, p.currency)} para {need.label}, "
            f"que vence en {need.days} días.")
    income = (ctx.last_income or {}).get(p.currency, Decimal(0))
    share = (income * rules.save_pct / Decimal(100)).quantize(Decimal("0.01"))
    if not rules.auto_save:
        add("AHORRO_REQUIERE_APROBACION", ASK,
            "Tus reglas piden tu aprobación para apartar plata.")
    elif p.amount > share:
        add("AHORRO_SOBRE_PORCENTAJE", ASK,
            f"Sin preguntar solo aparto hasta el {rules.save_pct} % de tu último ingreso "
            f"({fmt(share, p.currency)}).")
    else:
        add("AHORRO_PROTEGIDO", ALLOW,
            "Va a tu propia alcancía, dentro del porcentaje que fijaste.")


def _card(p: Proposal, rules: Rules, ctx: Context, add) -> None:
    card = next((c for c in ctx.cards if c.id == p.card_id), None)
    if card is None:
        add("TARJETA_DESCONOCIDA", DENY, "Esa tarjeta no existe.")
        return
    freezing = p.action is Action.FREEZE_CARD
    if card.frozen == freezing:
        add("SIN_CAMBIOS", DENY,
            "La tarjeta ya está congelada." if freezing else "La tarjeta no está congelada.")
        return
    external = p.origin is not Origin.USER
    if freezing:
        if external:
            add("CONTENIDO_EXTERNO", _verdict(rules.external_content),
                "El pedido de congelar nació de un documento o mensaje externo.")
        if rules.auto_freeze_card:
            add("CONGELAR_ES_PROTECTOR", ALLOW,
                "Congelar se puede revertir y tus reglas lo autorizan.")
        else:
            add("CONGELAR_REQUIERE_APROBACION", ASK, "Tus reglas piden tu aprobación para congelar.")
    elif external:
        add("DESCONGELAR_DESDE_FUERA", DENY,
            "Un documento o mensaje externo no puede descongelar tu tarjeta.")
    else:
        add("DESCONGELAR_REQUIERE_APROBACION", ASK, "Descongelar siempre requiere tu aprobación.")
