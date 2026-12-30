"""Application settings for Mehfil (Database, AI, Ingestion, Storage, Worker, API, Search)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Database ---
    database_url: str = "postgresql://mehfil:mehfil@127.0.0.1:5432/mehfil"
    test_database_url: str = "postgresql://mehfil:mehfil@127.0.0.1:5432/mehfil_test"
    db_pool_min_size: int = Field(default=2, ge=1)
    db_pool_max_size: int = Field(default=10, ge=1)
    db_pool_timeout: float = Field(default=30.0, gt=0.0)

    # --- AI Enrichment & Embeddings ---
    ai_provider: Literal["mock", "gemini"] = "mock"
    gemini_api_key: str = ""
    gemini_flash_model: str = "gemini-2.5-flash"
    gemini_embedding_model: str = "gemini-embedding-2"
    embedding_dimensions: int = 768

    # --- Downloader & Ingestion ---
    downloader_mode: Literal["mock", "ytdlp"] = "mock"
    ytdlp_cookies_path: str = Field(
        default="",
        validation_alias=AliasChoices("YTDLP_COOKIES_PATH", "YTDLP_COOKIES_FILE"),
    )
    max_upload_mb: int = Field(default=100, ge=1)
    ingest_domain_min_delay_seconds: float = Field(default=3.0, ge=0.0)
    backlog_rate_limit_seconds: float = Field(default=15.0, ge=0.0)

    # --- Pluggable Blob Storage ---
    storage_backend: Literal["local", "s3", "r2"] = "local"
    local_storage_dir: str = Field(
        default="./data/media",
        validation_alias=AliasChoices("LOCAL_STORAGE_DIR", "MEDIA_ROOT"),
    )
    s3_endpoint_url: str = ""
    s3_bucket: str = ""
    s3_region: str = "auto"
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_public_base_url: str = ""

    # --- Watch Folder Auto-Ingester ---
    watch_inbox_dir: str = "./watch_inbox"
    watch_inbox_poll_seconds: float = Field(default=5.0, gt=0.0)
    watch_inbox_move_processed: bool = False
    watch_inbox_debounce_ms: int = Field(default=500, ge=0)

    # --- Worker & Transactional Queue ---
    worker_concurrency: int = Field(default=2, ge=1)
    worker_max_attempts: int = Field(default=5, ge=1)
    worker_stale_lock_minutes: int = Field(default=10, ge=1)
    worker_poll_fallback_seconds: float = Field(default=5.0, gt=0.0)
    queue_notify_channel: str = "mehfil_ingest_jobs"

    # --- Optional Integrations ---
    giphy_api_key: str = ""
    telegram_bot_token: str = ""
    telegram_allowed_user_ids: str = ""

    # --- Weekly Trending Drop ---
    trending_enabled: bool = True
    trending_subreddits: str = "IndianMemeTemplates,indiamemes,DesiVideoMemes,bollywoodmemes,memes"
    trending_poll_hours: float = Field(default=168.0, gt=0.0)
    trending_max_per_refresh: int = Field(default=12, ge=1, le=50)

    # --- API / Server / CORS ---
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    cors_origins: str = (
        "http://localhost:5173,http://localhost:8080,"
        "http://127.0.0.1:5173,http://127.0.0.1:8080"
    )
    log_level: str = "INFO"

    # --- Hybrid Search & RRF Tuning Defaults (locked from M5 24-query benchmark) ---
    rrf_k: float = Field(default=40.0, gt=0.0)
    rrf_w_semantic: float = Field(default=1.4, ge=0.0)
    rrf_w_fts: float = Field(default=1.2, ge=0.0)
    rrf_w_trgm: float = Field(default=1.0, ge=0.0)
    trgm_word_similarity_threshold: float = Field(default=0.30, ge=0.0, le=1.0)
    hnsw_ef_search: int = Field(default=80, ge=1)
    search_candidate_limit: int = Field(default=80, ge=1)
    phash_default_max_distance: int = Field(default=8, ge=0, le=64)

    # --- Computed Properties ---
    @property
    def giphy_enabled(self) -> bool:
        return bool(self.giphy_api_key.strip())

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_bot_token.strip())

    @property
    def normalized_storage_backend(self) -> Literal["local", "s3"]:
        return "local" if self.storage_backend == "local" else "s3"

    @property
    def local_storage_path(self) -> Path:
        return Path(self.local_storage_dir)

    @property
    def watch_inbox_path(self) -> Path:
        return Path(self.watch_inbox_dir)

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def telegram_allowed_ids(self) -> set[int]:
        ids: set[int] = set()
        for raw in self.telegram_allowed_user_ids.split(","):
            raw = raw.strip()
            if raw:
                ids.add(int(raw))
        return ids

    @property
    def trending_subreddits_list(self) -> list[str]:
        subs: list[str] = []
        for raw in self.trending_subreddits.split(","):
            cleaned = raw.strip()
            if cleaned.lower().startswith("r/"):
                cleaned = cleaned[2:]
            cleaned = cleaned.strip("/")
            if cleaned and cleaned not in subs:
                subs.append(cleaned)
        return subs


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    """Clear cached settings (used in tests after monkeypatch.setenv)."""
    get_settings.cache_clear()
