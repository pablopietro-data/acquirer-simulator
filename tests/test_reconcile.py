import unittest
from collections import defaultdict
from datetime import date
from decimal import Decimal

from acquirer import fees
from reconcile.engine import Reconciliation, check_fees
from scenario import pipeline, statement


def small_run():
    return pipeline.run(date(2026, 10, 1), date(2026, 10, 12),
                        date(2026, 10, 25), seed=7, scale=0.6)


class EndToEndTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = small_run()
        cls.summary = cls.result.summary
        cls.found = defaultdict(set)
        for divergence in cls.result.reconciliation.divergences:
            cls.found[divergence["payout_id"]].add(divergence["category"])
        cls.resolved = {resolution["payout_id"]: resolution["rule"]
                        for resolution in cls.result.reconciliation.resolutions}

    def test_every_planted_defect_is_found(self):
        missed = [
            entry for entry in self.result.truth
            if entry["expected_category"] not in self.found[entry["payout_id"]]
            and self.resolved.get(entry["payout_id"]) != entry["expected_category"]
        ]
        self.assertEqual(missed, [], f"{len(missed)} planted defects were not classified")

    def test_nothing_is_left_unexplained(self):
        self.assertEqual(self.summary["unexplained"], 0)

    def test_closing_rate_is_above_the_target(self):
        self.assertGreaterEqual(self.summary["closing_rate_pct"], 99.9)

    def test_counts_add_up(self):
        total = (self.summary["matched_exact"] + self.summary["resolved"]
                 + self.summary["divergences"] + self.summary["unexplained"])
        self.assertEqual(total, self.summary["items"])

    def test_the_statement_has_lines(self):
        self.assertGreater(self.summary["statement_lines"], 20)

    def test_each_category_appears(self):
        categories = {bucket["category"] for bucket in self.summary["by_category"]}
        self.assertEqual(categories, {"MDR_OVERCHARGE", "PAYOUT_NOT_CREDITED",
                                      "AMOUNT_MISMATCH", "DUPLICATE_CREDIT"})

    def test_duplicate_credit_is_owed_back_to_the_acquirer(self):
        duplicates = [d for d in self.result.reconciliation.divergences
                      if d["category"] == "DUPLICATE_CREDIT"]
        self.assertTrue(all(d["side"] == "merchant" for d in duplicates))
        self.assertTrue(all(d["difference"] > 0 for d in duplicates))


class FeeCheckTest(unittest.TestCase):
    def setUp(self):
        self.payment = {
            "id": "pay_1", "method": "credit", "brand": "visa", "installments": 1,
        }

    def payout(self, mdr_rate: str, mdr_amount: str) -> dict:
        return {
            "id": "po_1", "recipient": "acct_centro",
            "lines": [{
                "payment_id": "pay_1", "kind": "payment", "method": "credit",
                "brand": "visa", "installments": 1, "gross_amount": "1000.00",
                "mdr_rate": mdr_rate, "mdr_amount": mdr_amount,
                "fixed_fee": "0.00", "net_amount": str(1000 - Decimal(mdr_amount)),
            }],
        }

    def test_contract_rate_passes(self):
        self.assertIsNone(check_fees(self.payout("0.0319", "31.90"), {"pay_1": self.payment}))

    def test_overcharge_is_flagged_with_the_difference(self):
        issue = check_fees(self.payout("0.0359", "35.90"), {"pay_1": self.payment})
        self.assertEqual(issue["category"], "MDR_OVERCHARGE")
        self.assertEqual(issue["difference"], Decimal("4.00"))
        self.assertIn("3.59%", issue["justification"])

    def test_undercharge_is_flagged_on_the_other_side(self):
        issue = check_fees(self.payout("0.0299", "29.90"), {"pay_1": self.payment})
        self.assertEqual(issue["category"], "MDR_UNDERCHARGE")
        self.assertEqual(issue["side"], "merchant")


class MatchingTest(unittest.TestCase):
    def payout(self, payout_id: str, net: str, date_: str = "2026-10-05") -> dict:
        return {"id": payout_id, "recipient": "acct_centro", "settlement_date": date_,
                "expected_credit_date": date_, "net_amount": net, "gross_amount": net,
                "lines": []}

    def line(self, document: str, amount: str, posted: str = "2026-10-05") -> dict:
        return {"posted_on": posted, "document": document,
                "amount": Decimal(amount), "description": "", "balance": None}

    def test_one_payout_credited_in_two_parts(self):
        reconciliation = Reconciliation(
            [], [self.payout("po_1", "100.00")],
            [self.line("po_1", "40.00"), self.line("po_1", "60.00")], "2026-10-31")
        summary = reconciliation.run()
        self.assertEqual(summary["resolved"], 1)
        self.assertEqual(reconciliation.resolutions[0]["rule"], "SPLIT_CREDIT")

    def test_late_credit_is_resolved_not_flagged(self):
        reconciliation = Reconciliation(
            [], [self.payout("po_1", "100.00")],
            [self.line("po_1", "100.00", "2026-10-07")], "2026-10-31")
        summary = reconciliation.run()
        self.assertEqual(summary["resolved"], 1)
        self.assertEqual(reconciliation.resolutions[0]["rule"], "SETTLEMENT_DELAY")

    def test_missing_credit_is_named(self):
        reconciliation = Reconciliation([], [self.payout("po_1", "100.00")], [],
                                        "2026-10-31")
        summary = reconciliation.run()
        self.assertEqual(summary["divergences"], 1)
        self.assertEqual(summary["by_category"][0]["category"], "PAYOUT_NOT_CREDITED")

    def test_extra_credit_is_a_duplicate(self):
        reconciliation = Reconciliation(
            [], [self.payout("po_1", "100.00")],
            [self.line("po_1", "100.00"), self.line("po_1", "100.00")], "2026-10-31")
        summary = reconciliation.run()
        self.assertEqual(summary["matched_exact"], 1)
        self.assertEqual(summary["divergences"], 1)
        self.assertEqual(summary["by_category"][0]["category"], "DUPLICATE_CREDIT")

    def test_unknown_credit_is_unmatched(self):
        reconciliation = Reconciliation([], [], [self.line("po_9", "100.00")],
                                        "2026-10-31")
        summary = reconciliation.run()
        self.assertEqual(summary["by_category"][0]["category"], "UNMATCHED_CREDIT")


class StatementTest(unittest.TestCase):
    def test_csv_round_trip(self):
        import tempfile
        from pathlib import Path

        result = small_run()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "statement.csv"
            statement.write_csv(result.statement_lines, path)
            rows = statement.read_csv(path)
        self.assertEqual(len(rows), len(result.statement_lines))
        self.assertEqual(rows[0]["amount"], result.statement_lines[0]["amount"])


if __name__ == "__main__":
    unittest.main()
