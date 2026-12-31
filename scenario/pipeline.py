"""The whole demo as one function: traffic, settlement, statement, reconciliation.

The API runs on a random port in a background thread and receives real HTTP
requests, so what the reconciliation reads is exactly what a merchant would
download from the acquirer.
"""

from __future__ import annotations

import json
import threading
import urllib.request
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from acquirer import config
from acquirer.api import Api, serve
from acquirer.store import Store
from reconcile.engine import Reconciliation

from . import statement, traffic


@dataclass
class Run:
    payments: list[dict]
    payouts: list[dict]
    statement_lines: list[dict]
    truth: list[dict]
    reconciliation: Reconciliation
    summary: dict
    traffic_report: dict


def _get(base: str, path: str, merchant: str = "acct_centro") -> dict:
    request = urllib.request.Request(
        base + path,
        headers={"Authorization": f"Bearer {config.MERCHANTS[merchant]['api_key']}"},
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def _post(base: str, path: str, payload: dict, merchant: str = "acct_centro") -> dict:
    request = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {config.MERCHANTS[merchant]['api_key']}",
        },
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8"))


def run(start: date, end: date, cutoff: date, seed: int = 20261230,
        scale: float = 1.0) -> Run:
    store = Store()
    server = serve(Api(store), port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    try:
        traffic_report = traffic.generate(base, start, end, seed=seed, scale=scale)

        # settle every day from the first capture to the last credit date, so
        # the acquirer reports payouts the statement does not cover yet
        day = start
        while day <= end + timedelta(days=31):
            _post(base, "/v1/settlements", {"date": day.isoformat()})
            day += timedelta(days=1)

        truth = statement.plant_acquirer_defects(list(store.payouts.values()), cutoff,
                                                seed=seed)

        payouts = _get(base, "/v1/payouts?limit=5000")["data"]
        payments: list[dict] = []
        for merchant in config.MERCHANTS:
            payments.extend(_get(base, "/v1/payments?limit=5000", merchant)["data"])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    statement_payouts = [p for p in store.payouts.values()
                         if p.settlement_date <= cutoff.isoformat()]
    lines, statement_truth = statement.build(statement_payouts, cutoff, seed=seed)

    in_scope = [p for p in payouts if p["settlement_date"] <= cutoff.isoformat()]
    in_transit = [p for p in payouts if p["settlement_date"] > cutoff.isoformat()]

    reconciliation = Reconciliation(payments, in_scope, lines, cutoff.isoformat())
    summary = reconciliation.run()
    summary["in_transit_payouts"] = len(in_transit)
    summary["in_transit_value"] = str(sum(
        (Decimal(p["net_amount"]) for p in in_transit), Decimal("0.00")))
    summary["period"] = {"start": start.isoformat(), "end": end.isoformat()}
    summary["seed"] = seed
    summary["planted_defects"] = len(truth) + len(statement_truth)

    return Run(
        payments=payments,
        payouts=payouts,
        statement_lines=lines,
        truth=truth + statement_truth,
        reconciliation=reconciliation,
        summary=summary,
        traffic_report=traffic_report,
    )


def write_artifacts(run_result: Run, data_dir: Path, out_dir: Path) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "acquirer_payments.json").write_text(
        json.dumps(run_result.payments, ensure_ascii=False, indent=1), encoding="utf-8")
    (data_dir / "acquirer_payouts.json").write_text(
        json.dumps(run_result.payouts, ensure_ascii=False, indent=1), encoding="utf-8")
    statement.write_csv(run_result.statement_lines, data_dir / "bank_statement.csv")
    run_result.reconciliation.write_csv(out_dir)
    (out_dir / "summary.json").write_text(
        json.dumps(run_result.summary, indent=2), encoding="utf-8")
    (out_dir / "scenario_truth.json").write_text(
        json.dumps(run_result.truth, indent=2, ensure_ascii=False), encoding="utf-8")
