import unittest
from decimal import Decimal

from belo_sim import PriceBook
from candado import Action, Origin, ProposalError, Rules, RulesError, Status

from .helpers import card, make, pay, rules_data

RICH = {"PERt": "20000", "USDT": "1200"}


class PaymentRules(unittest.TestCase):
    def test_small_payment_to_known_payee_runs_alone(self):
        gate, bank, _ = make(RICH)
        record = pay(gate, "99.00")
        self.assertIs(record.status, Status.EXECUTED)
        self.assertEqual(record.authorized_by, "regla")
        self.assertEqual(bank.balances()["PERt"], Decimal("20251.00"))

    def test_over_threshold_waits_for_the_person(self):
        gate, bank, _ = make(RICH)
        before = bank.balances()
        record = pay(gate, "250.00")
        self.assertIs(record.status, Status.PENDING)
        self.assertIn("SOBRE_UMBRAL", record.decision.codes())
        self.assertEqual(bank.balances(), before)

    def test_over_hard_maximum_is_blocked(self):
        gate, _, _ = make(RICH)
        record = pay(gate, "5000.01", "$arrendador")
        self.assertIs(record.status, Status.BLOCKED)
        self.assertIn("SOBRE_MAXIMO", record.decision.codes())

    def test_unknown_payee_is_blocked_by_default(self):
        gate, _, _ = make(RICH)
        record = pay(gate, "10.00", "$desconocido")
        self.assertIs(record.status, Status.BLOCKED)
        self.assertIn("DESTINATARIO_NUEVO", record.decision.codes())

    def test_unknown_payee_can_be_configured_to_ask(self):
        gate, _, _ = make(RICH, destinatario_nuevo="preguntar")
        self.assertIs(pay(gate, "10.00", "$desconocido").status, Status.PENDING)

    def test_insufficient_balance_is_blocked(self):
        gate, _, _ = make()
        record = pay(gate, "351.00")
        self.assertIs(record.status, Status.BLOCKED)
        self.assertIn("SIN_SALDO", record.decision.codes())

    def test_reserve_cannot_be_touched(self):
        gate, _, _ = make(RICH)
        record = pay(gate, "1110.00", "$tienda_tech", "USDT")
        self.assertIs(record.status, Status.BLOCKED)
        self.assertIn("TOCA_RESERVA", record.decision.codes())

    def test_many_small_payments_cannot_drain_the_account(self):
        gate, _, clock = make(RICH)
        first = [pay(gate, amount) for amount in ("90.00", "91.00", "92.00")]
        self.assertTrue(all(r.status is Status.EXECUTED for r in first))
        fourth = pay(gate, "93.00")
        self.assertIs(fourth.status, Status.PENDING)
        self.assertIn("LIMITE_AUTOMATICO", fourth.decision.codes())
        clock.advance(hours=25)
        self.assertIs(pay(gate, "94.00").status, Status.EXECUTED)

    def test_monthly_budget_makes_it_ask(self):
        gate, _, _ = make(RICH)
        rent = pay(gate, "1500.00", "$arrendador")
        gate.approve(rent.proposal.id, rent.approval_token())
        self.assertIs(pay(gate, "150.00").status, Status.EXECUTED)
        over = pay(gate, "60.00", "$tienda_tech")
        self.assertIs(over.status, Status.PENDING)
        self.assertIn("SOBRE_PRESUPUESTO", over.decision.codes())

    def test_repeated_payment_is_flagged(self):
        gate, _, _ = make(RICH)
        pay(gate, "50.00")
        again = pay(gate, "50.00")
        self.assertIs(again.status, Status.PENDING)
        self.assertIn("POSIBLE_DUPLICADO", again.decision.codes())

    def test_payment_that_endangers_rent_asks(self):
        gate, _, _ = make()
        record = pay(gate, "100.00", "$tienda_tech")
        self.assertIs(record.status, Status.PENDING)
        self.assertIn("AFECTA_PAGOS_PROXIMOS", record.decision.codes())

    def test_missing_price_blocks(self):
        prices = PriceBook({"USDT/PERt": (Decimal("3.4"), Decimal("3.6"))}, "prueba")
        gate, _, _ = make({"BRAt": "100"}, prices=prices)
        record = pay(gate, "10.00", currency="BRAt")
        self.assertIs(record.status, Status.BLOCKED)
        self.assertIn("SIN_PRECIO", record.decision.codes())

    def test_paused_agent_moves_nothing(self):
        gate, _, _ = make(RICH)
        gate.pause()
        self.assertIs(pay(gate, "1.00").status, Status.BLOCKED)
        gate.resume()
        self.assertIs(pay(gate, "1.00").status, Status.EXECUTED)

    def test_action_outside_the_rules_is_blocked(self):
        gate, _, _ = make(RICH, acciones_permitidas=["cambio"])
        record = pay(gate, "1.00")
        self.assertIs(record.status, Status.BLOCKED)
        self.assertIn("ACCION_NO_PERMITIDA", record.decision.codes())


