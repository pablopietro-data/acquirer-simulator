import json
import unittest

from acquirer import config
from acquirer.api import Api, ApiError
from acquirer.store import Store

KEY = config.MERCHANTS["acct_centro"]["api_key"]


def headers(merchant: str = "acct_centro", **extra) -> dict:
    return {"Authorization": f"Bearer {config.MERCHANTS[merchant]['api_key']}", **extra}


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.api = Api(self.store)

    def post(self, path, body=None, merchant="acct_centro", **extra):
        return self.api.handle("POST", path, headers(merchant, **extra), body or {})

    def get(self, path, merchant="acct_centro"):
        return self.api.handle("GET", path, headers(merchant), {})


class AuthTest(ApiTestCase):
    def test_missing_key_is_rejected(self):
        with self.assertRaises(ApiError) as error:
            self.api.handle("GET", "/v1/payments", {}, {})
        self.assertEqual(error.exception.status, 401)

    def test_unknown_key_is_rejected(self):
        with self.assertRaises(ApiError) as error:
            self.api.handle("GET", "/v1/payments", {"Authorization": "Bearer nope"}, {})
        self.assertEqual(error.exception.status, 401)

    def test_health_needs_no_key(self):
        status, payload, _ = self.api.handle("GET", "/health", {}, {})
        self.assertEqual(status, 200)
        self.assertEqual(payload["status"], "ok")

    def test_unknown_route_is_404(self):
        with self.assertRaises(ApiError) as error:
            self.get("/v1/nothing")
        self.assertEqual(error.exception.status, 404)


class PaymentTest(ApiTestCase):
    def test_pix_payment_gets_fee_and_settlement_date(self):
        status, payment, _ = self.post("/v1/payments", {
            "amount": "100.00", "method": "pix", "captured_at": "2026-10-01T10:00:00"})
        self.assertEqual(status, 201)
        self.assertEqual(payment["fee"]["mdr_amount"], "0.99")
        self.assertEqual(payment["net_amount"], "99.01")
        self.assertEqual(payment["settlement_date"], "2026-10-01")
        self.assertEqual(payment["status"], "captured")

    def test_credit_settles_thirty_days_later(self):
        _, payment, _ = self.post("/v1/payments", {
            "amount": "500.00", "method": "credit", "brand": "visa",
            "installments": 3, "captured_at": "2026-10-01T10:00:00"})
        self.assertEqual(payment["settlement_date"], "2026-10-31")
        self.assertEqual(payment["fee"]["mdr_rate"], "0.0359")

    def test_amount_must_be_positive(self):
        with self.assertRaises(ApiError) as error:
            self.post("/v1/payments", {"amount": "0", "method": "pix"})
        self.assertEqual(error.exception.status, 422)

    def test_method_must_be_known(self):
        with self.assertRaises(ApiError):
            self.post("/v1/payments", {"amount": "10.00", "method": "cash"})

    def test_credit_requires_a_brand(self):
        with self.assertRaises(ApiError):
            self.post("/v1/payments", {"amount": "10.00", "method": "credit"})

    def test_installments_are_capped(self):
        with self.assertRaises(ApiError):
            self.post("/v1/payments", {"amount": "10.00", "method": "credit",
                                       "brand": "visa", "installments": 24})

    def test_installments_only_apply_to_credit(self):
        with self.assertRaises(ApiError):
            self.post("/v1/payments", {"amount": "10.00", "method": "pix",
                                       "installments": 3})

    def test_idempotency_key_returns_the_same_payment(self):
        payload = {"amount": "42.00", "method": "pix", "captured_at": "2026-10-01T10:00:00"}
        _, first, _ = self.post("/v1/payments", payload, **{"Idempotency-Key": "order-1"})
        _, second, _ = self.post("/v1/payments", payload, **{"Idempotency-Key": "order-1"})
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(len(self.store.payments), 1)

    def test_split_must_leave_something_to_the_merchant(self):
        with self.assertRaises(ApiError):
            self.post("/v1/payments", {
                "amount": "10.00", "method": "pix",
                "splits": [{"recipient": "acct_marketplace", "percentage": "100"}]})

    def test_split_creates_a_leg_per_recipient(self):
        _, payment, _ = self.post("/v1/payments", {
            "amount": "100.00", "method": "pix", "captured_at": "2026-10-01T10:00:00",
            "splits": [{"recipient": "acct_marketplace", "percentage": "10"}]})
        recipients = {leg["recipient"] for leg in payment["splits"]}
        self.assertEqual(recipients, {"acct_centro", "acct_marketplace"})


