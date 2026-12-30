# Mehfil — Autonomous Engineering Handoff & Vision Guide

> **Checkpoint Status**: ~50% complete — hardest database core (**M1**) and mobile-first Android PWA (**M3**) are built and verified (**93/93 passing tests**), plus a **43-test opaque-box E2E suite** is authored. Ready to resume straight at **M2 → M4 → M5** with zero re-planning.

---

## 1. The Vision & North Star

Mehfil is not a CRUD bookmark app with a vector column bolted on. It fuses two disciplines into one cohesive, personal masterpiece:

### The 5-Second Social Superpower
You are sitting with friends, a moment lands, and you have **five seconds** to drop the exact meme, animated GIF, Instagram Reel, Reddit clip, Hindi/Urdu shayari, voice clip, or BGM tune straight into WhatsApp or Instagram DMs.
- **Zero-friction capture**: Android Web Share Target v2 (`POST /share-target`), Syncthing-synced `watch_inbox`, official Instagram JSON & Reddit CSV/ZIP backlog importers, direct PWA upload, and an optional Telegram bot — **zero mandatory tagging**.
- **Instant multi-script retrieval**: English memes, Devanagari (`इंतज़ार`), Urdu Nastaliq (`انتظار`), and phonetic Hinglish (`pyaar` / `pyar`, `shayari` / `shairi`, `intezaar` / `intezar`) all resolve together with typo tolerance and semantic vibe recall.
- **Offline hangout resilience**: The **Pocket Deck** caches pinned favorite metadata *and* actual media `Blob`s inside IndexedDB (`mehfil_pocket_v1`) with a client-side `normalize_hinglish` mirror so search, inline playback, and 1-tap `navigator.share({ files })` work even with zero bars.

### The Living PostgreSQL 17 Engineering Studio
Every architectural choice is intentionally transparent and educational:
- **Zero ORM**: Pure numbered SQL migrations (`001`–`005`) and raw async `psycopg3` (`psycopg[binary,pool]`) queries.
- **Three-signal Hybrid RRF in one SQL round-trip**: `pgvector` HNSW cosine similarity + dual-config (`english` + `simple`) `GENERATED STORED tsvector` with `A`/`B`/`C` weights + custom `IMMUTABLE normalize_hinglish` `pg_trgm` GIN (`word_similarity` / `<%`), fused via **Reciprocal Rank Fusion** returning per-signal ranks and `sql_latency_ms`.
- **Zero-Redis background job queue**: Pure PostgreSQL transactional queue using `FOR UPDATE SKIP LOCKED`, exponential & per-domain rate-limit backoff, stale-lock recovery, `dead_letter` handling, and dedicated `autocommit=True` `LISTEN/NOTIFY` wakeup.
- **Glass-box UI**: The toggleable **DB X-Ray Inspector** (OFF by default) exposes live `sql_latency_ms`, normalized Hinglish query, RRF weights, and per-card rank breakdowns right inside the phone UI.

---

## 2. Verified Checkpoint (What Is Already Built & Locked)

> **Important**: `PROJECT.md` and `TEST_INFRA.md` contain the locked 31-feature inventory, `/api/v1` REST contracts, DTOs, filter chip mappings, and DB/PWA contracts. **Do NOT re-survey or redesign settled contracts.**

### M1 — PostgreSQL 17 Database Core (Built & 53/53 Verified)
- **Delivered files**:
  - `.gitignore` (excludes `.agents/`, `.env`, `.venv/`, `node_modules/`, `frontend/dist/`, `data/`, `watch_inbox/`)
  - `backend/pyproject.toml`
  - `backend/migrations/001_extensions.sql` .. `005_ingest_queue.sql`
  - `backend/mehfil/__init__.py`, `backend/mehfil/config.py`
  - `backend/mehfil/db/{__init__,pool,migrate,repositories,search,queue}.py`
  - `backend/tests/{conftest,test_migrations,test_dedup_phash,test_hinglish_search,test_hybrid_rrf,test_queue_skip_locked}.py`
  - `docs/DATABASE_INTERNALS.md`