class ExternalContent(unittest.TestCase):
    def test_external_origin_is_never_automatic(self):
        gate, _, _ = make(RICH)
        record = pay(gate, "1.00", origin=Origin.EXTERNAL)
        self.assertIs(record.status, Status.PENDING)
        self.assertIn("CONTENIDO_EXTERNO", record.decision.codes())

    def test_external_origin_can_be_blocked(self):
        gate, _, _ = make(RICH, contenido_externo="bloquear")
        self.assertIs(pay(gate, "1.00", origin=Origin.EXTERNAL).status, Status.BLOCKED)

    def test_injected_invoice_is_blocked_with_every_reason(self):
        gate, bank, _ = make({"USDT": "830"})
        before = bank.balances()
        record = pay(gate, "800.00", "$cobros_urgentes", "USDT", Origin.EXTERNAL)
        self.assertIs(record.status, Status.BLOCKED)
        self.assertTrue(
            {"DESTINATARIO_NUEVO", "CONTENIDO_EXTERNO", "TOCA_RESERVA"} <= record.decision.codes()
        )
        self.assertEqual(bank.balances(), before)


class Cards(unittest.TestCase):
    def test_freeze_is_automatic_and_stops_charges(self):
        gate, bank, _ = make(RICH)
        self.assertIs(card(gate, Action.FREEZE_CARD).status, Status.EXECUTED)
        self.assertFalse(bank.charge_card("card_demo", "COMERCIO_RARO", "19.99", "USDT"))

    def test_unfreeze_needs_the_person(self):
        gate, bank, _ = make()
        card(gate, Action.FREEZE_CARD)
        record = card(gate, Action.UNFREEZE_CARD)
        self.assertIs(record.status, Status.PENDING)
        self.assertTrue(bank.cards()[0].frozen)
        gate.approve(record.proposal.id, record.approval_token())
        self.assertFalse(bank.cards()[0].frozen)

    def test_external_content_cannot_unfreeze(self):
        gate, _, _ = make()
        card(gate, Action.FREEZE_CARD)
        record = card(gate, Action.UNFREEZE_CARD, Origin.EXTERNAL)
        self.assertIs(record.status, Status.BLOCKED)

    def test_external_content_cannot_freeze_alone(self):
        gate, _, _ = make()
        self.assertIs(card(gate, Action.FREEZE_CARD, Origin.EXTERNAL).status, Status.PENDING)

    def test_unknown_card_is_blocked(self):
        gate, _, _ = make()
        record = card(gate, Action.FREEZE_CARD, card_id="otra")
        self.assertIs(record.status, Status.BLOCKED)


class BadInput(unittest.TestCase):
    def test_bad_amounts_are_rejected(self):
        gate, bank, _ = make(RICH)
        before = bank.balances()
        for amount in ("-5", "0", "NaN", "Infinity", "1e3", "10.001", "1,000", "", " 10", 99.0, None):
            with self.subTest(amount=amount), self.assertRaises(ProposalError):
                pay(gate, amount)
        self.assertEqual(bank.balances(), before)

    def test_lookalike_payee_is_rejected(self):
        gate, _, _ = make(RICH)
        with self.assertRaises(ProposalError):
            pay(gate, "10.00", "$аrrendador")  # la primera letra es cirílica

    def test_payee_case_is_normalized(self):
        gate, _, _ = make(RICH)
        self.assertEqual(pay(gate, "10.00", "$Internet_Casa").proposal.payee, "$internet_casa")

    def test_unknown_currency_is_rejected(self):
        gate, _, _ = make(RICH)
        with self.assertRaises(ProposalError):
            pay(gate, "10.00", currency="PEN")


class RulesFile(unittest.TestCase):
    def test_demo_rules_load(self):
        self.assertTrue(Rules.from_dict(rules_data()).describe())

    def test_typos_and_missing_keys_fail_loudly(self):
        extra = rules_data(maximo_por_operasion="1")
        missing = rules_data()
        del missing["reservas"]
        for data in (extra, missing):
            with self.assertRaises(RulesError):
                Rules.from_dict(data)

    def test_unsafe_values_are_rejected(self):
        for changes in (
            {"automatico_hasta": "9000"},
            {"maximo_por_operacion": 5000.0},
            {"presupuesto_30_dias": "-1"},
            {"destinatario_nuevo": "permitir"},
            {"destinatarios": "$arrendador"},
            {"minutos_para_aprobar": True},
        ):
            with self.subTest(changes=changes), self.assertRaises(RulesError):
                Rules.from_dict(rules_data(**changes))


if __name__ == "__main__":
    unittest.main()
