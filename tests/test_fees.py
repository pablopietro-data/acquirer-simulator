import unittest
from decimal import Decimal

from acquirer import config, fees


class FeeRateTest(unittest.TestCase):
    def test_pix_rate(self):
        self.assertEqual(fees.mdr_rate("pix"), Decimal("0.0099"))

    def test_boleto_has_no_mdr(self):
        self.assertEqual(fees.mdr_rate("boleto"), Decimal("0"))

    def test_credit_rate_depends_on_brand(self):
        self.assertEqual(fees.mdr_rate("credit", "visa"), Decimal("0.0319"))
        self.assertEqual(fees.mdr_rate("credit", "amex"), Decimal("0.0399"))

    def test_installments_add_to_the_rate(self):
        self.assertEqual(fees.mdr_rate("credit", "visa", 1), Decimal("0.0319"))
        self.assertEqual(fees.mdr_rate("credit", "visa", 3), Decimal("0.0359"))
        self.assertEqual(fees.mdr_rate("credit", "visa", 12), Decimal("0.0459"))

    def test_unknown_brand_is_rejected(self):
        with self.assertRaises(ValueError):
            fees.mdr_rate("credit", "diners")

    def test_unknown_method_is_rejected(self):
        with self.assertRaises(ValueError):
            fees.mdr_rate("cheque")


class FeeAmountTest(unittest.TestCase):
    def test_fee_is_rounded_to_the_cent(self):
        fee = fees.calculate_fee(Decimal("100.00"), "pix")
        self.assertEqual(fee["mdr_amount"], Decimal("0.99"))
        self.assertEqual(fee["total"], Decimal("0.99"))

    def test_boleto_charges_the_fixed_fee_only(self):
        fee = fees.calculate_fee(Decimal("250.00"), "boleto")
        self.assertEqual(fee["mdr_amount"], Decimal("0.00"))
        self.assertEqual(fee["fixed_fee"], Decimal("1.90"))
        self.assertEqual(fee["total"], Decimal("1.90"))

    def test_installment_sale_costs_more_than_a_single_payment(self):
        single = fees.calculate_fee(Decimal("1000.00"), "credit", "visa", 1)
        twelve = fees.calculate_fee(Decimal("1000.00"), "credit", "visa", 12)
        self.assertEqual(single["total"], Decimal("31.90"))
        self.assertEqual(twelve["total"], Decimal("45.90"))


class SplitTest(unittest.TestCase):
    def test_legs_add_up_to_the_payment(self):
        legs = fees.allocate_splits(
            Decimal("1000.00"), Decimal("0.0319"), Decimal("0.00"),
            [{"recipient": "acct_marketplace", "percentage": "15"}],
        )
        self.assertEqual(sum(leg["gross_amount"] for leg in legs), Decimal("1000.00"))
        self.assertEqual(legs[0]["recipient"], None)  # the merchant leg comes first
        self.assertEqual(legs[1]["gross_amount"], Decimal("150.00"))

    def test_partner_leg_carries_mdr_on_its_own_gross(self):
        legs = fees.allocate_splits(
            Decimal("200.00"), Decimal("0.0500"), Decimal("0.00"),
            [{"recipient": "acct_marketplace", "percentage": "10"}],
        )
        partner = legs[1]
        self.assertEqual(partner["gross_amount"], Decimal("20.00"))
        self.assertEqual(partner["mdr_amount"], Decimal("1.00"))
        self.assertEqual(partner["net_amount"], Decimal("19.00"))

    def test_fixed_fee_stays_with_the_merchant(self):
        legs = fees.allocate_splits(
            Decimal("300.00"), Decimal("0.0000"), Decimal("1.90"),
            [{"recipient": "acct_logistics", "percentage": "5"}],
        )
        self.assertEqual(legs[0]["fixed_fee"], Decimal("1.90"))
        self.assertEqual(legs[1]["fixed_fee"], Decimal("0.00"))

    def test_rounding_remainder_goes_to_the_merchant(self):
        legs = fees.allocate_splits(
            Decimal("100.00"), Decimal("0.0199"), Decimal("0.00"),
            [{"recipient": "acct_marketplace", "percentage": "33.33"},
             {"recipient": "acct_logistics", "percentage": "3.33"}],
        )
        self.assertEqual(sum(leg["gross_amount"] for leg in legs), Decimal("100.00"))
        self.assertEqual(fees.totals(legs)["total"],
                         sum(leg["mdr_amount"] for leg in legs) + sum(leg["fixed_fee"] for leg in legs))


if __name__ == "__main__":
    unittest.main()