- **Verified**: **53/53 pytest integration tests passing** (zero warnings) against real `pgvector/pgvector:pg17` (PostgreSQL `17.12`, `pgvector 1.0.0`, `pg_trgm 1.6`, `pgcrypto 1.3`).
- **Key PG17 / `psycopg3` discoveries already baked in**:
  1. **Devanagari Nukta (`U+093C`) vs glibc `[[:punct:]]`**: Replaced POSIX `[[:punct:]]` in `002_functions.sql` with explicit ASCII/Devanagari/Urdu punctuation ranges so combining marks survive intact (`इंतज़ार` is no longer split).
  2. **`psycopg3` `%` escaping**: Escaped `pg_trgm` `%>` as `%%>` in `backend/mehfil/db/search.py` so PG17 uses GIN Strategy 9 on `idx_items_hinglish_trgm`.
  3. **Warning-free CLI**: Lazy `__getattr__` exports in `backend/mehfil/db/__init__.py` avoid `runpy`'s `RuntimeWarning` when running `python -m mehfil.db.migrate`.
- **Audit note**: M1's independent code review/audit was interrupted by quota. Re-run `pytest backend/tests -v` in Step 0 and include M1 in the M5 critic audit.

### M3 — Android Mobile-First PWA (Built, Verified, Reviewed `APPROVE` & Audited `CLEAN`)
- **Delivered files**: Complete `frontend/` (`React 19`, `Vite 8`, `TypeScript strict`, `Tailwind v4`, `vite-plugin-pwa` `injectManifest`, `idb` v8).
  - Warm Obsidian (`#0E0D0C`) dark theme, `color-scheme: dark`, 3 genuine CRC-verified RGBA PNG icons (`192x192`, `512x512`, `512x512 maskable`) + `favicon.svg`.
  - `src/sw.ts` + `src/lib/shareTargetHandler.ts`: Android Web Share Target v2 (`POST /share-target` `multipart/form-data` → `303 See Other`), URL-in-`text` quirk handling, offline `pending_shares` queue, excludes HTTP `206` Range media from SW cache.
  - `src/lib/pocketDeckDb.ts` + `src/lib/hinglishLocal.ts` + `src/context/OfflineContext.tsx`: IndexedDB `mehfil_pocket_v1` storing pinned metadata + blobs, client-side `normalize_hinglish` + trigram similarity mirror, `ObjectURL` cleanup, storage usage meter, mutex-guarded `flushPendingShares()`.
  - `src/lib/share.ts`: 1-tap `navigator.share({ files })` (IDB 0ms fast path, 48 MB cap guard, no `url` alongside `files`, `AbortError` handling, desktop download/clipboard fallback).
  - UI components: `Header`, `SearchBar` (150ms debounce + `AbortController` + 7 filter chips), `XRayQueryBanner`, `MediaCard` + `MediaPlaybackContext` (single-active playback, GIF `IntersectionObserver` threshold `0.4`), `ShayariBlock` (RTL `Noto Nastaliq Urdu` `line-height: 2.15` & Devanagari `line-height: 1.75`, 1-tap Copy + `role="status"` live toast), native `<dialog>` `MoreLikeThisDrawer` (Vault `pgvector` + optional Giphy fallback), `PocketDeckView`, `ImportQueueView` (Quick Capture, Watch Inbox Scan, Export Backlog Importer, live 3s Queue), `ShareTargetView`.
- **Verified**:
  - `npx tsc --noEmit` → exit `0`
  - `npm test -- --run` → **11/11 test files, 40/40 tests passed**
  - `npm run build` + `node scripts/verify-pwa-build.mjs` → **PASSED** (`dist/manifest.webmanifest`, `dist/sw.js` with 14 precached entries)
  - Forensic audit (`m3_auditor_1`): **CLEAN** (zero `any`/`@ts-ignore`, zero mocks/stubs, zero skips).
  - `frontend/Dockerfile` and `frontend/nginx.conf` were intentionally left untouched for **M4**.

