# Mehfil — PostgreSQL 17 Database Internals & Engineering Guide

Mehfil is engineered both as a 5-second mobile retrieval vault and as a hands-on PostgreSQL 17 learning reference. Every table, index, trigger, custom SQL function, hybrid ranking query, and background job queue operation is written in **pure SQL** and executed via **raw async `psycopg3`** with zero ORM abstraction.

> **Verified Engine**: PostgreSQL 17.12 (`pgvector/pgvector:pg17`) with `pgcrypto`, `pg_trgm 1.6`, and `vector 1.0.0`.

---

## 1. Why Raw Async `psycopg3` (Zero ORM)

ORMs hide the exact SQL constructs that make PostgreSQL 17 shine: functional GIN indexes, `GENERATED ALWAYS AS (...) STORED` dual-config `tsvector` columns, `pgvector` HNSW distance operators (`<=>`) with `hnsw.iterative_scan`, `BIT(64)` XOR + `bit_count()`, lateral joins, `FOR UPDATE OF j, dt SKIP LOCKED`, and `LISTEN/NOTIFY`.

In Mehfil's database layer:
- [`backend/mehfil/db/migrate.py`](../backend/mehfil/db/migrate.py) executes pure numbered `.sql` files from [`backend/migrations/`](../backend/migrations/) directly.
- [`backend/mehfil/db/pool.py`](../backend/mehfil/db/pool.py) manages an `AsyncConnectionPool` with `row_factory=dict_row`, `open=False`, and `register_vector_async`, plus a separate non-pooled `autocommit=True` connection for `LISTEN`.
- [`backend/mehfil/db/repositories.py`](../backend/mehfil/db/repositories.py), [`backend/mehfil/db/search.py`](../backend/mehfil/db/search.py), and [`backend/mehfil/db/queue.py`](../backend/mehfil/db/queue.py) accept an `AsyncConnection` as their first argument so callers can compose multiple SQL statements inside a single ACID transaction (`async with conn.transaction():`).

### Crucial `psycopg3` Engineering Lessons
1. **Escaping `%` in parameterized queries**: `pg_trgm`'s commutator operator `%>` starts with `%`. Inside a parameterized `cur.execute(sql, params)` call, `psycopg3` parses `%` as a placeholder prefix (`%s`, `%b`, `%t`), so `%>` MUST be written as `%%>` (see [`backend/mehfil/db/search.py`](../backend/mehfil/db/search.py)).
2. **Transaction-local GUC tuning with bind parameters**: PostgreSQL's `SET LOCAL guc = $1` syntax rejects bound parameters. Instead, Mehfil uses `SELECT set_config('hnsw.ef_search', %(hnsw_ef_search)s::text, true)` inside `async with conn.transaction():`, which is transaction-scoped (`is_local = true`) and safely parameterized.

---

## 2. Normalized 8-Table Schema & Entity Relationships

Defined across [`backend/migrations/003_core_tables.sql`](../backend/migrations/003_core_tables.sql) and [`backend/migrations/005_ingest_queue.sql`](../backend/migrations/005_ingest_queue.sql), the schema separates vault metadata, binary media variants, multi-script transcripts, normalized tags, user collections, and transactional queue state, supported by `domain_throttle` and `schema_migrations`.

```mermaid
erDiagram
    items ||--o{ item_media : "has variants (playable/thumb/keyframe/audio)"
    items ||--o| item_transcripts : "has OCR & multi-script text"
    items ||--o{ item_tags : "tagged via"
    tags ||--o{ item_tags : "categorizes"
    collections ||--o{ collection_items : "contains"
    items ||--o{ collection_items : "grouped into"
    items ||--o{ ingest_jobs : "produced or enriched by"
    domain_throttle ||--o{ ingest_jobs : "throttles external domain"

    items {
        uuid id PK
        text title
        text media_category "CHECK 7 categories"
        text source_channel "CHECK 8 channels"
        text canonical_url "UNIQUE partial"
        char64 content_sha256 "UNIQUE partial"
        bit64 primary_phash "64-bit pHash"
        jsonb platform_metadata "GIN jsonb_path_ops"
        vector768 embedding "HNSW cosine"
        text transcript_text "trigger projection"
        text tags_text "trigger projection"
        text hinglish_search_text "trigger + GIN pg_trgm"
        tsvector search_tsv "GENERATED STORED + GIN"
    }

    item_media {
        uuid id PK
        uuid item_id FK
        text role "original|playable|thumbnail|keyframe|audio"
        text storage_backend "local|s3"
        text storage_key
        bigint file_size_bytes
        char64 sha256_hash
        bit64 phash
    }

    item_transcripts {
        uuid id PK
        uuid item_id UK
        text ocr_text
        text spoken_transcript
        text romanized_hinglish
        text original_script
    }

    tags {
        uuid id PK
        text name
        text slug UK
        text kind "mood|situation|user|platform"
    }

    item_tags {
        uuid item_id PK
        uuid tag_id PK
        text source "ai|user|import"
    }

    collections {
        uuid id PK
        text name
        text slug UK
        boolean is_offline_deck
    }

    collection_items {
        uuid collection_id PK
        uuid item_id PK
        integer position
    }

    ingest_jobs {
        uuid id PK
        text job_type
        text source_channel
        text status "queued|running|completed|failed|dead_letter|cancelled"
        smallint priority
        text domain "default local"
        text dedup_key "UNIQUE partial active"
        uuid item_id FK
        timestamptz run_after
        timestamptz locked_at
    }

    domain_throttle {
        text domain PK
        integer min_interval_seconds
        timestamptz next_allowed_at
        integer consecutive_rate_limits
    }
```

