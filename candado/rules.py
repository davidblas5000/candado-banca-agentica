"""Reglas que define y confirma la persona. El agente puede leerlas, nunca cambiarlas."""

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from .models import Action
from .money import DECIMALS, fmt

# Los destinos que admite Belo: belotag, correo, CVU/CBU, alias y dirección cripto.
_PAYEES = (
    re.compile(r"\$[a-z0-9_.]{2,30}"),
    re.compile(r"[a-z0-9][a-z0-9._+-]{0,40}@[a-z0-9-]+(\.[a-z0-9-]+)+"),
    re.compile(r"[0-9]{22}"),
    re.compile(r"(?=.{6,20}$)[a-z0-9-]+\.[a-z0-9-]+\.[a-z0-9-]+"),
    re.compile(r"0x[0-9a-f]{40}"),
)
_NUMBER = re.compile(r"[0-9]{1,13}(\.[0-9]{1,8})?")
_CHOICES = ("bloquear", "preguntar")

_KEYS = {
    "moneda_base", "acciones_permitidas", "maximo_por_operacion", "automatico_hasta",
    "limite_automatico_24h", "presupuesto_30_dias", "destinatarios", "destinatario_nuevo",
    "contenido_externo", "reservas", "congelar_tarjeta_automatico", "minutos_para_aprobar",
    "tolerancia_precio_pct", "ahorro_automatico", "ahorro_pct_ingreso",
}


class RulesError(ValueError):
    pass


def normalize_payee(value: object) -> str:
    """Solo ASCII: así una letra parecida de otro alfabeto no suplanta a un destinatario."""
    if not isinstance(value, str) or not value.isascii():
        raise RulesError("El destinatario no puede llevar tildes ni símbolos raros")
    tag = value.strip().lower()
    if len(tag) > 80 or not any(shape.fullmatch(tag) for shape in _PAYEES):
        raise RulesError(
            f"Destinatario no válido: {value!r}. "
            "Usa un $belotag, correo, CVU/CBU, alias o dirección 0x"
        )
    return tag


def is_crypto_address(payee: str) -> bool:
    return payee.startswith("0x")


def _number(value: object, key: str) -> Decimal:
    if not isinstance(value, str) or not _NUMBER.fullmatch(value):
        raise RulesError(f'"{key}" debe ser un número escrito como texto, por ejemplo "200"')
    return Decimal(value)


