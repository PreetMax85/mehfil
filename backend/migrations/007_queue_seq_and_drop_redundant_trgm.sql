-- 007_queue_seq_and_drop_redundant_trgm.sql
-- 1. Drop redundant expression GIN index superseded by idx_items_normalized_hinglish_trgm (006).
-- 2. Add monotonic sequence column `seq` on ingest_jobs so list_jobs() orders deterministically
--    even when bulk export imports insert multiple jobs within the same PG transaction (identical now()).

DROP INDEX IF EXISTS idx_items_hinglish_trgm;

ALTER TABLE ingest_jobs
  ADD COLUMN IF NOT EXISTS seq BIGINT GENERATED ALWAYS AS IDENTITY;

CREATE INDEX IF NOT EXISTS idx_ingest_jobs_created_seq
  ON ingest_jobs (created_at DESC, seq DESC);