### Zero N+1 Card Hydration via `LATERAL` Joins
Every list, search, similarity, duplicate, and Pocket Deck query shares `ITEM_CARD_COLUMNS_SQL` and `ITEM_CARD_LATERAL_JOINS_SQL` in [`backend/mehfil/db/repositories.py`](../backend/mehfil/db/repositories.py). Instead of issuing separate queries per item for transcripts, tags, primary playable media, and thumbnails, PostgreSQL resolves each item's highest-priority media variant (`playable` → `original` → `audio`) and thumbnail (`thumbnail` → `keyframe`) via indexed `LEFT JOIN LATERAL (... LIMIT 1)` lookups *after* pagination limits the result set to ≤24 rows.

---

## 3. SHA-256 Exact Dedup & 64-Bit pHash `bit_count()` Near-Duplicate Math

Files:
- Schema & indexes: [`backend/migrations/003_core_tables.sql`](../backend/migrations/003_core_tables.sql)
- Python helpers & queries: [`backend/mehfil/db/repositories.py`](../backend/mehfil/db/repositories.py) (`create_item`, `phash_hex_to_bits`, `find_near_duplicates_by_phash`)
- Tests: [`backend/tests/test_dedup_phash.py`](../backend/tests/test_dedup_phash.py)

### Exact Deduplication Under Concurrency
`items` defines two partial unique indexes:
```sql
CREATE UNIQUE INDEX idx_items_content_sha256
  ON items (content_sha256)
  WHERE content_sha256 IS NOT NULL;

CREATE UNIQUE INDEX idx_items_canonical_url
  ON items (canonical_url)
  WHERE canonical_url IS NOT NULL;
```
`create_item()` runs `INSERT INTO items (...) VALUES (...) ON CONFLICT DO NOTHING RETURNING id`. When two workers or Syncthing uploads race to insert the identical SHA-256 hash concurrently under `READ COMMITTED`, PostgreSQL blocks the second transaction on the index tuple lock until the first commits; the second then observes a conflict, returns 0 rows, and resolves the existing item cleanly via `get_item_by_sha256()`. Proven under a 5-worker barrier race in `test_concurrent_sha256_dedup_race`.

### Why `BIT(64)` Beats `BIGINT` for Perceptual Hashes
`imagehash` produces 64-bit unsigned hex hashes (`0x0000000000000000` through `0xFFFFFFFFFFFFFFFF`). Two PostgreSQL pitfalls bite naive implementations:
1. Any hash with MSB=1 (`0x8000000000000000`–`0xFFFFFFFFFFFFFFFF`) overflows PostgreSQL's signed 64-bit `BIGINT`.
2. PostgreSQL 17's native popcount function `bit_count()` accepts `bit` and `bytea` — **not** `bigint`.

Mehfil converts every 16-char hex string into a validated 64-char `'0'/'1'` bitstring (`phash_hex_to_bits`) and stores it as native `BIT(64)`. Near-duplicate meme detection is a single XOR (`#`) + popcount (`bit_count`):
```sql
SELECT
  i.id,
  bit_count(i.primary_phash # %(target_phash)s::bit(64))::int AS hamming_distance
FROM items i
WHERE i.primary_phash IS NOT NULL
  AND (%(exclude_item_id)s::uuid IS NULL OR i.id <> %(exclude_item_id)s::uuid)
  AND bit_count(i.primary_phash # %(target_phash)s::bit(64)) <= %(max_distance)s
ORDER BY hamming_distance ASC, i.created_at DESC, i.id ASC
LIMIT %(limit)s;
```
A Hamming distance of `<= 8` catches re-compressed WhatsApp/Instagram JPEGs, crops, and watermarked meme reposts while rejecting unrelated images (typical random distance ≈ 32).

---

## 4. JSONB Platform Metadata & `jsonb_path_ops` GIN Internals

