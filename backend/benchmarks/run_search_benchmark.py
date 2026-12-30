"""Empirical 24-query 4-stratum Hybrid RRF benchmark & PG17 EXPLAIN (ANALYZE, BUFFERS) runner.

Usage:
    .venv/bin/python backend/benchmarks/run_search_benchmark.py [--dsn postgresql://...]
"""

from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
import json
from pathlib import Path
import statistics
import tempfile
from typing import Any

from mehfil.ai import MockAIProvider
from mehfil.cli import seed_mock_fixtures
from mehfil.config import Settings
from mehfil.db.pool import open_pool_with_migrations
from mehfil.db.search import explain_hybrid_search, hybrid_search

BENCHMARK_DIR = Path(__file__).resolve().parent
GOLDEN_PATH = BENCHMARK_DIR / "golden_queries.json"


async def evaluate_config(
    conn: Any,
    queries: list[dict[str, Any]],
    ai: MockAIProvider,
    embeddings: dict[str, list[float]],
    *,
    rrf_k: float,
    w_semantic: float,
    w_fts: float,
    w_trgm: float,
    trgm_threshold: float,
) -> dict[str, Any]:
    per_stratum: dict[str, dict[str, list[float]]] = defaultdict(
        lambda: {"p3": [], "r5": [], "mrr10": [], "lat": []}
    )
    all_p3: list[float] = []
    all_r5: list[float] = []
    all_mrr10: list[float] = []
    all_lat: list[float] = []

    for qobj in queries:
        q = qobj["query"]
        stratum = qobj["stratum"]
        relevant = set(qobj["relevant_slugs"])

        res = await hybrid_search(
            conn,
            query=q,
            query_embedding=embeddings[q],
            limit=10,
            rrf_k=rrf_k,
            w_semantic=w_semantic,
            w_fts=w_fts,
            w_trgm=w_trgm,
            word_similarity_threshold=trgm_threshold,
        )
        returned_slugs = [
            str((r.item.get("platform_metadata") or {}).get("seed_slug") or "")
            for r in res.results
        ]

        hits_at_3 = sum(1 for s in returned_slugs[:3] if s in relevant)
        p3 = hits_at_3 / float(min(3, len(relevant)))
        hits_at_5 = sum(1 for s in returned_slugs[:5] if s in relevant)
        r5 = hits_at_5 / float(len(relevant))
        rr = 0.0
        for rank_idx, s in enumerate(returned_slugs[:10], start=1):
            if s in relevant:
                rr = 1.0 / float(rank_idx)
                break

        per_stratum[stratum]["p3"].append(p3)
        per_stratum[stratum]["r5"].append(r5)
        per_stratum[stratum]["mrr10"].append(rr)
        per_stratum[stratum]["lat"].append(res.sql_latency_ms)

        all_p3.append(p3)
        all_r5.append(r5)
        all_mrr10.append(rr)
        all_lat.append(res.sql_latency_ms)

    def _mean(vals: list[float]) -> float:
        return round(sum(vals) / len(vals), 4) if vals else 0.0

    strata_summary = {
        st: {
            "p_at_3": _mean(d["p3"]),
            "r_at_5": _mean(d["r5"]),
            "mrr_at_10": _mean(d["mrr10"]),
            "median_ms": round(statistics.median(d["lat"]), 2) if d["lat"] else 0.0,
        }
        for st, d in sorted(per_stratum.items())
    }
    sorted_lat = sorted(all_lat)
    p95_idx = min(len(sorted_lat) - 1, int(round(0.95 * (len(sorted_lat) - 1))))
    return {
        "config": {
            "rrf_k": rrf_k,
            "w_semantic": w_semantic,
            "w_fts": w_fts,
            "w_trgm": w_trgm,
            "trgm_threshold": trgm_threshold,
        },
        "overall": {
            "p_at_3": _mean(all_p3),
            "r_at_5": _mean(all_r5),
            "mrr_at_10": _mean(all_mrr10),
            "median_ms": round(statistics.median(all_lat), 2),
            "p95_ms": round(sorted_lat[p95_idx], 2),
        },
        "by_stratum": strata_summary,
    }


