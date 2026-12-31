"""Synthetic traffic: what a real merchant portfolio sends an acquirer.

Three merchants, four payment methods, installment sales, marketplace splits,
refunds and chargebacks, spread over a period with weekday volume. Everything
goes through the HTTP API, so the data is produced by the same code path a
merchant would hit, not written straight into the store.
"""

from __future__ import annotations

import json
import random
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from decimal import Decimal

from acquirer import config

MERCHANT_KEYS = {merchant: data["api_key"] for merchant, data in config.MERCHANTS.items()}

# weekday volume multiplier: Monday to Sunday
WEEKDAY = [1.0, 1.0, 1.05, 1.1, 1.25, 1.35, 0.7]

METHOD_MIX = {
    "acct_centro": [("pix", 45), ("debit", 22), ("credit", 28), ("boleto", 5)],
    "acct_shopping": [("pix", 34), ("debit", 16), ("credit", 45), ("boleto", 5)],
    "acct_online": [("pix", 30), ("debit", 6), ("credit", 54), ("boleto", 10)],
}

AMOUNT_RANGE = {
    "pix": (25, 420),
    "debit": (18, 260),
    "credit": (60, 1400),
    "boleto": (90, 700),
}

INSTALLMENTS = [(1, 58), (2, 12), (3, 12), (6, 11), (12, 7)]


def _post(base: str, path: str, payload: dict, merchant: str) -> dict:
    request = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {MERCHANT_KEYS[merchant]}",
        },
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8"))


def _pick(rng: random.Random, weighted: list[tuple[str, int]]) -> str:
    total = sum(weight for _, weight in weighted)
    draw = rng.uniform(0, total)
    upto = 0
    for value, weight in weighted:
        upto += weight
        if draw <= upto:
            return value
    return weighted[-1][0]


def _amount(rng: random.Random, method: str) -> Decimal:
    low, high = AMOUNT_RANGE[method]
    # most tickets sit in the low half, a few big ones pull the average up
    value = rng.lognormvariate(0.0, 0.55)
    value = min(value, 2.2) / 2.2
    amount = low + (high - low) * value
    return Decimal(f"{amount:.2f}")


def _timestamp(day: date, rng: random.Random) -> str:
    hour = rng.choices(range(24), weights=[
        1, 1, 1, 1, 1, 2, 3, 5, 7, 9, 10, 10, 9, 8, 8, 8, 8, 7, 6, 6, 5, 4, 3, 2
    ])[0]
    minute = rng.randint(0, 59)
    second = rng.randint(0, 59)
    return datetime(day.year, day.month, day.day, hour, minute, second).isoformat()


def generate(base: str, start: date, end: date, seed: int = 20261230,
             scale: float = 1.0) -> dict:
    """Send the traffic and return a small report of what was created."""
    rng = random.Random(seed)
    created = {"payments": 0, "refunds": 0, "chargebacks": 0, "splits": 0,
               "volume": Decimal("0.00"), "by_merchant": {}}

    day = start
    while day <= end:
        factor = WEEKDAY[day.weekday()]
        for merchant in MERCHANT_KEYS:
            base_volume = {"acct_centro": 14, "acct_shopping": 11, "acct_online": 17}[merchant]
            count = max(1, int(rng.gauss(base_volume * factor, 3) * scale))

            for _ in range(count):
                method = _pick(rng, METHOD_MIX[merchant])
                amount = _amount(rng, method)
                brand = None
                installments = 1
                if method == "credit":
                    brand = rng.choices(config.BRANDS, weights=[52, 30, 12, 6])[0]
                    installments = int(_pick(rng, [(str(n), w) for n, w in INSTALLMENTS]))
                elif method == "debit":
                    brand = rng.choices(config.BRANDS, weights=[58, 32, 8, 2])[0]

                payload = {
                    "amount": str(amount),
                    "method": method,
                    "captured_at": _timestamp(day, rng),
                    "metadata": {"channel": "pos" if merchant != "acct_online" else "web"},
                }
                if brand:
                    payload["brand"] = brand
                if installments > 1:
                    payload["installments"] = installments

                if merchant == "acct_online":
                    # marketplace sales: platform and logistics take a share
                    splits = []
                    if rng.random() < 0.55:
                        splits.append({"recipient": "acct_marketplace",
                                       "percentage": f"{rng.uniform(10, 18):.2f}"})
                    if rng.random() < 0.25:
                        splits.append({"recipient": "acct_logistics",
                                       "percentage": f"{rng.uniform(3, 6):.2f}"})
                    if splits:
                        payload["splits"] = splits
                        created["splits"] += 1

                payment = _post(base, "/v1/payments", payload, merchant)
                created["payments"] += 1
                created["volume"] += Decimal(payment["amount"])
                created["by_merchant"][merchant] = created["by_merchant"].get(merchant, 0) + 1

                # a refund, usually within the next few days
                if rng.random() < 0.018:
                    refund_day = day + timedelta(days=rng.randint(0, 6))
                    if refund_day <= end + timedelta(days=10):
                        share = 1.0 if rng.random() < 0.6 else rng.uniform(0.2, 0.9)
                        refund_amount = (Decimal(payment["amount"]) * Decimal(f"{share:.4f}"))
                        refund_amount = refund_amount.quantize(Decimal("0.01"))
                        if refund_amount > 0:
                            _post(base, f"/v1/payments/{payment['id']}/refunds",
                                  {"amount": str(refund_amount),
                                   "reason": "customer_return",
                                   "created_at": _timestamp(refund_day, rng)},
                                  merchant)
                            created["refunds"] += 1

                # a chargeback, weeks later, only on card sales
                if method == "credit" and rng.random() < 0.004:
                    cb_day = day + timedelta(days=rng.randint(8, 28))
                    if cb_day <= end + timedelta(days=10):
                        _post(base, f"/v1/payments/{payment['id']}/chargebacks",
                              {"amount": payment["amount"],
                               "reason": rng.choice(["fraud", "product_not_received",
                                                     "duplicate"]),
                               "created_at": _timestamp(cb_day, rng)},
                              merchant)
                        created["chargebacks"] += 1
        day += timedelta(days=1)

    created["volume"] = str(created["volume"].quantize(Decimal("0.01")))
    return created
