"""Single-query Hybrid Reciprocal Rank Fusion (RRF) search and More Like This pgvector queries.

Combines three PostgreSQL 17 retrieval signals in a single SQL statement:
  1. pgvector HNSW cosine nearest neighbors (768-dim unified multimodal embeddings)
  2. Dual-config ('english' + 'simple') GENERATED STORED tsvector full-text search (A/B/C weights)
  3. Custom IMMUTABLE normalize_hinglish() + pg_trgm GIN word_similarity (%> / <%)

No materialized ``filtered_items`` or cross-joined ``params`` CTEs are used so PostgreSQL 17
directly plans ``idx_items_embedding_hnsw``, ``idx_items_search_tsv``, and ``idx_items_normalized_hinglish_trgm``.
"""

from __future__ import annotations

from collections.abc import Sequence
import time
from typing import Any, Literal
from uuid import UUID

from psycopg import AsyncConnection
from pydantic import BaseModel

from mehfil.db.repositories import (
    ITEM_CARD_COLUMNS_SQL,
    ITEM_CARD_LATERAL_JOINS_SQL,
    row_to_item_card,
    to_pgvector,
)

SortMode = Literal["recent", "most_shared", "random"]

_BROWSE_ORDER_SQL: dict[SortMode, str] = {
    "recent": "i.created_at DESC, i.id ASC",
    "most_shared": "i.share_count DESC, i.is_favorite DESC, i.created_at DESC, i.id ASC",
    "random": "random()",
}

_HYBRID_ORDER_SQL: dict[SortMode, str] = {
    "recent": "fu.rrf_score DESC, i_ord.created_at DESC, fu.id ASC",
    "most_shared": "i_ord.share_count DESC, fu.rrf_score DESC, i_ord.created_at DESC, fu.id ASC",
    "random": "random()",
}


class RRFConfig(BaseModel):
    k: float = 40.0
    w_semantic: float = 1.4
    w_fts: float = 1.2
    w_trgm: float = 1.0


class SearchXRay(BaseModel):
    rrf_score: float = 0.0
    semantic_rank: int | None = None
    semantic_score: float | None = None
    fts_rank: int | None = None
    fts_score: float | None = None
    trgm_rank: int | None = None
    trgm_score: float | None = None


class SearchResultRow(BaseModel):
    item: dict[str, Any]
    xray: SearchXRay


class SearchResponse(BaseModel):
    query: str
    normalized_query: str
    mode: Literal["hybrid_rrf", "browse"]
    sql_latency_ms: float
    rrf_config: RRFConfig
    total: int
    results: list[SearchResultRow]


class SimilarItemRow(BaseModel):
    item: dict[str, Any]
    similarity: float


class SimilarResponse(BaseModel):
    source_item_id: UUID
    sql_latency_ms: float
    items: list[SimilarItemRow]


_INLINE_FILTERS_SQL = """
  (%(categories)s::text[] IS NULL OR i.media_category = ANY(%(categories)s::text[]))
  AND (NOT %(favorites_only)s::boolean OR i.is_favorite = TRUE)
  AND (NOT %(pinned_offline)s::boolean OR i.is_pinned_offline = TRUE)
  AND (%(tag_slug)s::text IS NULL OR EXISTS (
        SELECT 1 FROM item_tags it
        JOIN tags t ON t.id = it.tag_id
        WHERE it.item_id = i.id AND t.slug = %(tag_slug)s::text
      ))
  AND (%(collection_id)s::uuid IS NULL OR EXISTS (
        SELECT 1 FROM collection_items ci
        WHERE ci.item_id = i.id AND ci.collection_id = %(collection_id)s::uuid
      ))
"""