class AdjustmentTest(ApiTestCase):
    def setUp(self):
        super().setUp()
        _, self.payment, _ = self.post("/v1/payments", {
            "amount": "200.00", "method": "credit", "brand": "visa",
            "captured_at": "2026-10-01T10:00:00"})

    def test_refund_reduces_the_payment(self):
        status, refund, _ = self.post(f"/v1/payments/{self.payment['id']}/refunds",
                                      {"amount": "50.00"})
        self.assertEqual(status, 201)
        self.assertEqual(refund["amount"], "50.00")
        self.assertEqual(self.store.payments[self.payment["id"]].refunded_amount, 50)

    def test_full_refund_changes_the_status(self):
        self.post(f"/v1/payments/{self.payment['id']}/refunds", {})
        self.assertEqual(self.store.payments[self.payment["id"]].status, "refunded")

    def test_refund_above_the_captured_amount_is_rejected(self):
        with self.assertRaises(ApiError):
            self.post(f"/v1/payments/{self.payment['id']}/refunds", {"amount": "250.00"})

    def test_chargeback_sets_the_status(self):
        self.post(f"/v1/payments/{self.payment['id']}/chargebacks",
                  {"reason": "fraud"})
        self.assertEqual(self.store.payments[self.payment["id"]].status, "chargeback")


class PayoutTest(ApiTestCase):
    def setUp(self):
        super().setUp()
        for amount in ("100.00", "300.00"):
            self.post("/v1/payments", {
                "amount": amount, "method": "pix", "captured_at": "2026-10-01T10:00:00"})

    def test_settlement_creates_a_payout_per_recipient(self):
        status, payload, _ = self.post("/v1/settlements", {"date": "2026-10-01"})
        self.assertEqual(status, 201)
        self.assertEqual(len(payload["data"]), 1)
        payout = payload["data"][0]
        self.assertEqual(payout["gross_amount"], "400.00")
        self.assertEqual(payout["fee_amount"], "3.96")
        self.assertEqual(payout["net_amount"], "396.04")
        self.assertEqual(payout["line_count"], 2)

    def test_payout_is_available_through_the_api(self):
        self.post("/v1/settlements", {"date": "2026-10-01"})
        _, listing, _ = self.get("/v1/payouts")
        self.assertEqual(listing["count"], 1)

    def test_settlement_report_is_csv(self):
        self.post("/v1/settlements", {"date": "2026-10-01"})
        status, body, content_type = self.get("/v1/settlements/2026-10-01/report.csv")
        self.assertEqual(status, 200)
        self.assertTrue(content_type.startswith("text/csv"))
        lines = body.strip().splitlines()
        self.assertEqual(len(lines), 3)  # header + two payment lines
        self.assertIn("payout_id", lines[0])

    def test_settlement_requires_a_valid_date(self):
        with self.assertRaises(ApiError):
            self.post("/v1/settlements", {"date": "01/10/2026"})

    def test_contract_is_public_to_key_holders(self):
        _, contract, _ = self.get("/v1/contracts")
        self.assertEqual(contract["settlement_days"]["credit"], 30)
        self.assertIn("visa", contract["mdr"]["credit"])


if __name__ == "__main__":
    unittest.main()
