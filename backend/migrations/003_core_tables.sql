-- 003_core_tables.sql
-- Normalized core vault schema (7 tables; 8th core table ingest_jobs in 005_ingest_queue.sql).

CREATE TABLE items (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  title TEXT NOT NULL DEFAULT '',
  media_category TEXT NOT NULL CHECK (
    media_category IN ('meme', 'shayari', 'video_clip', 'gif', 'voice_clip', 'bgm_tune', 'image')
  ),
  source_channel TEXT NOT NULL CHECK (
    source_channel IN (
      'share_target', 'direct_upload', 'watch_inbox',
      'instagram_export', 'reddit_export', 'telegram',
      'manual_url', 'seed'
    )
  ),
  source_url TEXT,
  canonical_url TEXT,
  content_sha256 CHAR(64) CHECK (
    content_sha256 IS NULL OR content_sha256 ~ '^[0-9a-fA-F]{64}$'
  ),
  primary_phash BIT(64),
  scene_description TEXT NOT NULL DEFAULT '',
  meme_template TEXT NOT NULL DEFAULT '',
  user_note TEXT NOT NULL DEFAULT '',
  is_favorite BOOLEAN NOT NULL DEFAULT FALSE,
  is_pinned_offline BOOLEAN NOT NULL DEFAULT FALSE,
  share_count INTEGER NOT NULL DEFAULT 0 CHECK (share_count >= 0),
  platform_metadata JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (
    jsonb_typeof(platform_metadata) = 'object'
  ),
  ai_status TEXT NOT NULL DEFAULT 'pending' CHECK (
    ai_status IN ('pending', 'enriched', 'failed')
  ),
  embedding vector(768),
  -- Trigger-synced denormalized search projections from normalized child tables
  transcript_text TEXT NOT NULL DEFAULT '',
  tags_text TEXT NOT NULL DEFAULT '',
  hinglish_search_text TEXT NOT NULL DEFAULT '',
  -- Dual-config weighted GENERATED STORED tsvector (strictly IMMUTABLE expressions)
  search_tsv TSVECTOR GENERATED ALWAYS AS (
    setweight(to_tsvector('english'::regconfig, coalesce(title, '') || ' ' || coalesce(meme_template, '')), 'A') ||
    setweight(to_tsvector('simple'::regconfig,  coalesce(title, '') || ' ' || coalesce(meme_template, '')), 'A') ||
    setweight(to_tsvector('english'::regconfig, coalesce(tags_text, '') || ' ' || coalesce(transcript_text, '')), 'B') ||
    setweight(to_tsvector('simple'::regconfig,  coalesce(tags_text, '') || ' ' || coalesce(transcript_text, '')), 'B') ||
    setweight(to_tsvector('english'::regconfig, coalesce(scene_description, '') || ' ' || coalesce(user_note, '')), 'C') ||
    setweight(to_tsvector('simple'::regconfig,  coalesce(scene_description, '') || ' ' || coalesce(user_note, '')), 'C')
  ) STORED,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Exact deduplication & perceptual hash lookup indexes on items
CREATE UNIQUE INDEX idx_items_content_sha256
  ON items (content_sha256)
  WHERE content_sha256 IS NOT NULL;

CREATE UNIQUE INDEX idx_items_canonical_url
  ON items (canonical_url)
  WHERE canonical_url IS NOT NULL;

CREATE INDEX idx_items_primary_phash_nonnull
  ON items (id)
  WHERE primary_phash IS NOT NULL;

CREATE TRIGGER trg_items_set_updated_at
  BEFORE UPDATE ON items
  FOR EACH ROW
  EXECUTE FUNCTION set_updated_at();

-- ---------------------------------------------------------------------------

CREATE TABLE item_media (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  item_id UUID NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (
    role IN ('original', 'playable', 'thumbnail', 'keyframe', 'audio')
  ),
  storage_backend TEXT NOT NULL DEFAULT 'local' CHECK (
    storage_backend IN ('local', 's3')
  ),
  storage_key TEXT NOT NULL,
  mime_type TEXT NOT NULL,
  file_size_bytes BIGINT NOT NULL CHECK (file_size_bytes >= 0),
  sha256_hash CHAR(64) NOT NULL CHECK (sha256_hash ~ '^[0-9a-fA-F]{64}$'),
  phash BIT(64),
  width INTEGER CHECK (width IS NULL OR width > 0),
  height INTEGER CHECK (height IS NULL OR height > 0),
  duration_ms INTEGER CHECK (duration_ms IS NULL OR duration_ms >= 0),
  frame_index INTEGER CHECK (frame_index IS NULL OR frame_index >= 0),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_item_media_item_role ON item_media (item_id, role);
CREATE INDEX idx_item_media_sha256 ON item_media (sha256_hash);
CREATE INDEX idx_item_media_phash_nonnull ON item_media (item_id) WHERE phash IS NOT NULL;

-- ---------------------------------------------------------------------------

CREATE TABLE item_transcripts (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  item_id UUID NOT NULL UNIQUE REFERENCES items(id) ON DELETE CASCADE,
  ocr_text TEXT NOT NULL DEFAULT '',
  spoken_transcript TEXT NOT NULL DEFAULT '',
  romanized_hinglish TEXT NOT NULL DEFAULT '',
  original_script TEXT NOT NULL DEFAULT '',
  detected_languages TEXT[] NOT NULL DEFAULT '{}',
  extractor_model TEXT NOT NULL DEFAULT '',
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TRIGGER trg_item_transcripts_set_updated_at
  BEFORE UPDATE ON item_transcripts
  FOR EACH ROW
  EXECUTE FUNCTION set_updated_at();

-- ---------------------------------------------------------------------------

CREATE TABLE tags (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name TEXT NOT NULL,
  slug TEXT NOT NULL UNIQUE,
  kind TEXT NOT NULL DEFAULT 'mood' CHECK (
    kind IN ('mood', 'situation', 'user', 'platform')
  ),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX idx_tags_kind_slug ON tags (kind, slug);

-- ---------------------------------------------------------------------------

CREATE TABLE item_tags (
  item_id UUID NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  tag_id UUID NOT NULL REFERENCES tags(id) ON DELETE CASCADE,
  source TEXT NOT NULL DEFAULT 'ai' CHECK (source IN ('ai', 'user', 'import')),
  confidence REAL CHECK (confidence IS NULL OR (confidence >= 0.0 AND confidence <= 1.0)),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (item_id, tag_id)
);

CREATE INDEX idx_item_tags_tag_id ON item_tags (tag_id, item_id);

-- ---------------------------------------------------------------------------

CREATE TABLE collections (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  name TEXT NOT NULL,
  slug TEXT NOT NULL UNIQUE,
  description TEXT NOT NULL DEFAULT '',
  is_offline_deck BOOLEAN NOT NULL DEFAULT FALSE,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TRIGGER trg_collections_set_updated_at
  BEFORE UPDATE ON collections
  FOR EACH ROW
  EXECUTE FUNCTION set_updated_at();

-- ---------------------------------------------------------------------------

CREATE TABLE collection_items (
  collection_id UUID NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
  item_id UUID NOT NULL REFERENCES items(id) ON DELETE CASCADE,
  position INTEGER NOT NULL DEFAULT 0,
  added_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (collection_id, item_id)
);

CREATE INDEX idx_collection_items_item ON collection_items (item_id);
CREATE INDEX idx_collection_items_order ON collection_items (collection_id, position ASC, added_at DESC);
