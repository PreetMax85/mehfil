# Mehfil E2E Test Infrastructure (`TEST_INFRA.md`)

> **Owner**: E2E Testing Orchestrator (`tests_e2e/**`, `TEST_INFRA.md`, `TEST_READY.md`)  
> **Source of Truth**: `PROJECT.md` (§ Feature Inventory & § Interface Contracts) and `.agents/teamwork/ORIGINAL_REQUEST.md`  
> **Status**: Ready for Test Implementation & Progressive Verification across Milestones M1–M5

---

## 1. Test Philosophy

The `tests_e2e/` suite is **strictly opaque-box, requirement-driven, and progressively testable**:

1. **Opaque-Box Discipline**:
   - Tests interact **exclusively** through documented external interfaces defined in `PROJECT.md § Interface Contracts`:
     - PostgreSQL 17 SQL catalog, functions, indexes, and transactional queue semantics (`TEST_DATABASE_URL`).
     - FastAPI REST HTTP API under `/api/v1/*` (via `httpx.AsyncClient(ASGITransport)` in-process or live `E2E_BASE_URL`).
     - Documented CLI & background worker entrypoints (`python -m mehfil.cli migrate | seed-mock | import-export | run-worker | watch-scan`).
     - Filesystem capture boundary (`WATCH_INBOX_DIR` and isolated temporary `MEDIA_ROOT`).
     - Official export formats (Instagram Data Download JSON `saved_posts.json` / `liked_posts.json`, Reddit Data Export CSV `saved_posts.csv` / `upvoted_posts.csv`, and ZIP bundles).
     - Frontend production PWA build artifacts (`frontend/dist/index.html`, `frontend/dist/manifest.webmanifest`, `frontend/dist/sw.js`).
     - Packaging and infrastructure configuration (`docker compose config --format json`, `.env.example`, `frontend/nginx.conf`, `README.md`, `docs/DATABASE_INTERNALS.md`, `.gitignore`).
   - Tests **NEVER** import private backend internals, NEVER mock out PostgreSQL or the FastAPI application layer, and NEVER hardcode private column or helper names beyond the locked contracts.
2. **Requirement-Driven Real Assertions**:
   - Every test validates genuine user-facing or database-level domain behavior (e.g., actual `bit_count` Hamming distances, real concurrent `FOR UPDATE SKIP LOCKED` multi-connection claiming, authentic Meta Latin-1/UTF-8 mojibake decoding, actual HTTP `206 Partial Content` byte slices, actual RRF score/rank invariants).
   - Zero trivial/tautological assertions and zero silent exception swallowing or unconditional `pytest.skip` escapes.
3. **Zero-Dependency Collection & Progressive Testability**:
   - All `tests_e2e/*.py` files restrict top-level imports strictly to `pytest` and the Python 3.12 standard library. Runtime dependencies (`httpx`, `psycopg`, `PIL`, `mehfil.api.app`) are imported lazily inside fixtures/helpers.
   - This guarantees `python3 -m py_compile tests_e2e/*.py` and `pytest --collect-only tests_e2e` pass cleanly even before parallel milestones M1–M4 finish, while full runtime execution runs cleanly against the real PostgreSQL 17 + backend virtualenv once milestones land.

---

## 2. Complete Feature Inventory to 4-Tier Mapping

Every single one of the 31 features in `PROJECT.md § Feature Inventory` is mapped to explicit tests across Tiers 1–4:

