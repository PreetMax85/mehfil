# Project: Mehfil

Private, self-hosted personal entertainment vault and mobile-first Android PWA for automatically capturing, archiving, searching, playing, and instantly sharing memes, video GIFs, Instagram Reels, Reddit posts, shayaris, voice clips, and background tunes — engineered both as a daily 5-second Android retrieval app and a hands-on PostgreSQL 17 database engineering masterpiece.

---

## Architecture

- **Database Layer (`PostgreSQL 17` via `pgvector/pgvector:pg17`)**:
  - Raw async SQL via `psycopg[binary,pool]` (psycopg3) — **ZERO ORM**.
  - Pure numbered SQL migrations (`backend/migrations/001_...sql` .. `005_...sql`) tracked by `schema_migrations`.
  - 8 normalized core tables (`items`, `item_media`, `item_transcripts`, `tags`, `item_tags`, `collections`, `collection_items`, `ingest_jobs`) + `domain_throttle` + `schema_migrations`.
  - SHA-256 exact deduplication + 64-bit perceptual hash (`BIT(64)`) near-duplicate meme detection via `bit_count(primary_phash # $1::bit(64))`.
  - `JSONB` platform metadata indexed with `GIN (platform_metadata jsonb_path_ops)`.
  - Dual-config (`'english'::regconfig` + `'simple'::regconfig`) `GENERATED ALWAYS AS (...) STORED` `tsvector` with `A`/`B`/`C` weights fed by trigger-synced projections from `item_transcripts` & `item_tags`.
  - Custom `IMMUTABLE STRICT PARALLEL SAFE` `normalize_hinglish(text)` SQL function (handling Hinglish vowel/consonant variants + Urdu/Arabic Unicode canonicalization `ك→ک`, `ي→ی`, `ه→ہ`) indexed with `GIN (normalize_hinglish(hinglish_search_text) gin_trgm_ops)` queried via `word_similarity` (`<%`).
  - 768-dim `pgvector` unified multimodal embeddings (`vector(768)`) indexed with HNSW cosine (`vector_cosine_ops`) + `SET LOCAL hnsw.iterative_scan = strict_order`.
  - Single hybrid SQL search query fusing semantic, FTS, and Hinglish trigram candidate pools via Reciprocal Rank Fusion (RRF), returning per-signal ranks/scores and `sql_latency_ms`.
  - Zero-Redis PostgreSQL transactional background queue using `FOR UPDATE SKIP LOCKED`, exponential & domain rate-limit backoff, stale-lock recovery, `dead_letter` handling, and dedicated `autocommit=True` `LISTEN/NOTIFY` wakeup.
- **Ingestion, Storage, AI & API Layer (`Python 3.12 + FastAPI + Worker`)**:
  - Pluggable async `BlobStorage` (`LocalDiskBlobStorage` default + `S3BlobStorage` for S3/Cloudflare R2).
  - Four capture channels feeding `ingest_jobs`: (1) decoupled `yt-dlp` + `ffmpeg` URL worker (`cookies.txt`, polite per-domain throttling), (2) `watch_inbox` auto-ingester (Syncthing-safe temp exclusion + SHA-256 dedup), (3) Official Export Backlog Importer (CLI + REST upload for Instagram JSON `saved_posts.json`/`liked_posts.json` with Meta mojibake fix & Reddit CSV `saved_posts.csv`/`upvoted_posts.csv` with staggered gentle pacing), (4) Direct PWA uploads, Web Share Target (`POST /api/v1/ingest/share`), text shayari capture, and optional Telegram bot adapter (`TELEGRAM_BOT_TOKEN`).
  - AI Enrichment: Google `google-genai` SDK — Gemini Flash structured JSON extraction (`AIEnrichmentSchema`) + `gemini-embedding-2` 768-dim unified multimodal embeddings (no `task_type`). Optional Giphy Discover Similar (`GIPHY_API_KEY`) with silent fallback to internal `pgvector` matches.
  - Full deterministic `AI_PROVIDER=mock` (≥30 curated multi-script fixtures + semantically structured concept-axis + Hinglish n-gram 768-dim mock embedder) and `DOWNLOADER_MODE=mock` (valid local PNG/GIF/MP4/MP3 assets, zero outbound network).
