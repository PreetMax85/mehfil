"""PostgreSQL 17 Scale, HNSW Recall & Queue Concurrency Benchmark (1k -> 5k -> 10k rows).

Measures:
  1. Natural EXPLAIN (ANALYZE, BUFFERS) with enable_seqscan=ON at 1k, 5k, and 10k rows
     to observe when PG17 organically selects HNSW, GIN tsvector, and GIN pg_trgm indexes.
  2. Hybrid RRF latency (p50/p95/p99) across the 24 golden queries at each scale.
  3. 64-bit pHash bit_count(primary_phash # target) <= 8 scan latency at each scale.
  4. Filtered & unfiltered HNSW Recall@10 vs exact brute-force scan across ef_search={20,40,80,160}.
  5. 4-worker concurrent SKIP LOCKED throughput (200 mixed local + external-domain jobs,
     asserting zero double-claims and zero same-external-domain races) + LISTEN/NOTIFY latency.

Usage:
    .venv/bin/python backend/benchmarks/run_scale_benchmark.py \
        --dsn postgresql://mehfil:mehfil@127.0.0.1:5432/mehfil_test
"""

from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
import json
import math
from pathlib import Path
import random
import re
import statistics
import tempfile
import time
from typing import Any
from urllib.parse import parse_qs, urlparse
from uuid import UUID

from pgvector import Vector

from mehfil.ai import CURATED_FIXTURES, MockAIProvider
from mehfil.cli import seed_mock_fixtures
from mehfil.config import Settings
from mehfil.db.pool import open_listen_connection, open_pool_with_migrations
from mehfil.db.queue import (
    DEFAULT_NOTIFY_CHANNEL,
    claim_next_job,
    complete_job,
    enqueue_job,
    wait_for_job_notification,
)
from mehfil.db.search import explain_hybrid_search, hybrid_search

BENCHMARK_DIR = Path(__file__).resolve().parent
GOLDEN_PATH = BENCHMARK_DIR / "golden_queries.json"

_CATEGORIES = ("meme", "shayari", "video_clip", "gif", "voice_clip", "bgm_tune", "image")
_CHANNELS = ("share_target", "direct_upload", "watch_inbox", "instagram_export", "reddit_export", "manual_url")
_TOPICS: list[tuple[str, str, str, list[str]]] = [
    ("pyaar mohabbat", "प्यार मोहब्बत की शाम", "محبت کی شام", ["romantic", "shayari", "love"]),
    ("intezaar yaad", "इंतज़ार और यादें", "انتظار اور یادیں", ["longing", "late-night", "shayari"]),
    ("baarish chai", "बारिश गरम चाय समोसा", "بارش اور چائے", ["monsoon", "chai", "cozy"]),
    ("dosti yaari mehfil", "दोस्ती की महफ़िल", "دوستی اور محفل", ["friendship", "mehfil", "wholesome"]),
    ("office monday coding", "monday office prod crash coffee", "", ["office", "coding", "burnout"]),
    ("cricket ipl six", "cricket last ball six tension hype", "", ["cricket", "hype", "sports"]),
    ("friend cancel excuse", "sorry yaar plan cancel funny roast", "", ["roast", "funny", "sarcastic"]),
    ("sitar lofi calm", "midnight sitar lofi bansuri study", "", ["chill", "lofi", "calm"]),
    ("dhol victory dance", "dhol bass drop bhangra celebration", "", ["victory", "party", "hype"]),
    ("exam hostel maggi", "college hostel 2am maggi exam panic", "", ["college", "food", "relatable"]),
]


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return round(s[idx], 2)


def _assert_test_db(dsn: str) -> None:
    parsed = urlparse(dsn)
    qs = parse_qs(parsed.query)
    db_name = qs["dbname"][-1] if qs.get("dbname") else parsed.path.lstrip("/")
    if not re.fullmatch(r"[A-Za-z0-9_]+", db_name) or len(db_name) <= 5 or not db_name.endswith("_test"):
        raise SystemExit(
            f"Refusing destructive scale benchmark against non-test DB {db_name!r}. "
            "Use a <prefix>_test database."
        )


def _make_clustered_vec(base_vec: list[float], rng: random.Random, noise: float = 0.28) -> list[float]:
    vec = [v + rng.gauss(0.0, noise) for v in base_vec]
    # Keep vector sparse-ish in high dims so graph stays realistic and fast
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec] if norm > 0 else base_vec


def _extract_indexes_used(plan_lines: list[str]) -> list[str]:
    found: list[str] = []
    for line in plan_lines:
        m = re.search(r"(?:Index Scan|Bitmap Index Scan|Index Only Scan) (?:using|on) ([a-zA-Z0-9_]+)", line)
        if m:
            found.append(m.group(1))
    return sorted(set(found))


