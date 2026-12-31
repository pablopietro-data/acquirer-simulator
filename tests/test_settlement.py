import unittest
from decimal import Decimal

from acquirer import config
from acquirer.settlement import settle
from acquirer.store import Store


def store_with_payments() -> Store:
    store = Store()
    store.create_payment("acct_centro", Decimal("100.00"), "pix", None, 1,
                         "2026-10-01T10:00:00")
    store.create_payment("acct_centro", Decimal("200.00"), "credit", "visa", 1,
                         "2026-10-01T11:00:00")
    store.create_payment("acct_centro", Decimal("50.00"), "debit", "elo", 1,
                         "2026-10-01T12:00:00")
    return store


class SettlementWindowTest(unittest.TestCase):
    def test_each_method_settles_on_its_own_window(self):
        store = store_with_payments()
        settle(store, "2026-10-01")
        self.assertEqual(len(store.payouts), 1)  # pix only
        settle(store, "2026-10-02")
        self.assertEqual(len(store.payouts), 2)  # plus debit
        settle(store, "2026-10-31")
        self.assertEqual(len(store.payouts), 3)  # plus credit

    def test_a_payout_is_not_created_twice(self):
        store = store_with_payments()
        settle(store, "2026-10-01")
        settle(store, "2026-10-01")
        self.assertEqual(len(store.payouts), 1)


class SplitSettlementTest(unittest.TestCase):
    def test_split_payment_pays_both_recipients(self):
        store = Store()
        store.create_payment("acct_online", Decimal("1000.00"), "pix", None, 1,
                             "2026-10-01T10:00:00",
                             splits=[{"recipient": "acct_marketplace", "percentage": "15"}])
        settle(store, "2026-10-01")
        recipients = {payout.recipient for payout in store.payouts.values()}
        self.assertEqual(recipients, {"acct_online", "acct_marketplace"})
        marketplace = next(p for p in store.payouts.values()
                           if p.recipient == "acct_marketplace")
        self.assertEqual(marketplace.gross_amount, Decimal("150.00"))
        merchant = next(p for p in store.payouts.values() if p.recipient == "acct_online")
        self.assertEqual(merchant.gross_amount, Decimal("850.00"))
        self.assertEqual(merchant.gross_amount + marketplace.gross_amount, Decimal("1000.00"))


class AdjustmentSettlementTest(unittest.TestCase):
    def test_refund_on_a_settled_payment_lands_in_the_next_payout(self):
        store = Store()
        payment = store.create_payment("acct_centro", Decimal("100.00"), "pix", None, 1,
                                       "2026-10-01T10:00:00")
        settle(store, "2026-10-01")
        store.create_adjustment("refund", payment, Decimal("40.00"), "return",
                                "2026-10-02T09:00:00")
        settle(store, "2026-10-02")
        second = [p for p in store.payouts.values() if p.settlement_date == "2026-10-02"][0]
        self.assertEqual(second.lines[0].kind, "refund")
        self.assertEqual(second.lines[0].gross_amount, Decimal("-40.00"))
        self.assertEqual(second.net_amount, Decimal("-39.60"))  # MDR comes back too

    def test_refund_before_settlement_reduces_the_same_payout(self):
        store = Store()
        payment = store.create_payment("acct_centro", Decimal("100.00"), "credit", "visa", 1,
                                       "2026-10-01T10:00:00")
        store.create_adjustment("refund", payment, Decimal("100.00"), "return",
                                "2026-10-05T09:00:00")
        settle(store, "2026-10-31")
        payout = list(store.payouts.values())[0]
        # the payment and its refund land in the same payout and cancel out
        self.assertEqual(payout.net_amount, Decimal("0.00"))

    def test_chargeback_carries_the_dispute_fee(self):
        store = Store()
        payment = store.create_payment("acct_centro", Decimal("100.00"), "pix", None, 1,
                                       "2026-10-01T10:00:00")
        settle(store, "2026-10-01")
        store.create_adjustment("chargeback", payment, Decimal("100.00"), "fraud",
                                "2026-10-03T09:00:00")
        settle(store, "2026-10-03")
        payout = [p for p in store.payouts.values() if p.settlement_date == "2026-10-03"][0]
        self.assertEqual(payout.net_amount,
                         -(Decimal("100.00") + config.CHARGEBACK_FEE))


if __name__ == "__main__":
    unittest.main()
