"""HTTP API of the simulated acquirer.

Standard library only: ``ThreadingHTTPServer`` plus a small router. The shape
follows the acquirer APIs a merchant already integrates with (Stripe, Adyen,
Cielo): bearer key per merchant, ``Idempotency-Key`` on writes, payments that
are captured on creation, refunds and chargebacks as sub-resources, payouts as
the settlement result, and a settlement report per day in CSV.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import config, fees
from .settlement import settle
from .store import Store

MAX_AMOUNT = Decimal("1000000.00")


class ApiError(Exception):
    def __init__(self, status: int, error_type: str, message: str, param: str | None = None):
        super().__init__(message)
        self.status = status
        self.error_type = error_type
        self.message = message
        self.param = param


def _amount(value, param: str) -> Decimal:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ApiError(422, "invalid_request_error", "amount must be a number", param)
    if amount <= 0:
        raise ApiError(422, "invalid_request_error", "amount must be greater than zero", param)
    if amount > MAX_AMOUNT:
        raise ApiError(422, "invalid_request_error", "amount above the per-transaction limit", param)
    return fees.money(amount)


class Api:
    def __init__(self, store: Store) -> None:
        self.store = store

    # -- auth -------------------------------------------------------------
    def _merchant(self, headers) -> str:
        header = headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            raise ApiError(401, "authentication_error", "missing bearer token")
        merchant = config.merchant_by_key(header[7:].strip())
        if merchant is None:
            raise ApiError(401, "authentication_error", "invalid API key")
        return merchant

    # -- router -----------------------------------------------------------
    def handle(self, method: str, raw_path: str, headers, body: dict):
        parsed = urlparse(raw_path)
        path = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)
        parts = [part for part in path.split("/") if part]

        if path == "/health":
            return 200, {"status": "ok", "payments": len(self.store.payments),
                         "payouts": len(self.store.payouts)}, "application/json"

        merchant = self._merchant(headers)

        if parts[:2] == ["v1", "contracts"] and method == "GET":
            return 200, self._contract(), "application/json"

        if parts[:2] == ["v1", "payments"]:
            if len(parts) == 2 and method == "POST":
                return self._create_payment(merchant, headers, body)
            if len(parts) == 2 and method == "GET":
                return self._list_payments(merchant, query)
            if len(parts) == 3 and method == "GET":
                return self._get_payment(parts[2])
            if len(parts) == 4 and method == "POST" and parts[3] == "refunds":
                return self._create_adjustment("refund", parts[2], body)
            if len(parts) == 4 and method == "POST" and parts[3] == "chargebacks":
                return self._create_adjustment("chargeback", parts[2], body)

        if parts[:2] == ["v1", "payouts"]:
            if len(parts) == 2 and method == "GET":
                return self._list_payouts(query)
            if len(parts) == 3 and method == "GET":
                payout = self.store.get_payout(parts[2])
                if payout is None:
                    raise ApiError(404, "not_found", f"no payout {parts[2]}")
                return 200, payout.to_dict(), "application/json"

        if parts[:2] == ["v1", "settlements"] and method == "POST" and len(parts) == 2:
            return self._settle(body)
        if parts[:2] == ["v1", "settlements"] and method == "GET" and len(parts) == 4 \
                and parts[3].endswith(".csv"):
            return self._settlement_report(parts[2])

        raise ApiError(404, "not_found", f"no route for {method} {path}")

    # -- payments ---------------------------------------------------------
    def _create_payment(self, merchant: str, headers, body: dict):
        method = str(body.get("method", "")).lower()
        if method not in config.METHODS:
            raise ApiError(422, "invalid_request_error",
                           f"method must be one of {', '.join(config.METHODS)}", "method")

        brand = body.get("brand")
        brand = str(brand).lower() if brand else None
        if method == "credit":
            if brand not in config.BRANDS:
                raise ApiError(422, "invalid_request_error",
                               f"brand must be one of {', '.join(config.BRANDS)}", "brand")
        elif method == "debit" and brand is not None and brand not in config.BRANDS:
            raise ApiError(422, "invalid_request_error", "unknown card brand", "brand")
        elif method in ("pix", "boleto"):
            brand = None

        installments = int(body.get("installments", 1) or 1)
        if method != "credit" and installments != 1:
            raise ApiError(422, "invalid_request_error",
                           "installments only apply to credit", "installments")
        if not 1 <= installments <= config.MAX_INSTALLMENTS:
            raise ApiError(422, "invalid_request_error",
                           f"installments must be between 1 and {config.MAX_INSTALLMENTS}",
                           "installments")

        amount = _amount(body.get("amount"), "amount")

        splits = body.get("splits") or []
        if not isinstance(splits, list):
            raise ApiError(422, "invalid_request_error", "splits must be a list", "splits")
        clean_splits = []
        total_percentage = Decimal("0")
        for split in splits:
            recipient = split.get("recipient")
            if recipient not in config.RECIPIENTS:
                raise ApiError(422, "invalid_request_error", "unknown split recipient", "splits")
            percentage = Decimal(str(split.get("percentage", "0")))
            if not Decimal("0") < percentage < Decimal("100"):
                raise ApiError(422, "invalid_request_error",
                               "split percentage must be between 0 and 100", "splits")
            total_percentage += percentage
            clean_splits.append({"recipient": recipient, "percentage": str(percentage)})
        if total_percentage >= Decimal("100"):
            raise ApiError(422, "invalid_request_error",
                           "split percentages must leave something to the merchant", "splits")

        captured_at = body.get("captured_at") or datetime.now().replace(microsecond=0).isoformat()
        try:
            datetime.fromisoformat(captured_at)
        except ValueError:
            raise ApiError(422, "invalid_request_error", "captured_at must be ISO 8601",
                           "captured_at")

        idempotency_key = headers.get("Idempotency-Key")
        payment = self.store.create_payment(
            merchant=merchant,
            amount=amount,
            method=method,
            brand=brand,
            installments=installments,
            captured_at=captured_at,
            splits=clean_splits,
            metadata=body.get("metadata") or {},
            idempotency_key=idempotency_key,
        )
        return 201, payment.to_dict(), "application/json"

    def _get_payment(self, payment_id: str):
        payment = self.store.get_payment(payment_id)
        if payment is None:
            raise ApiError(404, "not_found", f"no payment {payment_id}")
        return 200, payment.to_dict(), "application/json"

    def _list_payments(self, merchant: str, query: dict):
        offset = int(query.get("offset", ["0"])[0])
        limit = min(int(query.get("limit", ["100"])[0]), 5000)
        rows, total = self.store.list_payments(
            merchant=merchant,
            status=query.get("status", [None])[0],
            method=query.get("method", [None])[0],
            settlement_date=query.get("settlement_date", [None])[0],
            offset=offset,
            limit=limit,
        )
        return 200, {"object": "list", "count": total, "offset": offset,
                     "data": [row.to_dict() for row in rows]}, "application/json"

    def _create_adjustment(self, kind: str, payment_id: str, body: dict):
        payment = self.store.get_payment(payment_id)
        if payment is None:
            raise ApiError(404, "not_found", f"no payment {payment_id}")

        remaining = payment.amount - payment.refunded_amount - payment.chargeback_amount
        if body.get("amount") in (None, ""):
            amount = remaining
        else:
            amount = _amount(body.get("amount"), "amount")
        if amount > remaining:
            raise ApiError(422, "invalid_request_error",
                           "amount above what is still open on the payment", "amount")

        created_at = body.get("created_at") or datetime.now().replace(microsecond=0).isoformat()
        try:
            adjustment = self.store.create_adjustment(
                kind=kind,
                payment=payment,
                amount=amount,
                reason=str(body.get("reason", "")),
                created_at=created_at,
            )
        except ValueError as error:
            raise ApiError(422, "invalid_request_error", str(error), "amount")
        return 201, adjustment.to_dict(), "application/json"

    # -- payouts ----------------------------------------------------------
    def _list_payouts(self, query: dict):
        offset = int(query.get("offset", ["0"])[0])
        limit = min(int(query.get("limit", ["100"])[0]), 5000)
        rows, total = self.store.list_payouts(
            recipient=query.get("recipient", [None])[0],
            settlement_date=query.get("settlement_date", [None])[0],
            offset=offset,
            limit=limit,
        )
        return 200, {"object": "list", "count": total, "offset": offset,
                     "data": [row.to_dict() for row in rows]}, "application/json"

    def _settle(self, body: dict):
        day = body.get("date")
        if not day:
            raise ApiError(422, "invalid_request_error", "date is required", "date")
        try:
            date.fromisoformat(day)
        except ValueError:
            raise ApiError(422, "invalid_request_error", "date must be YYYY-MM-DD", "date")
        payouts = settle(self.store, day)
        return 201, {"object": "list", "settlement_date": day,
                     "data": [payout.to_dict() for payout in payouts]}, "application/json"

    def _settlement_report(self, day: str):
        rows = ["payout_id,recipient,settlement_date,expected_credit_date,kind,payment_id,"
                "method,brand,installments,gross_amount,mdr_rate,mdr_amount,fixed_fee,net_amount"]
        payouts, _ = self.store.list_payouts(settlement_date=day, limit=5000)
        for payout in payouts:
            for line in payout.lines:
                rows.append(",".join([
                    payout.id, payout.recipient, payout.settlement_date,
                    payout.expected_credit_date, line.kind, line.payment_id, line.method,
                    line.brand or "", str(line.installments), str(line.gross_amount),
                    line.mdr_rate, str(line.mdr_amount), str(line.fixed_fee),
                    str(line.net_amount),
                ]))
        return 200, "\n".join(rows) + "\n", "text/csv"

    # -- contract ---------------------------------------------------------
    def _contract(self):
        return {
            "currency": config.CURRENCY,
            "mdr": {
                "pix": str(config.MDR["pix"]),
                "debit": str(config.MDR["debit"]),
                "boleto": str(config.MDR["boleto"]),
                "credit": {brand: str(rate) for brand, rate in config.MDR["credit"].items()},
            },
            "installment_uplift": {str(k): str(v) for k, v in config.INSTALLMENT_UPLIFT.items()},
            "fixed_fee": {method: str(value) for method, value in config.FIXED_FEE.items()},
            "settlement_days": config.SETTLEMENT_DAYS,
            "chargeback_fee": str(config.CHARGEBACK_FEE),
        }


def make_handler(api: Api):
    class Handler(BaseHTTPRequestHandler):
        server_version = "AcquirerSim/1.0"
        protocol_version = "HTTP/1.1"

        def do_GET(self):  # noqa: N802
            self._dispatch("GET")

        def do_POST(self):  # noqa: N802
            self._dispatch("POST")

        def _dispatch(self, method: str):
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            body: dict = {}
            if raw:
                try:
                    body = json.loads(raw)
                except json.JSONDecodeError:
                    self._send(400, {"error": {"type": "invalid_request_error",
                                               "message": "body must be JSON"}},
                               "application/json")
                    return
            try:
                status, payload, content_type = api.handle(method, self.path, self.headers, body)
            except ApiError as error:
                self._send(error.status, {"error": {"type": error.error_type,
                                                    "message": error.message,
                                                    "param": error.param}},
                           "application/json")
                return
            except Exception as error:  # noqa: BLE001 - a simulator must not leak a traceback
                self._send(500, {"error": {"type": "api_error", "message": str(error)}},
                           "application/json")
                return
            self._send(status, payload, content_type)

        def _send(self, status: int, payload, content_type: str):
            if isinstance(payload, str):
                body = payload.encode("utf-8")
            else:
                body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", f"{content_type}; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):  # keep the demo output clean
            pass

    return Handler


def serve(api: Api, port: int = 0, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(api))
    server.daemon_threads = True
    return server