Files:
- Schema & index: [`backend/migrations/003_core_tables.sql`](../backend/migrations/003_core_tables.sql), [`backend/migrations/004_search_indexes_and_triggers.sql`](../backend/migrations/004_search_indexes_and_triggers.sql)
- Query: `find_items_by_platform_metadata()` in [`backend/mehfil/db/repositories.py`](../backend/mehfil/db/repositories.py)
- Test: `test_jsonb_platform_metadata_containment_and_gin_plan` in [`backend/tests/test_dedup_phash.py`](../backend/tests/test_dedup_phash.py)

Platform-specific fields (Reddit subreddit/upvotes, Instagram creator/audio track, Telegram chat ID) live in `items.platform_metadata JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(platform_metadata) = 'object')`, indexed with:
```sql
CREATE INDEX idx_items_platform_metadata
  ON items USING GIN (platform_metadata jsonb_path_ops);
```
Unlike the default `jsonb_ops` operator class (which indexes every key and value as separate GIN entries), `jsonb_path_ops` hashes each complete key-path + leaf-value pair into a single 32-bit GIN entry. That makes the index ~2–3× smaller on disk and accelerates containment (`@>`) lookups dramatically.

### Real PostgreSQL 17.12 `EXPLAIN (ANALYZE, BUFFERS)` Output
```text
Bitmap Heap Scan on items  (cost=17.23..21.25 rows=1 width=48) (actual time=0.024..0.033 rows=9 loops=1)
  Recheck Cond: (platform_metadata @> '{"platform": "reddit", "subreddit": "IndianDankMemes"}'::jsonb)
  Heap Blocks: exact=3
  Buffers: shared hit=7
  ->  Bitmap Index Scan on idx_items_platform_metadata  (cost=0.00..17.23 rows=1 width=0) (actual time=0.015..0.015 rows=18 loops=1)
        Index Cond: (platform_metadata @> '{"platform": "reddit", "subreddit": "IndianDankMemes"}'::jsonb)
        Buffers: shared hit=4
Planning Time: 0.103 ms
Execution Time: 0.045 ms
```

---

## 5. Generated `STORED` `tsvector` with A/B/C Weights & Cross-Table Sync Triggers

Files:
- Column definition: [`backend/migrations/003_core_tables.sql`](../backend/migrations/003_core_tables.sql)
- Projection triggers: [`backend/migrations/004_search_indexes_and_triggers.sql`](../backend/migrations/004_search_indexes_and_triggers.sql)
- Tests: [`backend/tests/test_hinglish_search.py`](../backend/tests/test_hinglish_search.py)

### PostgreSQL `SQLSTATE 42P17` Immutability Rules
A `GENERATED ALWAYS AS (...) STORED` column may only reference strictly `IMMUTABLE` expressions:
- 1-argument `to_tsvector(text)` is `STABLE` (depends on `default_text_search_config`), so it fails DDL creation. We always pass explicit `'english'::regconfig` and `'simple'::regconfig`.
- `concat_ws()` is `STABLE`, so we concatenate with `coalesce(col, '') || ' ' || ...`.

### Why Dual `'english'` + `'simple'` Configs?
`'english'` stems English meme captions (`"running"` → `'run'`), while `'simple'` preserves Hinglish, Hindi, and Urdu tokens verbatim without mangling them through an English stemmer or dropping Hinglish words that happen to collide with English stopwords.

| Weight | Fields | Purpose |
|--------|--------|---------|
| **A** | `title`, `meme_template` | Highest boost for explicit titles and known meme formats |
| **B** | `tags_text`, `transcript_text` | OCR text, spoken audio transcript, romanized Hinglish, original script, AI/user tags |
| **C** | `scene_description`, `user_note` | Visual description and personal context notes |

### Cascade-Safe Projection Triggers
Because PostgreSQL generated columns can only read columns on the same row, [`004_search_indexes_and_triggers.sql`](../backend/migrations/004_search_indexes_and_triggers.sql) maintains two denormalized projection columns (`items.transcript_text` and `items.tags_text`) via triggers on `item_transcripts`, `item_tags`, and `tags (AFTER UPDATE OF name)`.

Every child trigger checks `PERFORM 1 FROM items WHERE id = ...; IF FOUND THEN UPDATE items ...` so that `DELETE FROM items` cascading into `item_transcripts` and `item_tags` never fails or recurses. Then `trg_items_sync_hinglish_text` (`BEFORE INSERT OR UPDATE ON items`) updates `NEW.hinglish_search_text` **before** PostgreSQL computes the `GENERATED STORED` `search_tsv` and updates both GIN indexes in a single statement.

---

## 6. Custom `IMMUTABLE normalize_hinglish(text)` & `pg_trgm` `word_similarity` (`%>` / `<%`)

Files:
- Function definition: [`backend/migrations/002_functions.sql`](../backend/migrations/002_functions.sql)
- Functional GIN index: [`backend/migrations/004_search_indexes_and_triggers.sql`](../backend/migrations/004_search_indexes_and_triggers.sql)
- Tests: [`backend/tests/test_hinglish_search.py`](../backend/tests/test_hinglish_search.py)

