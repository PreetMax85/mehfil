# Mehfil

**Mehfil** is a private, self-hosted personal entertainment vault and mobile-first Android PWA for archiving, searching, playing, and instantly sharing memes, animated GIFs, Instagram Reels, Reddit posts, Hindi/Urdu shayaris, voice clips, and BGM tunes.

- **5-second hangout superpower**: Zero mandatory tagging, instant multi-script search (English, Hinglish phonetic variants, Devanagari, Urdu Nastaliq), offline Pocket Deck (IndexedDB + blobs), and 1-tap `navigator.share({ files })`.
- **PostgreSQL 17 engineering studio**: Zero ORM, pure SQL migrations (`001`–`005`), single-query 3-signal **Hybrid RRF** (`pgvector` HNSW + dual-config `STORED tsvector` + `IMMUTABLE normalize_hinglish` `pg_trgm` GIN), `BIT(64)` pHash near-duplicate detection, and a zero-Redis `FOR UPDATE SKIP LOCKED` + `LISTEN/NOTIFY` background queue. See [`docs/DATABASE_INTERNALS.md`](docs/DATABASE_INTERNALS.md).

---

## Quickstart (WSL2 / Linux + Docker Compose)

```bash
cp .env.example .env
mkdir -p data/media watch_inbox
docker compose up --build -d
```

Seed the vault with 34 curated multi-script demo items (zero external API keys required in default `mock` mode):

```bash
docker compose exec api python -m mehfil.cli seed-mock
```

Open **http://localhost:8080** in your browser. The 4 services are:
- `db`: `pgvector/pgvector:pg17` (PostgreSQL 17 with `vector`, `pg_trgm`, `pgcrypto`)
- `api`: FastAPI REST server (`/api/v1`, HTTP `206 Partial Content` Range streaming)
- `worker`: Pure-PostgreSQL `SKIP LOCKED` + `LISTEN/NOTIFY` ingestion & AI enrichment worker
- `frontend`: Nginx serving the built React PWA + same-origin `/api/` reverse proxy preserving byte-range headers

### Local Development (without rebuilding containers)

```bash
python3 -m venv .venv
.venv/bin/pip install -e "backend[dev]"
docker compose up -d db
.venv/bin/python -m mehfil.db.migrate
.venv/bin/python -m mehfil.cli seed-mock

# Terminal 1: API
.venv/bin/uvicorn mehfil.api.app:app --reload --port 8000

# Terminal 2: Worker
.venv/bin/python -m mehfil.cli run-worker

# Terminal 3: Frontend PWA
cd frontend && npm ci && npm run dev
```

---

## Android Setup: Syncthing Folder Sync → `watch_inbox`

Mehfil watches `./watch_inbox` (mounted at `/watch_inbox` inside `api` and `worker`) and automatically skips Syncthing temp files (`.syncthing.*.tmp`, `~syncthing~*`), enforces write-stability debouncing, and deduplicates via SHA-256.

1. Install **Syncthing** on Windows/WSL2 (or inside WSL2) and **Syncthing-Fork** on Android.
2. On Android, create a folder (e.g. `Mehfil Drop` / `WhatsApp Memes`) and set **Folder Type → Send Only**.
3. Pair your laptop/WSL2 device ID and share the folder, mapping its local path to this repo's `./watch_inbox` directory.
4. Any meme, GIF, video, or audio dropped into that phone folder is automatically archived, pHash-checked, AI-enriched, and indexed within seconds.

---

## Android Setup: Tailscale HTTPS (`tailscale serve`) for PWA & Share Sheet

Android Chrome requires **HTTPS** to install Mehfil as a standalone PWA and register its **Web Share Target v2** (`POST /share-target`) inside the Android Share Sheet.

1. Install and sign in to **Tailscale** on both your WSL2/Linux host and Android phone.
2. Enable **MagicDNS** and **HTTPS Certificates** in your Tailscale admin console.
3. Expose Mehfil's Nginx frontend over private Tailscale HTTPS:
   ```bash
   tailscale serve --bg http://127.0.0.1:8080
   ```
4. Check your private HTTPS URL with `tailscale serve status` (e.g. `https://<machine>.<tailnet>.ts.net`).
5. Open that HTTPS URL in Chrome on Android → tap **Menu → Install app** (or **Add to Home screen**).
6. Mehfil now appears directly in your Android **Share Sheet** from Instagram, Reddit, WhatsApp, and Gallery — share with **zero mandatory tagging**!

---

## Official Export Backlog Importer (Instagram & Reddit)

Import years of saved/liked posts safely with Meta Latin-1/UTF-8 mojibake repair, Reddit `direction=down` filtering, canonical URL deduplication, and gentle staggered pacing:

- **Web UI**: Open **Import & Queue → Instagram JSON & Reddit CSV Backlog** and upload `saved_posts.json`, `liked_posts.json`, `saved_posts.csv`, `upvoted_posts.csv`, or the `.zip` archive.
- **CLI**:
  ```bash
  docker compose exec api python -m mehfil.cli import-export /watch_inbox/saved_posts.json --source auto --pace-seconds 15
  ```

---

## Optional Live Integrations (`.env`)

| Feature | Variables | Default Behavior When Unset |
|---------|-----------|-----------------------------|
| Live AI (Gemini Flash + `gemini-embedding-2`) | `AI_PROVIDER=gemini`, `GEMINI_API_KEY=...` | Deterministic multi-script `mock` provider |
| Live Media Downloads (`yt-dlp` + `cookies.txt`) | `DOWNLOADER_MODE=ytdlp`, `YTDLP_COOKIES_PATH=...` | Valid local `mock` assets (zero network) |
| Giphy Discover Similar | `GIPHY_API_KEY=...` | Silent fallback to internal `pgvector` matches |
| Telegram Capture Bot | `TELEGRAM_BOT_TOKEN=...`, `TELEGRAM_ALLOWED_USER_IDS=...` | Completely disabled |
| Cloudflare R2 / S3 Storage | `STORAGE_BACKEND=r2`, `S3_*` | Local atomic disk storage (`./data/media`) |

---

## Verification & Benchmarks

```bash
# Backend unit + PG17 integration tests
.venv/bin/pytest backend/tests -v

# Opaque-box E2E suite (Tiers 1–4)
TEST_DATABASE_URL="postgresql://mehfil:mehfil@127.0.0.1:5432/mehfil_test" \
  .venv/bin/pytest tests_e2e -v

# Hybrid search ranking benchmark & EXPLAIN plans
.venv/bin/python backend/benchmarks/run_search_benchmark.py

# Frontend TypeScript, Vitest & PWA build verification
cd frontend && npx tsc --noEmit && npm test -- --run && npm run build && node scripts/verify-pwa-build.mjs
```