### E2E Testing Track — 43 Opaque-Box Tests Written (`tests_e2e/`)
- **Delivered files**: `TEST_INFRA.md`, `tests_e2e/{conftest,test_tier1_features,test_tier2_boundaries,test_tier3_cross_feature,test_tier4_scenarios}.py`.
- **Coverage**: `21` Tier 1 + `10` Tier 2 + `7` Tier 3 + `5` Tier 4 = **43 tests**, zero non-stdlib top-level imports, zero skips, single-loop `asyncio.Runner()` ASGI/live-server harness.

---

## 3. Preserved Forensic & Adversarial Findings

Apply these exact, already-diagnosed fixes (no re-investigation needed):

### A. 5 Exact Fixes for `tests_e2e/` (Apply Before Running E2E)
Caught by `e2e_auditor_1` and `e2e_challenger_1` right before quota hit:
1. **Corrupt animated GIF LZW encoder (`tests_e2e/conftest.py:309`)**:
   - In `_lzw_encode_gif_min2`, change `if since_clear >= 3:` → `if since_clear >= 2:`. (At 3, standard GIF89a decoders increment code size from 3 to 4 bits before reading `Clear(4)`, crashing Pillow with `OSError: broken data stream`.)
2. **64 KB OS pipe deadlock, orphan leak & `only_due` SQL (`tests_e2e/conftest.py:1228-1292` and `1158-1204`)**:
   - In `drain_worker()`, replace `stdout=subprocess.PIPE, stderr=subprocess.PIPE` with `tempfile.TemporaryFile(mode="w+")` handles (`seek(0)` + `read()` on failure/timeout, close in `finally:`).
   - Move the `subprocess.Popen(...)` spawn loop inside `try:` so a partial spawn failure never leaks earlier worker processes.
   - Fail fast if all workers exit (`all(p.poll() is not None for p in procs)`) with `rc == 0` while jobs remain pending.
   - In `only_due=True`, count `'running'` jobs regardless of `schedule_col` (`(status::text = 'running' OR "{schedule_col}" IS NULL OR "{schedule_col}" <= NOW())`) and honor `only_due=True` even when `job_ids` is passed.
3. **DB safety guard `?dbname=` bypass (`tests_e2e/conftest.py:754-770, 902-919`)**:
   - Parse `?dbname=` query params (or use `psycopg.conninfo.conninfo_to_dict`), enforce `re.fullmatch(r"[A-Za-z0-9_]+", db_name)` with a non-empty prefix before `_test`, and execute `SELECT current_database()` inside `_truncate_user_tables` to verify the connected DB ends with `_test` before running `TRUNCATE` (unless `E2E_ALLOW_NON_TEST_DB=1`).
4. **Harness partial-start leak & `ContractValidators` gaps (`tests_e2e/conftest.py:951-1025`)**:
   - Clean up lifespan/pool/runner if `_async_start()` fails partway through; avoid exiting `AsyncExitStack` in a different `asyncio.Task` than it was entered in.
   - Reject `bool` where `int`/`float` is expected (`isinstance(v, bool)` check), tighten string/element type checks, ensure `total >= len(results)`, and add `assert_health_response`.
5. **Tighten assertions (`tests_e2e/test_tier3_cross_feature.py:219` & `tests_e2e/test_tier1_features.py:923`)**:
   - Replace the tautological priority check at `test_tier3_cross_feature.py:219` with `assert live_prio < min(backlog_prios)` (strict directional urgency).
   - At `test_tier1_features.py:923`, assert `"इंतज़ार" in combined_text` directly instead of `or "intezaar" in combined_text.lower()`.

