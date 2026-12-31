"""Reconciliation: the acquirer's ledger against the bank statement.

Three checks, in this order, because they answer different questions:

1. **Fee check** - was MDR charged what the contract says, line by line? This
   is the check that catches an acquirer charging above contract, which a
   report-versus-statement comparison can never see.
2. **Match** - did the payout the acquirer promised reach the bank account,
   for the right amount? Exact first, then the shapes that are not 1:1: one
   payout credited in parts, two payouts credited together, a credit a couple
   of days late.
3. **Classification** - whatever is left gets a name: not credited, credited
   twice, credited short. Every leftover ends in a category with the number
   that justifies it, so nothing reaches the analyst as "it doesn't match".

Closing rate = matched + resolved + classified, over the items in scope. The
unexplained count is the one that has to stay at zero.
"""

from __future__ import annotations

import csv
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from acquirer import fees

CENT = Decimal("0.01")
DATE_TOLERANCE_DAYS = 5

SIDE = {
    "MDR_OVERCHARGE": "acquirer",
    "MDR_UNDERCHARGE": "merchant",
    "PAYOUT_NOT_CREDITED": "acquirer",
    "DUPLICATE_CREDIT": "merchant",
    "AMOUNT_MISMATCH": "acquirer",
    "UNMATCHED_CREDIT": "unknown",
}

ACTION = {
    "MDR_OVERCHARGE": "charge the difference between charged and contracted MDR back from the acquirer",
    "MDR_UNDERCHARGE": "expect the acquirer to debit the difference on the next payout",
    "PAYOUT_NOT_CREDITED": "open a ticket with the acquirer quoting the payout id and settlement date",
    "DUPLICATE_CREDIT": "do not use the amount; ask the acquirer to reverse the duplicate credit",
    "AMOUNT_MISMATCH": "ask the acquirer for the missing amount, or return the excess",
    "UNMATCHED_CREDIT": "identify where the credit came from before recognising it",
}

RULE = {
    "SPLIT_CREDIT": "one payout credited in parts that add up to the reported net",
    "CONSOLIDATED_CREDIT": "two settlement dates of the same recipient credited in one line",
    "SETTLEMENT_DELAY": "credit posted after the expected date",
}


def _money(value) -> Decimal:
    return Decimal(str(value)).quantize(CENT)


def _days_between(first: str, second: str) -> int:
    return (date.fromisoformat(second) - date.fromisoformat(first)).days


def check_fees(payout: dict, payments: dict) -> dict | None:
    """Recompute MDR from the contract and compare with what was charged."""
    expected_total = Decimal("0.00")
    charged_total = Decimal("0.00")
    worst = None

    for line in payout["lines"]:
        if line["kind"] != "payment":
            continue
        payment = payments.get(line["payment_id"])
        if payment is None:
            continue
        rate = fees.mdr_rate(payment["method"], payment.get("brand"),
                             int(payment.get("installments", 1)))
        gross = _money(line["gross_amount"])
        expected = fees.money(gross * rate)
        charged = _money(line["mdr_amount"])
        expected_total += expected
        charged_total += charged
        delta = charged - expected
        if abs(delta) >= CENT and (worst is None or abs(delta) > abs(worst["delta"])):
            worst = {
                "payment_id": line["payment_id"],
                "method": line["method"],
                "brand": line.get("brand"),
                "installments": line.get("installments", 1),
                "contracted_rate": rate,
                "charged_rate": line["mdr_rate"],
                "delta": delta,
            }

    if worst is None or abs(charged_total - expected_total) < CENT:
        return None

    delta = charged_total - expected_total
    category = "MDR_OVERCHARGE" if delta > 0 else "MDR_UNDERCHARGE"
    installments = int(worst["installments"])
    justification = (
        f"{worst['method']}"
        + (f" {worst['brand']}" if worst["brand"] else "")
        + (f" {installments}x" if installments > 1 else "")
        + f" on {worst['payment_id']}: charged "
        f"{Decimal(worst['charged_rate']) * 100:.2f}% against "
        f"{Decimal(worst['contracted_rate']) * 100:.2f}% contracted, "
        f"R$ {abs(worst['delta']):.2f} on that line; "
        f"R$ {abs(delta):.2f} over the whole payout"
    )
    return {
        "category": category,
        "side": SIDE[category],
        "expected": expected_total,
        "actual": charged_total,
        "difference": delta,
        "justification": justification,
    }