- **Frontend Android PWA Layer (`React + Vite + TypeScript + Tailwind`)**:
  - Mobile-first warm obsidian dark UI optimized for the 5-second social window (≤3 taps: Search → Play → Share/Copy).
  - `vite-plugin-pwa` with `strategies: 'injectManifest'` (`src/sw.ts`) handling `manifest.webmanifest` Android Web Share Target v2 (`POST /share-target` → `303 See Other`, zero mandatory tagging).
  - Offline Pocket Deck caching pinned favorite metadata AND media `Blob`s in IndexedDB (`mehfil_pocket_v1`) + SW app-shell precaching for offline Hinglish search, `ObjectURL` playback, and instant `navigator.share({ files })`.
  - Toggleable DB X-Ray Inspector (OFF by default) displaying live PostgreSQL RRF rank breakdown, normalized Hinglish query, and `sql_latency_ms`.
- **Packaging Layer (`Docker Compose`)**:
  - 4 services: `db` (`pgvector/pgvector:pg17`), `api`, `worker`, `frontend` (Nginx serving built PWA + same-origin reverse proxy `/api/` → `api:8000`).

---

## Code Layout & Exclusive File Ownership

```
/home/antigravity/PreetMax85/mehfil/
├── .gitignore                         # M1 (MUST include .agents/, .env, .venv/, node_modules/, dist/, data/, watch_inbox/)
├── .env.example                       # M4
├── docker-compose.yml                 # M4
├── README.md                          # M4 (WSL2, Syncthing watch_inbox, Tailscale HTTPS PWA + Share Sheet)
├── PROJECT.md                         # Project Orchestrator
├── TEST_INFRA.md                      # E2E Testing Orchestrator
├── TEST_READY.md                      # E2E Testing Orchestrator
├── docs/
│   └── DATABASE_INTERNALS.md          # M1 (enriched with real benchmark/EXPLAIN results in M5)
├── backend/
│   ├── Dockerfile                     # M4
│   ├── pyproject.toml                 # M1 (dependencies locked via uv/pip; extended in M2 if needed via M2 ownership notice)
│   ├── migrations/                    # M1
│   │   ├── 001_extensions.sql
│   │   ├── 002_functions.sql
│   │   ├── 003_core_tables.sql
│   │   ├── 004_search_indexes_and_triggers.sql
│   │   └── 005_ingest_queue.sql
│   ├── mehfil/
│   │   ├── __init__.py                # M1
│   │   ├── config.py                  # M1 (settings for DB, AI, Downloader, Storage, Worker, Watch Inbox, Giphy, Telegram, RRF)
│   │   ├── db/                        # M1
│   │   │   ├── __init__.py
│   │   │   ├── pool.py                # AsyncConnectionPool(open=False, configure=register_vector_async) + dedicated LISTEN conn
│   │   │   ├── migrate.py             # Pure SQL migration runner + schema_migrations ledger
│   │   │   ├── repositories.py        # Raw async SQL CRUD, SHA-256 dedup, pHash bit_count near-dup, collections, tags, stats
│   │   │   ├── search.py              # Single Hybrid RRF SQL query + More Like This pgvector query + timing
│   │   │   └── queue.py               # FOR UPDATE SKIP LOCKED claim, enqueue, backoff, rate-limit, dead-letter, stale-lock reaper, LISTEN/NOTIFY
│   │   ├── storage/                   # M2
│   │   │   ├── __init__.py
│   │   │   ├── base.py                # BlobStorage protocol
│   │   │   ├── local.py               # LocalDiskBlobStorage (atomic writes, path-traversal guard, range read)
│   │   │   ├── s3.py                  # S3BlobStorage (Cloudflare R2 / S3 compatible)
│   │   │   └── factory.py
│   │   ├── ai/                        # M2
│   │   │   ├── __init__.py
│   │   │   ├── schemas.py             # AIEnrichmentSchema (strict Pydantic v2)
│   │   │   ├── base.py                # AIProvider protocol
│   │   │   ├── gemini.py              # Gemini Flash + gemini-embedding-2 (768-dim, NO task_type)
│   │   │   ├── mock.py                # Deterministic semantic-axis + Hinglish n-gram 768-dim embedder & enricher
│   │   │   ├── fixtures.py            # >=30 curated multi-script fixtures (memes, GIFs, Devanagari/Nastaliq/Hinglish shayaris, Reels, voice, BGM)
│   │   │   ├── discover.py            # Optional Giphy Search (q<=50 chars) with clean internal pgvector fallback
│   │   │   └── factory.py
│   │   ├── ingestion/                 # M2
│   │   │   ├── __init__.py
│   │   │   ├── url_utils.py           # URL extraction from messy Android share text, tracking param stripping, domain extraction
│   │   │   ├── media_processor.py     # SHA-256, 64-bit pHash (imagehash), ffmpeg/ffprobe thumbnails/keyframes/audio/faststart
│   │   │   ├── downloader.py          # yt-dlp + direct URL downloader (cookies.txt, domain throttle) + DOWNLOADER_MODE=mock
│   │   │   ├── watch_inbox.py         # Watch folder auto-ingester (Syncthing tmp guard, debounce, SHA-256 dedup)
│   │   │   ├── export_importers.py    # Instagram JSON (saved_posts/liked_posts + mojibake fix) & Reddit CSV (saved/upvoted/votes) + ZIP
│   │   │   └── telegram_bot.py        # Optional Telegram long-polling bot adapter (enabled only when TELEGRAM_BOT_TOKEN set)
│   │   ├── worker/                    # M2
│   │   │   ├── __init__.py
│   │   │   ├── handlers.py            # Job execution pipeline (download/extract -> dedup -> pHash -> AI enrich -> embed -> persist)
│   │   │   └── runner.py              # LISTEN/NOTIFY wakeup loop + SKIP LOCKED workers + watch_inbox + optional telegram + stale reaper
│   │   ├── api/                       # M2
│   │   │   ├── __init__.py
│   │   │   ├── app.py                 # FastAPI app + lifespan (migrate -> pool.open -> storage/AI init) + CORS + error envelope
│   │   │   ├── schemas.py             # Pydantic v2 request/response DTOs matching Interface Contracts
│   │   │   ├── routes_health.py       # /api/v1/health, /api/v1/stats
│   │   │   ├── routes_search.py       # /api/v1/search (Hybrid RRF + X-Ray)
│   │   │   ├── routes_items.py        # /api/v1/items CRUD, favorite, pin-offline, shared, similar, discover, duplicates, pocket-deck
│   │   │   ├── routes_ingest.py       # /api/v1/ingest/share, url, upload, text; /api/v1/imports/export; /api/v1/watch-inbox/scan
│   │   │   ├── routes_jobs.py         # /api/v1/jobs, retry, cancel
│   │   │   ├── routes_media.py        # /api/v1/media/{media_id} (HTTP 206 Partial Content Range streaming)
│   │   │   └── routes_collections.py  # /api/v1/collections, /api/v1/tags
│   │   └── cli.py                     # CLI: migrate, seed-mock, import-export, run-worker, watch-scan
│   ├── benchmarks/                    # M5 (Critic search ranking benchmark & RRF/normalization tuning script + report)
│   │   ├── run_search_benchmark.py
│   │   └── golden_queries.json
│   └── tests/                         # M1 (DB unit/integration) + M2 (Ingestion/AI/Worker/API integration)
│       ├── conftest.py
│       ├── test_migrations.py
│       ├── test_dedup_phash.py
│       ├── test_hinglish_search.py
│       ├── test_hybrid_rrf.py
│       ├── test_queue_skip_locked.py
│       ├── test_storage.py
│       ├── test_ai_mock.py
│       ├── test_watch_inbox.py
│       ├── test_export_importers.py
│       ├── test_worker_pipeline.py
│       └── test_api_endpoints.py
├── frontend/                          # M3 (exclusively owned by M3; Dockerfile/nginx.conf added in M4)
│   ├── Dockerfile                     # M4
│   ├── nginx.conf                     # M4
│   ├── package.json                   # M3
│   ├── tsconfig.json                  # M3
│   ├── vite.config.ts                 # M3
│   ├── index.html                     # M3
│   ├── public/icons/                  # M3
│   └── src/                           # M3
│       ├── main.tsx
│       ├── sw.ts
│       ├── App.tsx
│       ├── index.css
│       ├── types/api.ts
│       ├── lib/ (api.ts, pocketDeckDb.ts, share.ts, scriptDetect.ts, hinglishLocal.ts)
│       ├── context/ (MediaPlaybackContext.tsx, OfflineContext.tsx)
│       ├── components/ (Header.tsx, SearchBar.tsx, XRayQueryBanner.tsx, MediaCard.tsx, ShayariBlock.tsx, MoreLikeThisDrawer.tsx, PocketDeckView.tsx, ImportQueueView.tsx, ShareTargetView.tsx, ToastRegion.tsx)
│       └── __tests__/
└── tests_e2e/                         # E2E Testing Track (exclusively owned by E2E Testing Orchestrator)
```

