# Acquirer simulator

A fake acquirer API that produces payments, MDR, splits, chargebacks and payouts, plus a reconciliation engine that closes the acquirer's ledger against a bank statement.

Standard library only. Python 3.10 or newer, nothing to install.

*Português: [README.pt-BR.md](README.pt-BR.md)*

## Why this exists

Most reconciliation projects start with the acquirer file already sitting on disk. The interesting part, the money the acquirer says it will pay versus the money that actually arrived, arrives as a fixture and is never explained.

Here the acquirer is part of the project. It charges MDR from a contract, settles on D+n windows, splits marketplace sales between recipients and publishes the payout report. The bank statement is built from those payouts with a known list of defects on both sides. That gives the reconciliation something to be measured against: 24 planted defects, all of which have to come out classified, and nothing left without an explanation.

## What is inside

- **The acquirer API.** Bearer key per merchant, `Idempotency-Key` on writes, payments captured on creation, refunds and chargebacks as sub-resources, payouts as the settlement result, and a settlement report per day in CSV.
- **Settlement.** D+0 for Pix, D+1 for debit and boleto, D+30 for credit, MDR and fixed fee deducted per line, splits paid to each recipient, refunds and chargebacks netted out of the payout they belong to.
- **The scenario.** Three merchants, 61 days of traffic, installment sales, marketplace splits, refunds and chargebacks, sent over real HTTP to the API.
- **The statement.** A bank statement built from the payouts, with the defects a real one shows: a payout that never arrived, one that arrived twice, one in two parts, two settlement dates credited together, a late credit, a credit that came up short.
- **The reconciliation.** Contract check per payout line, matching by document, auto-resolution of the cases that are not 1:1, and a category with a number behind it for everything that does not match.

## Quick start

```bash
python -m acquirer --port 8080
```

```bash
curl -s localhost:8080/v1/payments \
  -H 'Authorization: Bearer acq_sim_key_online' \
  -H 'Content-Type: application/json' \
  -H 'Idempotency-Key: order-4711' \
  -d '{"amount": "249.90", "method": "credit", "brand": "visa", "installments": 3,
       "captured_at": "2026-10-01T14:22:00",
       "splits": [{"recipient": "acct_marketplace", "percentage": "15"}]}'
```

```json
{
  "id": "pay_000001",
  "object": "payment",
  "merchant": "acct_online",
  "amount": "249.90",
  "method": "credit",
  "brand": "visa",
  "installments": 3,
  "status": "captured",
  "fee": {"mdr_rate": "0.0359", "mdr_amount": "8.98", "fixed_fee": "0.00", "total": "8.98"},
  "net_amount": "240.92",
  "settlement_date": "2026-10-31",
  "splits": [
    {"recipient": "acct_online", "gross_amount": "212.41", "mdr_amount": "7.63", "net_amount": "204.78"},
    {"recipient": "acct_marketplace", "gross_amount": "37.49", "mdr_amount": "1.35", "net_amount": "36.14"}
  ]
}
```

Then run the whole demo, which writes the statement, the reports and the summary:

```bash
python scripts/run_all.py
```

The run is deterministic: same seed, same numbers, every time.

## The API

| Method | Path | What it does |
| --- | --- | --- |
| GET | `/health` | liveness, no key needed |
| GET | `/v1/contracts` | the MDR table, fees and settlement windows the contract defines |
| POST | `/v1/payments` | capture a payment, with optional splits |
| GET | `/v1/payments` | list payments, filtered by method, status or settlement date |
| GET | `/v1/payments/{id}` | one payment, with fee breakdown and split legs |
| POST | `/v1/payments/{id}/refunds` | refund part or all of a payment |
| POST | `/v1/payments/{id}/chargebacks` | register a chargeback |
| GET | `/v1/payouts` | list payouts, filtered by recipient or settlement date |
| GET | `/v1/payouts/{id}` | one payout, line by line |
| POST | `/v1/settlements` | run settlement for a date and create the payouts |
| GET | `/v1/settlements/{date}/report.csv` | the settlement report for that date |

Full reference with request and response bodies, error format and idempotency: [docs/api.md](docs/api.md).

The keys are fake and obviously fake: `acq_sim_key_centro`, `acq_sim_key_shopping`, `acq_sim_key_online`.

## The contract

Everything the merchant signed lives in `acquirer/config.py`, and the fee engine, the settlement and the reconciliation all read the same numbers.