Romanized Hindi/Urdu has no single canonical spelling (`pyaar`/`pyar`, `shayari`/`shairi`/`shayri`/`shaayari`, `intezaar`/`intezar`/`intejaar`, `mohabbat`/`muhabbat`, `khwaab`/`khwab`/`khvaab`). Meanwhile, Urdu copy-pastes frequently mix Arabic Unicode codepoints (`ك`, `ي`, `ى`, `ه`, `ة`) and harakat diacritics (`مُحَبَّت`) with standard Urdu codepoints (`ک`, `ی`, `ہ`).

`normalize_hinglish(input TEXT)` is declared `LANGUAGE SQL IMMUTABLE STRICT PARALLEL SAFE` so PostgreSQL can:
1. Index it directly via `CREATE INDEX idx_items_hinglish_trgm ON items USING GIN (normalize_hinglish(hinglish_search_text) gin_trgm_ops);`
2. Inline the SQL function and constant-fold `normalize_hinglish(query)` at plan time!

### Critical Unicode Discovery Verified on PG17
Naive punctuation stripping with `[^[:alnum:]\s]+` **breaks Devanagari** because vowel matras (`ा`, `ि`, `ी`, `ु`, `ू`, `े`, `ै`, `ो`, `ौ`) and anusvara (`ं`) are Unicode `Mn`/`Mc` combining marks rather than `[:alnum:]`. Even more subtly, glibc's POSIX `[[:punct:]]` on Debian PG17 matches the Devanagari nukta (`़`, `U+093C`), splitting `इंतज़ार` into `इंतज ार`!

Step 4 of [`002_functions.sql`](../backend/migrations/002_functions.sql) therefore strips **only** explicit ASCII punctuation ranges plus explicit Urdu/Devanagari/typographic punctuation (`،`, `؛`, `؟`, `۔`, `।`, `॥`, dashes/quotes, NBSP) — preserving 100% of Devanagari combining marks and nukta while canonicalizing Arabic lookalikes (`ك→ک`, `ي/ى→ی`, `ه/ة→ہ`) and stripping harakat (`\064B-\065F`).

### Why `word_similarity` (`%>` / `<%`) Beats `similarity` (`%`)
For a 4-character query like `"pyar"` searched against a 250-character shayari, global Jaccard trigram `similarity()` drops near `0.02` because the denominator includes all trigrams of the entire poem. `word_similarity(query, document)` compares the query against the **best-matching contiguous substring** of the document, scoring `1.0` when `"pyar"` appears inside a long couplet and `>= 0.50` even with typos. Using the GIN Strategy 9 operator `normalize_hinglish(i.hinglish_search_text) %> normalize_hinglish(query)` drives `idx_items_hinglish_trgm` directly.

---

## 7. 768-Dim `pgvector` HNSW Cosine Index & Iterative Scans

Files:
- Index: [`backend/migrations/004_search_indexes_and_triggers.sql`](../backend/migrations/004_search_indexes_and_triggers.sql)
- Queries: `hybrid_search` & `find_similar_items` in [`backend/mehfil/db/search.py`](../backend/mehfil/db/search.py)

```sql
CREATE INDEX idx_items_embedding_hnsw
  ON items USING hnsw (embedding vector_cosine_ops)
  WITH (m = 16, ef_construction = 64);
```
Because Mehfil supports filtered vector search (e.g., `"late night rain vibe"` filtered to `categories = ['shayari']` or `favorites_only = TRUE`), standard HNSW scans can return fewer than `K` results if the closest neighbors fail the filter predicate. Mehfil sets two transaction-local GUCs before every vector query:
- `hnsw.iterative_scan = 'strict_order'` (available in `pgvector >= 0.8.0`; our container runs `1.0.0`): automatically continues traversing the HNSW graph until `LIMIT` filtered rows are found in strict distance order.
- `hnsw.ef_search = '80'`: raises recall over the default `40` while keeping query latency sub-millisecond on personal vaults.

`find_similar_items()` powers the **More Like This** drawer by fetching the source item's vector and passing it as a direct bind parameter `%(target_vec)s::vector(768)` (never a correlated subquery) so PostgreSQL always picks `idx_items_embedding_hnsw`.

---

## 8. Single-Query Hybrid RRF Search & Real `EXPLAIN (ANALYZE, BUFFERS)` Walkthrough

Files:
- Implementation: [`backend/mehfil/db/search.py`](../backend/mehfil/db/search.py)
- Tests: [`backend/tests/test_hybrid_rrf.py`](../backend/tests/test_hybrid_rrf.py)

