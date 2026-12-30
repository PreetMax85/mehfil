# Mehfil — Cross-Model Architecture, Product & Decision Audit Brief

> **How to use this document:** Drop this file (along with the repository or relevant diffs) into any other AI model (Claude, GPT, Gemini, o-series, etc.) and ask it to audit Mehfil for blind spots, security bugs, over-engineering, UX friction, and better alternatives. Every major decision, its rationale, the user's exact prompts and requirements, and the known weak spots are written down transparently so an outside reviewer can challenge assumptions rather than rubber-stamp them.

---

## Suggested Audit Prompt for Other Models

```text
You are doing a skeptical, first-principles audit of Mehfil (a personal self-hosted
Indian entertainment vault for WhatsApp sharing: memes, GIFs, video memes, shayaris,
trending Reels/BGM). Read docs/REVIEW_BRIEF.md and inspect the referenced code.
Challenge every major decision:
1. Where does the current design fail the user's actual WhatsApp search-and-send workflow?
2. Are there security, privacy, SSRF, CORS, Docker, or data-loss bugs?
3. Is anything over-engineered or fragile in live mode (Gemini, yt-dlp, Reddit JSON, Syncthing, Android PWA/IndexedDB)?
4. What concrete, minimal changes give the biggest daily friction reduction?
Be direct and rank findings by real-world impact. Do not suggest enterprise bloat.
```

---

## 1. User Profile, Core Problem & Prompt-by-Prompt Analysis

### Communication Style & Engineering Values
- **Direct, pragmatic, anti-bloat:** The user explicitly dislikes filler and over-engineering (*"i don't want slop here, and i actually want this to be minimal, not over-engineered"*).
- **Wants leverage & daily friction removal:** Wants one tight tool that solves real everyday annoyance with smart features that pay for themselves immediately—not sprawling dashboards or enterprise abstractions.
- **Skeptical of "free" cloud trade-offs & setup friction:** Immediately asked *"If something is free, we are the product"* about Oracle Cloud Always Free and deliberately deferred cloud VM setup until after validating the app locally/offline.
- **Values second opinions / rigorous review:** Explicitly asked for this brief so independent models can find mistakes in our decisions and assumptions.

### Prompt-by-Prompt Breakdown & Derived Requirements

| # | Summary of User Prompt | Derived Product / Technical Requirement |
|---|---|---|
| **1** | Fresh-eyes architectural, security, and UX review of `PreetMax85/mehfil` at `694809d` covering daily ergonomics, live mode (`gemini`, `ytdlp`, Syncthing, Android Share Target), DB/test hygiene (`list_jobs` flake, redundant trgm index, `hnsw.ef_search = 80`), and Tailscale self-hosting security. | Prioritize real correctness, live-mode readiness, deterministic tests, and personal Tailscale security without speculative refactors. |
| **2** | *"woah woah woah, so you actually found a lot of fixes haha. I agree, i don't want slop here, and i actually want this to be minimal, not over-engineered... proceed ahead."* | Fix the high-impact issues directly, polish daily UX, skip enterprise fluff, keep the codebase lean. |
| **3** | Explained the **true core problem**: in a WhatsApp chat, when a meme/video meme/shayari/trending Insta Reel/BGM pops into their head, WhatsApp GIFs/keyboard search fail to return the exact one. Currently forced to Google → Images → download → convert to sticker → send; and has *zero* good way to search & play video memes, voice/video reactions, shayaris, or trending Insta BGM audio. | **Speed from thought → WhatsApp send is the #1 metric.** Exact personal recall (Hinglish/Devanagari/Urdu/mood/dialogue) beats giant generic GIF search engines. Video clips, GIFs, images, shayaris, and BGM audio must all be searchable and 1-tap shareable/playable. |
| **4** | Asked two key questions before installing on phone: (a) Mehfil searches only their own stash—can a **weekly job** check trending memes / Insta BGM / Reels? (b) If the host laptop is off, can everything run **on the phone** using the phone's own DB/server? | Two gaps identified: **Discovery** (discovering fresh weekly trends without manually hunting) and **Availability** (searching/sharing when the laptop is asleep/off). |
| **5** | Asked about **Oracle Cloud Always Free VM** costs, "are we the product" incentive, India latency, and community complaints. Chose to **stash Oracle Cloud for later**, build **Option C (Laptop + Smarter Offline Cache)** now, add a **Weekly Trending Drop** feature, and write a **cross-model review brief** analyzing all prompts, requirements, and decisions. | Implement Option C + Weekly Trending Drop now; keep deployment laptop-only via Tailscale; stash OCI research; produce this brutally honest audit doc. |

