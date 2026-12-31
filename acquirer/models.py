"""Domain objects of the acquirer: payments, refunds, chargebacks and payouts.

Money is Decimal in memory and a string with two decimals in JSON, so the API
never hands out a float and nothing is lost between a payment and its payout.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from .fees import money


def _dec(value) -> Decimal:
    return Decimal(str(value)).quantize(Decimal("0.01"))


@dataclass
class Payment:
    id: str
    merchant: str
    amount: Decimal
    currency: str
    method: str
    brand: str | None
    installments: int
    status: str
    created_at: str
    captured_at: str
    mdr_rate: str
    mdr_amount: Decimal
    fixed_fee: Decimal
    fee_total: Decimal
    net_amount: Decimal
    settlement_date: str
    splits: list[dict] = field(default_factory=list)
    refunded_amount: Decimal = Decimal("0.00")
    chargeback_amount: Decimal = Decimal("0.00")
    payout_id: str | None = None
    idempotency_key: str | None = None
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "object": "payment",
            "merchant": self.merchant,
            "amount": str(money(self.amount)),
            "currency": self.currency,
            "method": self.method,
            "brand": self.brand,
            "installments": self.installments,
            "status": self.status,
            "created_at": self.created_at,
            "captured_at": self.captured_at,
            "fee": {
                "mdr_rate": self.mdr_rate,
                "mdr_amount": str(money(self.mdr_amount)),
                "fixed_fee": str(money(self.fixed_fee)),
                "total": str(money(self.fee_total)),
            },
            "net_amount": str(money(self.net_amount)),
            "settlement_date": self.settlement_date,
            "splits": [
                {
                    "recipient": leg["recipient"],
                    "percentage": leg.get("percentage"),
                    "gross_amount": str(money(leg["gross_amount"])),
                    "mdr_amount": str(money(leg["mdr_amount"])),
                    "fixed_fee": str(money(leg["fixed_fee"])),
                    "net_amount": str(money(leg["net_amount"])),
                }
                for leg in self.splits
            ],
            "refunded_amount": str(money(self.refunded_amount)),
            "chargeback_amount": str(money(self.chargeback_amount)),
            "payout_id": self.payout_id,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Payment":
        fee = data.get("fee", {})
        return cls(
            id=data["id"],
            merchant=data["merchant"],
            amount=_dec(data["amount"]),
            currency=data.get("currency", "BRL"),
            method=data["method"],
            brand=data.get("brand"),
            installments=int(data.get("installments", 1)),
            status=data["status"],
            created_at=data["created_at"],
            captured_at=data["captured_at"],
            mdr_rate=fee.get("mdr_rate", "0"),
            mdr_amount=_dec(fee.get("mdr_amount", "0")),
            fixed_fee=_dec(fee.get("fixed_fee", "0")),
            fee_total=_dec(fee.get("total", "0")),
            net_amount=_dec(data.get("net_amount", "0")),
            settlement_date=data["settlement_date"],
            splits=data.get("splits", []),
            refunded_amount=_dec(data.get("refunded_amount", "0")),
            chargeback_amount=_dec(data.get("chargeback_amount", "0")),
            payout_id=data.get("payout_id"),
            idempotency_key=data.get("idempotency_key"),
            metadata=data.get("metadata", {}),
        )


@dataclass
class Adjustment:
    """A refund or a chargeback: money that comes back out of a payout."""
    id: str
    kind: str  # "refund" | "chargeback"
    payment_id: str
    merchant: str
    amount: Decimal
    fee_returned: Decimal
    created_at: str
    reason: str
    status: str
    payout_id: str | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "object": self.kind,
            "payment_id": self.payment_id,
            "merchant": self.merchant,
            "amount": str(money(self.amount)),
            "fee_returned": str(money(self.fee_returned)),
            "created_at": self.created_at,
            "reason": self.reason,
            "status": self.status,
            "payout_id": self.payout_id,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Adjustment":
        return cls(
            id=data["id"],
            kind=data.get("object", data.get("kind", "refund")),
            payment_id=data["payment_id"],
            merchant=data["merchant"],
            amount=_dec(data["amount"]),
            fee_returned=_dec(data.get("fee_returned", "0")),
            created_at=data["created_at"],
            reason=data.get("reason", ""),
            status=data.get("status", "succeeded"),
            payout_id=data.get("payout_id"),
        )


@dataclass
class PayoutLine:
    payment_id: str
    kind: str  # payment | refund | chargeback
    method: str
    brand: str | None
    installments: int
    gross_amount: Decimal
    mdr_rate: str
    mdr_amount: Decimal
    fixed_fee: Decimal
    net_amount: Decimal

    def to_dict(self) -> dict:
        return {
            "payment_id": self.payment_id,
            "kind": self.kind,
            "method": self.method,
            "brand": self.brand,
            "installments": self.installments,
            "gross_amount": str(money(self.gross_amount)),
            "mdr_rate": self.mdr_rate,
            "mdr_amount": str(money(self.mdr_amount)),
            "fixed_fee": str(money(self.fixed_fee)),
            "net_amount": str(money(self.net_amount)),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "PayoutLine":
        return cls(
            payment_id=data["payment_id"],
            kind=data.get("kind", "payment"),
            method=data.get("method", "pix"),
            brand=data.get("brand"),
            installments=int(data.get("installments", 1)),
            gross_amount=_dec(data["gross_amount"]),
            mdr_rate=data.get("mdr_rate", "0"),
            mdr_amount=_dec(data.get("mdr_amount", "0")),
            fixed_fee=_dec(data.get("fixed_fee", "0")),
            net_amount=_dec(data["net_amount"]),
        )


@dataclass
class Payout:
    id: str
    merchant: str
    recipient: str
    settlement_date: str
    expected_credit_date: str
    status: str
    currency: str
    bank_account: str
    acquiring_bank: str
    lines: list[PayoutLine] = field(default_factory=list)
    duplicate_of: str | None = None

    @property
    def gross_amount(self) -> Decimal:
        return money(sum((line.gross_amount for line in self.lines), Decimal("0.00")))

    @property
    def fee_amount(self) -> Decimal:
        return money(sum((line.mdr_amount + line.fixed_fee for line in self.lines), Decimal("0.00")))

    @property
    def net_amount(self) -> Decimal:
        return money(sum((line.net_amount for line in self.lines), Decimal("0.00")))

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "object": "payout",
            "merchant": self.merchant,
            "recipient": self.recipient,
            "settlement_date": self.settlement_date,
            "expected_credit_date": self.expected_credit_date,
            "status": self.status,
            "currency": self.currency,
            "bank_account": self.bank_account,
            "acquiring_bank": self.acquiring_bank,
            "gross_amount": str(self.gross_amount),
            "fee_amount": str(self.fee_amount),
            "net_amount": str(self.net_amount),
            "line_count": len(self.lines),
            "lines": [line.to_dict() for line in self.lines],
            "duplicate_of": self.duplicate_of,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Payout":
        return cls(
            id=data["id"],
            merchant=data["merchant"],
            recipient=data.get("recipient", data["merchant"]),
            settlement_date=data["settlement_date"],
            expected_credit_date=data.get("expected_credit_date", data["settlement_date"]),
            status=data.get("status", "paid"),
            currency=data.get("currency", "BRL"),
            bank_account=data.get("bank_account", ""),
            acquiring_bank=data.get("acquiring_bank", ""),
            lines=[PayoutLine.from_dict(line) for line in data.get("lines", [])],
            duplicate_of=data.get("duplicate_of"),
        )