| # | Feature (`PROJECT.md`) | Tier 1 (Isolated Features) | Tier 2 (Boundaries & Errors) | Tier 3 (Cross-Feature Pairs) | Tier 4 (E2E User Scenarios) |
|---|---|---|---|---|---|
| 1 | Repo Hygiene & PG17 Test Env | `test_health_and_stats`, `test_packaging_and_repo_hygiene` | — | — | Scenario 5 |
| 2 | Normalized 8-Table Schema | `test_sql_migrations_schema_extensions_and_indexes` | — | — | Scenario 5 |
| 3 | SHA-256 Exact Deduplication | `test_sha256_exact_deduplication_upload_and_text` | `test_dirty_android_share_string_tracking_strip` | Pair 2, Pair 6 | Scenarios 2, 3 |
| 4 | 64-bit pHash Near-Duplicate Detection | `test_phash_near_duplicate_detection_via_bit_count` | — | Pair 2 | Scenario 2 |
| 5 | JSONB Platform Metadata + GIN | `test_jsonb_platform_metadata_persistence_and_gin` | — | Pair 4 | Scenario 3 |
| 6 | Generated `STORED` `tsvector` (A/B/C Weights) | `test_generated_stored_tsvector_and_trigger_sync` | — | Pair 3 | Scenario 4 |
| 7 | `IMMUTABLE normalize_hinglish` + `pg_trgm` GIN | `test_hinglish_normalization_and_fuzzy_search` | `test_search_empty_whitespace_long_and_sqli_resilience` | Pair 3, Pair 5 | Scenarios 1, 4 |
| 8 | 768-dim `pgvector` HNSW Cosine Index | `test_sql_migrations_schema_extensions_and_indexes`, `test_more_like_this_pgvector_similarity` | — | Pair 1, Pair 5 | Scenarios 1, 4 |
| 9 | Single Hybrid SQL RRF Search Query | `test_hybrid_rrf_search_xray_and_filter_chips` | `test_search_empty_whitespace_long_and_sqli_resilience` | Pair 1, Pair 7 | Scenarios 1, 4 |
| 10 | PostgreSQL `SKIP LOCKED` + `LISTEN/NOTIFY` Queue | `test_skip_locked_concurrent_job_claiming_and_listen_notify` | `test_stale_lock_dead_letter_retry_and_cancel` | Pair 3 (priority) | Scenario 3 |
| 11 | Educational `docs/DATABASE_INTERNALS.md` | `test_packaging_and_repo_hygiene` | — | — | Scenario 5 |
| 12 | Pluggable Blob Storage (Local + S3/R2) | `test_health_and_stats`, `test_http_206_range_streaming` | `test_path_traversal_blocked` | Pair 4 | Scenario 5 |
| 13 | Decoupled `yt-dlp` + `ffmpeg` Worker (`mock`) | `test_url_ingest_and_mock_worker_pipeline` | `test_stale_lock_dead_letter_retry_and_cancel` | Pair 1, Pair 3 | Scenario 3 |
| 14 | Watch Folder Auto-Ingester (`watch_inbox`) | `test_watch_inbox_scan_auto_ingest` | `test_watch_inbox_ignores_syncthing_tmp_zero_byte_and_unsupported` | Pair 2 | Scenario 2 |
| 15 | Official Export Backlog Importer (IG JSON & Reddit CSV) | `test_instagram_json_and_reddit_csv_export_import` | `test_export_malformed_downvotes_and_meta_mojibake` | Pair 3 (priority) | Scenario 3 |
| 16 | Direct Upload, Web Share Target & Telegram Config | `test_direct_upload_and_item_crud`, `test_text_shayari_ingest`, `test_web_share_target_capture_channels` | `test_upload_zero_byte_and_unsupported_mime`, `test_dirty_android_share_string_tracking_strip` | Pair 1, Pair 3, Pair 6 | Scenarios 1, 3 |
| 17 | Gemini Flash Structured Extraction & `gemini-embedding-2` (`mock`) | `test_direct_upload_and_item_crud`, `test_text_shayari_ingest`, `test_url_ingest_and_mock_worker_pipeline` | — | Pair 1, Pair 5 | Scenarios 1, 4 |
| 18 | Discover Similar (Giphy + `pgvector` Fallback) | `test_discover_similar_giphy_fallback` | `test_discover_long_query_and_missing_key_fallback` | — | Scenario 4 |
| 19 | FastAPI REST API + HTTP Range Media Streaming | `test_http_206_range_streaming`, all CRUD/search tests | `test_invalid_uuids_and_nonexistent_ids`, `test_media_range_416_and_404` | Pair 4 | Scenarios 1, 4 |
| 20 | Android PWA Manifest & Web Share Target v2 | `test_pwa_manifest_and_service_worker_artifacts` | — | — | Scenario 5 |
| 21 | Instant Search + 7 Media Filter Chips | `test_hybrid_rrf_search_xray_and_filter_chips` | `test_search_empty_whitespace_long_and_sqli_resilience` | Pair 7 | Scenario 1 |
| 22 | Inline Media Playback & RTL Shayari Cards | `test_http_206_range_streaming`, `test_text_shayari_ingest` | — | Pair 5 | Scenarios 1, 4 |
| 23 | 1-Tap Shayari Copy & 1-Tap Android Web Share | `test_direct_upload_and_item_crud` (`/shared`) | — | Pair 4 | Scenario 1 |
| 24 | Instant More Like This Drawer | `test_more_like_this_pgvector_similarity`, `test_discover_similar_giphy_fallback` | `test_discover_long_query_and_missing_key_fallback` | Pair 1, Pair 5 | Scenarios 1, 4 |
| 25 | Import & Queue Status View | `test_instagram_json_and_reddit_csv_export_import`, `test_watch_inbox_scan_auto_ingest` | `test_stale_lock_dead_letter_retry_and_cancel` | Pair 3 | Scenario 3 |
| 26 | Offline-Capable Pocket Deck (SW + IndexedDB) | `test_offline_pocket_deck_endpoint`, `test_pwa_manifest_and_service_worker_artifacts` | — | Pair 4 | Scenario 4 |
| 27 | Toggleable DB X-Ray Inspector | `test_hybrid_rrf_search_xray_and_filter_chips` | — | Pair 1, Pair 7 | Scenario 1 |
| 28 | Docker Compose, `.env.example` & `README.md` | `test_packaging_and_repo_hygiene` | — | — | Scenario 5 |
| 29 | Search Ranking Quality & RRF Weights Contract | `test_hinglish_normalization_and_fuzzy_search`, `test_hybrid_rrf_search_xray_and_filter_chips` | — | Pair 7 | Scenarios 1, 4 |
| 30 | 5-Second Hangout Ergonomics & Latency Budget | — | — | — | Scenario 1 (`< 5.0s`) |
| 31 | Opaque-Box E2E Suite (Tiers 1–4) | `tests_e2e/test_tier1_features.py` | `tests_e2e/test_tier2_boundaries.py` | `tests_e2e/test_tier3_cross_feature.py` | `tests_e2e/test_tier4_scenarios.py` |