### Reciprocal Rank Fusion Formula
Instead of trying to normalize incompatible raw scores (cosine similarity `[-1, 1]`, unbounded `ts_rank_cd`, and `word_similarity [0, 1]`), Reciprocal Rank Fusion combines each signal's **rank position** in one SQL query:

$$\text{RRF}(d) = \frac{w_{\text{sem}}}{k + r_{\text{sem}}(d)} + \frac{w_{\text{fts}}}{k + r_{\text{fts}}(d)} + \frac{w_{\text{trgm}}}{k + r_{\text{trgm}}(d)}$$

Defaults: $k = 60$, $w_{\text{sem}} = 1.0$, $w_{\text{fts}} = 1.0$, $w_{\text{trgm}} = 1.0$ (all tunable per-request and via [`backend/mehfil/config.py`](../backend/mehfil/config.py)). Missing signals contribute `0.0` via `COALESCE(...)`. Every row returns `semantic_rank`, `semantic_score`, `fts_rank`, `fts_score`, `trgm_rank`, `trgm_score`, and `rrf_score` for the frontend **DB X-Ray Inspector**.

### Why Inline Predicates Beat Wrapper CTEs
Two common CTE patterns accidentally disable PostgreSQL's index selection:
1. A shared `filtered_items AS (SELECT ... FROM items WHERE ...)` CTE forces PostgreSQL to scan/materialize the filtered subset first, preventing `semantic_hits` from using `idx_items_embedding_hnsw` and `trgm_hits` from using `idx_items_hinglish_trgm`.
2. A cross-joined `params AS (SELECT ...)` CTE turns `ORDER BY i.embedding <=> params.q_vec` into a join expression instead of a constant-operand index scan.

Mehfil therefore queries `items i` **directly** inside each of `semantic_hits`, `fts_hits`, and `trgm_hits` with inline filter predicates and direct bind parameters, and branches `semantic_hits` to `WHERE FALSE` when `query_embedding is None` for zero-cost graceful degradation.

### Real PostgreSQL 17.12 `EXPLAIN (ANALYZE, BUFFERS)` Plan (All 3 Indexes Verified)
Captured directly from `mehfil-pg17` via `explain_hybrid_search(..., query="shayari", disable_seqscan=True)`:

```text
Incremental Sort  (cost=495.63..4338.25 rows=80 width=666) (actual time=7.661..7.676 rows=24 loops=1)
  Buffers: shared hit=445
  CTE semantic_hits
    ->  WindowAgg  (cost=89.68..136.78 rows=90 width=48) (actual time=0.449..0.467 rows=25 loops=1)
          ->  Incremental Sort  (...)
                ->  Subquery Scan on s_1  (...)
                      ->  Limit  (cost=88.67..129.80 rows=90 width=32) (actual time=0.207..0.358 rows=25 loops=1)
                            ->  Index Scan using idx_items_embedding_hnsw on items i_1
                                  (actual time=0.206..0.353 rows=25 loops=1)
                                  Order By: (embedding <=> '[1,0,0,...]'::vector(768))
                                  Filter: (embedding IS NOT NULL)
                                  Buffers: shared hit=165
  CTE fts_hits
    ->  WindowAgg  (cost=16.84..16.87 rows=1 width=40) (actual time=0.196..0.216 rows=25 loops=1)
          ->  Subquery Scan on f_1  (...)
                ->  Limit  (...)
                      ->  Sort  (...)
                            ->  Bitmap Heap Scan on items i_2  (actual time=0.090..0.168 rows=25 loops=1)
                                  Recheck Cond: (search_tsv @@ '''shayari'''::tsquery)
                                  ->  Bitmap Index Scan on idx_items_search_tsv
                                        (actual time=0.052..0.052 rows=50 loops=1)
                                        Index Cond: (search_tsv @@ '''shayari'''::tsquery)
                                        Buffers: shared hit=3
  CTE trgm_hits
    ->  WindowAgg  (cost=60.47..60.50 rows=1 width=40) (actual time=6.081..6.099 rows=25 loops=1)
          ->  Subquery Scan on t_2  (...)
                ->  Limit  (...)
                      ->  Sort  (...)
                            ->  Bitmap Heap Scan on items i_3  (actual time=0.260..3.697 rows=25 loops=1)
                                  Recheck Cond: (normalize_hinglish(hinglish_search_text) %> 'shairi'::text)
                                  ->  Bitmap Index Scan on idx_items_hinglish_trgm
                                        (actual time=0.069..0.069 rows=50 loops=1)
                                        Index Cond: (normalize_hinglish(hinglish_search_text) %> 'shairi'::text)
                                        Buffers: shared hit=13
  ->  Nested Loop Left Join  (actual time=4.836..5.201 rows=24 loops=1)
        -- Lateral hydration (transcripts, tags, playable media, thumbnail) executes ONLY on the 24 paged rows!
Planning Time: 4.355 ms
Execution Time: 5.905 ms
```