| Method | MDR |
| --- | ---: |
| Pix | 0.99% |
| Debit | 1.49% |
| Credit, Visa | 3.19% |
| Credit, Mastercard | 3.39% |
| Credit, Elo | 3.49% |
| Credit, Amex | 3.99% |
| Boleto | 0.00% plus a R$ 1.90 fixed fee |

Installments add to the credit rate: 2x +0.20pp, 3x +0.40pp, 6x +0.80pp, 12x +1.40pp. Settlement is D+0 for Pix, D+1 for debit and boleto, D+30 for credit. A chargeback costs the amount plus a R$ 15.00 dispute fee.

## How settlement works

Settlement groups everything due on a date by recipient. Each payment contributes a line with its gross, the MDR charged and the fixed fee. Split legs are their own lines, paid to their own recipient, each charged the contracted MDR on its own gross.

Refunds and chargebacks recorded before settlement reduce that payout. Recorded after, they land in the recipient's next payout as a negative line, which is the case that makes a bank statement hard to read by hand: the credit on the 12th has nothing to do with the sales of the 12th.

Payouts are what the acquirer says it will pay. They are the left side of the reconciliation.

## The reconciliation

Three checks, in this order, because they answer different questions.

**1. Contract check.** Every payout line is recomputed from the contract: method, brand, installments, gross, contracted rate. If the acquirer charged more than the contract says, the payout report and the bank agree with each other and both are wrong. A reconciliation that only compares report to statement never finds this.

**2. Matching.** Payouts are matched to statement lines by document, which carries the payout id. Exact first. Then the shapes that are not 1:1: one payout credited in two parts, two settlement dates credited together in one line, a credit that arrived two days late.

**3. Classification.** Whatever is left gets a name, a side and the numbers that justify it.

| Category | Side | What happened |
| --- | --- | --- |
| `MDR_OVERCHARGE` | acquirer owes | MDR charged above the contracted rate |
| `MDR_UNDERCHARGE` | merchant owes | MDR charged below the contract |
| `PAYOUT_NOT_CREDITED` | acquirer owes | the payout never reached the account |
| `DUPLICATE_CREDIT` | merchant owes | the same payout was credited twice |
| `AMOUNT_MISMATCH` | acquirer owes | the credit is short |
| `UNMATCHED_CREDIT` | unknown | a credit with no payout behind it |

| Auto-resolved rule | What it closes |
| --- | --- |
| `SPLIT_CREDIT` | one payout credited in parts that add up to the reported net |
| `CONSOLIDATED_CREDIT` | two settlement dates of one recipient credited in a single line |
| `SETTLEMENT_DELAY` | credit posted after the expected date, inside the tolerance window |

Closing rate = matched + resolved + classified, over the items in scope. The unexplained count is the one that has to stay at zero.

## Results

Period 2026-10-01 to 2026-11-30, statement cut off at 2026-12-15, seed 20261230. Numbers from `python scripts/run_all.py`.

| Traffic | Value |
| --- | ---: |
| Payments | 2,637 |
| Gross volume | R$ 1,152,572.31 |
| MDR and fixed fees | R$ 32,226.53 (2.76% of gross) |
| Refunds | 42 |
| Chargebacks | 6 |
| Payments with splits | 717 |
| Payouts | 445 |
| Payout lines | 3,544 |
| Statement lines up to the cutoff | 370 |

| Reconciliation | Value |
| --- | ---: |
| Payouts in scope | 371 |
| Items (payouts plus 2 duplicate credits) | 373 |
| Matched exactly | 349 (93.6%) |
| Auto-resolved | 9 (96.0% automatic) |
| Classified divergences | 15 |
| **Unexplained** | **0** |
| **Closing rate** | **100.0%** |
| Value in divergence | R$ 4,926.50 |
| Acquirer owes | R$ 4,800.19 |
| Merchant owes | R$ 126.31 |

Exact match is 93.6% and not 99.9% because the scenario plants 24 defects on 373 items, far denser than a real operation. That is the point: each one has to come out named.

| Divergence | Items | Value |
| --- | ---: | ---: |
| `PAYOUT_NOT_CREDITED` | 3 | R$ 4,560.95 |
| `MDR_OVERCHARGE` | 8 | R$ 139.79 |
| `DUPLICATE_CREDIT` | 2 | R$ 126.31 |
| `AMOUNT_MISMATCH` | 2 | R$ 99.45 |

