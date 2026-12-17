"""Local retrieval evaluation benchmark (Recall@K, MRR, p50/p95 latency) (Issue #26)."""

import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from engramvault.db.engine import Database
from engramvault.search.hybrid import HybridSearcher


def _is_hit(result: Dict[str, Any], case: Dict[str, Any]) -> bool:
    expected_conv_ids = set(case.get("expected_conversation_ids") or [])
    if expected_conv_ids and result.get("conversation_id") in expected_conv_ids:
        return True

    expected_subs = [s.lower() for s in (case.get("expected_substrings") or []) if s]
    if expected_subs:
        haystack = f"{result.get('conv_title') or ''} {result.get('chunk_text') or ''}".lower()
        if any(sub in haystack for sub in expected_subs):
            return True

    return False


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = int(round((pct / 100.0) * (len(ordered) - 1)))
    idx = max(0, min(idx, len(ordered) - 1))
    return round(ordered[idx], 2)


def evaluate_retrieval(
    db: Database,
    golden_cases: Sequence[Dict[str, Any]],
    k_values: Tuple[int, ...] = (5, 10),
    searcher: Optional[HybridSearcher] = None,
) -> Dict[str, Any]:
    """
    Evaluates BM25, Vector, and Hybrid RRF retrieval against a golden set of queries.
    Returns Recall@K, MRR, latency (avg/p50/p95), and per-query diagnostics for each mode.
    """
    srch = searcher or HybridSearcher(db)
    max_k = max(k_values) if k_values else 10
    modes = {
        "bm25": lambda q, prov: srch.search_bm25(q, limit=max_k, provider=prov),
        "vector": lambda q, prov: srch.search_vector(q, limit=max_k, provider=prov),
        "hybrid": lambda q, prov: srch.hybrid_search(q, limit=max_k, provider=prov),
    }

    summary: Dict[str, Any] = {
        "total_queries": len(golden_cases),
        "k_values": list(k_values),
        "modes": {},
    }

    for mode_name, fn in modes.items():
        latencies_ms: List[float] = []
        reciprocal_ranks: List[float] = []
        recall_hits: Dict[int, int] = {k: 0 for k in k_values}
        per_query: List[Dict[str, Any]] = []

        for case in golden_cases:
            query = (case.get("query") or "").strip()
            provider = case.get("provider")
            t0 = time.perf_counter()
            results = fn(query, provider) if query else []
            elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            latencies_ms.append(elapsed_ms)

            first_hit_rank: Optional[int] = None
            for rank, item in enumerate(results, start=1):
                if _is_hit(item, case):
                    first_hit_rank = rank
                    break

            rr = (1.0 / first_hit_rank) if first_hit_rank else 0.0
            reciprocal_ranks.append(rr)

            for k in k_values:
                if first_hit_rank is not None and first_hit_rank <= k:
                    recall_hits[k] += 1

            per_query.append(
                {
                    "query": query,
                    "first_hit_rank": first_hit_rank,
                    "reciprocal_rank": round(rr, 4),
                    "latency_ms": elapsed_ms,
                    "results_count": len(results),
                }
            )

        n = len(golden_cases) or 1
        metrics: Dict[str, Any] = {
            f"recall@{k}": round(recall_hits[k] / n, 4) for k in k_values
        }
        metrics["mrr"] = round(sum(reciprocal_ranks) / n, 4)
        metrics["latency_avg_ms"] = round(sum(latencies_ms) / n, 2) if latencies_ms else 0.0
        metrics["latency_p50_ms"] = _percentile(latencies_ms, 50)
        metrics["latency_p95_ms"] = _percentile(latencies_ms, 95)
        metrics["per_query"] = per_query

        summary["modes"][mode_name] = metrics

    return summary
