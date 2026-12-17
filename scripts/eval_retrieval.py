#!/usr/bin/env python3
"""CLI script to run the local EngramVault retrieval benchmark (Recall@5/10, MRR, latency)."""

import argparse
import json
from pathlib import Path

from engramvault.config import DEFAULT_DB_PATH
from engramvault.db.engine import Database
from engramvault.search.eval import evaluate_retrieval


def main() -> None:
    parser = argparse.ArgumentParser(description="EngramVault local retrieval benchmark (Recall@5, Recall@10, MRR)")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="Path to SQLite vault.db")
    parser.add_argument("--golden", type=Path, required=True, help="Path to golden queries JSON file")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Output raw JSON report")
    args = parser.parse_args()

    golden_cases = json.loads(args.golden.read_text(encoding="utf-8"))
    if not isinstance(golden_cases, list):
        raise SystemExit("Golden file must contain a JSON array of query objects.")

    db = Database(args.db)
    report = evaluate_retrieval(db, golden_cases)

    if args.as_json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return

    print(f"EngramVault Retrieval Benchmark ({report['total_queries']} queries)")
    print("-" * 74)
    print(f"{'Mode':<10} {'Recall@5':>10} {'Recall@10':>10} {'MRR':>10} {'p50 (ms)':>10} {'p95 (ms)':>10}")
    print("-" * 74)
    for mode, m in report["modes"].items():
        print(
            f"{mode:<10} {m.get('recall@5', 0.0):>10.4f} {m.get('recall@10', 0.0):>10.4f} "
            f"{m.get('mrr', 0.0):>10.4f} {m.get('latency_p50_ms', 0.0):>10.2f} {m.get('latency_p95_ms', 0.0):>10.2f}"
        )


if __name__ == "__main__":
    main()