class Reconciliation:
    def __init__(self, payments: list[dict], payouts: list[dict],
                 statement_lines: list[dict], cutoff: str):
        self.payments = {payment["id"]: payment for payment in payments}
        self.payouts = sorted(payouts, key=lambda p: (p["settlement_date"], p["id"]))
        self.lines = statement_lines
        self.cutoff = cutoff
        self.rows: dict[str, dict] = {}
        self.divergences: list[dict] = []
        self.resolutions: list[dict] = []

    # -- matching ---------------------------------------------------------
    def run(self) -> dict:
        by_document: dict[str, list[dict]] = defaultdict(list)
        for line in self.lines:
            by_document[line["document"]].append(line)

        used: set[int] = set()
        pending: list[dict] = []

        for payout in self.payouts:
            row = self._new_row(payout)
            self.rows[payout["id"]] = row
            fee_issue = check_fees(payout, self.payments)
            expected = row["expected_amount"]
            candidates = [line for line in by_document.get(payout["id"], [])
                          if id(line) not in used]

            exact = next((line for line in candidates
                          if abs(_money(line["amount"]) - expected) <= CENT), None)
            if exact is not None:
                used.add(id(exact))
                row["credit_date"] = exact["posted_on"]
                row["credited_amount"] = _money(exact["amount"])
                delay = _days_between(payout["expected_credit_date"], exact["posted_on"])
                if delay <= 0:
                    row["status"] = "matched"
                else:
                    row["status"] = "resolved"
                    row["rule"] = "SETTLEMENT_DELAY"
                    self.resolutions.append({
                        "payout_id": payout["id"],
                        "rule": "SETTLEMENT_DELAY",
                        "detail": f"expected {payout['expected_credit_date']}, credited "
                                  f"{exact['posted_on']} ({delay:+d} days)",
                        "amount": _money(exact["amount"]),
                    })
            elif candidates:
                total = sum((_money(line["amount"]) for line in candidates), Decimal("0.00"))
                if len(candidates) > 1 and abs(total - expected) <= CENT:
                    for line in candidates:
                        used.add(id(line))
                    row["credit_date"] = candidates[0]["posted_on"]
                    row["credited_amount"] = total
                    row["status"] = "resolved"
                    row["rule"] = "SPLIT_CREDIT"
                    self.resolutions.append({
                        "payout_id": payout["id"],
                        "rule": "SPLIT_CREDIT",
                        "detail": f"{len(candidates)} credits on {candidates[0]['posted_on']} "
                                  f"adding up to R$ {total:.2f}",
                        "amount": total,
                    })
                else:
                    for line in candidates:
                        used.add(id(line))
                    row["credit_date"] = candidates[0]["posted_on"]
                    row["credited_amount"] = total
                    row["difference"] = total - expected
                    row["status"] = "divergence"
                    row["category"] = "AMOUNT_MISMATCH"
                    self._add_divergence(
                        row, payout, expected, total, "AMOUNT_MISMATCH",
                        f"payout of R$ {expected:.2f} credited as R$ {total:.2f} on "
                        f"{candidates[0]['posted_on']}")
            else:
                pending.append(payout)

            if fee_issue is not None:
                row["fee_difference"] = fee_issue["difference"]
                if row["status"] != "divergence":
                    row["status"] = "divergence"
                    row["category"] = fee_issue["category"]
                self._add_divergence(row, payout, fee_issue["expected"],
                                     fee_issue["actual"], fee_issue["category"],
                                     fee_issue["justification"])

        self._resolve_consolidated(pending, by_document, used)
        self._classify_rest(by_document, used)
        return self._summary()

    def _resolve_consolidated(self, pending: list[dict], by_document: dict,
                              used: set[int]) -> None:
        """One statement line covering two settlement dates of one recipient."""
        open_payouts: dict[tuple[str, str], list[dict]] = defaultdict(list)
        for payout in pending:
            open_payouts[(payout["recipient"], payout["settlement_date"])].append(payout)

        for document, document_lines in by_document.items():
            if not document.startswith("CONSOL-"):
                continue
            lines = [line for line in document_lines if id(line) not in used]
            if not lines:
                continue
            parts = document.split("-")
            recipient = parts[1]
            posted = date.fromisoformat("-".join(parts[2:]))
            window = [(posted - timedelta(days=1)).isoformat(), posted.isoformat()]
            group = [payout for day in window
                     for payout in open_payouts.get((recipient, day), [])]
            if not group:
                continue
            total = sum((_money(line["amount"]) for line in lines), Decimal("0.00"))
            expected = sum((_money(payout["net_amount"]) for payout in group), Decimal("0.00"))
            if abs(total - expected) > CENT:
                continue
            for line in lines:
                used.add(id(line))
            for payout in group:
                row = self.rows[payout["id"]]
                if row["status"] != "divergence":
                    row["status"] = "resolved"
                    row["rule"] = "CONSOLIDATED_CREDIT"
                row["credit_date"] = lines[0]["posted_on"]
                row["credited_amount"] = _money(payout["net_amount"])
                self.resolutions.append({
                    "payout_id": payout["id"],
                    "rule": "CONSOLIDATED_CREDIT",
                    "detail": f"credited together with {len(group) - 1} other settlement "
                              f"date on {lines[0]['posted_on']} (document {document})",
                    "amount": _money(payout["net_amount"]),
                })

    def _classify_rest(self, by_document: dict, used: set[int]) -> None:
        for payout in self.payouts:
            row = self.rows[payout["id"]]
            if row["status"] in ("matched", "resolved"):
                continue
            if row["credit_date"]:
                continue  # the credit arrived; only the fee is wrong
            if row["category"] == "PAYOUT_NOT_CREDITED":
                continue
            expected = row["expected_amount"]
            row["status"] = "divergence"
            row["category"] = "PAYOUT_NOT_CREDITED"
            self._add_divergence(
                row, payout, expected, Decimal("0.00"), "PAYOUT_NOT_CREDITED",
                f"no statement line with document {payout['id']} up to {self.cutoff}; "
                f"R$ {expected:.2f} expected on {payout['expected_credit_date']}")

        for line in self.lines:
            if id(line) in used:
                continue
            document = line["document"]
            known = document in self.rows
            category = "DUPLICATE_CREDIT" if known else "UNMATCHED_CREDIT"
            amount = _money(line["amount"])
            self.divergences.append({
                "payout_id": document,
                "recipient": "",
                "settlement_date": line["posted_on"],
                "category": category,
                "side": SIDE[category],
                "expected": Decimal("0.00"),
                "actual": amount,
                "difference": amount,
                "justification": (
                    f"statement line {document} on {line['posted_on']} for R$ {amount:.2f} "
                    "has no open payout"
                    + (" (the same payout was already credited)" if known else "")),
                "action": ACTION[category],
            })

    # -- helpers ----------------------------------------------------------
    def _new_row(self, payout: dict) -> dict:
        return {
            "payout_id": payout["id"],
            "recipient": payout["recipient"],
            "settlement_date": payout["settlement_date"],
            "expected_credit_date": payout["expected_credit_date"],
            "expected_amount": _money(payout["net_amount"]),
            "credit_date": "",
            "credited_amount": Decimal("0.00"),
            "difference": Decimal("0.00"),
            "status": "",
            "rule": "",
            "category": "",
            "fee_difference": Decimal("0.00"),
        }

    def _add_divergence(self, row: dict, payout: dict, expected: Decimal,
                        actual: Decimal, category: str, justification: str) -> None:
        difference = _money(actual - expected)
        side = SIDE[category]
        if category == "AMOUNT_MISMATCH" and difference > 0:
            side = "merchant"
        self.divergences.append({
            "payout_id": payout["id"],
            "recipient": payout["recipient"],
            "settlement_date": payout["settlement_date"],
            "category": category,
            "side": side,
            "expected": _money(expected),
            "actual": _money(actual),
            "difference": difference,
            "justification": justification,
            "action": ACTION[category],
        })

    def _summary(self) -> dict:
        rows = list(self.rows.values())
        matched = sum(1 for row in rows if row["status"] == "matched")
        resolved = sum(1 for row in rows if row["status"] == "resolved")
        divergence_rows = sum(1 for row in rows if row["status"] == "divergence")
        extra_items = sum(1 for divergence in self.divergences
                          if divergence["category"] in ("DUPLICATE_CREDIT",
                                                        "UNMATCHED_CREDIT"))
        items = len(rows) + extra_items
        divergences = divergence_rows + extra_items
        unexplained = items - matched - resolved - divergences

        by_category: dict[str, dict] = {}
        for divergence in self.divergences:
            bucket = by_category.setdefault(divergence["category"],
                                            {"category": divergence["category"],
                                             "items": 0, "amount": Decimal("0.00")})
            bucket["items"] += 1
            bucket["amount"] += abs(divergence["difference"])

        by_rule: dict[str, dict] = {}
        for resolution in self.resolutions:
            bucket = by_rule.setdefault(resolution["rule"],
                                        {"rule": resolution["rule"], "items": 0,
                                         "amount": Decimal("0.00")})
            bucket["items"] += 1
            bucket["amount"] += resolution["amount"]

        gross = sum((_money(payout["gross_amount"]) for payout in self.payouts), Decimal("0.00"))
        net = sum((_money(payout["net_amount"]) for payout in self.payouts), Decimal("0.00"))
        credited = sum((row["credited_amount"] for row in rows), Decimal("0.00"))
        acquirer_owes = sum((abs(d["difference"]) for d in self.divergences
                             if d["side"] == "acquirer"), Decimal("0.00"))
        merchant_owes = sum((abs(d["difference"]) for d in self.divergences
                             if d["side"] == "merchant"), Decimal("0.00"))

        def pct(part: int) -> float:
            return round(100.0 * part / items, 1) if items else 0.0

        return {
            "cutoff": self.cutoff,
            "payments": len(self.payments),
            "payouts": len(self.payouts),
            "statement_lines": len(self.lines),
            "items": items,
            "matched_exact": matched,
            "resolved": resolved,
            "divergences": divergences,
            "unexplained": unexplained,
            "exact_match_rate_pct": pct(matched),
            "auto_resolution_rate_pct": pct(matched + resolved),
            "closing_rate_pct": pct(matched + resolved + divergences),
            "gross_amount": str(gross),
            "net_amount": str(net),
            "credited_amount": str(credited),
            "fee_amount": str(gross - net),
            "divergence_value": str(sum((abs(d["difference"]) for d in self.divergences),
                                        Decimal("0.00"))),
            "acquirer_owes": str(acquirer_owes),
            "merchant_owes": str(merchant_owes),
            "by_category": sorted(
                ({"category": bucket["category"], "items": bucket["items"],
                  "amount": str(_money(bucket["amount"]))}
                 for bucket in by_category.values()),
                key=lambda bucket: -bucket["items"]),
            "by_rule": sorted(
                ({"rule": bucket["rule"], "items": bucket["items"],
                  "amount": str(_money(bucket["amount"]))}
                 for bucket in by_rule.values()),
                key=lambda bucket: -bucket["items"]),
        }

    # -- output -----------------------------------------------------------
    def write_csv(self, out_dir) -> None:
        fields = ["payout_id", "recipient", "settlement_date", "expected_credit_date",
                  "expected_amount", "credit_date", "credited_amount", "difference",
                  "status", "rule", "category"]
        with open(out_dir / "payouts.csv", "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            for row in self.rows.values():
                writer.writerow({key: row[key] for key in fields})

        with open(out_dir / "divergences.csv", "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["payout_id", "recipient", "settlement_date", "category",
                             "side", "expected", "actual", "difference", "justification",
                             "action"])
            for row in self.divergences:
                writer.writerow([row["payout_id"], row["recipient"], row["settlement_date"],
                                 row["category"], row["side"], f"{row['expected']:.2f}",
                                 f"{row['actual']:.2f}", f"{row['difference']:.2f}",
                                 row["justification"], row["action"]])

        with open(out_dir / "resolutions.csv", "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["payout_id", "rule", "detail", "amount"])
            for row in self.resolutions:
                writer.writerow([row["payout_id"], row["rule"], row["detail"],
                                 f"{row['amount']:.2f}"])


def run(payments: list[dict], payouts: list[dict], statement_lines: list[dict],
        cutoff: str) -> dict:
    return Reconciliation(payments, payouts, statement_lines, cutoff).run()