---

## Feature Inventory

Every feature from `ORIGINAL_REQUEST.md` and Surveys 1–3 is assigned to a milestone (zero unassigned):

| # | Feature | Description | Milestone | Source |
|---|---------|-------------|-----------|--------|
| 1 | Repo Hygiene & PG17 Test Env | `.gitignore` (excluding `.agents/`), Python 3.12 `.venv` with `psycopg[binary,pool]`, real `pgvector/pgvector:pg17` Docker DB (`mehfil` + `mehfil_test`) | M1 | Survey 1 |
| 2 | Normalized 8-Table Schema | Numbered pure SQL migrations (zero ORM) for `items`, `item_media`, `item_transcripts`, `tags`, `item_tags`, `collections`, `collection_items`, `ingest_jobs` + `domain_throttle` + `schema_migrations` | M1 | ORIGINAL_REQUEST, Survey 2 |
| 3 | SHA-256 Exact Deduplication | Content-hash dedup across media blobs & canonical shayaris via unique partial index + graceful conflict handling | M1, M2 | ORIGINAL_REQUEST, Survey 2 |
| 4 | 64-bit pHash Near-Duplicate Detection | `BIT(64)` `primary_phash` / `item_media.phash` + Hamming distance via PostgreSQL `bit_count(phash # $1::bit(64)) <= threshold` | M1, M2 | ORIGINAL_REQUEST, Survey 2 |
| 5 | JSONB Platform Metadata + GIN | `items.platform_metadata JSONB` with `GIN (platform_metadata jsonb_path_ops)` | M1 | ORIGINAL_REQUEST, Survey 2 |
| 6 | Generated `STORED` `tsvector` (A/B/C Weights) | Dual `'english'::regconfig` + `'simple'::regconfig` `STORED` `search_tsv` with A/B/C weights + triggers syncing `item_transcripts` & `item_tags` | M1 | ORIGINAL_REQUEST, Survey 2 |
| 7 | `IMMUTABLE normalize_hinglish` + `pg_trgm` GIN | Custom SQL phonetic/orthographic + Urdu/Arabic Unicode normalizer indexed with `gin_trgm_ops`, queried via `word_similarity` (`<%`) | M1, M5 | ORIGINAL_REQUEST, Survey 2, 3 |
| 8 | 768-dim `pgvector` HNSW Cosine Index | `items.embedding vector(768)` with HNSW `vector_cosine_ops` + `hnsw.iterative_scan = strict_order` + More Like This query | M1 | ORIGINAL_REQUEST, Survey 2 |
| 9 | Single Hybrid SQL RRF Search Query | One SQL round-trip fusing pgvector semantic, tsvector FTS, and pg_trgm Hinglish ranks via RRF returning per-signal ranks/scores + `sql_latency_ms` | M1, M2, M5 | ORIGINAL_REQUEST, Survey 2, 3 |
| 10 | PostgreSQL `SKIP LOCKED` + `LISTEN/NOTIFY` Queue | Transactional zero-Redis queue with `FOR UPDATE SKIP LOCKED`, exponential & domain rate-limit backoff, dead-lettering, stale-lock reaper, dedicated `LISTEN` conn | M1, M2 | ORIGINAL_REQUEST, Survey 2 |
| 11 | Educational `docs/DATABASE_INTERNALS.md` | Deep PostgreSQL guide referencing exact migration/query/test files + real `EXPLAIN (ANALYZE, BUFFERS)` and benchmark tables | M1, M5 | ORIGINAL_REQUEST, Survey 2 |
| 12 | Pluggable Blob Storage (Local + S3/R2) | Async `BlobStorage` protocol defaulting to `LocalDiskBlobStorage`, with `S3BlobStorage` (Cloudflare R2/S3) ready via env config | M2 | ORIGINAL_REQUEST, Survey 2 |
| 13 | Decoupled `yt-dlp` + `ffmpeg` Worker | Downloads MP4/GIF/MP3/images, optional `cookies.txt`, polite per-domain throttling (Reels/Reddit), `ffmpeg` thumbnails/keyframes/audio/faststart + `DOWNLOADER_MODE=mock` | M2 | ORIGINAL_REQUEST, Survey 2 |
| 14 | Watch Folder Auto-Ingester (`watch_inbox`) | Monitors `WATCH_INBOX_DIR` (Syncthing-safe temp exclusion & stability debounce) with automatic SHA-256 deduplication | M2 | ORIGINAL_REQUEST, Survey 2 |
| 15 | Official Export Backlog Importer (CLI + UI) | Parses Instagram JSON (`saved_posts.json`, `liked_posts.json` + Meta mojibake fix) & Reddit CSV (`saved_posts.csv`, `upvoted_posts.csv`) + ZIP with URL dedup & gentle staggered pacing | M2, M3 | ORIGINAL_REQUEST, Survey 2, 3 |
| 16 | Direct Upload, Web Share Target & Telegram Bot | FastAPI direct file upload, text shayari capture, Web Share Target endpoint (zero mandatory tagging, URL extraction from messy text), optional Telegram bot when `TELEGRAM_BOT_TOKEN` set | M2, M3 | ORIGINAL_REQUEST, Survey 2, 3 |
| 17 | Gemini Flash Structured Extraction & `gemini-embedding-2` | `google-genai` structured JSON schema (`AIEnrichmentSchema`) + unified 768-dim multimodal embeddings (no `task_type`) + deterministic semantic `AI_PROVIDER=mock` (>=30 rich fixtures) | M2 | ORIGINAL_REQUEST, Survey 2, 3 |
| 18 | Discover Similar (Giphy + `pgvector` Fallback) | Optional Giphy API when `GIPHY_API_KEY` set (q<=50 chars), clean silent fallback to internal `pgvector` matches | M2, M3 | ORIGINAL_REQUEST, Survey 2, 3 |
| 19 | FastAPI REST API + HTTP Range Media Streaming | Full `/api/v1` surface with `206 Partial Content` streaming for smooth mobile video/audio playback & caching | M2 | ORIGINAL_REQUEST, Survey 2 |
| 20 | Android PWA Manifest & Web Share Target v2 | `vite-plugin-pwa` (`injectManifest`) `manifest.webmanifest` + `src/sw.ts` handling `POST /share-target` (`multipart/form-data`) → `303 See Other` | M3 | ORIGINAL_REQUEST, Survey 3 |
| 21 | Instant Search + 7 Media Filter Chips | Thumb-reachable instant search bar + `All`, `Memes`, `GIFs`, `Shayaris`, `Videos`, `Tunes`, `Favorites` chips | M3 | ORIGINAL_REQUEST, Survey 3 |
| 22 | Inline Media Playback & RTL Shayari Cards | Smooth inline video, muted `IntersectionObserver` GIF loops, audio playback (single-active coordinator), Devanagari & RTL `Noto Nastaliq Urdu` rendering | M3 | ORIGINAL_REQUEST, Survey 3 |
| 23 | 1-Tap Shayari Copy & 1-Tap Android Web Share | Clipboard copy with accessible live toast + `navigator.share({ files })` (with `canShare`, 50MB guard, `AbortError` handling, desktop fallback) | M3 | ORIGINAL_REQUEST, Survey 3 |
| 24 | Instant More Like This Drawer | Native `<dialog>` bottom sheet with scroll containment powered by `pgvector` + optional Giphy tab | M3 | ORIGINAL_REQUEST, Survey 3 |
| 25 | Import & Queue Status View | Unified view for quick URL/file/shayari capture, watch-folder status/scan, Instagram JSON & Reddit CSV upload, and live queue status with Retry | M3 | ORIGINAL_REQUEST, Survey 3 |
| 26 | Offline-Capable Pocket Deck (SW + IndexedDB) | IndexedDB (`mehfil_pocket_v1`) storing pinned favorite metadata + media blobs for offline Hinglish search, `ObjectURL` playback, and offline 1-tap share | M3 | ORIGINAL_REQUEST, Survey 3 |
| 27 | Toggleable DB X-Ray Inspector | Default-OFF header toggle showing live `sql_latency_ms`, `normalized_query`, RRF weights, and per-card `semantic_rank`/`fts_rank`/`trgm_rank`/`rrf_score` | M3 | ORIGINAL_REQUEST, Survey 3 |
| 28 | Docker Compose, `.env.example` & `README.md` | 4-service `docker-compose.yml` (`pgvector/pgvector:pg17`, `api`, `worker`, `frontend` Nginx proxy), `.env.example`, `README.md` (WSL2, Syncthing, Tailscale HTTPS) | M4 | ORIGINAL_REQUEST, Survey 1 |
| 29 | Critic Search Ranking Benchmark & Empirical Tuning | 24-query 4-stratum benchmark (Hinglish, typos, vibe-only, cross-script) against real PG17; before/after RRF weight & `normalize_hinglish` tuning locked into code | M5 | ORIGINAL_REQUEST, Survey 3 |
| 30 | Critic UX Ergonomics & Anti-Clutter Audit | Audit 5-second search-play-share flow (<=3 taps), mobile viewports, RTL Nastaliq, offline Pocket Deck; trim clutter/bloat | M5 | ORIGINAL_REQUEST, Survey 3 |
| 31 | Opaque-Box E2E Suite (Tiers 1–4) & Tier 5 Hardening | Comprehensive E2E test suite covering all requirements + Tier 5 adversarial challenger hardening + final clean git commit & push | E2E Track, M5 | ORIGINAL_REQUEST, Survey 3 |