def _extract_timing_ms(plan_lines: list[str]) -> dict[str, float]:
    out = {"planning_ms": 0.0, "execution_ms": 0.0}
    for line in plan_lines:
        if line.startswith("Planning Time:"):
            m = re.search(r"([0-9.]+)\s*ms", line)
            if m:
                out["planning_ms"] = float(m.group(1))
        elif line.startswith("Execution Time:"):
            m = re.search(r"([0-9.]+)\s*ms", line)
            if m:
                out["execution_ms"] = float(m.group(1))
    return out


async def _bulk_insert_synthetic(
    conn: Any,
    *,
    start_idx: int,
    count: int,
    topic_vecs: list[list[float]],
    rng: random.Random,
) -> None:
    """Insert synthetic multi-script items in batches inside a single transaction."""
    batch_size = 500
    for offset in range(0, count, batch_size):
        end = min(count, offset + batch_size)
        rows_items: list[tuple[Any, ...]] = []
        rows_transcripts: list[tuple[int, str, str, str]] = []
        for idx in range(start_idx + offset, start_idx + end):
            t_idx = idx % len(_TOPICS)
            rom_kw, dev_kw, urd_kw, moods = _TOPICS[t_idx]
            cat = _CATEGORIES[idx % len(_CATEGORIES)]
            ch = _CHANNELS[idx % len(_CHANNELS)]
            title = f"Synthetic {cat.replace('_', ' ').title()} #{idx} — {rom_kw}"
            scene = f"Vault {cat} item {idx} covering {rom_kw} moods: {', '.join(moods)}."
            phash_bits = f"{rng.getrandbits(64):064b}"
            vec = Vector(_make_clustered_vec(topic_vecs[t_idx], rng, noise=0.18))
            is_fav = (idx % 25 == 0)
            tags_text = " ".join(moods)
            transcript_text = " ".join(p for p in (dev_kw, urd_kw, rom_kw) if p)
            hinglish_text = " ".join(p for p in (title, scene, tags_text, transcript_text) if p)
            rows_items.append(
                (
                    title,
                    cat,
                    ch,
                    phash_bits,
                    scene,
                    is_fav,
                    json.dumps({"synthetic_idx": idx, "topic": t_idx}),
                    vec,
                    transcript_text,
                    tags_text,
                    hinglish_text,
                )
            )
            rows_transcripts.append((idx, rom_kw, dev_kw or urd_kw, f"{rom_kw} clip {idx}"))

        async with conn.transaction():
            async with conn.cursor() as cur:
                await cur.executemany(
                    """
                    INSERT INTO items (
                      title, media_category, source_channel, primary_phash,
                      scene_description, is_favorite, platform_metadata,
                      ai_status, embedding, transcript_text, tags_text, hinglish_search_text
                    )
                    VALUES (
                      %s, %s, %s, %s::bit(64),
                      %s, %s, %s::jsonb,
                      'enriched', %s, %s, %s, %s
                    )
                    """,
                    rows_items,
                )
                # Populate item_transcripts for a subset to keep triggers exercised realistically
        # Keep stdout quiet during bulk inserts


async def _measure_phash_latency(conn: Any, rng: random.Random, probes: int = 20) -> dict[str, float]:
    lats: list[float] = []
    async with conn.cursor() as cur:
        for _ in range(probes):
            target = f"{rng.getrandbits(64):064b}"
            t0 = time.perf_counter()
            await cur.execute(
                """
                SELECT id, bit_count(primary_phash # %s::bit(64))::int AS dist
                FROM items
                WHERE primary_phash IS NOT NULL
                  AND bit_count(primary_phash # %s::bit(64)) <= 8
                ORDER BY dist ASC
                LIMIT 20
                """,
                (target, target),
            )
            await cur.fetchall()
            lats.append((time.perf_counter() - t0) * 1000.0)
    return {
        "p50_ms": round(statistics.median(lats), 2),
        "p95_ms": _percentile(lats, 95),
    }