def _build_hybrid_rrf_sql(*, has_embedding: bool, sort: SortMode = "recent") -> str:
    """Build the single-query Hybrid RRF SQL statement with index-friendly branching."""
    hybrid_order = _HYBRID_ORDER_SQL[sort]
    if has_embedding:
        semantic_cte = f"""
        semantic_hits AS (
          SELECT
            s.id,
            ROW_NUMBER() OVER (ORDER BY s.cosine_dist ASC, s.created_at DESC, s.id ASC) AS semantic_rank,
            (1.0 - s.cosine_dist)::double precision AS semantic_score
          FROM (
            SELECT
              i.id,
              i.created_at,
              (i.embedding <=> %(query_embedding)s::vector(768)) AS cosine_dist
            FROM items i
            WHERE i.embedding IS NOT NULL
              AND {_INLINE_FILTERS_SQL}
            ORDER BY i.embedding <=> %(query_embedding)s::vector(768) ASC
            LIMIT %(candidate_limit)s
          ) s
        )"""
    else:
        semantic_cte = """
        semantic_hits AS (
          SELECT
            NULL::uuid AS id,
            NULL::bigint AS semantic_rank,
            NULL::double precision AS semantic_score
          WHERE FALSE
        )"""

    return f"""
    WITH
    {semantic_cte},
    fts_hits AS (
      SELECT
        f.id,
        ROW_NUMBER() OVER (ORDER BY f.fts_score DESC, f.created_at DESC, f.id ASC) AS fts_rank,
        f.fts_score
      FROM (
        SELECT
          i.id,
          i.created_at,
          GREATEST(
            ts_rank_cd(i.search_tsv, websearch_to_tsquery('english'::regconfig, %(query)s::text)),
            ts_rank_cd(i.search_tsv, websearch_to_tsquery('simple'::regconfig,  %(query)s::text))
          )::double precision AS fts_score
        FROM items i
        WHERE %(query)s::text <> ''
          AND (
            i.search_tsv @@ websearch_to_tsquery('english'::regconfig, %(query)s::text)
            OR i.search_tsv @@ websearch_to_tsquery('simple'::regconfig,  %(query)s::text)
          )
          AND {_INLINE_FILTERS_SQL}
        ORDER BY fts_score DESC, i.created_at DESC, i.id ASC
        LIMIT %(candidate_limit)s
      ) f
    ),
    trgm_hits AS (
      SELECT
        t.id,
        ROW_NUMBER() OVER (ORDER BY t.trgm_score DESC, t.created_at DESC, t.id ASC) AS trgm_rank,
        t.trgm_score
      FROM (
        SELECT
          i.id,
          i.created_at,
          word_similarity(
            normalize_hinglish(%(query)s::text),
            i.normalized_hinglish
          )::double precision AS trgm_score
        FROM items i
        WHERE length(normalize_hinglish(%(query)s::text)) >= 2
          AND i.normalized_hinglish %%> normalize_hinglish(%(query)s::text)
          AND {_INLINE_FILTERS_SQL}
        ORDER BY trgm_score DESC, i.created_at DESC, i.id ASC
        LIMIT %(candidate_limit)s
      ) t
    ),
    all_ids AS (
      SELECT id FROM semantic_hits
      UNION
      SELECT id FROM fts_hits
      UNION
      SELECT id FROM trgm_hits
    ),
    fused AS (
      SELECT
        a.id,
        s.semantic_rank,
        s.semantic_score,
        f.fts_rank,
        f.fts_score,
        t.trgm_rank,
        t.trgm_score,
        (
          COALESCE(%(w_semantic)s::double precision / (%(rrf_k)s::double precision + s.semantic_rank), 0.0) +
          COALESCE(%(w_fts)s::double precision      / (%(rrf_k)s::double precision + f.fts_rank),      0.0) +
          COALESCE(%(w_trgm)s::double precision     / (%(rrf_k)s::double precision + t.trgm_rank),     0.0)
        ) AS rrf_score
      FROM all_ids a
      LEFT JOIN semantic_hits s ON s.id = a.id
      LEFT JOIN fts_hits      f ON f.id = a.id
      LEFT JOIN trgm_hits     t ON t.id = a.id
    ),
    paged AS (
      SELECT
        sub.*,
        ROW_NUMBER() OVER () AS rn
      FROM (
        SELECT
          fu.*,
          COUNT(*) OVER () AS total_matches
        FROM fused fu
        JOIN items i_ord ON i_ord.id = fu.id
        ORDER BY {hybrid_order}
        LIMIT %(limit)s OFFSET %(offset)s
      ) sub
    )
    SELECT
      p.total_matches,
      p.semantic_rank,
      p.semantic_score,
      p.fts_rank,
      p.fts_score,
      p.trgm_rank,
      p.trgm_score,
      p.rrf_score,
      {ITEM_CARD_COLUMNS_SQL}
    FROM paged p
    JOIN items i ON i.id = p.id
    {ITEM_CARD_LATERAL_JOINS_SQL}
    ORDER BY p.rn ASC
    """


