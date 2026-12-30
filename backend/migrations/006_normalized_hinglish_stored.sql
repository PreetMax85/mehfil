-- 006_normalized_hinglish_stored.sql
-- Pre-compute normalize_hinglish(hinglish_search_text) as a STORED generated column
-- and index it with GIN gin_trgm_ops so Bitmap Heap Scan Recheck and word_similarity()
-- read stored text instead of re-running 16 nested regexp_replace() calls per candidate row.
-- Discovered by the M5 10k-row scale benchmark (1,576 ms trgm recheck -> sub-30 ms).

ALTER TABLE items
  ADD COLUMN IF NOT EXISTS normalized_hinglish TEXT
  GENERATED ALWAYS AS (normalize_hinglish(hinglish_search_text)) STORED;

CREATE INDEX IF NOT EXISTS idx_items_normalized_hinglish_trgm
  ON items USING GIN (normalized_hinglish gin_trgm_ops);
