import unittest
from datetime import date
from decimal import Decimal

from belo_sim import PriceBook
from candado.breakeven import Need, analyze, find_need
from candado.port import Obligation

from .helpers import convert, make

ZERO, TEN = Decimal("0"), Decimal("0.10")


class Estimates(unittest.TestCase):
    def setUp(self):
        self.book = PriceBook.from_snapshot()

    def analyze(self, currency, need=None, amount="1000"):
        return analyze(
            Decimal(amount), currency,
            self.book.rate(currency, "USDT"), self.book.rate("USDT", currency),
            ZERO, TEN, need,
        )

    def test_days_to_recover_per_currency(self):
        expected = {"ARGt": 46, "BRAt": 55, "COLt": 86, "MEXt": 111,
                    "CHLt": 111, "BOLt": 121, "PERt": 188}
        found = {c: self.analyze(c).days_to_recover for c in expected}
        self.assertEqual(found, expected)

    def test_soles_example_loses_about_45(self):
        result = self.analyze("PERt", Need("alquiler", 12, Decimal("991")))
        self.assertEqual(result.round_trip_cost_pct, Decimal("4.80"))
        self.assertEqual(result.net_at_need, Decimal("-45.01"))

    def test_without_extra_yield_it_never_recovers(self):
        result = analyze(
            Decimal("100"), "PERt", self.book.rate("PERt", "USDT"),
            self.book.rate("USDT", "PERt"), TEN, TEN, None,
        )
        self.assertIsNone(result.days_to_recover)

    def test_find_need_accumulates_by_due_date(self):
        today = date(2026, 11, 27)
        bills = [
            Obligation("$b", Decimal("1500"), "PERt", date(2026, 12, 9), "alquiler"),
            Obligation("$a", Decimal("99"), "PERt", date(2026, 12, 5), "internet"),
        ]
        need = find_need(Decimal("608"), bills, today)
        self.assertEqual((need.label, need.days, need.shortfall), ("alquiler", 12, Decimal("991")))
        self.assertIsNone(find_need(Decimal("1599"), bills, today))
        self.assertIsNone(find_need(Decimal("608"), bills, today, within_days=10))


class InsideTheGate(unittest.TestCase):
    def test_saving_money_needed_soon_is_flagged_with_figures(self):
        gate, _, _ = make({"PERt": "1258"})
        record = convert(gate, "1000.00", "PERt", "USDT")
        self.assertIn("NO_SE_RECUPERA_A_TIEMPO", record.decision.codes())
        message = next(
            f.message for f in record.decision.findings if f.code == "NO_SE_RECUPERA_A_TIEMPO"
        )
        for figure in ("188 días", "12 días", "S/ 991.00", "S/ 45.01"):
            self.assertIn(figure, message)

    def test_spare_money_is_not_flagged(self):
        gate, _, _ = make({"PERt": "5000"})
        record = convert(gate, "1000.00", "PERt", "USDT")
        self.assertNotIn("NO_SE_RECUPERA_A_TIEMPO", record.decision.codes())
        self.assertIn("COSTO_DE_CAMBIO", record.decision.codes())


if __name__ == "__main__":
    unittest.main()
