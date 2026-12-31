"""Settlement: turns captured payments into payouts.

The acquirer batches what it owes per recipient and per settlement date, nets
out MDR and the fixed fee, and adds back whatever came out in the meantime
(refunds and chargebacks). A refund on a payment that already settled lands in
the recipient's next payout as a negative line, which is exactly the case that
makes a bank statement hard to read by hand.
"""

from __future__ import annotations

from decimal import Decimal

from . import config, fees
from .models import Payout, PayoutLine
from .store import Store, new_id


def _payment_lines(payment, recipient: str) -> list[PayoutLine]:
    """The lines this payment contributes to ``recipient``'s payout."""
    return [
        PayoutLine(
            payment_id=payment.id,
            kind="payment",
            method=payment.method,
            brand=payment.brand,
            installments=payment.installments,
            gross_amount=Decimal(str(leg["gross_amount"])),
            mdr_rate=payment.mdr_rate,
            mdr_amount=Decimal(str(leg["mdr_amount"])),
            fixed_fee=Decimal(str(leg["fixed_fee"])),
            net_amount=Decimal(str(leg["net_amount"])),
        )
        for leg in payment.splits
        if leg["recipient"] == recipient
    ]


def _adjustment_line(adjustment) -> PayoutLine:
    """A refund gives MDR back; a chargeback costs the amount plus the dispute fee."""
    dispute_fee = (config.CHARGEBACK_FEE if adjustment.kind == "chargeback"
                   else Decimal("0.00"))
    return PayoutLine(
        payment_id=adjustment.payment_id,
        kind=adjustment.kind,
        method="chargeback" if adjustment.kind == "chargeback" else "refund",
        brand=None,
        installments=1,
        gross_amount=-adjustment.amount,
        mdr_rate="0",
        mdr_amount=-adjustment.fee_returned,
        fixed_fee=dispute_fee,
        net_amount=-(adjustment.amount - adjustment.fee_returned + dispute_fee),
    )


def settle(store: Store, settlement_date: str) -> list[Payout]:
    """Create every payout due on ``settlement_date``."""
    created: list[Payout] = []

    due_payments = [p for p in store.payments.values()
                    if p.settlement_date == settlement_date and p.payout_id is None]

    # who gets paid on this date: merchants with sales, plus split partners
    recipients: dict[str, list[PayoutLine]] = {}
    for payment in sorted(due_payments, key=lambda p: (p.captured_at, p.id)):
        for leg in payment.splits:
            recipients.setdefault(leg["recipient"], []).extend(
                _payment_lines(payment, leg["recipient"])
            )

    # refunds and chargebacks recorded for payments already settled
    for merchant in config.MERCHANTS:
        for adjustment in store.pending_adjustments(merchant):
            if adjustment.created_at[:10] <= settlement_date:
                recipients.setdefault(merchant, []).append(_adjustment_line(adjustment))

    for recipient, lines in sorted(recipients.items()):
        if not lines:
            continue
        info = config.RECIPIENTS[recipient]
        payout = Payout(
            id=new_id("po"),
            merchant=recipient,
            recipient=recipient,
            settlement_date=settlement_date,
            expected_credit_date=settlement_date,
            status="paid",
            currency=config.CURRENCY,
            bank_account=info["bank_account"],
            acquiring_bank=info["acquiring_bank"],
            lines=lines,
        )
        store.add_payout(payout)
        for adjustment in store.adjustments.values():
            if adjustment.payout_id is None and adjustment.merchant == recipient \
                    and adjustment.created_at[:10] <= settlement_date:
                store.mark_adjustment_settled(adjustment.id, payout.id)
        created.append(payout)

    return created