---

## 3. Test Architecture & Runner Specification

### 3.1 File Layout

```text
tests_e2e/
├── conftest.py                  # Opaque-box harness, PG17 DB setup/isolation, ASGI/Live client, worker drain, synthetic media/export fixtures
├── test_tier1_features.py       # Tier 1: Isolated happy-path feature tests (@pytest.mark.tier1)
├── test_tier2_boundaries.py     # Tier 2: Boundaries, corner cases, negative & error-handling tests (@pytest.mark.tier2)
├── test_tier3_cross_feature.py  # Tier 3: Pairwise cross-feature interaction tests (@pytest.mark.tier3)
└── test_tier4_scenarios.py      # Tier 4: Realistic multi-feature E2E user workflows (@pytest.mark.tier4)
```

### 3.2 Runner Commands

```bash
# 1. Syntax & Collection check (works at ANY stage, even without backend/.venv):
python3 -m py_compile tests_e2e/*.py
pytest --collect-only tests_e2e

# 2. Full E2E execution against real PostgreSQL 17 (default in-process ASGI + real worker subprocess):
TEST_DATABASE_URL="postgresql://mehfil:mehfil@127.0.0.1:5432/mehfil_test" \
AI_PROVIDER=mock \
DOWNLOADER_MODE=mock \
STORAGE_BACKEND=local \
backend/.venv/bin/pytest tests_e2e -v
# (or `.venv/bin/pytest tests_e2e -v` if repo root `.venv` is used)

# 3. Tier-selective runs:
backend/.venv/bin/pytest tests_e2e -m tier1 -v
backend/.venv/bin/pytest tests_e2e -m tier2 -v
backend/.venv/bin/pytest tests_e2e -m tier3 -v
backend/.venv/bin/pytest tests_e2e -m tier4 -v

# 4. Live-server / Docker Compose execution mode (same suite against running Nginx/FastAPI + Worker stack):
E2E_BASE_URL="http://127.0.0.1:8000" \
TEST_DATABASE_URL="postgresql://mehfil:mehfil@127.0.0.1:5432/mehfil_test" \
backend/.venv/bin/pytest tests_e2e -v
```

### 3.3 Environment Variables & Isolation

