"""Alcancías, destinos de Belo y reglas que la persona cambia."""

import unittest
from decimal import Decimal

from candado import Action, AgentTools, Origin, Rules, RulesError, Status
from candado.rules import normalize_payee

from .helpers import make, pay, rules_data

WALLET = "0x" + "ab" * 20


def save(gate, amount, currency="USDT", goal="impuestos", origin=Origin.USER):
    return gate.submit(Action.SAVE, origin, amount=amount, currency=currency, goal=goal)


class Savings(unittest.TestCase):
    def setUp(self):
        self.gate, self.bank, _ = make(funds={"USDT": "1000.00"})  # un ingreso de 1,000

    def test_within_the_percentage_it_is_automatic(self):
        record = save(self.gate, "150.00")
        self.assertEqual(record.status, Status.EXECUTED)
        goal = next(g for g in self.bank.goals() if g.id == "impuestos")
        self.assertEqual(goal.balances["USDT"], Decimal("150.00"))
        self.assertEqual(self.bank.balances()["USDT"], Decimal("875.00"))

    def test_above_the_percentage_it_asks(self):
        record = save(self.gate, "150.01")
        self.assertEqual(record.status, Status.PENDING)
        self.assertIn("AHORRO_SOBRE_PORCENTAJE", record.decision.codes())
        self.assertEqual(self.gate.approve(record.proposal.id, record.approval_token()).status,
                         Status.EXECUTED)

    def test_it_never_touches_the_reserve_or_unknown_goals(self):
        self.assertIn("TOCA_RESERVA", save(self.gate, "950.00").decision.codes())
        self.assertEqual(save(self.gate, "10.00", goal="otra").status, Status.BLOCKED)

    def test_external_text_makes_it_ask(self):
        record = save(self.gate, "10.00", origin=Origin.EXTERNAL)
        self.assertEqual(record.status, Status.PENDING)

    def test_saving_does_not_use_the_spending_limits(self):
        save(self.gate, "150.00")
        self.assertEqual(pay(self.gate, "199.00").status, Status.PENDING)  # no hay soles de sobra
        self.assertEqual(pay(self.gate, "10.00", currency="USDT").status, Status.EXECUTED)


class Destinations(unittest.TestCase):
    def test_belo_destinations_are_understood(self):
        for value in ("$maria", "Ana.Perez@correo.pe", "0" * 22, "casa.perro.sol", WALLET.upper()):
            self.assertTrue(normalize_payee(value.replace("0X", "0x")), value)

    def test_odd_destinations_are_not(self):
        for value in ("maria", "$ma ria", "0" * 21, "0x1234", "a@b", "$mаria", 7, "x" * 90):
            with self.assertRaises(RulesError, msg=str(value)):
                normalize_payee(value)

    def test_a_crypto_address_always_asks(self):
        gate, _, _ = make(funds={"USDT": "500.00"}, destinatarios=[WALLET])
        record = pay(gate, "1.00", payee=WALLET, currency="USDT")
        self.assertEqual(record.status, Status.PENDING)
        self.assertIn("ENVIO_IRREVERSIBLE", record.decision.codes())

    def test_an_unknown_wallet_is_blocked(self):
        gate, _, _ = make(funds={"USDT": "500.00"})
        record = pay(gate, "1.00", payee=WALLET, currency="USDT")
        self.assertEqual(record.status, Status.BLOCKED)
        self.assertIn("DESTINATARIO_NUEVO", record.decision.codes())


class Editing(unittest.TestCase):
    def test_rules_round_trip(self):
        rules = Rules.from_dict(rules_data())
        self.assertEqual(Rules.from_dict(rules.to_dict()), rules)

    def test_a_stricter_rule_applies_to_what_was_pending(self):
        gate, bank, _ = make(funds={"PERt": "1000.00"})
        record = pay(gate, "300.00")
        gate.set_rules(Rules.from_dict(rules_data(destinatarios=[])))
        result = gate.approve(record.proposal.id, record.approval_token())
        self.assertEqual(result.status, Status.BLOCKED)
        self.assertEqual(bank.balances()["PERt"], Decimal("1350.00"))

    def test_the_agent_has_no_tool_to_change_them(self):
        names = {tool["name"] for tool in AgentTools.definitions()}
        self.assertFalse({n for n in names if "rule" in n} - {"rules_summary"})

    def test_after_reading_documents_nothing_moves_alone_except_freezing(self):
        gate, _, _ = make(funds={"USDT": "1000.00"})
        agent = AgentTools(gate, Origin.USER)
        agent.call("inbox_documents")
        saved = agent.call("propose_savings", {
            "amount": "10.00", "currency": "USDT", "goal": "impuestos", "reason": "x"})
        frozen = agent.call("propose_card_freeze", {"card_id": "card_demo", "reason": "x"})
        self.assertEqual(saved["result"]["status"], "pendiente")
        self.assertEqual(frozen["result"]["status"], "ejecutada")
        unfrozen = agent.call("propose_card_unfreeze", {"card_id": "card_demo", "reason": "x"})
        self.assertEqual(unfrozen["result"]["status"], "bloqueada")


if __name__ == "__main__":
    unittest.main()
