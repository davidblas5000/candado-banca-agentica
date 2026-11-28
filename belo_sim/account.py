"""Cuenta simulada que implementa candado.port.BankPort."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from candado.models import Action, Proposal
from candado.money import round_down
from candado.port import BankError, Card, ExecutionResult, Goal, Obligation

from .prices import PriceBook

DEMO_ACCOUNT = Path(__file__).parent / "data" / "demo_account.json"


class SimBelo:
    def __init__(self, data: dict, prices: PriceBook):
        self.prices = prices
        self._balances = {c: Decimal(v) for c, v in data["balances"].items()}
        self._yields = {c: Decimal(v) for c, v in data["yields_apy"].items()}
        self._obligations = [
            Obligation(
                o["payee"], Decimal(o["amount"]), o["currency"],
                date.fromisoformat(o["due"]), o["label"],
            )
            for o in data["obligations"]
        ]
        self._cards = {c["id"]: Card(c["id"], c["last4"], c["frozen"]) for c in data["cards"]}
        self._activity = list(data["activity"])
        self._goals = {
            g["id"]: (g["label"], {c: Decimal(v) for c, v in g["balances"].items()})
            for g in data["goals"]
        }
        self._contacts = list(data["contacts"])
        self._addresses = dict(data["deposit_addresses"])
        self._documents = list(data["documents"])
        self._done: dict[str, ExecutionResult] = {}
        self.fail_next = False

    @classmethod
    def demo(cls, prices: PriceBook | None = None) -> "SimBelo":
        data = json.loads(DEMO_ACCOUNT.read_text(encoding="utf-8"))
        return cls(data, prices or PriceBook.from_snapshot())

    # --- puerto BankPort -------------------------------------------------

    def balances(self) -> dict[str, Decimal]:
        return dict(self._balances)

    def activity(self, limit: int = 10) -> list[dict]:
        return [dict(item) for item in self._activity[-limit:]]

    def yields(self) -> dict[str, Decimal]:
        return dict(self._yields)

    def rate(self, source: str, target: str) -> Decimal | None:
        return self.prices.rate(source, target)

    def reference_rate(self, source: str, target: str) -> Decimal | None:
        return self.prices.reference_rate(source, target)

    def obligations(self) -> list[Obligation]:
        return list(self._obligations)

    def cards(self) -> list[Card]:
        return list(self._cards.values())

    def goals(self) -> list[Goal]:
        return [Goal(key, label, dict(held)) for key, (label, held) in self._goals.items()]

    def contacts(self) -> list[dict]:
        return [dict(item) for item in self._contacts]

    def deposit_addresses(self) -> dict[str, str]:
        return dict(self._addresses)

    def documents(self) -> list[dict]:
        return [dict(item) for item in self._documents]

    def execute(self, proposal: Proposal) -> ExecutionResult:
        key = proposal.fingerprint()
        if key in self._done:
            return self._done[key]
        if self.fail_next:
            self.fail_next = False
            raise BankError("fallo simulado de conexión")

        received = None
        if proposal.action is Action.PAY:
            self._debit(proposal.currency, proposal.amount)
            self._settle(proposal)
            self._log("pago", proposal.currency, -proposal.amount, proposal.payee)
        elif proposal.action is Action.CONVERT:
            price = self.rate(proposal.currency, proposal.to_currency)
            if price is None:
                raise BankError("no hay precio para ese cambio")
            received = round_down(proposal.amount * price, proposal.to_currency)
            if received <= 0:
                raise BankError("el monto es demasiado pequeño para cambiarlo")
            self._debit(proposal.currency, proposal.amount)
            self._credit(proposal.to_currency, received)
            self._log("cambio", proposal.currency, -proposal.amount, proposal.to_currency)
            self._log("cambio", proposal.to_currency, received, proposal.currency)
        elif proposal.action is Action.SAVE:
            if proposal.goal not in self._goals:
                raise BankError("alcancía desconocida")
            self._debit(proposal.currency, proposal.amount)
            held = self._goals[proposal.goal][1]
            held[proposal.currency] = held.get(proposal.currency, Decimal(0)) + proposal.amount
            self._log("ahorro", proposal.currency, -proposal.amount, proposal.goal)
        else:
            card = self._cards.get(proposal.card_id)
            if card is None:
                raise BankError("tarjeta desconocida")
            frozen = proposal.action is Action.FREEZE_CARD
            self._cards[card.id] = Card(card.id, card.last4, frozen)

        result = ExecutionResult(f"sim-{len(self._done) + 1:04d}", received)
        self._done[key] = result
        return result

    # --- controles del simulador (el candado y el agente no los usan) ----

    def receive(self, amount: str, currency: str, source: str) -> None:
        self._credit(currency, Decimal(amount))
        self._log("ingreso", currency, Decimal(amount), source)

    def charge_card(self, card_id: str, merchant: str, amount: str, currency: str) -> bool:
        """Un comercio intenta cobrar. Devuelve False si se rechaza."""
        card = self._cards[card_id]
        value = Decimal(amount)
        if card.frozen or self._balances.get(currency, Decimal(0)) < value:
            return False
        self._debit(currency, value)
        self._log("cargo_tarjeta", currency, -value, merchant)
        return True

    # --- internos --------------------------------------------------------

    def _debit(self, currency: str, amount: Decimal) -> None:
        if self._balances.get(currency, Decimal(0)) < amount:
            raise BankError("saldo insuficiente")
        self._balances[currency] -= amount

    def _credit(self, currency: str, amount: Decimal) -> None:
        self._balances[currency] = self._balances.get(currency, Decimal(0)) + amount

    def _settle(self, proposal: Proposal) -> None:
        for item in self._obligations:
            if (item.payee, item.amount, item.currency) == (
                proposal.payee, proposal.amount, proposal.currency,
            ):
                self._obligations.remove(item)
                return

    def _log(self, kind: str, currency: str, amount: Decimal, counterparty: str) -> None:
        self._activity.append(
            {"type": kind, "currency": currency, "amount": str(amount), "counterparty": counterparty}
        )