---

## Milestones

| # | Name | Scope | Dependencies | Status |
|---|------|-------|--------------|--------|
| M1 | Database Core, Migrations, Hybrid RRF Search & Queue | `.gitignore`, PG17 Docker setup, `backend/pyproject.toml`, SQL migrations `001`–`005`, `mehfil/config.py`, `mehfil/db/*`, DB pytest suite (real PG17), `docs/DATABASE_INTERNALS.md` | none | IN_PROGRESS (`fab1cb48324a1a8c09293d196c20535c`) |
| M2 | Storage, AI Enrichment, Ingestion Pipeline, Worker & REST API | `mehfil/storage/*`, `mehfil/ai/*` (Gemini + deterministic semantic mock + >=30 fixtures + Giphy fallback), `mehfil/ingestion/*` (yt-dlp/ffmpeg, watch_inbox, IG/Reddit importers, Telegram), `mehfil/worker/*`, `mehfil/api/*` (`/api/v1`), `mehfil/cli.py`, backend integration pytest suite (real PG17) | M1 | PLANNED |
| M3 | Android Mobile PWA & Offline Pocket Deck | `frontend/**`: React+Vite+TS+Tailwind PWA, `injectManifest` SW + Web Share Target v2, instant search + 7 filter chips, inline playback + RTL Nastaliq/Devanagari Shayari cards, 1-tap Copy & Web Share API, `<dialog>` More Like This drawer, Import & Queue Status view, IndexedDB Offline Pocket Deck, DB X-Ray Inspector, Vitest + `tsc` + `vite build` | none (parallel via locked API contracts) | IN_PROGRESS (`f9ec6302971b578eab1bc504d3df1190`) |
| E2E | E2E Testing Track (Opaque-Box Suite) | `TEST_INFRA.md`, `tests_e2e/**` (Tiers 1–4 covering all features against live PG17 + FastAPI + Worker + Frontend build/PWA artifacts + Docker Compose config), publishes `TEST_READY.md` | none (parallel via locked contracts) | IN_PROGRESS (`6adba07ab7e2e31007ee242be2021387`) |
| M4 | Docker Compose Packaging, `.env.example` & `README.md` | `backend/Dockerfile`, `frontend/Dockerfile`, `frontend/nginx.conf`, `docker-compose.yml`, `.env.example`, `README.md` (WSL2, Syncthing, Tailscale HTTPS), `docker compose config` & container smoke verification | M2, M3 | PLANNED |
| M5 | Final Milestone: Critic Benchmarks/UX Audit, E2E Pass (Tiers 1–4), Tier 5 Hardening & Git Push | Search ranking benchmark & empirical RRF/`normalize_hinglish` tuning, UX ergonomics/anti-clutter audit, 100% E2E Tiers 1–4 pass, Tier 5 adversarial challenger hardening, full verification gate, clean `git commit` & `git push -u origin main` | M1, M2, M3, M4, E2E | PLANNED |