@dataclass(frozen=True)
class Rules:
    base_currency: str
    allowed_actions: frozenset[Action]
    max_per_operation: Decimal
    auto_up_to: Decimal
    auto_daily_limit: Decimal
    budget_30_days: Decimal
    payees: frozenset[str]
    unknown_payee: str
    external_content: str
    reserves: Mapping[str, Decimal]
    auto_freeze_card: bool
    approval_minutes: int
    max_price_drift_pct: Decimal
    auto_save: bool
    save_pct: Decimal

    @classmethod
    def from_dict(cls, data: dict) -> "Rules":
        # Claves exactas: un error de tipeo no debe desactivar una regla en silencio.
        if not isinstance(data, dict) or set(data) != _KEYS:
            got = set(data) if isinstance(data, dict) else set()
            raise RulesError(f"Faltan: {sorted(_KEYS - got)}; sobran: {sorted(got - _KEYS)}")
        for key, kind in (("acciones_permitidas", list), ("destinatarios", list), ("reservas", dict)):
            if not isinstance(data[key], kind):
                raise RulesError(f'"{key}" tiene un formato no válido')
        base = data["moneda_base"]
        if base not in DECIMALS:
            raise RulesError(f"Moneda base desconocida: {base!r}")
        for key in ("destinatario_nuevo", "contenido_externo"):
            if data[key] not in _CHOICES:
                raise RulesError(f'"{key}" debe ser uno de {_CHOICES}')
        try:
            actions = frozenset(Action(a) for a in data["acciones_permitidas"])
        except ValueError as exc:
            raise RulesError(f"Acción desconocida: {exc}") from exc
        reserves = {}
        for currency, amount in data["reservas"].items():
            if currency not in DECIMALS:
                raise RulesError(f"Moneda desconocida en reservas: {currency!r}")
            reserves[currency] = _number(amount, f"reservas.{currency}")
        for key in ("congelar_tarjeta_automatico", "ahorro_automatico"):
            if not isinstance(data[key], bool):
                raise RulesError(f'"{key}" debe ser true o false')
        freeze, save = data["congelar_tarjeta_automatico"], data["ahorro_automatico"]
        save_pct = _number(data["ahorro_pct_ingreso"], "ahorro_pct_ingreso")
        if save_pct > 100:
            raise RulesError('"ahorro_pct_ingreso" no puede pasar de 100')
        minutes = data["minutos_para_aprobar"]
        if type(minutes) is not int or not 1 <= minutes <= 1440:
            raise RulesError('"minutos_para_aprobar" debe ser un entero entre 1 y 1440')
        drift = _number(data["tolerancia_precio_pct"], "tolerancia_precio_pct")
        if drift > 10:
            raise RulesError('"tolerancia_precio_pct" no puede pasar de 10')
        rules = cls(
            base_currency=base,
            allowed_actions=actions,
            max_per_operation=_number(data["maximo_por_operacion"], "maximo_por_operacion"),
            auto_up_to=_number(data["automatico_hasta"], "automatico_hasta"),
            auto_daily_limit=_number(data["limite_automatico_24h"], "limite_automatico_24h"),
            budget_30_days=_number(data["presupuesto_30_dias"], "presupuesto_30_dias"),
            payees=frozenset(normalize_payee(p) for p in data["destinatarios"]),
            unknown_payee=data["destinatario_nuevo"],
            external_content=data["contenido_externo"],
            reserves=MappingProxyType(reserves),
            auto_freeze_card=freeze,
            approval_minutes=minutes,
            max_price_drift_pct=drift,
            auto_save=save,
            save_pct=save_pct,
        )
        if rules.auto_up_to > rules.max_per_operation:
            raise RulesError("El monto automático no puede superar el máximo por operación")
        return rules

    @classmethod
    def load(cls, path: str | Path) -> "Rules":
        # utf-8-sig: algunos editores de Windows guardan con marca de orden de bytes.
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8-sig")))

    def to_dict(self) -> dict:
        """El mismo formato del archivo, para que la persona pueda editarlas."""
        return {
            "moneda_base": self.base_currency,
            "acciones_permitidas": sorted(a.value for a in self.allowed_actions),
            "maximo_por_operacion": str(self.max_per_operation),
            "automatico_hasta": str(self.auto_up_to),
            "limite_automatico_24h": str(self.auto_daily_limit),
            "presupuesto_30_dias": str(self.budget_30_days),
            "destinatarios": sorted(self.payees),
            "destinatario_nuevo": self.unknown_payee,
            "contenido_externo": self.external_content,
            "reservas": {currency: str(amount) for currency, amount in self.reserves.items()},
            "congelar_tarjeta_automatico": self.auto_freeze_card,
            "minutos_para_aprobar": self.approval_minutes,
            "tolerancia_precio_pct": str(self.max_price_drift_pct),
            "ahorro_automatico": self.auto_save,
            "ahorro_pct_ingreso": str(self.save_pct),
        }

    def describe(self) -> list[str]:
        """La ficha de reglas en lenguaje simple."""
        base = self.base_currency
        lines = [
            f"Puede hacer: {', '.join(sorted(a.value.replace('_', ' ') for a in self.allowed_actions))}.",
            f"Sin preguntarte: hasta {fmt(self.auto_up_to, base)} por operación y "
            f"{fmt(self.auto_daily_limit, base)} en 24 horas.",
            f"Nunca: más de {fmt(self.max_per_operation, base)} en una operación.",
            f"Presupuesto de pagos en 30 días: {fmt(self.budget_30_days, base)}; por encima, te pregunta.",
            f"Paga a: {', '.join(sorted(self.payees)) or 'nadie todavía'}. "
            f"Con un destinatario nuevo: {self.unknown_payee}.",
            f"Si la orden nace de un documento o mensaje externo: {self.external_content}.",
        ]
        for currency, amount in sorted(self.reserves.items()):
            lines.append(f"Reserva intocable: {fmt(amount, currency)}.")
        lines.append(
            f"Apartar en tus alcancías: solo, hasta el {self.save_pct} % de tu último ingreso."
            if self.auto_save else "Apartar en tus alcancías: te pregunta."
        )
        lines.append(
            "Congelar la tarjeta: " + ("automático." if self.auto_freeze_card else "te pregunta.")
        )
        lines.append(
            f"Una aprobación vence en {self.approval_minutes} minutos y se anula si el precio "
            f"empeora más de {self.max_price_drift_pct} %."
        )
        return lines