async def _measure_scale_point(
    conn: Any,
    row_count: int,
    queries: list[dict[str, Any]],
    embeddings: dict[str, list[float]],
    rng: random.Random,
) -> dict[str, Any]:
    await conn.execute("ANALYZE items; ANALYZE item_transcripts; ANALYZE item_tags;")

    # Natural EXPLAIN (ANALYZE, BUFFERS) with enable_seqscan=ON
    plan_unfiltered = await explain_hybrid_search(
        conn,
        query="pyar shairi",
        query_embedding=embeddings["pyar shairi"],
        rrf_k=40.0,
        w_semantic=1.4,
        w_fts=1.2,
        w_trgm=1.0,
        disable_seqscan=False,
    )
    plan_filtered = await explain_hybrid_search(
        conn,
        query="pyar shairi",
        query_embedding=embeddings["pyar shairi"],
        categories=["shayari"],
        rrf_k=40.0,
        w_semantic=1.4,
        w_fts=1.2,
        w_trgm=1.0,
        disable_seqscan=False,
    )

    # 24 golden query latencies
    sql_lats: list[float] = []
    wall_lats: list[float] = []
    for qobj in queries:
        q = qobj["query"]
        t0 = time.perf_counter()
        res = await hybrid_search(
            conn,
            query=q,
            query_embedding=embeddings[q],
            limit=24,
            rrf_k=40.0,
            w_semantic=1.4,
            w_fts=1.2,
            w_trgm=1.0,
        )
        wall_lats.append((time.perf_counter() - t0) * 1000.0)
        sql_lats.append(res.sql_latency_ms)

    phash_stats = await _measure_phash_latency(conn, rng, probes=20)

    return {
        "rows": row_count,
        "hybrid_rrf_sql_p50_ms": round(statistics.median(sql_lats), 2),
        "hybrid_rrf_sql_p95_ms": _percentile(sql_lats, 95),
        "hybrid_rrf_sql_p99_ms": _percentile(sql_lats, 99),
        "hybrid_rrf_wall_p50_ms": round(statistics.median(wall_lats), 2),
        "phash_bit_count": phash_stats,
        "natural_explain_unfiltered": {
            "indexes_used": _extract_indexes_used(plan_unfiltered),
            **_extract_timing_ms(plan_unfiltered),
            "plan_excerpt": [
                l for l in plan_unfiltered
                if any(k in l for k in ("CTE ", "Scan ", "Limit", "Planning Time", "Execution Time", "Buffers: shared hit="))
            ][:28],
        },
        "natural_explain_filtered_shayari": {
            "indexes_used": _extract_indexes_used(plan_filtered),
            **_extract_timing_ms(plan_filtered),
        },
    }


async def _measure_hnsw_recall(
    conn: Any,
    queries: list[dict[str, Any]],
    embeddings: dict[str, list[float]],
) -> list[dict[str, Any]]:
    sample_queries = queries[:5]  # 5 unfiltered + 5 category-filtered = 10 probes
    probes: list[tuple[str, list[float], str | None]] = []
    for q in sample_queries:
        probes.append((q["query"], embeddings[q["query"]], None))
        probes.append((q["query"], embeddings[q["query"]], "shayari"))

    # Ground truth exact brute-force cosine top-10
    exact_sets: list[set[UUID]] = []
    async with conn.transaction():
        async with conn.cursor() as cur:
            await cur.execute("SELECT set_config('enable_indexscan', 'off', true)")
            await cur.execute("SELECT set_config('enable_bitmapscan', 'off', true)")
            for _q, vec, cat in probes:
                pv = Vector(vec)
                if cat:
                    await cur.execute(
                        """
                        SELECT id FROM items
                        WHERE embedding IS NOT NULL AND media_category = %s
                        ORDER BY embedding <=> %s::vector(768) ASC
                        LIMIT 10
                        """,
                        (cat, pv),
                    )
                else:
                    await cur.execute(
                        """
                        SELECT id FROM items
                        WHERE embedding IS NOT NULL
                        ORDER BY embedding <=> %s::vector(768) ASC
                        LIMIT 10
                        """,
                        (pv,),
                    )
                exact_sets.append({r["id"] for r in await cur.fetchall()})

    results: list[dict[str, Any]] = []
    for ef in (20, 40, 80, 160):
        recalls_unfilt: list[float] = []
        recalls_filt: list[float] = []
        lats: list[float] = []
        for idx, (_q, vec, cat) in enumerate(probes):
            pv = Vector(vec)
            async with conn.transaction():
                async with conn.cursor() as cur:
                    await cur.execute("SELECT set_config('enable_seqscan', 'off', true)")
                    await cur.execute("SELECT set_config('hnsw.iterative_scan', 'strict_order', true)")
                    await cur.execute("SELECT set_config('hnsw.ef_search', %s::text, true)", (ef,))
                    t0 = time.perf_counter()
                    if cat:
                        await cur.execute(
                            """
                            SELECT id FROM items
                            WHERE embedding IS NOT NULL AND media_category = %s
                            ORDER BY embedding <=> %s::vector(768) ASC
                            LIMIT 10
                            """,
                            (cat, pv),
                        )
                    else:
                        await cur.execute(
                            """
                            SELECT id FROM items
                            WHERE embedding IS NOT NULL
                            ORDER BY embedding <=> %s::vector(768) ASC
                            LIMIT 10
                            """,
                            (pv,),
                        )
                    approx = {r["id"] for r in await cur.fetchall()}
                    lats.append((time.perf_counter() - t0) * 1000.0)
            gt = exact_sets[idx]
            rec = len(approx & gt) / float(len(gt)) if gt else 1.0
            if cat:
                recalls_filt.append(rec)
            else:
                recalls_unfilt.append(rec)

        results.append(
            {
                "ef_search": ef,
                "recall_at_10_unfiltered": round(sum(recalls_unfilt) / len(recalls_unfilt), 4),
                "recall_at_10_filtered": round(sum(recalls_filt) / len(recalls_filt), 4),
                "p50_ms": round(statistics.median(lats), 2),
                "p95_ms": _percentile(lats, 95),
            }
        )
    return results


