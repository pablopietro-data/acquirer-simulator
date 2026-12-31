"""The bank statement, and the mistakes planted on both sides of it.

Two different things go wrong in a payment operation, and this module keeps
them apart on purpose:

* the acquirer gets the money wrong - it charges MDR above contract, so the
  payout is smaller than the contract says;
* the bank statement does not say what the acquirer reported - a payout never
  arrives, arrives twice, arrives in two parts, arrives consolidated with
  another settlement date, arrives late, or arrives short.

The statement is built from the acquirer's payouts, so every difference has a
known cause. That is what lets the tests check that the reconciliation finds
all of them instead of trusting a nice-looking percentage.
"""

from __future__ import annotations

import csv
import random
from datetime import date, timedelta
from decimal import Decimal

from acquirer import config, fees

OPENING_BALANCE = Decimal("184320.55")


def _description(payout) -> str:
    merchant = config.RECIPIENTS.get(payout.recipient, {}).get("name", payout.recipient)
    return f"ACQ {payout.acquiring_bank.upper()} LIQ {payout.settlement_date} {merchant.upper()}"


def plant_acquirer_defects(payouts: list, cutoff: date, seed: int = 20261230,
                           count: int = 8) -> list[dict]:
    """Charge MDR above contract on a few payouts.

    The payout report and the bank agree with each other; both are wrong
    against the contract. This is the case a reconciliation that only compares
    report to statement can never see.
    """
    rng = random.Random(seed + 1)
    candidates = [p for p in payouts
                  if p.lines and p.net_amount > Decimal("200")
                  and p.settlement_date <= cutoff.isoformat()]
    chosen = rng.sample(sorted(candidates, key=lambda p: p.id), k=min(count, len(candidates)))
    truth: list[dict] = []

    for payout in chosen:
        overcharged = Decimal("0.00")
        for line in payout.lines:
            if line.kind != "payment":
                continue
            contracted = fees.mdr_rate(line.method, line.brand, line.installments)
            charged = Decimal(line.mdr_rate) + Decimal("0.0040")
            line.mdr_rate = str(charged.quantize(Decimal("0.000001")))
            line.mdr_amount = fees.money(line.gross_amount * charged)
            line.net_amount = line.gross_amount - line.mdr_amount - line.fixed_fee
            overcharged += line.mdr_amount - fees.money(line.gross_amount * contracted)
        if overcharged > Decimal("1.00"):
            truth.append({
                "kind": "acquirer_fee_overcharge",
                "payout_id": payout.id,
                "recipient": payout.recipient,
                "settlement_date": payout.settlement_date,
                "expected_category": "MDR_OVERCHARGE",
                "amount": str(fees.money(overcharged)),
            })
    return truth


