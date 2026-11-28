import unittest
from decimal import Decimal

from belo_sim import PriceBook
from candado import ApprovalError, AuditLog, Status

from .helpers import convert, make, pay

RICH = {"PERt": "5000", "USDT": "1200"}


def approve(gate, record):
    """Lo que hace la interfaz de la persona: aprueba lo que está viendo."""
    return gate.approve(record.proposal.id, record.approval_token())


class Approvals(unittest.TestCase):
    def setUp(self):
        self.gate, self.bank, self.clock = make(RICH)
        self.record = pay(self.gate, "1500.00", "$arrendador")
        self.id = self.record.proposal.id

    def balance(self):
        return self.bank.balances()["PERt"]

    def test_approval_executes_exactly_once(self):
        self.assertIs(approve(self.gate, self.record).status, Status.EXECUTED)
        with self.assertRaises(ApprovalError):
            approve(self.gate, self.record)
        self.assertEqual(self.balance(), Decimal("3850.00"))

    def test_wrong_code_moves_nothing(self):
        with self.assertRaises(ApprovalError):
            self.gate.approve(self.id, "codigo-incorrecto")
        self.assertEqual(self.balance(), Decimal("5350.00"))

    def test_code_of_another_proposal_does_not_work(self):
        other = pay(self.gate, "1400.00", "$tienda_tech")
        with self.assertRaises(ApprovalError):
            self.gate.approve(self.id, other.approval_token())

    def test_approval_expires(self):
        self.clock.advance(minutes=16)
        self.assertIs(approve(self.gate, self.record).status, Status.EXPIRED)
        self.assertEqual(self.balance(), Decimal("5350.00"))

    def test_expired_proposals_leave_the_pending_list(self):
        self.clock.advance(minutes=16)
        self.assertEqual(self.gate.pending(), [])

    def test_rejected_cannot_be_approved(self):
        self.gate.reject(self.id)
        with self.assertRaises(ApprovalError):
            approve(self.gate, self.record)

    def test_pause_stops_an_already_pending_operation(self):
        self.gate.pause()
        self.assertIs(approve(self.gate, self.record).status, Status.BLOCKED)
        self.assertEqual(self.balance(), Decimal("5350.00"))


class RecheckAtApproval(unittest.TestCase):
    def test_balance_spent_in_between_blocks(self):
        gate, _, _ = make({"PERt": "2000"}, presupuesto_30_dias="9000")
        first = pay(gate, "1500.00", "$arrendador")
        second = pay(gate, "1400.00", "$tienda_tech")
        approve(gate, first)
        result = approve(gate, second)
        self.assertIs(result.status, Status.BLOCKED)
        self.assertIn("SIN_SALDO", result.decision.codes())

    def test_new_warnings_require_a_second_approval(self):
        gate, _, _ = make(RICH)
        rent = pay(gate, "1500.00", "$arrendador")
        shop = pay(gate, "300.00", "$tienda_tech")
        approve(gate, rent)
        seen_before = shop.approval_token()
        result = gate.approve(shop.proposal.id, seen_before)
        self.assertIs(result.status, Status.PENDING)
        self.assertIn("SOBRE_PRESUPUESTO", result.decision.codes())
        with self.assertRaises(ApprovalError):
            gate.approve(shop.proposal.id, seen_before)
        self.assertIs(approve(gate, result).status, Status.EXECUTED)

    def test_worse_price_cancels_the_approval(self):
        gate, bank, _ = make(RICH)
        record = convert(gate, "100.00")
        bank.prices = bank.prices.with_pair("USDT/PERt", "3.30", "3.571429")
        self.assertIs(approve(gate, record).status, Status.EXPIRED)
        self.assertEqual(bank.balances()["USDT"], Decimal("1225.00"))

    def test_price_within_tolerance_still_executes(self):
        gate, bank, _ = make(RICH)
        record = convert(gate, "100.00")
        bank.prices = bank.prices.with_pair("USDT/PERt", "3.39", "3.571429")
        result = approve(gate, record)
        self.assertIs(result.status, Status.EXECUTED)
        self.assertEqual(result.received, Decimal("339.00"))


class Failures(unittest.TestCase):
    def test_bank_error_is_reported_and_still_counts(self):
        gate, bank, _ = make(RICH, limite_automatico_24h="100", automatico_hasta="100")
        bank.fail_next = True
        failed = pay(gate, "60.00")
        self.assertIs(failed.status, Status.FAILED)
        self.assertEqual(bank.balances()["PERt"], Decimal("5350.00"))
        # Pudo haber ocurrido en el banco: sigue contando para el límite.
        self.assertIn("LIMITE_AUTOMATICO", pay(gate, "61.00").decision.codes())

    def test_error_while_valuing_leaves_nothing_pending(self):
        gate, bank, _ = make(RICH)
        real, calls = bank.reference_rate, []

        def flaky(source, target):
            calls.append(1)
            if len(calls) > 1:  # funciona al evaluar y falla al ejecutar
                raise OSError("sin red")
            return real(source, target)

        bank.reference_rate = flaky
        record = pay(gate, "10.00", "$tienda_tech", "USDT")
        self.assertIs(record.status, Status.FAILED)
        self.assertEqual(gate.pending(), [])
        self.assertEqual(bank.balances()["USDT"], Decimal("1225.00"))

    def test_simulator_never_executes_a_proposal_twice(self):
        gate, bank, _ = make(RICH)
        record = pay(gate, "99.00")
        after = bank.balances()
        self.assertEqual(bank.execute(record.proposal).tx_id, record.tx_id)
        self.assertEqual(bank.balances(), after)


class Audit(unittest.TestCase):
    def setUp(self):
        gate, _, _ = make(RICH)
        pay(gate, "99.00")
        pay(gate, "10.00", "$desconocido")
        self.gate = gate

    def test_chain_is_valid(self):
        self.assertTrue(AuditLog.verify(self.gate.audit.entries()))

    def test_edit_is_detected(self):
        entries = self.gate.audit.entries()
        entries[1]["data"]["que"] = "Pagar S/ 1.00 a $internet_casa"
        self.assertFalse(AuditLog.verify(entries))

    def test_removed_entry_is_detected(self):
        entries = self.gate.audit.entries()
        del entries[1]
        self.assertFalse(AuditLog.verify(entries))

    def test_callers_get_a_copy(self):
        self.gate.audit.entries()[0]["event"] = "otra"
        self.assertTrue(AuditLog.verify(self.gate.audit.entries()))


class Prices(unittest.TestCase):
    def test_snapshot_direction(self):
        book = PriceBook.from_snapshot()
        sell = book.rate("USDT", "PERt")
        buy = book.rate("PERt", "USDT")
        self.assertEqual(sell.quantize(Decimal("0.01")), Decimal("3.40"))
        self.assertLess(sell * buy, 1)  # ir y volver siempre cuesta


if __name__ == "__main__":
    unittest.main()