| Variable | Default in Harness | Purpose |
|---|---|---|
| `TEST_DATABASE_URL` | `postgresql://mehfil:mehfil@127.0.0.1:5432/mehfil_test` | Real PostgreSQL 17 database (`pgvector/pgvector:pg17`). Harness guards against truncating any DB whose name does not end with `_test` (unless `E2E_ALLOW_NON_TEST_DB=1`). |
| `AI_PROVIDER` | `mock` | Deterministic local AI enrichment & 768-dim semantic+Hinglish embeddings (zero external API keys). |
| `DOWNLOADER_MODE` | `mock` | Deterministic local media asset generation for URL/export worker jobs (zero outbound network). |
| `STORAGE_BACKEND` | `local` | Pluggable local filesystem blob storage pointing at an isolated per-session temporary directory. |
| `MEDIA_ROOT` / `LOCAL_STORAGE_DIR` | `<tmp_path_factory>/media_root` | Isolated temporary directory for stored media blobs and thumbnails. |
| `WATCH_INBOX_DIR` | `<tmp_path_factory>/watch_inbox` | Isolated temporary Syncthing/local drop folder, emptied cleanly between tests. |
| `GIPHY_API_KEY` | `""` | Unset by default so Discover Similar exercises clean fallback to `internal_pgvector`. |
| `TELEGRAM_BOT_TOKEN` | `""` | Unset by default (`telegram_enabled == false`). |
| `E2E_BASE_URL` | unset (ASGI mode) | When set, switches `httpx.AsyncClient` from in-process `ASGITransport` to live HTTP target. |

### 3.4 Harness Design (`tests_e2e/conftest.py`)

1. **Single-Event-Loop `asyncio.Runner()` + Synchronous Test Functions**:
   - Avoids `pytest-asyncio` dependency at collection/runtime and eliminates `psycopg_pool.AsyncConnectionPool` cross-event-loop errors by running FastAPI lifespan startup/shutdown, `httpx.AsyncClient(transport=ASGITransport(app=app))` calls, and concurrent `asyncio.gather(...)` probes on a single session-scoped `asyncio.Runner()`.
2. **Real PostgreSQL 17 Lifecycle**:
   - Pre-flight connects via `psycopg` to `TEST_DATABASE_URL`; auto-creates `mehfil_test` if PG17 is reachable and the catalog does not exist yet; fails loudly with remediation guidance if PG17 is down.
   - Runs pure SQL migrations via documented entrypoints (`python -m mehfil.cli migrate` → fallback `python -m mehfil.db.migrate` → fallback sorted `backend/migrations/[0-9][0-9][0-9]_*.sql`).
   - Per-test `clean_state` fixture truncates all `public` tables except `schema_migrations` (`TRUNCATE ... RESTART IDENTITY CASCADE`) and clears `WATCH_INBOX_DIR`, guaranteeing deterministic test independence.
3. **Opaque-Box Worker Draining (`drain_worker`)**:
   - In ASGI mode, launches the real documented CLI worker subprocess (`[sys.executable, "-m", "mehfil.cli", "run-worker"]`) with the isolated environment, polls `GET /api/v1/jobs` until target/runnable jobs transition out of `queued`/`running` (failing immediately with captured stderr if the worker crashes), and cleanly terminates via `SIGTERM`.
   - Supports optional `target_job_ids`, `only_due=True` (respects intentionally staggered future export jobs), and multi-worker spawning for concurrency checks.
   - In `E2E_BASE_URL` mode, polls `GET /api/v1/jobs` directly against the live stack.
4. **Deterministic Pure-Python Synthetic Fixtures**:
   - **Multi-Frequency Asymmetric Meme PNGs (`make_meme_png`)**: 64×64 RGB PNGs built via `struct` + `zlib` + `math` engineered so 2D-DCT pHash Hamming distance is `0` (`<= 8`) between `variant="a"` and `variant="a_near"` (distinct SHA-256) and `~36` (`>> 8`) between `variant="a"` and `variant="b"` (avoiding smooth-gradient DCT drift).
   - **Cross-Format JPEG Re-encode (`make_meme_jpeg`)**: Deferred `PIL.Image` JPEG quality-85 re-encode of `variant="a"` (distinct SHA-256, near-duplicate pHash).
   - **Animated GIF89a (`make_animated_gif`)**: 2-frame looping GIF89a (`NETSCAPE2.0`).
   - **Audio & Video (`make_wav_audio`, `make_mp3_audio`, `make_mp4_video`)**: Valid binary WAV, ID3v2+MPEG MP3, and ISO BMFF MP4 payloads (`>= 4 KB`) suitable for HTTP `206 Partial Content` Range streaming.
   - **Export Generators (`make_instagram_export_json`, `make_reddit_export_csv`, `make_export_zip`)**: Authentic Instagram `saved_posts.json` / `liked_posts.json` (including real Meta Latin-1-as-UTF-8 mojibake sequences such as `\u00e2\u009d\u00a4\u00ef\u00b8\u008f` and Devanagari UTF-8 bytes encoded as Latin-1), Reddit `saved_posts.csv` / `upvoted_posts.csv` (with `direction=up` and `direction=down` rows), and in-memory `.zip` archives.
   - **Watch Inbox Helper (`drop_in_watch_inbox`)**: Writes files into `WATCH_INBOX_DIR` and backdates `mtime` via `os.utime()` by ≥15 seconds to satisfy Syncthing stability debounce deterministically (including for `.syncthing.*.tmp` negative tests so rejection proves filename-pattern filtering rather than freshness).