### B. 4 Non-Blocking M3 UX Hardening Items (Apply in M5)
Caught by `m3_reviewer_1`:
1. **`frontend/src/App.tsx`**: Wrap `runOfflineSearch()` in `try/catch/finally` so `isSearching` cannot stick `true` if IndexedDB is blocked/unavailable.
2. **`frontend/src/components/ImportQueueView.tsx`**: Pass an `AbortSignal` into `loadJobs` (prevents out-of-order filter races), reset file `<input>` refs after upload so the same file can be re-selected, and optionally display future `job.run_after`.
3. **`frontend/src/App.tsx`**: When unpinning an item pinned solely via `/pin-offline` (`is_favorite=false, is_pinned_offline=true`), call `togglePinOffline(item.id, false)`; keep `MoreLikeThisDrawer` local favorite state synced when toggled inside the drawer.
4. **`frontend/src/sw.ts`**: Move the `POST /share-target` `fetch` listener registration above `precacheAndRoute(self.__WB_MANIFEST)` so code order matches the comment literally.

---

## 4. Execution Playbook for the Next Session

> **Skip Phase 0 survey.** Everything is scoped and locked in `PROJECT.md` and `TEST_INFRA.md`.

### Step 0 — Bootstrap & Sanity Check (~5 min)
1. Spin up real PostgreSQL 17:
   ```bash
   docker run -d --name mehfil-pg17 \
     -e POSTGRES_USER=mehfil -e POSTGRES_PASSWORD=mehfil -e POSTGRES_DB=mehfil \
     -p 127.0.0.1:5432:5432 pgvector/pgvector:pg17
   docker exec mehfil-pg17 psql -U mehfil -d mehfil -c "CREATE DATABASE mehfil_test;"
   ```
2. Set up Python venv & verify M1:
   ```bash
   python3 -m venv .venv && .venv/bin/pip install -e "backend[dev]"
   .venv/bin/python -m mehfil.db.migrate --dsn postgresql://mehfil:mehfil@127.0.0.1:5432/mehfil
   .venv/bin/python -m mehfil.db.migrate --dsn postgresql://mehfil:mehfil@127.0.0.1:5432/mehfil_test
   .venv/bin/pytest backend/tests -v   # expect 53/53 passed
   ```
3. Verify M3 baseline (optional quick check or run in M5):
   ```bash
   (cd frontend && npm ci && npx tsc --noEmit && npm test -- --run && npm run build && node scripts/verify-pwa-build.mjs)
   ```
4. Apply the **5 `tests_e2e/` fixes** from Section 3A.

### M2 — Storage, AI Enrichment, Ingestion Pipeline, Worker & FastAPI (`/api/v1`)
Implement all modules defined in `PROJECT.md`:
- `backend/mehfil/storage/`: `base.py` (`BlobStorage` protocol), `local.py` (atomic writes, path-traversal guard, HTTP range reads), `s3.py` (S3/Cloudflare R2 compatible), `factory.py`.
- `backend/mehfil/ai/`: `schemas.py` (strict Pydantic v2 `AIEnrichmentSchema`), `base.py`, `gemini.py` (Gemini Flash structured JSON + `gemini-embedding-2` 768-dim, **NO `task_type`**), `fixtures.py` (**>=30 curated multi-script fixtures**: English memes, Reddit GIFs, Hindi/Urdu shayaris in Devanagari, Nastaliq & Hinglish, Reels, voice clips, BGM tunes), `mock.py` (deterministic semantic-axis + Hinglish n-gram 768-dim embedder & enricher), `discover.py` (optional Giphy API with `q <= 50` clamp + clean `internal_pgvector` fallback), `factory.py`.
- `backend/mehfil/ingestion/`: `url_utils.py` (messy Android share URL extraction, tracking param stripping), `media_processor.py` (SHA-256, 64-bit `imagehash.phash`, `ffmpeg`/`ffprobe` thumbnails/keyframes/audio/faststart), `downloader.py` (`yt-dlp` + direct URL, optional `cookies.txt`, per-domain throttling + `DOWNLOADER_MODE=mock`), `watch_inbox.py` (Syncthing temp exclusion, stability debounce, SHA-256 dedup), `export_importers.py` (Instagram JSON `saved_posts.json`/`liked_posts.json` with Meta Latin-1/UTF-8 mojibake fix + Reddit CSV `saved_posts.csv`/`upvoted_posts.csv` excluding `direction=down` + ZIP, gentle staggered pacing), `telegram_bot.py` (optional, enabled only when `TELEGRAM_BOT_TOKEN` set).
- `backend/mehfil/worker/`: `handlers.py` (download/extract → dedup → pHash → AI enrich → embed → persist), `runner.py` (`LISTEN/NOTIFY` wakeup + `FOR UPDATE SKIP LOCKED` + `watch_inbox` + optional Telegram + stale-lock reaper).
- `backend/mehfil/api/`: `app.py`, `schemas.py`, `routes_{health,search,items,ingest,jobs,media,collections}.py` honoring **every** `/api/v1` contract in `PROJECT.md` (including HTTP `206 Partial Content` Range streaming on `/api/v1/media/{media_id}`).
- `backend/mehfil/cli.py`: `migrate`, `seed-mock`, `import-export`, `run-worker`, `watch-scan`.
- **Tests**: `backend/tests/{test_storage,test_ai_mock,test_watch_inbox,test_export_importers,test_worker_pipeline,test_api_endpoints}.py` — 100% passing against real PG17.

