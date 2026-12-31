# API reference

Base URL in the demo: `http://127.0.0.1:8080`. Every `/v1` route needs a bearer key; the keys are fake and belong to the three merchants in `acquirer/config.py`.

```
acq_sim_key_centro    Loja Centro
acq_sim_key_shopping  Loja Shopping
acq_sim_key_online    Loja Online
```

## Errors

Any failure comes back as JSON with an HTTP status and a body in this shape:

```json
{"error": {"type": "invalid_request_error", "message": "method must be one of pix, debit, credit, boleto", "param": "method"}}
```

| Status | `type` | When |
| --- | --- | --- |
| 400 | `invalid_request_error` | the body is not JSON |
| 401 | `authentication_error` | missing or unknown bearer key |
| 404 | `not_found` | no route, or no payment/payout with that id |
| 422 | `invalid_request_error` | a field failed validation; `param` says which |
| 500 | `api_error` | anything unexpected |

## Idempotency

`POST /v1/payments` accepts an `Idempotency-Key` header. The same key returns the payment created the first time instead of creating a second one, which is what a merchant needs when a request times out and the client retries.

## Payments

### `POST /v1/payments`

| Field | Type | Required | Notes |
| --- | --- | --- | --- |
| `amount` | string or number | yes | greater than zero, up to R$ 1,000,000.00 |
| `method` | string | yes | `pix`, `debit`, `credit` or `boleto` |
| `brand` | string | for `credit` | `visa`, `mastercard`, `elo` or `amex` |
| `installments` | integer | no | 1 to 12, credit only |
| `captured_at` | ISO 8601 | no | defaults to now; drives the settlement date |
| `splits` | list | no | `[{"recipient": "acct_marketplace", "percentage": "15"}]`, percentages must leave something to the merchant |
| `metadata` | object | no | stored and returned as sent |

```bash
curl -s localhost:8080/v1/payments \
  -H 'Authorization: Bearer acq_sim_key_centro' \
  -d '{"amount": "149.90", "method": "credit", "brand": "visa", "installments": 3,
       "captured_at": "2026-10-01T10:00:00"}'
```

```json
{
  "id": "pay_000001",
  "object": "payment",
  "merchant": "acct_centro",
  "amount": "149.90",
  "currency": "BRL",
  "method": "credit",
  "brand": "visa",
  "installments": 3,
  "status": "captured",
  "created_at": "2026-10-01T10:00:00",
  "captured_at": "2026-10-01T10:00:00",
  "fee": {"mdr_rate": "0.0359", "mdr_amount": "5.38", "fixed_fee": "0.00", "total": "5.38"},
  "net_amount": "144.52",
  "settlement_date": "2026-10-31",
  "splits": [{"recipient": "acct_centro", "percentage": null, "gross_amount": "149.90",
              "mdr_amount": "5.38", "fixed_fee": "0.00", "net_amount": "144.52"}],
  "refunded_amount": "0.00",
  "chargeback_amount": "0.00",
  "payout_id": null,
  "metadata": {}
}
```

`status` is `captured`, `refunded` or `chargeback`. `settlement_date` comes from the method's window: D+0 for Pix, D+1 for debit and boleto, D+30 for credit.

### `GET /v1/payments`

Query: `offset`, `limit` (max 5000), `method`, `status`, `settlement_date`. Always scoped to the merchant that owns the key.

```json
{"object": "list", "count": 12, "offset": 0, "data": [ ... ]}
```

### `POST /v1/payments/{id}/refunds`

`amount` optional (defaults to what is still open), `reason` optional, `created_at` optional. Refunding returns the MDR in proportion to what was refunded.

```json
{"id": "re_000001", "object": "refund", "payment_id": "pay_000001", "amount": "50.00",
 "fee_returned": "1.79", "status": "succeeded", "payout_id": null}
```

### `POST /v1/payments/{id}/chargebacks`

Same body shape, `reason` is one of `fraud`, `product_not_received`, `duplicate` in the scenario. A chargeback costs the amount plus the R$ 15.00 dispute fee, deducted from the payout.

## Payouts

### `POST /v1/settlements`

```json
{"date": "2026-10-31"}
```

Creates one payout per recipient that has something due on that date. Calling it twice for the same date does not duplicate anything.

```json
{
  "object": "list",
  "settlement_date": "2026-10-31",
  "data": [{
    "id": "po_000001",
    "object": "payout",
    "merchant": "acct_centro",
    "recipient": "acct_centro",
    "settlement_date": "2026-10-31",
    "expected_credit_date": "2026-10-31",
    "status": "paid",
    "bank_account": "itau-1234",
    "acquiring_bank": "Itau",
    "gross_amount": "1980.40",
    "fee_amount": "55.12",
    "net_amount": "1925.28",
    "line_count": 14,
    "lines": [{
      "payment_id": "pay_000001", "kind": "payment", "method": "credit", "brand": "visa",
      "installments": 3, "gross_amount": "149.90", "mdr_rate": "0.0359",
      "mdr_amount": "5.38", "fixed_fee": "0.00", "net_amount": "144.52"
    }]
  }]
}
```

A line is `payment`, `refund` or `chargeback`. Refund and chargeback lines are negative.

### `GET /v1/payouts`

Query: `offset`, `limit`, `recipient`, `settlement_date`.

### `GET /v1/settlements/{date}/report.csv`

The settlement report as a merchant would download it, one row per payout line:

```csv
payout_id,recipient,settlement_date,expected_credit_date,kind,payment_id,method,brand,installments,gross_amount,mdr_rate,mdr_amount,fixed_fee,net_amount
po_000001,acct_centro,2026-10-31,2026-10-31,payment,pay_000001,credit,visa,3,149.90,0.0359,5.38,0.00,144.52
```

## Contract

`GET /v1/contracts` returns the MDR table, installment uplift, fixed fees, settlement windows and the chargeback fee. The reconciliation reads the same numbers from `acquirer/config.py`; the endpoint exists so a client can see what it is being charged against.
