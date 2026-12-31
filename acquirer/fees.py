"""MDR and split arithmetic.

Two rules keep the money honest: every rate comes from the contract in
``config``, and every amount is rounded once, at the cent, with HALF_UP. The
reconciliation recomputes each payout line with these same functions, so a
payout that was charged above contract shows up as a number, not as a hunch.
"""

from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP

from . import config

CENT = Decimal("0.01")
ZERO = Decimal("0.00")


def money(value) -> Decimal:
    """Round to the cent, the way an acquirer books it."""
    return Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)


def _installment_uplift(installments: int) -> Decimal:
    uplift = config.INSTALLMENT_UPLIFT[1]
    for count in sorted(config.INSTALLMENT_UPLIFT):
        if installments >= count:
            uplift = config.INSTALLMENT_UPLIFT[count]
    return uplift


def mdr_rate(method: str, brand: str | None = None, installments: int = 1) -> Decimal:
    if method in ("pix", "boleto"):
        return config.MDR[method]
    if method == "debit":
        return config.MDR["debit"]
    if method == "credit":
        if brand not in config.MDR["credit"]:
            raise ValueError(f"unknown card brand: {brand!r}")
        return config.MDR["credit"][brand] + _installment_uplift(installments)
    raise ValueError(f"unknown payment method: {method!r}")


def calculate_fee(amount: Decimal, method: str, brand: str | None = None,
                  installments: int = 1) -> dict:
    """MDR plus fixed fee for one transaction."""
    rate = mdr_rate(method, brand, installments)
    mdr_amount = money(Decimal(amount) * rate)
    fixed = config.FIXED_FEE[method]
    total = mdr_amount + fixed
    return {
        "mdr_rate": str(rate),
        "mdr_amount": mdr_amount,
        "fixed_fee": fixed,
        "total": total,
    }


def allocate_splits(amount: Decimal, rate: Decimal, fixed_fee: Decimal,
                    splits: list[dict]) -> list[dict]:
    """Split one payment between the merchant and its partners.

    ``splits`` carries the partners and their percentage; the merchant keeps
    whatever is left. Every leg is charged the same contracted MDR on its own
    gross, so the rate on a partner leg is the rate on the contract, not an
    average. The fixed fee sits with the merchant, and the merchant leg absorbs
    the rounding remainder so the legs always add up to the payment exactly.
    """
    amount = money(amount)
    fixed_fee = money(fixed_fee)
    partner_legs: list[dict] = []
    allocated = ZERO

    for split in splits:
        percentage = Decimal(str(split["percentage"]))
        gross = money(amount * percentage / Decimal("100"))
        mdr = money(gross * rate)
        partner_legs.append({
            "recipient": split["recipient"],
            "percentage": str(percentage),
            "gross_amount": gross,
            "mdr_amount": mdr,
            "fixed_fee": ZERO,
            "net_amount": gross - mdr,
        })
        allocated += gross

    merchant_gross = amount - allocated
    merchant_mdr = money(merchant_gross * rate)
    merchant_leg = {
        "recipient": None,  # filled by the caller with the merchant id
        "percentage": None,
        "gross_amount": merchant_gross,
        "mdr_amount": merchant_mdr,
        "fixed_fee": fixed_fee,
        "net_amount": merchant_gross - merchant_mdr - fixed_fee,
    }
    return [merchant_leg] + partner_legs


def totals(legs: list[dict]) -> dict:
    """Sum a payment's legs back into the fee the merchant pays."""
    mdr = money(sum((leg["mdr_amount"] for leg in legs), ZERO))
    fixed = money(sum((leg["fixed_fee"] for leg in legs), ZERO))
    return {"mdr_amount": mdr, "fixed_fee": fixed, "total": mdr + fixed}