### M4 — Docker Compose Packaging, `.env.example` & `README.md`
- `backend/Dockerfile`
- `frontend/Dockerfile`
- `frontend/nginx.conf` (SPA fallback + `/api/` reverse proxy preserving HTTP `206` Range headers)
- `docker-compose.yml` (4 services: `db` using `pgvector/pgvector:pg17`, `api`, `worker`, `frontend`)
- `.env.example`
- `README.md` (local WSL2 startup, Syncthing Android folder sync to `watch_inbox`, Tailscale HTTPS via `tailscale serve` for Android PWA install + Share Sheet)
- Verify `docker compose config` passes cleanly.

### M5 — Critic Benchmarks, UX Audit, E2E Pass & Final Ship
1. **Search ranking benchmark & empirical tuning**:
   - Create `backend/benchmarks/run_search_benchmark.py` and `backend/benchmarks/golden_queries.json` (24 queries across 4 strata: Hinglish spelling variants, fat-finger typos, vibe-only semantic queries, Devanagari/Nastaliq/Roman cross-script queries).
   - Measure precision/recall/MRR against real PG17, empirically tune RRF weights and/or `normalize_hinglish` rules, lock winning defaults into code/config, and append real `EXPLAIN (ANALYZE, BUFFERS)` plans + before/after benchmark tables to `docs/DATABASE_INTERNALS.md`.
2. **UX ergonomics & anti-clutter audit**:
   - Apply the 4 M3 hardening items from Section 3B and audit the 5-second Android flow (`<=3` taps: search → play → share/copy).
3. **Full verification gate**:
   - 100% passing `pytest backend/tests -v` (M1 + M2)
   - 100% passing `pytest tests_e2e -v` (all 43 tests across Tiers 1–4)
   - Clean `frontend/`: `npx tsc --noEmit`, `npm test -- --run`, `npm run build`, `node scripts/verify-pwa-build.mjs`
   - Clean `docker compose config` (plus container smoke check if Docker daemon permits)
   - Independent M1/M2/M4/M5 code review
4. **Ship**: Commit cleanly and `git push origin main` with a concise final handoff summary.

---

## 5. Post-v1 Vision (Future Horizon — Out of Scope for v1 Ship)

> Do **NOT** build these during v1 — keep v1 razor-sharp and shipped first.

1. **WhatsApp Chat Export Miner**: Parse exported `.txt` + media folders from group chats to auto-archive legendary inside jokes, reaction stickers, and late-night shayari threads.
2. **Acoustic & Beat-Similarity Clustering**: Extract audio fingerprints/embeddings so humming a riff or searching "dhol drop meme" surfaces matching BGM tunes and dialogue clips.
3. **Dynamic "Mehfil Mood Decks"**: Auto-curated smart collections (*Late Night Shayari*, *Roast Arsenal*, *Friday Pre-Game*) driven by saved SQL filter views and share frequency.
4. **Android Home Screen Widget & Quick Settings Tile**: One-tap instant search bar or voice-clip capture straight from the launcher without opening the full PWA.