async def run_benchmark(dsn: str) -> dict[str, Any]:
    queries: list[dict[str, Any]] = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    ai = MockAIProvider()

    with tempfile.TemporaryDirectory(prefix="mehfil_bench_") as tmpdir:
        settings = Settings(
            database_url=dsn,
            ai_provider="mock",
            downloader_mode="mock",
            storage_backend="local",
            local_storage_dir=tmpdir,
        )
        # Clean tables before seeding benchmark snapshot
        pool, _ = await open_pool_with_migrations(dsn, min_size=1, max_size=4)
        try:
            async with pool.connection() as conn:
                await conn.execute(
                    "TRUNCATE TABLE collection_items, collections, item_tags, tags, "
                    "item_transcripts, item_media, ingest_jobs, items RESTART IDENTITY CASCADE"
                )
        finally:
            await pool.close()

        seed_res = await seed_mock_fixtures(settings, dsn=dsn)
        print(f"Seeded benchmark DB: {seed_res}")

        embeddings = {q["query"]: await ai.embed_text(q["query"]) for q in queries}

        pool, _ = await open_pool_with_migrations(dsn, min_size=1, max_size=4)
        try:
            async with pool.connection() as conn:
                await conn.execute("ANALYZE items; ANALYZE item_transcripts; ANALYZE item_tags;")

                baseline = await evaluate_config(
                    conn,
                    queries,
                    ai,
                    embeddings,
                    rrf_k=60.0,
                    w_semantic=1.0,
                    w_fts=1.0,
                    w_trgm=1.0,
                    trgm_threshold=0.30,
                )

                grid = [
                    (60.0, 1.0, 1.0, 1.0, 0.30),
                    (40.0, 1.5, 1.0, 1.0, 0.30),
                    (40.0, 1.8, 0.8, 1.2, 0.25),
                    (30.0, 2.0, 0.8, 1.2, 0.25),
                    (20.0, 1.6, 1.0, 1.2, 0.25),
                    (60.0, 2.0, 1.0, 1.0, 0.25),
                    (40.0, 1.5, 1.0, 1.3, 0.25),
                    (60.0, 1.2, 1.0, 1.4, 0.25),
                    (40.0, 1.4, 1.2, 1.0, 0.30),
                    (20.0, 1.5, 0.9, 1.1, 0.30),
                ]
                results: list[dict[str, Any]] = []
                for k, ws, wf, wt, th in grid:
                    res = await evaluate_config(
                        conn,
                        queries,
                        ai,
                        embeddings,
                        rrf_k=k,
                        w_semantic=ws,
                        w_fts=wf,
                        w_trgm=wt,
                        trgm_threshold=th,
                    )
                    results.append(res)

                best = max(
                    results,
                    key=lambda r: (
                        r["overall"]["mrr_at_10"],
                        r["overall"]["r_at_5"],
                        r["overall"]["p_at_3"],
                        -r["overall"]["median_ms"],
                    ),
                )

                plan_default = await explain_hybrid_search(
                    conn,
                    query="pyar shairi",
                    query_embedding=embeddings["pyar shairi"],
                    rrf_k=best["config"]["rrf_k"],
                    w_semantic=best["config"]["w_semantic"],
                    w_fts=best["config"]["w_fts"],
                    w_trgm=best["config"]["w_trgm"],
                    word_similarity_threshold=best["config"]["trgm_threshold"],
                    disable_seqscan=False,
                )
                plan_idx_forced = await explain_hybrid_search(
                    conn,
                    query="pyar shairi",
                    query_embedding=embeddings["pyar shairi"],
                    rrf_k=best["config"]["rrf_k"],
                    w_semantic=best["config"]["w_semantic"],
                    w_fts=best["config"]["w_fts"],
                    w_trgm=best["config"]["w_trgm"],
                    word_similarity_threshold=best["config"]["trgm_threshold"],
                    disable_seqscan=True,
                )
        finally:
            await pool.close()

    return {
        "seed": seed_res,
        "baseline": baseline,
        "best": best,
        "all_configs": results,
        "explain_default": plan_default,
        "explain_index_forced": plan_idx_forced,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Mehfil 24-query Hybrid RRF benchmark")
    parser.add_argument(
        "--dsn",
        default="postgresql://mehfil:mehfil@127.0.0.1:5432/mehfil_test",
    )
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()

    report = asyncio.run(run_benchmark(args.dsn))
    print("\n=== BASELINE (k=60, w=1/1/1, th=0.30) ===")
    print(json.dumps(report["baseline"], indent=2))
    print("\n=== BEST CONFIG ===")
    print(json.dumps(report["best"], indent=2))
    print("\n=== EXPLAIN (ANALYZE, BUFFERS) [enable_seqscan=off] ===")
    for line in report["explain_index_forced"][:45]:
        print(line)

    if args.json_out:
        args.json_out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