async def hybrid_search(
    conn: AsyncConnection[dict[str, Any]],
    *,
    query: str = "",
    query_embedding: Sequence[float] | None = None,
    categories: list[str] | None = None,
    favorites_only: bool = False,
    pinned_offline: bool = False,
    tag_slug: str | None = None,
    collection_id: UUID | None = None,
    sort: SortMode = "recent",
    limit: int = 24,
    offset: int = 0,
    rrf_k: float = 40.0,
    w_semantic: float = 1.4,
    w_fts: float = 1.2,
    w_trgm: float = 1.0,
    candidate_limit: int = 80,
    word_similarity_threshold: float = 0.30,
    hnsw_ef_search: int = 80,
) -> SearchResponse:
    """Execute Hybrid RRF Search (or chronological browse mode when query & embedding are empty)."""
    q = query.strip()
    clean_cats = [c for c in (categories or []) if c] or None
    q_vec = to_pgvector(query_embedding)
    rrf_cfg = RRFConfig(
        k=rrf_k,
        w_semantic=w_semantic,
        w_fts=w_fts,
        w_trgm=w_trgm,
    )

    if not q and q_vec is None:
        browse_order = _BROWSE_ORDER_SQL[sort]
        params = {
            "categories": clean_cats,
            "favorites_only": bool(favorites_only),
            "pinned_offline": bool(pinned_offline),
            "tag_slug": tag_slug,
            "collection_id": collection_id,
            "limit": limit,
            "offset": offset,
        }
        t0 = time.perf_counter()
        async with conn.cursor() as cur:
            await cur.execute(
                f"SELECT COUNT(*) AS total FROM items i WHERE {_INLINE_FILTERS_SQL}",
                params,
            )
            total_row = await cur.fetchone()
            total = int(total_row["total"]) if total_row else 0

            await cur.execute(
                f"""
                WITH matched AS (
                  SELECT
                    sub.id,
                    ROW_NUMBER() OVER () AS rn
                  FROM (
                    SELECT i.id
                    FROM items i
                    WHERE {_INLINE_FILTERS_SQL}
                    ORDER BY {browse_order}
                    LIMIT %(limit)s OFFSET %(offset)s
                  ) sub
                )
                SELECT {ITEM_CARD_COLUMNS_SQL}
                FROM matched m
                JOIN items i ON i.id = m.id
                {ITEM_CARD_LATERAL_JOINS_SQL}
                ORDER BY m.rn ASC
                """,
                params,
            )
            rows = await cur.fetchall()
        latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return SearchResponse(
            query=query,
            normalized_query="",
            mode="browse",
            sql_latency_ms=latency_ms,
            rrf_config=rrf_cfg,
            total=total,
            results=[
                SearchResultRow(item=row_to_item_card(r), xray=SearchXRay())
                for r in rows
            ],
        )

    eff_candidate_limit = max(candidate_limit, limit + offset + 36)
    has_embedding = q_vec is not None
    sql_query = _build_hybrid_rrf_sql(has_embedding=has_embedding, sort=sort)

    search_params: dict[str, Any] = {
        "query": q,
        "categories": clean_cats,
        "favorites_only": bool(favorites_only),
        "pinned_offline": bool(pinned_offline),
        "tag_slug": tag_slug,
        "collection_id": collection_id,
        "candidate_limit": eff_candidate_limit,
        "w_semantic": float(w_semantic),
        "w_fts": float(w_fts),
        "w_trgm": float(w_trgm),
        "rrf_k": float(rrf_k),
        "limit": limit,
        "offset": offset,
    }
    if has_embedding:
        search_params["query_embedding"] = q_vec

    async with conn.transaction():
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT
                  set_config('hnsw.iterative_scan', 'strict_order', true),
                  set_config('hnsw.ef_search', %(hnsw_ef_search)s::text, true),
                  set_config('pg_trgm.word_similarity_threshold', %(trgm_threshold)s::text, true),
                  normalize_hinglish(%(query)s::text) AS normalized_query
                """,
                {
                    "hnsw_ef_search": int(hnsw_ef_search),
                    "trgm_threshold": float(word_similarity_threshold),
                    "query": q,
                },
            )
            preamble = await cur.fetchone()
            normalized_query = (preamble["normalized_query"] or "") if preamble else ""

            t0 = time.perf_counter()
            await cur.execute(sql_query, search_params)
            rows = await cur.fetchall()
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    total = int(rows[0]["total_matches"]) if rows else 0
    results = [
        SearchResultRow(
            item=row_to_item_card(r),
            xray=SearchXRay(
                rrf_score=float(r["rrf_score"]),
                semantic_rank=(
                    int(r["semantic_rank"]) if r["semantic_rank"] is not None else None
                ),
                semantic_score=(
                    float(r["semantic_score"])
                    if r["semantic_score"] is not None
                    else None
                ),
                fts_rank=int(r["fts_rank"]) if r["fts_rank"] is not None else None,
                fts_score=float(r["fts_score"]) if r["fts_score"] is not None else None,
                trgm_rank=int(r["trgm_rank"]) if r["trgm_rank"] is not None else None,
                trgm_score=(
                    float(r["trgm_score"]) if r["trgm_score"] is not None else None
                ),
            ),
        )
        for r in rows
    ]

    return SearchResponse(
        query=query,
        normalized_query=normalized_query,
        mode="hybrid_rrf",
        sql_latency_ms=latency_ms,
        rrf_config=rrf_cfg,
        total=total,
        results=results,
    )


async def find_similar_items(
    conn: AsyncConnection[dict[str, Any]],
    item_id: UUID,
    *,
    limit: int = 8,
    hnsw_ef_search: int = 80,
) -> SimilarResponse | None:
    """Find top-K semantically similar items via pgvector HNSW cosine distance (More Like This)."""
    async with conn.cursor() as cur:
        await cur.execute(
            "SELECT id, embedding FROM items WHERE id = %(item_id)s::uuid",
            {"item_id": item_id},
        )
        source_row = await cur.fetchone()

    if source_row is None:
        return None

    target_vec = source_row["embedding"]
    if target_vec is None:
        return SimilarResponse(
            source_item_id=item_id,
            sql_latency_ms=0.0,
            items=[],
        )

    async with conn.transaction():
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT
                  set_config('hnsw.iterative_scan', 'strict_order', true),
                  set_config('hnsw.ef_search', %(ef_search)s::text, true)
                """,
                {"ef_search": int(hnsw_ef_search)},
            )
            t0 = time.perf_counter()
            await cur.execute(
                f"""
                WITH nearest AS (
                  SELECT
                    i.id,
                    (1.0 - (i.embedding <=> %(target_vec)s::vector(768)))::double precision AS similarity
                  FROM items i
                  WHERE i.id <> %(item_id)s::uuid
                    AND i.embedding IS NOT NULL
                  ORDER BY i.embedding <=> %(target_vec)s::vector(768) ASC
                  LIMIT %(limit)s
                )
                SELECT
                  n.similarity,
                  {ITEM_CARD_COLUMNS_SQL}
                FROM nearest n
                JOIN items i ON i.id = n.id
                {ITEM_CARD_LATERAL_JOINS_SQL}
                ORDER BY n.similarity DESC, i.created_at DESC, i.id ASC
                """,
                {
                    "item_id": item_id,
                    "target_vec": target_vec,
                    "limit": limit,
                },
            )
            rows = await cur.fetchall()
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    return SimilarResponse(
        source_item_id=item_id,
        sql_latency_ms=latency_ms,
        items=[
            SimilarItemRow(
                item=row_to_item_card(r),
                similarity=float(r["similarity"]),
            )
            for r in rows
        ],
    )