---

## 2. System Architecture & File Map

- **Database:** PostgreSQL 17 + `pgvector` (HNSW cosine index on 768-dim `gemini-embedding-2` vectors) + `pg_trgm` (fuzzy Hinglish trigram on stored `normalized_hinglish`) + FTS `tsvector`. Single-query Reciprocal Rank Fusion (RRF) merges semantic + FTS + trigram candidates.
  - Pure SQL checksum-enforced migrations: `backend/migrations/001`–`008`.
  - Search & RRF config: `backend/mehfil/config.py`, `backend/mehfil/db/search.py`.
- **Backend API:** FastAPI (`backend/mehfil/api/app.py`) with routers for health, search, items, ingest, jobs, media (byte-range streaming), collections, and weekly trending drops (`routes_trending.py`).
- **Zero-Redis Worker:** `backend/mehfil/worker/runner.py` + `backend/mehfil/db/queue.py` using `FOR UPDATE SKIP LOCKED`, `LISTEN/NOTIFY` wakeup, per-domain rate throttling (`domain_throttle`), stale-lock reaper, Syncthing `watch_inbox` poll loop, optional Telegram bot adapter, and weekly trending staleness loop (`_trending_loop`).
- **Ingestion & AI:**
  - `backend/mehfil/ai/gemini.py`: Gemini Flash metadata/OCR/transcript/transliteration enrichment + `gemini-embedding-2` multimodal embeddings (`mock` provider for zero-cost tests/dev).
  - `backend/mehfil/ingestion/downloader.py`: `yt-dlp` DASH merge + Reddit JSON / `og:image` fallback + direct media HTTP download (`mock` mode for tests/dev).
  - `backend/mehfil/ingestion/trending.py`: Weekly Trending Drop collector (mock fixtures in mock mode; Reddit top-of-week JSON + optional Giphy Trending in live mode).
  - `backend/mehfil/ingestion/watch_inbox.py`: Syncthing folder scanner with conflict exclusion & stat cache.
  - `backend/mehfil/ingestion/url_utils.py`: URL extraction, tracking-param stripping, canonicalization, and SSRF guard.
- **Frontend PWA:** React + Vite + TypeScript + Tailwind (`frontend/src/`), Service Worker (`sw.ts`) for Android Web Share Target, IndexedDB (`mehfil_pocket_v1` v2 in `frontend/src/lib/pocketDeckDb.ts`), native Web Share API (`frontend/src/lib/share.ts`).
- **Exposure:** `docker-compose.yml` binds `frontend` strictly to `127.0.0.1:8080:80` and expects private HTTPS via `tailscale serve --bg http://127.0.0.1:8080`.

---

## 3. Major Design Decisions & Rationale

### A. Database & Search Hygiene
1. **Stored `normalized_hinglish` + dropping redundant `idx_items_hinglish_trgm`** (`006`, `007`):
   - *Why:* Keeping two trigram indexes doubled write amplification and disk overhead for zero recall gain once queries and rows both normalize through the same stored column.
2. **Deterministic queue ordering via `ingest_jobs.seq BIGINT GENERATED ALWAYS AS IDENTITY`** (`007`):
   - *Why:* `ORDER BY created_at DESC, id ASC` broke ties using random UUIDv4s, flaking `test_scenario_3_backlog_migration_with_live_share_interruption`. `seq DESC` gives strictly deterministic LIFO tie-breaking.
3. **Aligned `search_candidate_limit = 80` with `hnsw.ef_search = 80`**:
   - *Why:* Asking for 100 candidates out of an HNSW graph with `ef_search = 80` adds dead SQL overhead; matching them eliminates mismatch without tuning regressions.
4. **Search embedding timeout (5s) → graceful FTS + trigram fallback** (`routes_search.py`):
   - *Why:* If Gemini has a latency spike or hits 429, live search still returns fast Hinglish lexical/fuzzy matches instead of throwing HTTP 500 while the user waits inside a WhatsApp chat.

### B. Security (Single-User Tailscale Model)
1. **Bind `frontend` to `127.0.0.1:8080` — NO custom user/password auth system**:
   - *Why:* Tailscale Serve already enforces device identity + WireGuard encryption + valid HTTPS cert (required for Android PWA & Web Share Target). Adding JWT/login screens for a single user would add complexity and daily friction for little marginal safety inside a private tailnet.
   - *Challenge this:* If the user ever puts Mehfil on a public IP or shares it with a friend, there is **zero application-level auth**.