---

## Interface Contracts

### 1. Database Schema & Search Contract (`M1 ↔ M2 ↔ M5`)

- **Allowed `media_category` values**: `'meme'`, `'shayari'`, `'video_clip'`, `'gif'`, `'voice_clip'`, `'bgm_tune'`, `'image'`
- **Allowed `source_channel` values**: `'share_target'`, `'direct_upload'`, `'watch_inbox'`, `'instagram_export'`, `'reddit_export'`, `'telegram'`, `'manual_url'`, `'seed'`
- **Allowed `ingest_jobs.status` values**: `'queued'`, `'running'`, `'completed'`, `'failed'`, `'dead_letter'`, `'cancelled'`
- **Allowed `item_media.role` values**: `'original'`, `'playable'`, `'thumbnail'`, `'keyframe'`, `'audio'`
- **pHash Format**: 64-bit unsigned hex string (16 hex chars) converted to 64-char `'0'/'1'` bit string for PostgreSQL `BIT(64)`. Hamming distance SQL: `bit_count(primary_phash # %(target_phash)s::bit(64)) <= %(max_distance)s`.
- **Hybrid RRF Search Function (`mehfil.db.search.hybrid_search`)**:
  - Parameters: `query: str`, `query_embedding: list[float] | None`, `categories: list[str] | None = None`, `favorites_only: bool = False`, `pinned_offline: bool = False`, `tag_slug: str | None = None`, `collection_id: UUID | None = None`, `limit: int = 24`, `offset: int = 0`, `rrf_k: float = 60.0`, `w_semantic: float = 1.0`, `w_fts: float = 1.0`, `w_trgm: float = 1.0` (defaults tunable via config/M5 benchmark).
  - Returns `SearchResponse` with `query`, `normalized_query`, `sql_latency_ms`, `mode` (`"hybrid_rrf" | "browse"`), `rrf_config: {k, w_semantic, w_fts, w_trgm}`, `total`, `results: list[SearchResultRow]` where each row has `item` + `xray: {rrf_score, semantic_rank, semantic_score, fts_rank, fts_score, trgm_rank, trgm_score}`.
  - **HNSW optimization**: Query `items` directly inside `semantic_hits` with inline filter predicates + `SET LOCAL hnsw.iterative_scan = strict_order; SET LOCAL hnsw.ef_search = 80;` and `SET LOCAL pg_trgm.word_similarity_threshold = 0.30;` (tunable) so PostgreSQL uses HNSW, GIN `tsvector`, and GIN `pg_trgm` indexes.