async def explain_hybrid_search(
    conn: AsyncConnection[dict[str, Any]],
    *,
    query: str,
    query_embedding: Sequence[float] | None = None,
    categories: list[str] | None = None,
    favorites_only: bool = False,
    pinned_offline: bool = False,
    tag_slug: str | None = None,
    collection_id: UUID | None = None,
    limit: int = 24,
    offset: int = 0,
    rrf_k: float = 40.0,
    w_semantic: float = 1.4,
    w_fts: float = 1.2,
    w_trgm: float = 1.0,
    candidate_limit: int = 80,
    word_similarity_threshold: float = 0.30,
    hnsw_ef_search: int = 80,
    disable_seqscan: bool = False,
) -> list[str]:
    """Run EXPLAIN (ANALYZE, BUFFERS) on the exact Hybrid RRF SQL query."""
    q = query.strip()
    clean_cats = [c for c in (categories or []) if c] or None
    q_vec = to_pgvector(query_embedding)
    has_embedding = q_vec is not None
    eff_candidate_limit = max(candidate_limit, limit + offset + 36)

    sql_query = _build_hybrid_rrf_sql(has_embedding=has_embedding)
    params: dict[str, Any] = {
        "query": q,
        "categories": clean_cats,
        "favorites_only": bool(favorites_only),
        "pinned_offline": bool(pinned_offline),
        "tag_slug": tag_slug,
        "collection_id": collection_id,
        "candidate_limit": eff_candidate_limit,
        "w_semantic": float(w_semantic),
        "w_fts": float(w_fts),
        "w_trgm": float(w_trgm),
        "rrf_k": float(rrf_k),
        "limit": limit,
        "offset": offset,
    }
    if has_embedding:
        params["query_embedding"] = q_vec

    async with conn.transaction():
        async with conn.cursor() as cur:
            await cur.execute(
                """
                SELECT
                  set_config('hnsw.iterative_scan', 'strict_order', true),
                  set_config('hnsw.ef_search', %(hnsw_ef_search)s::text, true),
                  set_config('pg_trgm.word_similarity_threshold', %(trgm_threshold)s::text, true)
                """,
                {
                    "hnsw_ef_search": int(hnsw_ef_search),
                    "trgm_threshold": float(word_similarity_threshold),
                },
            )
            if disable_seqscan:
                await cur.execute("SELECT set_config('enable_seqscan', 'off', true)")
            await cur.execute(f"EXPLAIN (ANALYZE, BUFFERS) {sql_query}", params)
            rows = await cur.fetchall()
    return [row["QUERY PLAN"] for row in rows]