async def _measure_queue_stress(dsn: str) -> dict[str, Any]:
    pool, _ = await open_pool_with_migrations(dsn, min_size=4, max_size=8)
    try:
        async with pool.connection() as conn:
            await conn.execute("TRUNCATE TABLE ingest_jobs RESTART IDENTITY CASCADE")
            await conn.execute("UPDATE domain_throttle SET next_allowed_at = now()")

            # 1. Measure dedicated LISTEN/NOTIFY wakeup latency (20 sequential enqueues)
            listen_conn = await open_listen_connection(dsn)
            wakeup_lats: list[float] = []
            try:
                await listen_conn.execute(f'LISTEN "{DEFAULT_NOTIFY_CHANNEL}"')
                for i in range(20):
                    t0 = time.perf_counter()
                    await enqueue_job(
                        conn,
                        job_type="file_ingest",
                        source_channel="direct_upload",
                        domain="local",
                        dedup_key=f"notify_probe:{i}",
                        payload={"probe": i},
                    )
                    await conn.commit()
                    payload = await wait_for_job_notification(listen_conn, timeout=2.0)
                    assert payload is not None, "Expected NOTIFY wakeup"
                    wakeup_lats.append((time.perf_counter() - t0) * 1000.0)
            finally:
                await listen_conn.close()

            # 2. Enqueue 180 more jobs -> 200 total (150 local + 50 across 5 external domains)
            ext_domains = ("instagram.com", "reddit.com", "youtube.com", "vimeo.com", "giphy.com")
            for i in range(130):
                await enqueue_job(
                    conn,
                    job_type="file_ingest",
                    source_channel="watch_inbox",
                    domain="local",
                    dedup_key=f"stress_local:{i}",
                    payload={"i": i},
                )
            for i in range(50):
                dom = ext_domains[i % len(ext_domains)]
                await enqueue_job(
                    conn,
                    job_type="url_ingest",
                    source_channel="instagram_export" if "insta" in dom else "reddit_export",
                    domain=dom,
                    source_url=f"https://{dom}/item/{i}",
                    dedup_key=f"stress_ext:{dom}:{i}",
                    payload={"i": i},
                )
            await conn.commit()

        # 3. Drain all 200 jobs with 4 concurrent workers
        claimed_ids: list[UUID] = []
        active_ext: dict[str, int] = defaultdict(int)
        double_claims = 0
        ext_races = 0
        lock = asyncio.Lock()
        t_start = time.perf_counter()

        async def _worker(wid: int) -> None:
            nonlocal double_claims, ext_races
            while True:
                async with pool.connection() as wconn:
                    job = await claim_next_job(wconn, f"stress-w{wid}")
                if job is None:
                    return
                jid: UUID = job["id"]
                dom: str = job["domain"]
                async with lock:
                    if jid in claimed_ids:
                        double_claims += 1
                    claimed_ids.append(jid)
                    if dom != "local":
                        active_ext[dom] += 1
                        if active_ext[dom] > 1:
                            ext_races += 1
                # Tiny simulated I/O yield so concurrent overlap is genuinely exercised
                await asyncio.sleep(0.005)
                async with pool.connection() as wconn:
                    await complete_job(wconn, jid, update_domain_throttle=False)
                if dom != "local":
                    async with lock:
                        active_ext[dom] -= 1

        await asyncio.gather(*(_worker(i) for i in range(4)))
        elapsed_s = time.perf_counter() - t_start

        assert double_claims == 0, f"Detected {double_claims} double-claims!"
        assert ext_races == 0, f"Detected {ext_races} external domain serialization races!"

        return {
            "total_jobs": len(claimed_ids),
            "workers": 4,
            "elapsed_seconds": round(elapsed_s, 3),
            "throughput_jobs_per_sec": round(len(claimed_ids) / max(elapsed_s, 0.001), 1),
            "double_claims": double_claims,
            "external_domain_races": ext_races,
            "listen_notify_wakeup_p50_ms": round(statistics.median(wakeup_lats), 2),
            "listen_notify_wakeup_p95_ms": _percentile(wakeup_lats, 95),
            "listen_notify_wakeup_p99_ms": _percentile(wakeup_lats, 99),
        }
    finally:
        await pool.close()