### 2. Canonical FastAPI REST Contract (`/api/v1`) (`M2 ↔ M3 ↔ E2E`)

All API routes are prefixed with `/api/v1`. Frontend Nginx proxy and Vite dev proxy forward `/api` → `http://api:8000` (dev `http://localhost:8000`).

#### Filter Chip Mapping (`M3 → M2`)
- `All` → no filter
- `Memes` → `categories=meme,image`
- `GIFs` → `categories=gif`
- `Shayaris` → `categories=shayari`
- `Videos` → `categories=video_clip`
- `Tunes` → `categories=bgm_tune,voice_clip`
- `Favorites` → `favorites_only=true`

#### Core DTO: `ItemCard`
```json
{
  "id": "uuid",
  "title": "string",
  "media_category": "meme|shayari|video_clip|gif|voice_clip|bgm_tune|image",
  "source_channel": "share_target|direct_upload|watch_inbox|instagram_export|reddit_export|telegram|manual_url|seed",
  "source_url": "string|null",
  "is_favorite": false,
  "is_pinned_offline": false,
  "share_count": 0,
  "ai_status": "pending|enriched|failed",
  "ocr_text": "string",
  "spoken_transcript": "string",
  "romanized_hinglish": "string",
  "original_script": "string",
  "scene_description": "string",
  "meme_template": "string",
  "user_note": "string",
  "mood_tags": ["string"],
  "situation_triggers": ["string"],
  "platform_metadata": {},
  "media_id": "uuid|null",
  "media_url": "/api/v1/media/{media_id}|null",
  "thumbnail_url": "/api/v1/media/{thumb_id}|null",
  "mime_type": "string|null",
  "file_size_bytes": 0,
  "duration_ms": null,
  "width": null,
  "height": null,
  "created_at": "iso8601",
  "updated_at": "iso8601"
}
```

