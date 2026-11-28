import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

from belo_sim import SimBelo
from candado import Action, Gate, Origin, Rules

ROOT = Path(__file__).resolve().parent.parent
LIMA = timezone(timedelta(hours=-5))


class Clock:
    def __init__(self):
        self.now = datetime(2026, 11, 27, 20, 0, tzinfo=LIMA)

    def __call__(self):
        return self.now

    def advance(self, **delta):
        self.now += timedelta(**delta)


def rules_data(**changes) -> dict:
    data = json.loads((ROOT / "rules.demo.json").read_text(encoding="utf-8"))
    data.update(changes)
    return data


def make(funds: dict | None = None, prices=None, **rule_changes):
    """La cuenta demo empieza con S/ 350.00 y 25.00 USDT; `funds` agrega saldo."""
    bank = SimBelo.demo(prices)
    for currency, amount in (funds or {}).items():
        bank.receive(amount, currency, "fondeo_de_prueba")
    clock = Clock()
    gate = Gate(bank, Rules.from_dict(rules_data(**rule_changes)), clock=clock)
    return gate, bank, clock


def pay(gate, amount, payee="$internet_casa", currency="PERt", origin=Origin.USER):
    return gate.submit(Action.PAY, origin, amount=amount, currency=currency, payee=payee)


def convert(gate, amount, source="USDT", target="PERt", origin=Origin.USER):
    return gate.submit(
        Action.CONVERT, origin, amount=amount, currency=source, to_currency=target
    )


def card(gate, action, origin=Origin.USER, card_id="card_demo"):
    return gate.submit(action, origin, card_id=card_id)
