"""Contract terms of the simulated acquirer.

Everything a merchant signed lives here: the MDR per payment method and brand,
the fixed per-transaction fee, the settlement window (D+n) and the bank account
the money is credited to. The simulator, the fee engine and the reconciliation
all read these same numbers, which is what makes "charged vs contracted" a
checkable fact instead of an opinion.
"""

from __future__ import annotations

from decimal import Decimal

CURRENCY = "BRL"

# MDR by payment method. Card rates depend on the brand; Pix and boleto do not.
MDR = {
    "pix": Decimal("0.0099"),
    "debit": Decimal("0.0149"),
    "boleto": Decimal("0.0000"),
    "credit": {
        "visa": Decimal("0.0319"),
        "mastercard": Decimal("0.0339"),
        "elo": Decimal("0.0349"),
        "amex": Decimal("0.0399"),
    },
}

# Installment sales cost more: the acquirer charges the issuer's installment
# risk on top of the credit rate. Keyed by installment count.
INSTALLMENT_UPLIFT = {
    1: Decimal("0.0000"),
    2: Decimal("0.0020"),
    3: Decimal("0.0040"),
    6: Decimal("0.0080"),
    12: Decimal("0.0140"),
}

# Fixed fee per transaction, on top of MDR.
FIXED_FEE = {
    "pix": Decimal("0.00"),
    "debit": Decimal("0.00"),
    "credit": Decimal("0.00"),
    "boleto": Decimal("1.90"),
}

# Chargebacks are not free: the acquirer charges a fixed fee per dispute.
CHARGEBACK_FEE = Decimal("15.00")

# Settlement window: how many days after capture the money is credited.
SETTLEMENT_DAYS = {"pix": 0, "debit": 1, "credit": 30, "boleto": 1}

MAX_INSTALLMENTS = 12
METHODS = ("pix", "debit", "credit", "boleto")
BRANDS = tuple(MDR["credit"])

# Merchants that hold an API key. The keys are fake and obviously so: this is a
# simulator, not a leak.
MERCHANTS = {
    "acct_centro": {
        "name": "Loja Centro",
        "api_key": "acq_sim_key_centro",
        "bank_account": "itau-1234",
        "acquiring_bank": "Itau",
    },
    "acct_shopping": {
        "name": "Loja Shopping",
        "api_key": "acq_sim_key_shopping",
        "bank_account": "bradesco-5521",
        "acquiring_bank": "Bradesco",
    },
    "acct_online": {
        "name": "Loja Online",
        "api_key": "acq_sim_key_online",
        "bank_account": "bb-8890",
        "acquiring_bank": "Banco do Brasil",
    },
}

# Recipients that only receive split legs, never their own sales.
SPLIT_RECIPIENTS = {
    "acct_marketplace": {
        "name": "Marketplace",
        "bank_account": "btg-3390",
        "acquiring_bank": "BTG Pactual",
    },
    "acct_logistics": {
        "name": "Logistics partner",
        "bank_account": "caixa-7712",
        "acquiring_bank": "Caixa",
    },
}

RECIPIENTS = {
    key: {"name": value["name"], "bank_account": value["bank_account"],
          "acquiring_bank": value["acquiring_bank"]}
    for key, value in {**MERCHANTS, **SPLIT_RECIPIENTS}.items()
}


def merchant_by_key(api_key: str) -> str | None:
    for merchant_id, merchant in MERCHANTS.items():
        if merchant["api_key"] == api_key:
            return merchant_id
    return None
