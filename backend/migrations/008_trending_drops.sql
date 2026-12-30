-- 008_trending_drops.sql
-- Staging inbox for Weekly Trending Drops (Keep / Skip before entering the personal Vault).

CREATE TABLE IF NOT EXISTS trending_drops (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    source TEXT NOT NULL CHECK (source IN ('reddit', 'giphy', 'mock')),
    source_label TEXT NOT NULL DEFAULT '',
    external_id TEXT NOT NULL,
    canonical_url TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL DEFAULT '',
    media_category TEXT NOT NULL DEFAULT 'meme' CHECK (
        media_category IN ('meme', 'shayari', 'video_clip', 'gif', 'voice_clip', 'bgm_tune', 'image')
    ),
    preview_url TEXT,
    media_url TEXT,
    score INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'kept', 'dismissed')),
    ingest_job_id UUID REFERENCES ingest_jobs(id) ON DELETE SET NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    reviewed_at TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_trending_drops_status_score
    ON trending_drops (status, score DESC, fetched_at DESC);