Notice three key details in the real PG17 plan:
- `semantic_hits` performs a direct `Index Scan using idx_items_embedding_hnsw`.
- `fts_hits` performs a `Bitmap Index Scan on idx_items_search_tsv`.
- `trgm_hits` inlines `normalize_hinglish()`, constant-folds `'shayari'` → `'shairi'`, and performs a `Bitmap Index Scan on idx_items_hinglish_trgm`.
- All lateral joins for `item_transcripts`, `item_tags`, and `item_media` execute only `loops=24` after `LIMIT`/`OFFSET`.

### Empirical 24-Query 4-Stratum Benchmark & RRF Tuning Results (M5)

Evaluated via [`backend/benchmarks/run_search_benchmark.py`](../backend/benchmarks/run_search_benchmark.py) and [`backend/benchmarks/golden_queries.json`](../backend/benchmarks/golden_queries.json) against real **PostgreSQL 17.12 (`pgvector/pgvector:pg17`)** seeded with all 34 curated multi-script fixtures (`seed-mock`).

#### Overall Before vs After Tuning

| Configuration | `rrf_k` | `w_sem` / `w_fts` / `w_trgm` | `trgm_threshold` | Precision@3 | Recall@5 | MRR@10 | Median SQL | p95 SQL |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Baseline** | `60.0` | `1.0 / 1.0 / 1.0` | `0.30` | `0.8750` | `0.9549` | `0.9583` | `26.21 ms` | `40.51 ms` |
| **Tuned (Locked Default)** | `40.0` | `1.4 / 1.2 / 1.0` | `0.30` | **`0.8889`** | `0.9549` | **`1.0000`** | **`24.09 ms`** | **`25.64 ms`** |

#### Per-Stratum Breakdown (Tuned Default: `k=40, w=1.4/1.2/1.0, th=0.30`)

| Stratum (6 queries each) | Baseline MRR@10 | Tuned MRR@10 | Tuned Precision@3 | Tuned Recall@5 | Median SQL |
|---|---:|---:|---:|---:|---:|
| `hinglish_variants` (`pyar shairi`, `intezar mohabat`, ...) | `0.9167` | **`1.0000`** | `0.8333` | `1.0000` | `24.97 ms` |
| `fat_finger_typos` (`shyaari`, `intzaar`, `monnday offce`, ...) | `0.9167` | **`1.0000`** | `0.8889` | `0.8750` | `23.86 ms` |
| `vibe_only_semantic` (*"friend ditches plans last minute"*, ...) | `1.0000` | **`1.0000`** | `1.0000` | `1.0000` | `25.02 ms` |
| `cross_script` (`इंतज़ार शायरी`, `شاعري محفل`, `دوستی یار`, ...) | `1.0000` | **`1.0000`** | `0.8333` | `0.9444` | `22.83 ms` |

#### Captured PG17 `EXPLAIN (ANALYZE, BUFFERS)` Plan (Tuned Query: `'pyar shairi'`, `enable_seqscan=off`)

```text
Incremental Sort  (cost=1527.42..2639.37 rows=24 width=611) (actual time=12.611..12.633 rows=24 loops=1)
  Sort Key: (((COALESCE(('1.4' / ('40' + s.semantic_rank)), 0)
             + COALESCE(('1.2' / ('40' + f.fts_rank)), 0)
             + COALESCE(('1'   / ('40' + t.trgm_rank)), 0))) DESC, i.created_at DESC, i.id
  Buffers: shared hit=1323
  CTE semantic_hits
    ->  Index Scan using idx_items_embedding_hnsw on items i_1  (cost=128.25..232.68 rows=34 width=32) (actual time=0.267..0.626 rows=34 loops=1)
          Order By: (embedding <=> '[...768-dim vector...]'::vector(768))
          Buffers: shared hit=313
  CTE fts_hits
    ->  Bitmap Index Scan on idx_items_search_tsv  (cost=0.00..199.95 rows=1 width=0) (actual time=0.387..0.388 rows=0 loops=1)
          Buffers: shared hit=47
  CTE trgm_hits
    ->  Bitmap Index Scan on idx_items_hinglish_trgm  (cost=0.00..860.34 rows=2 width=0) (actual time=1.331..1.331 rows=141 loops=1)
          Buffers: shared hit=202
Planning Time: 5.698 ms
Execution Time: 13.011 ms
```

Lowering `rrf_k` from `60` to `40` sharpens the reward curve for rank-#1 hits, while boosting `w_semantic=1.4` and `w_fts=1.2` relative to `w_trgm=1.0` lifted **MRR@10 to `1.0000`** across every stratum without sacrificing Recall@5 or adding any SQL latency. These values are locked in [`backend/mehfil/config.py`](../backend/mehfil/config.py), [`backend/mehfil/db/search.py`](../backend/mehfil/db/search.py), and [`.env.example`](../.env.example).