#### Endpoints
1. `GET /api/v1/health` → `{status, db_ok, pgvector_version, pg_trgm_ok, ai_provider, downloader_mode, storage_backend, giphy_enabled, telegram_enabled}`
2. `GET /api/v1/stats` → `{total_items, by_category: {meme, shayari, video_clip, gif, voice_clip, bgm_tune, image}, favorites_count, pinned_offline_count, queue_pending_count}`
3. `GET /api/v1/search?q=&category=&categories=&favorites_only=&tag=&collection_id=&limit=24&offset=0&w_sem=&w_fts=&w_trg=&rrf_k=`
   → `{query, normalized_query, mode: "hybrid_rrf"|"browse", sql_latency_ms, rrf_config: {k, w_semantic, w_fts, w_trgm}, total, results: [{item: ItemCard, xray: {rrf_score, semantic_rank, semantic_score, fts_rank, fts_score, trgm_rank, trgm_score}}]}`
4. `GET /api/v1/items?category=&categories=&favorites_only=&pinned_offline=&limit=24&offset=0` → `{items: ItemCard[], total}`
5. `GET /api/v1/items/{item_id}` → `ItemDetail` (extends `ItemCard` with `media[]`, `tags[]`, `near_duplicates[]`)
6. `PATCH /api/v1/items/{item_id}` → Update `title`, `media_category`, `user_note`, `is_favorite`, `is_pinned_offline`, `tags`
7. `DELETE /api/v1/items/{item_id}` → `204 No Content`
8. `POST /api/v1/items/{item_id}/favorite` (optional JSON `{is_favorite?: bool}`; toggles if omitted) → `{id, is_favorite, is_pinned_offline}`
9. `POST /api/v1/items/{item_id}/pin-offline` (optional JSON `{is_pinned_offline?: bool}`; toggles if omitted) → `{id, is_favorite, is_pinned_offline}`
10. `POST /api/v1/items/{item_id}/shared` → `{id, share_count}`
11. `GET /api/v1/items/{item_id}/similar?limit=8` → `{source_item_id, sql_latency_ms, items: [{item: ItemCard, similarity: float}]}`
12. `GET /api/v1/items/{item_id}/discover?limit=8` → `{source: "giphy"|"internal_pgvector", giphy_enabled: bool, query_used: string, fallback_reason: string|null, external_items: [{giphy_id, title, preview_url, mp4_url, gif_url, source_url}], internal_items: [{item: ItemCard, similarity: float}]}`
13. `GET /api/v1/discover/similar?q=&limit=8` → Same shape as above
14. `GET /api/v1/items/{item_id}/duplicates?max_distance=8` → `{item_id, threshold, duplicates: [{item: ItemCard, hamming_distance: int}]}`
15. `GET /api/v1/pocket-deck` → `{items: ItemCard[], total, total_media_bytes}` (returns items where `is_favorite = TRUE OR is_pinned_offline = TRUE`)
16. `GET /api/v1/media/{media_id}` → Binary stream with `Accept-Ranges: bytes`, `206 Partial Content` on `Range`, `Content-Type`, `ETag`, `Cache-Control: public, max-age=31536000, immutable`
17. `POST /api/v1/ingest/share` (multipart form-data `title?`, `text?`, `url?`, `media`/`files` OR JSON `{title?, text?, url?}`) → `202 Accepted` `{status: "queued"|"deduplicated"|"created", job_ids: [uuid], item_id: uuid|null, deduplicated: bool, detected_channel: "file"|"url"|"text"}`
18. `POST /api/v1/ingest/url` (JSON `{url, user_note?, collection_id?}`) → `202 Accepted` `{job_id, status, deduplicated, existing_item_id}`
19. `POST /api/v1/ingest/upload` (multipart `file`, optional `title`, `user_note`, `media_category`) → `202 Accepted` (or `200` on SHA-256 duplicate) `{job_id, item_id, status, deduplicated, near_duplicate_item_id}`
20. `POST /api/v1/ingest/text` (JSON `{text, title?, media_category?, user_note?}`) → `201 Created` `{item: ItemCard, job_id, deduplicated}`
21. `POST /api/v1/imports/export` (multipart `file`, optional form field `source=auto|instagram|reddit`, `pace_seconds?`) → `202 Accepted` `{source_detected, parsed_total, enqueued, duplicates_skipped, invalid_skipped, job_ids_sample: [uuid]}`
22. `GET /api/v1/jobs?status=&source_channel=&limit=50&offset=0` → `{counts_by_status: {queued, running, completed, failed, dead_letter, cancelled}, jobs: IngestJob[], watch_inbox: {dir, pending_files, processed_total, last_scan_at}}`
23. `POST /api/v1/jobs/{job_id}/retry` → `{job_id, status: "queued"}`
24. `POST /api/v1/jobs/{job_id}/cancel` → `{job_id, status: "cancelled"}`
25. `POST /api/v1/watch-inbox/scan` → `{scanned, enqueued, duplicates_skipped, ignored}`
26. `GET /api/v1/collections`, `POST /api/v1/collections`, `POST /api/v1/collections/{id}/items`, `GET /api/v1/tags`