2. **Tightened CORS (`allow_credentials=False`, explicit methods) & Nginx hardening** (`server_tokens off`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`, cold-launch `POST /share-target` `405 =303` fallback).
3. **Blocked active content (`.svg`, `.html`, `image/svg+xml`) + media sandbox CSP** (`default-src 'none'; img-src 'self'; media-src 'self'`):
   - *Why:* Prevents stored XSS if an uploaded/downloaded file masquerades as an image.
4. **Streaming upload cap (413) & 50 MB ZIP decompressed cap** (`_read_upload_bounded()`):
   - *Why:* Prevents OOM kills from oversized uploads or zip bombs.
5. **SSRF guard `assert_safe_public_url()`** (`url_utils.py`):
   - *Why:* Blocks `localhost`, `.local`, `.internal`, RFC1918 private IPs, link-local, loopback, IPv4-mapped IPv6, and Tailscale CGNAT (`100.64.0.0/10`) before outbound `downloader`/`trending` requests.
   - *Challenge this:* Check for DNS rebinding (TOCTOU between `socket.getaddrinfo` check and `httpx`/`yt-dlp` connection) and redirect target re-validation!
6. **Fail-closed Telegram allowlist**: Empty `TELEGRAM_ALLOWED_USER_IDS` denies all bot messages rather than defaulting to open access.

### C. Live Ingestion Readiness
1. **Gemini inline 14 MB cap + Files API upload/cleanup + GIF→PNG first-frame conversion + 60s timeout (`HttpOptions(timeout=60_000)`) + `429`/`RESOURCE_EXHAUSTED` → `RateLimitError`**.
2. **Video (>80s) and audio (>180s) embedding duration guards** in `worker/handlers.py`: avoids blowing token/timeout budgets on accidental long downloads while still storing the item with text/metadata enrichment.
3. **`yt-dlp` DASH merge (`bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/bv*+ba/b`) + `merge_output_format: mp4` + Reddit image-post (`og:image` / JSON) fallback + direct HTTP media download**.
4. **Syncthing `watch_inbox` `.sync-conflict-*` exclusion, symlink/confinement checks, and `(mtime_ns, size) -> sha256` stat cache**: avoids re-hashing unchanged files every 5 seconds and prevents ingesting half-synced conflict copies.

### D. Option C: Two-Tier Offline Vault (Laptop-Off Mode)
- *Why NOT run Postgres + FastAPI + yt-dlp directly on the phone (Option B)?* Android aggressively kills Termux background daemons, `pgvector` compilation/RAM on ARM phones is painful, and `yt-dlp` + Gemini ingestion drains battery and eats mobile storage.
- *Why Option C right now?* Zero cloud setup cost, zero ongoing server maintenance, and covers ~80–90% of real laptop-off WhatsApp moments:
  - **Tier 1 (`items` store — Pocket Deck):** Starred/pinned favorites keep **full offline blobs** (including heavy videos and audio) for 0ms playback & WhatsApp sharing.
  - **Tier 2 (`vault_cache` store — Laptop-Off Sync, IndexedDB v2):** One tap (`Sync Vault (Laptop-Off)`) indexes up to **500 vault items** (metadata, Hinglish/Devanagari/Urdu text, tags, shayaris) and auto-caches **lightweight memes/images/GIFs ≤ 2 MB** plus **video thumbnails only** (`blob: null, thumb_blob: Blob`) up to a **150 MB total IndexedDB budget**.
  - **UX guard:** Uncached heavy videos/audio show `"Host offline · Star to cache"` instead of a broken player. Offline search (`searchOfflineVault`) queries the deduplicated union of both stores. `clearPocketDeck()` wipes `items`, `vault_cache`, and `media_blobs` while strictly preserving `pending_shares` (shares captured while the laptop is off flush automatically on reconnect).

### E. Weekly Trending Drop (Discovery Without Polluting the Vault)
- *Why a staging inbox (`trending_drops`) instead of auto-inserting into `items`?* Auto-ingesting trends fills a personal meme stash with unfunny clutter, ruining the exact-recall signal the user wants. Every item waits for a 1-tap **Keep** (enqueues `url_ingest`) or **Skip** (`dismissed`).
- *Why Reddit top-of-week JSON (`IndianMemeTemplates`, `indiamemes`, `DesiVideoMemes`, `bollywoodmemes`, `memes`) + optional Giphy Trending instead of Instagram scraping?* Automated Instagram scraping with personal session cookies risks account checkpoints/bans and breaks constantly. Reddit public top-of-week JSON + Giphy API are low-risk, no-login discovery feeds, while Instagram Reels the user personally likes still flow in cleanly via Android Web Share Target.
- *Why keep the 3-tab mobile bottom nav?* Rather than adding a 4th tab ("Trending"), Weekly Trending Drop lives as a clean card inside **Import & Queue**, with a subtle dismissible 1-line pill on the Vault tab when pending drops exist.
- *Note on `source_channel`:* Kept drops enqueue with `source_channel='manual_url'` (with `user_note="Weekly drop (<source_label>)"`) to avoid breaking the existing `source_channel` CHECK constraint across `003`/`005` and E2E contract tests.

### F. Daily UX Polish (Turn 2)
- Non-sticky filter/sort/spaces chrome on scroll, Vault "Load more" pagination, 2-tap item delete, `"Relevant"` sort label while searching, synchronous focus for mobile keyboard, unique `useId()` playback keys (`playerKey` consistently applied), `canCancel = queued | failed`, Shayari↔URL smart clipboard paste switch, pending shares banner in Queue, offline/Back-stack/Giphy empty state handling in `MoreLikeThisDrawer`, 2-tap Clear Cache confirm, video `thumb_blob` fix, and `togglePinOffline(id, true)` sync.

---

## 4. Known Limitations, Trade-Offs & Audit Checklist for Other Models

External models should scrutinize these specific weak spots:

1. **WhatsApp Stickers vs. Media Files:** Mehfil shares images/GIFs/videos/audio via Android's Web Share API (`navigator.share({ files })`). WhatsApp receives them as media files (image/GIF/video/voice), **not** as native WhatsApp `.webp` sticker packs (which require a native Android ContentProvider app or manual WhatsApp sticker conversion). *Question: Is this acceptable, or is a tiny server-side "convert meme to 512×512 WebP sticker" export worth adding later?*
2. **Instagram Trending BGM / Reels Discovery Gap:** Because we intentionally avoided automated Instagram scraping, the Weekly Trending Drop pulls Reddit top-of-week memes/clips and optional Giphy GIFs—it does **not** automatically scrape Instagram's trending audio chart. *Question: Is there a low-ban-risk, free, reliable source for trending Indian Reels BGM audio (e.g., YouTube Music/Shorts chart RSS, curated feeds)?*
3. **Android Chrome IndexedDB Eviction:** Under low device storage, Android Chrome may evict IndexedDB data unless `navigator.storage.persist()` is called and granted. *Current gap: `OfflineContext.tsx` calls `navigator.storage.estimate()` but does not call `navigator.storage.persist()`.*
4. **SSRF DNS Rebinding & Redirects:** `assert_safe_public_url()` validates hostname resolution once before `httpx` (`follow_redirects=True`) or `yt-dlp` connects. A malicious redirect or DNS rebinding could bypass the initial check. *Note: Low risk for a single user sharing trusted links, higher risk if untrusted URLs are ever fed in.*
5. **Reddit Unauthenticated `.json` Rate Limiting / Blocking:** Reddit increasingly blocks datacenter IPs (relevant if migrating to Oracle Cloud later!) and throttles generic User-Agents on public `.json` endpoints. Home/residential Indian IPs usually work better than cloud VMs.
6. **Offline Sync Cap & Ordering:** `syncVaultForOffline()` fetches up to 500 items via `listItems` and skips images > 2 MB. Once the vault exceeds 500 items, older items won't be in `vault_cache`, and there is no delta/ETag sync (it replaces metadata each tap).
7. **Media Card Playback vs. Sharing Consistency:** `shareItem()` falls back cleanly to network fetch if uncached, and shows a clear offline message; check `MediaCard.tsx` for any edge case where a `gif` is uncached offline (uses `<img>`/`<video>` fallback) vs `video_clip`/`bgm_tune` (guarded with `unavailableOffline`).
8. **Docker Host Permissions & Syncthing:** Mounted `./watch_inbox` and `./data/media` assume container UID compatibility with host Syncthing files; Linux users often hit permission errors on `.processed` moves.
9. **No Automated Off-Host Backup Script:** Local Postgres volume (`pgdata`) and `./data/media` have no scheduled backup script yet (important before moving to a cloud VM).
10. **No Auth Layer Inside App:** Strictly assumes Tailscale private network exposure. Do not expose port `8000` or `8080` to the public internet without adding auth or reverse-proxy access control (e.g., Tailscale Funnel + auth / Cloudflare Access).
11. **Single-Key `trending_drops` Lifecycle:** Currently `list_trending_drops` filters by `status='pending'`, and `POST /trending/refresh` ignores `canonical_url` duplicates forever (`ON CONFLICT DO NOTHING`). Dismissed items stay hidden cleanly, though there's no UI tab to inspect/undo kept or dismissed drops.
12. **Client-Side `vault_cache` Does Not Run Semantic Embeddings Offline:** When the laptop is off, `searchOfflineVault()` uses Hinglish-normalized lexical + token/fuzzy scoring (`scoreOfflineMatch`). Pure conceptual queries where the word doesn't appear in title/transcript/tags won't match offline the way `pgvector` HNSW does online.

---

## 5. Stashed Hosting Research: Oracle Cloud Always Free VM (Verified Dec 2026)

*Status: **Stashed for later** (Option C is active now). Keep these facts handy when graduating to an always-on host (Option A).*

- **Current Always Free Specs (₹0/month, no expiry):**
  - **Ampere A1 (ARM):** **1,500 OCPU-hours + 9,000 GB-hours/month** = **2 OCPUs and 12 GB RAM always-on**.
  - *Critical 2026 update:* Oracle **quietly halved** the Always Free A1 allowance from `4 OCPU / 24 GB` to `2 OCPU / 12 GB` on **June 15, 2026** (with no blog announcement) and began terminating oversized free instances on August 18, 2026. Older blog posts/YouTube guides quoting 4 OCPU / 24 GB are outdated.
  - Also includes: 2 × AMD `E2.1.Micro` (1/8 OCPU, 1 GB RAM), **200 GB total block storage** (boot volumes of ~47–50 GB count toward this), 20 GB object storage, **10 TB/month outbound egress**.
- **"If it's free, are we the product?"**
  - It is a **developer-acquisition loss leader**, not an ad-tech/data-harvesting business model (same model as AWS/GCP/Azure free tiers: Oracle uses cheap-for-them Ampere capacity to get developers learning OCI). Your private Tailscale-encrypted traffic is not monetized for ads.
- **India Latency:**
  - Home region is permanent at signup. **Mumbai** (best for West/North India) and **Hyderabad** (best for South India) both offer low latency on Jio/Airtel connections and fast Tailscale WireGuard direct peering—much better than Singapore/US regions.
- **Real Community Gotchas (`r/oraclecloud`, `r/selfhosted`):**
  1. **Silent policy changes & abrupt closures:** Oracle halved A1 limits unannounced in June 2026, and users periodically report sudden free-tier account/VM terminations with zero warning and community-only support. **Hard rule: never keep your only copy on OCI — run off-Oracle backups (e.g., laptop/R2).**
  2. **7-day idle reclamation:** Always Free VMs can be reclaimed if 95th-percentile CPU, network, AND (on A1) memory are all `< 20%` over 7 days. Upgrading to **PAYG** removes idle reclamation and remains ₹0 within Always Free limits, *but* carries billing risk if misconfigured—mitigate with Tailscale-only firewall rules and OCI budget alerts.
  3. **India card & `"Out of host capacity"`:** Signup typically requires an international Visa/Mastercard credit card (Indian debit/prepaid/virtual cards frequently fail). Both Mumbai and Hyderabad have only **1 Availability Domain** each and regularly throw `"Out of capacity for shape VM.Standard.A1.Flex"` on Free Tier accounts (often overcome by retrying off-peak IST or upgrading to PAYG).
  4. **Datacenter IP blocks:** Reddit `.json` and `yt-dlp` (especially Instagram/YouTube) are significantly more likely to return 403/429/bot checks on cloud datacenter IPs than on a residential laptop IP.
- **Graduation Path (Option C → Option A):**
  - Mehfil's `docker-compose.yml` is already portable (PostgreSQL 17 + FastAPI + worker + Nginx). On an OCI 2 OCPU / 12 GB ARM VM (or a home Raspberry Pi 5 / mini-PC), copy the repo, `.env`, `data/media`, and `pg_dump` restore, run `tailscale serve --bg http://127.0.0.1:8080`, and update the phone bookmark to the VM's Tailscale URL. No application rewrite required.