---

## 9. Zero-Redis PostgreSQL Job Queue (`SKIP LOCKED` + `LISTEN/NOTIFY`)

Files:
- Schema & triggers: [`backend/migrations/005_ingest_queue.sql`](../backend/migrations/005_ingest_queue.sql)
- Queue operations: [`backend/mehfil/db/queue.py`](../backend/mehfil/db/queue.py)
- Tests: [`backend/tests/test_queue_skip_locked.py`](../backend/tests/test_queue_skip_locked.py)

Running Redis for a personal self-hosted vault adds operational overhead and breaks transactional atomicity (a DB commit can succeed while a Redis push fails, or vice versa). PostgreSQL gives Mehfil an ACID job queue in one table.

### Race-Free Local Concurrency + Strict External Domain Serialization
A naive `LEFT JOIN domain_throttle ... FOR UPDATE OF j SKIP LOCKED` has a subtle `READ COMMITTED` race: two concurrent workers claiming two queued `instagram.com` jobs can both evaluate `NOT EXISTS (... status = 'running')` as `TRUE` before either commits, violating per-domain politeness. Meanwhile, locking `domain_throttle` for `'local'` jobs would needlessly serialize concurrent local file/watch-inbox processing.

Mehfil solves both simultaneously in `claim_next_job()` ([`backend/mehfil/db/queue.py`](../backend/mehfil/db/queue.py)):
1. **`candidate_local`** selects eligible `domain = 'local'` jobs with `FOR UPDATE OF j SKIP LOCKED` — N workers claim N local jobs in parallel with zero lock contention.
2. **`candidate_external`** joins `domain_throttle dt` with **`FOR UPDATE OF j, dt SKIP LOCKED`** — the first worker locks `dt('instagram.com')`, causing any concurrent worker to immediately skip `instagram.com` and claim `reddit.com` instead without blocking or throwing unique violations!
3. Backed by two schema-level safety nets in [`005_ingest_queue.sql`](../backend/migrations/005_ingest_queue.sql):
   - `trg_ingest_jobs_ensure_domain_throttle`: auto-seeds `domain_throttle` rows for any new domain on `INSERT`/`UPDATE`.
   - `idx_ingest_jobs_one_running_external_domain`: partial unique index `ON ingest_jobs (domain) WHERE status = 'running' AND domain <> 'local'` guaranteeing the invariant at the storage layer.

### Backoff, Dead-Lettering, Stale-Lock Recovery & `LISTEN/NOTIFY`
- **Transient failure (`fail_job`)**: exponential backoff `LEAST(3600, 15 * 2^attempts)` seconds; transitions to `'dead_letter'` when `permanent = TRUE` or `attempts >= max_attempts`.
- **Rate-limit backoff (`rate_limit_job`)**: increments `domain_throttle.consecutive_rate_limits`, cools down the entire domain for `LEAST(1800, 60 * 2^(consecutive_rate_limits + 1))` seconds (or explicit `Retry-After`), and re-queues the job while preserving `attempts = GREATEST(attempts - 1, 0)` so upstream HTTP 429s do not prematurely dead-letter backlog imports.
- **Stale-lock reaper (`reap_stale_locks`)**: recovers crashed workers (`status = 'running' AND locked_at < now() - make_interval(mins => stale_minutes)`), re-queuing under-limit jobs and dead-lettering at-limit jobs.
- **Transactional `LISTEN/NOTIFY`**: `trg_ingest_jobs_notify` calls `pg_notify('mehfil_ingest_jobs', NEW.id::text)` inside the enqueuing transaction — PostgreSQL only delivers the notification if and when the transaction commits. Workers listen on a **dedicated non-pooled `autocommit=True` connection** (`open_listen_connection()` in [`backend/mehfil/db/pool.py`](../backend/mehfil/db/pool.py)), avoiding connection-pool `LISTEN` leaks (`psycopg#962`) and achieving sub-20ms wakeup latency (verified `< 500ms` in `test_listen_notify_wakeup_latency`).

---

## 10. Migration Runner & Bootstrap Ordering

Files:
- Runner: [`backend/mehfil/db/migrate.py`](../backend/mehfil/db/migrate.py)
- Pool bootstrap: [`backend/mehfil/db/pool.py`](../backend/mehfil/db/pool.py)
- Tests: [`backend/tests/test_migrations.py`](../backend/tests/test_migrations.py)