---

## 4. Tier 4 Real-World Application Scenarios (`tests_e2e/test_tier4_scenarios.py`)

1. **Scenario 1 — "5-Second Hangout Retrieval"**:
   Populates the vault across memes, GIFs, shayaris, videos, and BGM tunes, then executes a wall-clock-timed (`< 5.0s`) hangout flow: Hinglish typo query (`pyar shairi`) → category filter chips (`Memes`, `GIFs`, `Tunes`) → inline HTTP `206` Range playback → `pgvector` More Like This → 1-tap Share counter increment → DB X-Ray verification (`rrf_score`, `normalized_query`, `rrf_config`, `sql_latency_ms`).
2. **Scenario 2 — "Syncthing Android Meme Stash Sync & Dedup"**:
   Simulates an Android Syncthing folder sync containing active temp files (`.syncthing.*.tmp`, `~syncthing~*.tmp`), zero-byte corrupt files, and valid memes; scans & drains worker; then drops an exact SHA-256 copy plus a WhatsApp-recompressed/tweaked near-duplicate copy; proves temp/corrupt files are ignored, exact copy is deduplicated via SHA-256, and near-duplicate is linked via 64-bit pHash `bit_count` (`<= 8`) without false-matching unrelated memes.
3. **Scenario 3 — "Instagram + Reddit Backlog Migration with Live Share Interruption"**:
   Imports an Instagram JSON export (containing Meta mojibake UTF-8 titles and an internal duplicate URL) and a Reddit CSV export (containing both `direction=up` and `direction=down` rows) with gentle staggered pacing; immediately interrupts with live Android Web Share Target captures (dirty URL with `?igsh=...&utm_source=...` tracking params + direct media file, zero tags); verifies instant `202` acceptance, priority/preemption of live shares ahead of staggered backlog, cancellation of a backlog job, recovery of a `dead_letter` job via `/retry`, clean mojibake decoding, and exclusion of downvoted Reddit rows.
4. **Scenario 4 — "Multilingual Shayari & BGM Mood Discovery + Offline Pocket Deck Prep"**:
   Ingests shayaris across Devanagari, Nastaliq Urdu, and Roman Hinglish plus a BGM audio tune; organizes them into a collection; searches via Hinglish typo variants and Arabic/Urdu canonicalized characters; explores mood discovery via internal `pgvector` More Like This and Giphy-to-`internal_pgvector` fallback; favorites/pins items offline; fetches `GET /api/v1/pocket-deck` (`total_media_bytes > 0`) and verifies `206` Range + `immutable` cache headers on media for offline caching readiness.
5. **Scenario 5 — "Full Stack Packaging & PWA Artifact Readiness"**:
   Validates `docker compose config --format json` (4 services `db`, `api`, `worker`, `frontend`; `pgvector/pgvector:pg17`), `.env.example`, `README.md` (WSL2, Syncthing, Tailscale HTTPS), `frontend/nginx.conf` (`/api/` → `api:8000`), `docs/DATABASE_INTERNALS.md`, `.gitignore`, built PWA production artifacts (`frontend/dist/index.html`, `manifest.webmanifest` Android Web Share Target v2 contract, compiled `sw.js` with `/share-target` + `/api/v1/ingest/share` and no unreplaced `__WB_MANIFEST`), and live `/api/v1/health` + `/api/v1/stats`.
