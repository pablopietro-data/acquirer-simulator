"""Run the whole demo and write the artifacts.

    python scripts/run_all.py

Numbers in the README come from this run.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scenario import pipeline  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run the acquirer simulator demo.")
    parser.add_argument("--start", default="2026-10-01")
    parser.add_argument("--end", default="2026-11-30")
    parser.add_argument("--cutoff", default="2026-12-15",
                        help="last settlement date the bank statement covers")
    parser.add_argument("--seed", type=int, default=20261230)
    parser.add_argument("--scale", type=float, default=1.0,
                        help="multiplier on the daily transaction count")
    args = parser.parse_args(argv)

    run = pipeline.run(date.fromisoformat(args.start), date.fromisoformat(args.end),
                       date.fromisoformat(args.cutoff), seed=args.seed, scale=args.scale)
    pipeline.write_artifacts(run, ROOT / "data", ROOT / "out")

    report = run.traffic_report
    print(f"traffic: {report['payments']} payments, {report['refunds']} refunds, "
          f"{report['chargebacks']} chargebacks, R$ {report['volume']} gross")
    print(f"acquirer: {len(run.payments)} payments, {len(run.payouts)} payouts")
    print(f"statement: {len(run.statement_lines)} lines up to {args.cutoff}")
    print(json.dumps({key: run.summary[key] for key in (
        "items", "matched_exact", "resolved", "divergences", "unexplained",
        "exact_match_rate_pct", "auto_resolution_rate_pct", "closing_rate_pct",
        "divergence_value", "acquirer_owes", "merchant_owes")}, indent=2))
    print("by category:")
    for bucket in run.summary["by_category"]:
        print(f"  {bucket['category']:<20} {bucket['items']:>3}  R$ {bucket['amount']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