### 3. PWA Share Target & Service Worker Contract (`M3 ↔ M2 ↔ M4`)
- `manifest.webmanifest` `share_target`:
  - `action: "/share-target"`, `method: "POST"`, `enctype: "multipart/form-data"`
  - `params: { title: "title", text: "text", url: "url", files: [{ name: "media", accept: ["image/*", "video/*", "audio/*", ".jpg", ".jpeg", ".png", ".webp", ".gif", ".mp4", ".webm", ".mp3", ".m4a", ".ogg", ".wav"] }] }`
- `src/sw.ts` intercepts `POST /share-target`, extracts FormData (`title`, `text`, `url`, `media`), forwards to `POST /api/v1/ingest/share` (or saves to IndexedDB `pending_shares` when offline), and responds with `303 See Other` to `/share-target?status=queued` (or `offline_queued` / `error`). Zero mandatory tagging!

### 4. Environment & Test DB Contract (`M1 ↔ M2 ↔ M4 ↔ E2E`)
- Real PostgreSQL 17 container: `pgvector/pgvector:pg17` exposed on `127.0.0.1:5432` (`POSTGRES_USER=mehfil`, `POSTGRES_PASSWORD=mehfil`, `POSTGRES_DB=mehfil`, plus `mehfil_test` DB for pytest isolation).
- Default offline/CI mode: `AI_PROVIDER=mock`, `DOWNLOADER_MODE=mock`, `STORAGE_BACKEND=local`.