| Auto-resolved | Items | Value |
| --- | ---: | ---: |
| `CONSOLIDATED_CREDIT` | 4 | R$ 10,549.83 |
| `SETTLEMENT_DELAY` | 3 | R$ 7,768.91 |
| `SPLIT_CREDIT` | 2 | R$ 4,413.98 |

The money, from sale to bank account, on the payouts inside the cutoff:

| Step | Value |
| --- | ---: |
| Payouts gross | R$ 917,124.71 |
| MDR and fees deducted | -R$ 24,376.40 |
| Net the acquirer reported | R$ 892,748.31 |
| Credited to the bank account | R$ 888,087.91 |
| Difference | R$ 4,660.40 |
| Plus the duplicate credit the merchant has to give back | R$ 126.31 |
| Plus MDR charged above contract | R$ 139.79 |
| **Value in divergence** | **R$ 4,926.50** |

And the part of the period the statement does not cover yet: 74 payouts, R$ 208,158.41, reported by the acquirer with a credit date after the cutoff. In transit is not a divergence.

## Project decisions

**Decimal everywhere.** Float in reconciliation produces a cent nobody can explain later, and then the tolerance stops meaning anything.

**The acquirer is simulated, not mocked.** The scenario sends HTTP requests to a server that computes fees and builds payouts. A mocked acquirer would let the fee engine and the reconciliation agree on a wrong number.

**Two sources of truth for defects.** The acquirer plants its own mistakes (MDR above contract) and the statement plants the bank's (missing, duplicated, short, late, consolidated). The reconciliation has to find both, and the tests check against `out/scenario_truth.json`, not against a percentage.

**A category is not optional.** Every leftover ends in a named category with the number that sustains it. A new kind of divergence that fits nowhere comes out as unexplained and breaks the test, instead of sliding into the wrong bucket.

**In transit is not an exception.** A credit sale from November settles in December. If that entered the exception queue, the queue would be born with hundreds of false positives.

**Sequential ids.** A demo that produces different numbers every run is a demo nobody can check. Ids are counters, not random hex, so the same seed gives the same report.

**No dependencies.** Standard library only, so it runs on whatever Python the machine already has.

## Limitations

- Synthetic data. There is no integration with a real acquirer, bank or ERP.
- The statement is generated from the payouts, so it inherits their settlement dates. A real bank feed arrives whenever the bank feels like it.
- Installment sales are settled as one payout on D+30. Real acquirers pay installments month by month.
- No receivables anticipation, no FX, one currency (BRL).
- No card network: no authorization step separate from capture, no issuer declines, no 3DS.
- The store is in memory. Restarting the server loses the ledger; the demo exports it to `data/` instead.
- The reconciliation reads the full period on every run. No incremental load.
- Classification is by rule and sign, not by model. That is deliberate: a rule you can explain beats a score you cannot.

## Tests

```bash
python -m unittest discover -s tests -t . -v
```

58 tests: fee arithmetic and rounding, split allocation, API validation and idempotency, settlement windows and refund placement, the matching shapes, and an end-to-end run that asserts every planted defect is found, nothing is left unexplained and the closing rate stays above 99.9%.

GitHub Actions runs the suite on Python 3.10, 3.11 and 3.12, and runs the demo to check the closing rate and the unexplained count on every push.

## Layout

```
acquirer/            the fake acquirer
  config.py          contract: MDR, fees, settlement windows, merchants
  fees.py            MDR arithmetic and split allocation
  models.py          payment, adjustment, payout, payout line
  store.py           in-memory ledger with sequential ids
  settlement.py      payouts per recipient and settlement date
  api.py             HTTP router, stdlib only
scenario/            what a merchant portfolio would send
  traffic.py         61 days of payments, refunds and chargebacks over HTTP
  statement.py       bank statement plus the planted statement defects
  pipeline.py        the whole demo as one function
reconcile/
  engine.py          contract check, matching, classification, metrics
scripts/run_all.py   CLI that runs the demo and writes the artifacts
data/                generated: bank statement, acquirer exports
out/                 generated: summary, payouts, divergences, resolutions, truth
tests/               unit and end-to-end tests
docs/api.md          endpoint reference
```

## Related

- [conciliador](https://github.com/pablopietro-data/conciliador): the reconciliation engine this model comes from, with three sources (sale, acquirer file, statement) and a dashboard.
- [conciliador-etl](https://github.com/pablopietro-data/conciliador-etl): ingestion of acquirer and bank files into BigQuery.