def build(payouts: list, cutoff: date, seed: int = 20261230) -> tuple[list[dict], list[dict]]:
    """Turn payouts into statement lines, with a known set of anomalies."""
    rng = random.Random(seed + 2)
    in_scope = sorted(
        [p for p in payouts
         if p.settlement_date <= cutoff.isoformat() and p.net_amount != 0],
        key=lambda p: (p.settlement_date, p.recipient, p.id),
    )
    credits = [p for p in in_scope if p.net_amount > Decimal("0")]
    if len(credits) < 20:
        raise ValueError("not enough credits to build a statement")

    skipped = set(rng.sample([p.id for p in credits], k=3))
    duplicated = set(rng.sample([p.id for p in credits if p.id not in skipped], k=2))
    split_credits = set(rng.sample([p.id for p in credits
                                    if p.id not in skipped | duplicated], k=2))
    late = set(rng.sample([p.id for p in credits
                           if p.id not in skipped | duplicated | split_credits], k=3))
    short = rng.sample([p.id for p in credits
                        if p.id not in skipped | duplicated | split_credits | late], k=2)
    short_amounts = {short[0]: Decimal("87.40"), short[1]: Decimal("12.05")}
    touched = skipped | duplicated | split_credits | late | set(short)

    # consolidation: two consecutive settlement dates of one recipient paid
    # in a single credit
    by_recipient: dict[str, list] = {}
    for payout in credits:
        if payout.id not in touched:
            by_recipient.setdefault(payout.recipient, []).append(payout)
    pairs: list[tuple] = []
    for recipient in sorted(by_recipient):
        rows = sorted(by_recipient[recipient], key=lambda p: p.settlement_date)
        index = 0
        while index < len(rows) - 1 and len(pairs) < 2:
            first, second = rows[index], rows[index + 1]
            gap = (date.fromisoformat(second.settlement_date)
                   - date.fromisoformat(first.settlement_date)).days
            if gap == 1:
                pairs.append((first, second))
                index += 2
            else:
                index += 1
    consolidated = {payout.id for pair in pairs for payout in pair}

    truth: list[dict] = []
    lines: list[dict] = []

    for payout in in_scope:
        if payout.net_amount < 0:
            lines.append({"posted_on": payout.settlement_date,
                          "description": _description(payout),
                          "document": payout.id, "amount": payout.net_amount})
            continue

        if payout.id in skipped:
            truth.append({"kind": "payout_not_credited", "payout_id": payout.id,
                          "expected_category": "PAYOUT_NOT_CREDITED",
                          "amount": str(payout.net_amount)})
            continue

        posted = payout.settlement_date
        if payout.id in late:
            posted = (date.fromisoformat(payout.settlement_date)
                      + timedelta(days=2)).isoformat()
            truth.append({"kind": "late_credit", "payout_id": payout.id,
                          "expected_category": "SETTLEMENT_DELAY", "days": 2})

        if payout.id in consolidated:
            continue  # written once, below, for the pair

        if payout.id in split_credits:
            half = fees.money(payout.net_amount / 2)
            for amount in (half, payout.net_amount - half):
                lines.append({"posted_on": posted, "description": _description(payout),
                              "document": payout.id, "amount": amount})
            truth.append({"kind": "split_credit", "payout_id": payout.id,
                          "expected_category": "SPLIT_CREDIT"})
        elif payout.id in short_amounts:
            missing = short_amounts[payout.id]
            lines.append({"posted_on": posted, "description": _description(payout),
                          "document": payout.id,
                          "amount": payout.net_amount - missing})
            truth.append({"kind": "short_credit", "payout_id": payout.id,
                          "expected_category": "AMOUNT_MISMATCH",
                          "amount": str(missing)})
        else:
            lines.append({"posted_on": posted, "description": _description(payout),
                          "document": payout.id, "amount": payout.net_amount})

        if payout.id in duplicated:
            lines.append({"posted_on": posted, "description": _description(payout),
                          "document": payout.id, "amount": payout.net_amount})
            truth.append({"kind": "duplicate_credit", "payout_id": payout.id,
                          "expected_category": "DUPLICATE_CREDIT",
                          "amount": str(payout.net_amount)})

    for first, second in pairs:
        merchant = config.RECIPIENTS.get(second.recipient, {}).get("name", second.recipient)
        lines.append({
            "posted_on": second.settlement_date,
            "description": f"ACQ LIQ CONSOLIDADA {second.settlement_date} {merchant.upper()}",
            "document": f"CONSOL-{second.recipient}-{second.settlement_date}",
            "amount": fees.money(first.net_amount + second.net_amount),
        })
        for payout in (first, second):
            truth.append({"kind": "consolidated_credit", "payout_id": payout.id,
                          "expected_category": "CONSOLIDATED_CREDIT"})

    lines.sort(key=lambda row: (row["posted_on"], row["document"], row["amount"]))
    balance = OPENING_BALANCE
    for row in lines:
        balance += row["amount"]
        row["balance"] = fees.money(balance)

    return lines, truth


def write_csv(lines: list[dict], path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["posted_on", "description", "document", "amount", "balance"])
        for row in lines:
            writer.writerow([row["posted_on"], row["description"], row["document"],
                             f"{row['amount']:.2f}", f"{row['balance']:.2f}"])


def read_csv(path) -> list[dict]:
    rows = []
    with open(path, newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            rows.append({
                "posted_on": row["posted_on"],
                "description": row["description"],
                "document": row["document"],
                "amount": Decimal(row["amount"]),
                "balance": Decimal(row["balance"]) if row.get("balance") else None,
            })
    return rows