1. **Migrate BEFORE `register_vector_async`**: `pgvector.psycopg.register_vector_async` queries `pg_type` for the `vector` OID. On a brand-new database, that OID does not exist until `001_extensions.sql` runs `CREATE EXTENSION IF NOT EXISTS vector;`. Therefore `open_pool_with_migrations()` runs `apply_migrations()` on a plain bootstrap `AsyncConnection` first, and only then opens the `AsyncConnectionPool`.
2. **Concurrent startup safety**: `apply_migrations()` acquires `pg_advisory_lock(hashtext('mehfil_schema_migrations'))` so simultaneous `api` and `worker` container boots serialize cleanly.
3. **Immutable migration ledger**: Each file's SHA-256 checksum is stored in `schema_migrations`. Re-running is idempotent (`applied=[]`), while modifying an already-applied file raises `MigrationChecksumError` immediately.
4. **CLI execution**:
   ```bash
   python -m mehfil.db.migrate --dsn postgresql://mehfil:mehfil@127.0.0.1:5432/mehfil
   ```

---

## 11. PG17 Scale, HNSW Recall & Queue Concurrency Benchmarks (`1k → 10k` Rows)

Executed via [`backend/benchmarks/run_scale_benchmark.py`](../backend/benchmarks/run_scale_benchmark.py) against real **PostgreSQL 17.12 (`pgvector/pgvector:pg17`)** with **`enable_seqscan = on`** (organic planner decisions).

### Real-World Bottleneck Caught & Fixed at 10,000 Rows (`006_normalized_hinglish_stored.sql`)
On the initial 10k-row run, Hybrid RRF latency scaled linearly to **`2,427.38 ms`** because `trgm_hits` spent **`1,576 ms`** re-executing 16 nested `regexp_replace()` calls inside `normalize_hinglish(hinglish_search_text)` during **Bitmap Heap Scan Recheck** and `word_similarity()` scoring on 4,126 candidate rows.

Adding [`backend/migrations/006_normalized_hinglish_stored.sql`](../backend/migrations/006_normalized_hinglish_stored.sql) pre-computes `normalized_hinglish TEXT GENERATED ALWAYS AS (normalize_hinglish(hinglish_search_text)) STORED` with a dedicated GIN index `idx_items_normalized_hinglish_trgm`, yielding a **3.8×–5.1× end-to-end speedup** across 1k → 10k rows:

| Scale (Items) | Before `006` SQL p50 (p95) | After `006` SQL p50 (p95) | Speedup | pHash `bit_count` p50 | Organic Indexes (`enable_seqscan=on`) |
|---:|---:|---:|---:|---:|---|
| `1,000` | `269.39 ms` (`321.55 ms`) | **`70.24 ms`** (`78.75 ms`) | **3.8×** | `1.19 ms` | `items_pkey`, `idx_item_media_item_role`, `item_transcripts_item_id_key` |
| `5,000` | `1,267.90 ms` (`1,623.11 ms`) | **`283.06 ms`** (`320.97 ms`) | **4.5×** | `2.49 ms` | `items_pkey`, `item_transcripts_item_id_key` |
| `10,000` | `2,427.38 ms` (`2,924.14 ms`) | **`471.38 ms`** (`563.20 ms`) | **5.1×** | `4.98 ms` | **`idx_items_embedding_hnsw`**, **`idx_items_search_tsv`**, `items_pkey`, `idx_item_media_item_role` |

> **Key takeaway**: 64-bit pHash XOR popcount (`bit_count(primary_phash # target)`) runs in **`4.98 ms`** at 10,000 items with zero extra indexing complexity, and PG17 organically flips to `idx_items_embedding_hnsw` + `idx_items_search_tsv` by 10,000 rows.

### HNSW `ef_search` Recall@10 vs Latency Tradeoff (10,000 Rows, `strict_order`)

| `hnsw.ef_search` | Recall@10 (Unfiltered) | Recall@10 (Filtered `shayari`) | p50 Latency | p95 Latency |
|---:|---:|---:|---:|---:|
| `20` | `0.76` | `0.76` | `176.46 ms` | `289.43 ms` |
| `40` | `0.84` | `0.78` | `165.15 ms` | `188.80 ms` |
| **`80` (default)** | **`0.90`** | **`0.92`** | **`158.45 ms`** | **`163.55 ms`** |
| `160` | `0.92` | `0.92` | `172.88 ms` | `194.51 ms` |

`hnsw.ef_search = 80` hits the exact elbow: **90% unfiltered / 92% filtered recall** with the lowest tail latency (`163.55 ms` p95).

### Zero-Redis Queue Concurrency Stress (200 Mixed Jobs, 4 Workers)

| Metric | Measured Result |
|---|---:|
| Total Jobs (150 `local` + 50 across 5 external domains) | `200` |
| Concurrent Workers (`SKIP LOCKED` + `FOR UPDATE OF j, dt`) | `4` |
| Total Elapsed / Throughput | `1.113 s` (**`179.8 jobs/sec`**) |
| Double-Claims | **`0`** |
| Same-External-Domain Serialization Races | **`0`** |
| `LISTEN/NOTIFY` Wakeup Latency (p50 / p95 / p99) | **`5.05 ms`** / `6.75 ms` / `8.93 ms` |