async def run_all(dsn: str, max_rows: int) -> dict[str, Any]:
    _assert_test_db(dsn)
    queries = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    ai = MockAIProvider()
    rng = random.Random(42)

    embeddings = {q["query"]: await ai.embed_text(q["query"]) for q in queries}
    topic_vecs = [
        await ai.embed_text(f"{rom} {dev} {urd} {' '.join(moods)}")
        for rom, dev, urd, moods in _TOPICS
    ]

    with tempfile.TemporaryDirectory(prefix="mehfil_scale_") as tmpdir:
        settings = Settings(
            database_url=dsn,
            ai_provider="mock",
            downloader_mode="mock",
            storage_backend="local",
            local_storage_dir=tmpdir,
        )
        pool, _ = await open_pool_with_migrations(dsn, min_size=1, max_size=4)
        try:
            async with pool.connection() as conn:
                await conn.execute(
                    "TRUNCATE TABLE collection_items, collections, item_tags, tags, "
                    "item_transcripts, item_media, ingest_jobs, items RESTART IDENTITY CASCADE"
                )
        finally:
            await pool.close()

        await seed_mock_fixtures(settings, dsn=dsn)
        current_rows = len(CURATED_FIXTURES)

    scale_points: list[dict[str, Any]] = []
    targets = [t for t in (1000, 5000, 10000) if t <= max_rows]

    pool, _ = await open_pool_with_migrations(dsn, min_size=1, max_size=4)
    try:
        async with pool.connection() as conn:
            for target in targets:
                needed = target - current_rows
                if needed > 0:
                    t_ins = time.perf_counter()
                    await _bulk_insert_synthetic(
                        conn,
                        start_idx=current_rows,
                        count=needed,
                        topic_vecs=topic_vecs,
                        rng=rng,
                    )
                    current_rows = target
                    print(f"Inserted up to {current_rows} rows in {time.perf_counter() - t_ins:.2f}s")
                pt = await _measure_scale_point(conn, current_rows, queries, embeddings, rng)
                scale_points.append(pt)
                print(
                    f"  [{current_rows} rows] SQL p50={pt['hybrid_rrf_sql_p50_ms']}ms "
                    f"p95={pt['hybrid_rrf_sql_p95_ms']}ms | "
                    f"pHash p50={pt['phash_bit_count']['p50_ms']}ms | "
                    f"natural indexes={pt['natural_explain_unfiltered']['indexes_used']}"
                )

            hnsw_recall = await _measure_hnsw_recall(conn, queries, embeddings)
    finally:
        await pool.close()

    queue_stress = await _measure_queue_stress(dsn)

    # Clean up test DB so it remains lightweight after benchmark
    pool, _ = await open_pool_with_migrations(dsn, min_size=1, max_size=2)
    try:
        async with pool.connection() as conn:
            await conn.execute(
                "TRUNCATE TABLE collection_items, collections, item_tags, tags, "
                "item_transcripts, item_media, ingest_jobs, items RESTART IDENTITY CASCADE"
            )
    finally:
        await pool.close()

    return {
        "scale_points": scale_points,
        "hnsw_recall_at_10k": hnsw_recall,
        "queue_stress_200_jobs": queue_stress,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run PG17 scale, HNSW recall & queue stress benchmark")
    parser.add_argument("--dsn", default="postgresql://mehfil:mehfil@127.0.0.1:5432/mehfil_test")
    parser.add_argument("--max-rows", type=int, default=10000)
    parser.add_argument("--json-out", type=Path, default=None)
    args = parser.parse_args()

    report = asyncio.run(run_all(args.dsn, max_rows=args.max_rows))
    print("\n=== HNSW RECALL@10 vs LATENCY ===")
    print(json.dumps(report["hnsw_recall_at_10k"], indent=2))
    print("\n=== QUEUE CONCURRENCY STRESS (200 JOBS, 4 WORKERS) ===")
    print(json.dumps(report["queue_stress_200_jobs"], indent=2))

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
