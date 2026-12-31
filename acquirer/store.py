"""In-memory store of the simulator.

The API is a fake acquirer, so the store is deliberately boring: dictionaries
behind a lock, plus JSON export/import so a demo run can be inspected or
replayed. There is no database, and that is the point: the reconciliation reads
the acquirer's *reports*, exactly like a merchant would, not its tables.
"""

from __future__ import annotations

import threading
from datetime import date, timedelta
from decimal import Decimal

from . import config, fees
from .models import Adjustment, Payment, Payout


_COUNTERS: dict[str, int] = {}
_COUNTER_LOCK = threading.Lock()


def new_id(prefix: str) -> str:
    """Sequential ids: a demo run reproduces the same reports every time."""
    with _COUNTER_LOCK:
        _COUNTERS[prefix] = _COUNTERS.get(prefix, 0) + 1
        return f"{prefix}_{_COUNTERS[prefix]:06d}"


class Store:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.payments: dict[str, Payment] = {}
        self.adjustments: dict[str, Adjustment] = {}
        self.payouts: dict[str, Payout] = {}
        self.idempotency: dict[str, dict] = {}

    # -- payments ---------------------------------------------------------
    def create_payment(self, merchant: str, amount: Decimal, method: str,
                       brand: str | None, installments: int, captured_at: str,
                       splits: list[dict] | None = None, metadata: dict | None = None,
                       idempotency_key: str | None = None) -> Payment:
        with self.lock:
            if idempotency_key and idempotency_key in self.idempotency:
                return self.payments[self.idempotency[idempotency_key]["payment_id"]]

            rate = fees.mdr_rate(method, brand, installments)
            legs = fees.allocate_splits(amount, rate, config.FIXED_FEE[method], splits or [])
            for leg in legs:
                if leg["recipient"] is None:
                    leg["recipient"] = merchant
            fee = fees.totals(legs)

            captured = captured_at[:10]
            settlement = date.fromisoformat(captured) + timedelta(
                days=config.SETTLEMENT_DAYS[method]
            )
            payment = Payment(
                id=new_id("pay"),
                merchant=merchant,
                amount=fees.money(amount),
                currency=config.CURRENCY,
                method=method,
                brand=brand,
                installments=installments,
                status="captured",
                created_at=captured_at,
                captured_at=captured_at,
                mdr_rate=str(rate),
                mdr_amount=fee["mdr_amount"],
                fixed_fee=fee["fixed_fee"],
                fee_total=fee["total"],
                net_amount=fees.money(amount) - fee["total"],
                settlement_date=settlement.isoformat(),
                splits=legs,
                idempotency_key=idempotency_key,
                metadata=metadata or {},
            )
            self.payments[payment.id] = payment
            if idempotency_key:
                self.idempotency[idempotency_key] = {"payment_id": payment.id}
            return payment

    def get_payment(self, payment_id: str) -> Payment | None:
        return self.payments.get(payment_id)

    def list_payments(self, merchant: str | None = None, status: str | None = None,
                      method: str | None = None, settlement_date: str | None = None,
                      offset: int = 0, limit: int = 100) -> tuple[list[Payment], int]:
        rows = [p for p in self.payments.values()
                if (merchant is None or p.merchant == merchant)
                and (status is None or p.status == status)
                and (method is None or p.method == method)
                and (settlement_date is None or p.settlement_date == settlement_date)]
        rows.sort(key=lambda p: (p.captured_at, p.id))
        return rows[offset:offset + limit], len(rows)

    # -- refunds and chargebacks -----------------------------------------
    def create_adjustment(self, kind: str, payment: Payment, amount: Decimal,
                          reason: str, created_at: str) -> Adjustment:
        with self.lock:
            if kind == "refund":
                if payment.refunded_amount + amount > payment.amount:
                    raise ValueError("refund exceeds the captured amount")
                payment.refunded_amount += amount
                if payment.refunded_amount == payment.amount:
                    payment.status = "refunded"
                # the acquirer returns MDR in proportion to what was refunded
                share = amount / payment.amount
                fee_returned = fees.money(payment.fee_total * share)
            else:
                if payment.chargeback_amount + amount > payment.amount:
                    raise ValueError("chargeback exceeds the captured amount")
                payment.chargeback_amount += amount
                payment.status = "chargeback"
                fee_returned = Decimal("0.00")

            adjustment = Adjustment(
                id=new_id("re" if kind == "refund" else "cb"),
                kind=kind,
                payment_id=payment.id,
                merchant=payment.merchant,
                amount=fees.money(amount),
                fee_returned=fee_returned,
                created_at=created_at,
                reason=reason,
                status="succeeded",
            )
            self.adjustments[adjustment.id] = adjustment
            return adjustment

    def pending_adjustments(self, merchant: str) -> list[Adjustment]:
        rows = [a for a in self.adjustments.values()
                if a.merchant == merchant and a.payout_id is None]
        rows.sort(key=lambda a: (a.created_at, a.id))
        return rows

    # -- payouts ----------------------------------------------------------
    def add_payout(self, payout: Payout) -> Payout:
        with self.lock:
            self.payouts[payout.id] = payout
            for line in payout.lines:
                if line.kind == "payment":
                    payment = self.payments.get(line.payment_id)
                    if payment is not None:
                        payment.payout_id = payout.id
            return payout

    def get_payout(self, payout_id: str) -> Payout | None:
        return self.payouts.get(payout_id)

    def list_payouts(self, recipient: str | None = None, settlement_date: str | None = None,
                     merchant: str | None = None, offset: int = 0,
                     limit: int = 100) -> tuple[list[Payout], int]:
        rows = [p for p in self.payouts.values()
                if (recipient is None or p.recipient == recipient)
                and (merchant is None or p.merchant == merchant)
                and (settlement_date is None or p.settlement_date == settlement_date)]
        rows.sort(key=lambda p: (p.settlement_date, p.recipient, p.id))
        return rows[offset:offset + limit], len(rows)

    def mark_adjustment_settled(self, adjustment_id: str, payout_id: str) -> None:
        with self.lock:
            adjustment = self.adjustments.get(adjustment_id)
            if adjustment is not None:
                adjustment.payout_id = payout_id
