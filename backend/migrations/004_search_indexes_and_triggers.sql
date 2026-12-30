-- 004_search_indexes_and_triggers.sql
-- Search projection sync triggers + GIN, HNSW, and B-tree search/browse indexes on items.

-- 1. Keep items.hinglish_search_text always synchronized on INSERT/UPDATE
CREATE OR REPLACE FUNCTION trg_fn_sync_item_hinglish_text()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
  NEW.hinglish_search_text := btrim(
    regexp_replace(
      coalesce(NEW.title, '') || ' ' ||
      coalesce(NEW.meme_template, '') || ' ' ||
      coalesce(NEW.tags_text, '') || ' ' ||
      coalesce(NEW.transcript_text, '') || ' ' ||
      coalesce(NEW.scene_description, '') || ' ' ||
      coalesce(NEW.user_note, ''),
      '\s+', ' ', 'g'
    )
  );
  RETURN NEW;
END;
$$;

CREATE TRIGGER trg_items_sync_hinglish_text
  BEFORE INSERT OR UPDATE ON items
  FOR EACH ROW
  EXECUTE FUNCTION trg_fn_sync_item_hinglish_text();

-- 2. Sync item_transcripts -> items.transcript_text (cascade-safe)
CREATE OR REPLACE FUNCTION trg_fn_sync_item_transcripts()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
  v_text TEXT;
BEGIN
  IF TG_OP = 'DELETE' THEN
    PERFORM 1 FROM items WHERE id = OLD.item_id;
    IF FOUND THEN
      UPDATE items
      SET transcript_text = ''
      WHERE id = OLD.item_id
        AND transcript_text IS DISTINCT FROM '';
    END IF;
    RETURN OLD;
  END IF;

  IF TG_OP = 'UPDATE' AND OLD.item_id IS DISTINCT FROM NEW.item_id THEN
    PERFORM 1 FROM items WHERE id = OLD.item_id;
    IF FOUND THEN
      UPDATE items
      SET transcript_text = ''
      WHERE id = OLD.item_id
        AND transcript_text IS DISTINCT FROM '';
    END IF;
  END IF;

  v_text := btrim(
    regexp_replace(
      coalesce(NEW.ocr_text, '') || ' ' ||
      coalesce(NEW.spoken_transcript, '') || ' ' ||
      coalesce(NEW.romanized_hinglish, '') || ' ' ||
      coalesce(NEW.original_script, ''),
      '\s+', ' ', 'g'
    )
  );

  PERFORM 1 FROM items WHERE id = NEW.item_id;
  IF FOUND THEN
    UPDATE items
    SET transcript_text = v_text
    WHERE id = NEW.item_id
      AND transcript_text IS DISTINCT FROM v_text;
  END IF;

  RETURN NEW;
END;
$$;

CREATE TRIGGER trg_item_transcripts_sync
  AFTER INSERT OR UPDATE OR DELETE ON item_transcripts
  FOR EACH ROW
  EXECUTE FUNCTION trg_fn_sync_item_transcripts();

-- 3. Sync item_tags & tags.name -> items.tags_text (cascade-safe)
CREATE OR REPLACE FUNCTION refresh_item_tags_text(target_item_id UUID)
RETURNS VOID
LANGUAGE plpgsql
AS $$
DECLARE
  v_tags_text TEXT;
BEGIN
  PERFORM 1 FROM items WHERE id = target_item_id;
  IF NOT FOUND THEN
    RETURN;
  END IF;

  SELECT coalesce(string_agg(t.name, ' ' ORDER BY t.kind, t.name), '')
  INTO v_tags_text
  FROM item_tags it
  JOIN tags t ON t.id = it.tag_id
  WHERE it.item_id = target_item_id;

  UPDATE items
  SET tags_text = v_tags_text
  WHERE id = target_item_id
    AND tags_text IS DISTINCT FROM v_tags_text;
END;
$$;

CREATE OR REPLACE FUNCTION trg_fn_sync_item_tags()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
  IF TG_OP = 'DELETE' THEN
    PERFORM refresh_item_tags_text(OLD.item_id);
    RETURN OLD;
  ELSIF TG_OP = 'UPDATE' THEN
    IF OLD.item_id IS DISTINCT FROM NEW.item_id THEN
      PERFORM refresh_item_tags_text(OLD.item_id);
    END IF;
    PERFORM refresh_item_tags_text(NEW.item_id);
    RETURN NEW;
  ELSE
    PERFORM refresh_item_tags_text(NEW.item_id);
    RETURN NEW;
  END IF;
END;
$$;

CREATE TRIGGER trg_item_tags_sync
  AFTER INSERT OR UPDATE OR DELETE ON item_tags
  FOR EACH ROW
  EXECUTE FUNCTION trg_fn_sync_item_tags();

CREATE OR REPLACE FUNCTION trg_fn_sync_tag_rename()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
DECLARE
  v_item_id UUID;
BEGIN
  IF NEW.name IS NOT DISTINCT FROM OLD.name THEN
    RETURN NEW;
  END IF;

  FOR v_item_id IN
    SELECT DISTINCT item_id FROM item_tags WHERE tag_id = NEW.id
  LOOP
    PERFORM refresh_item_tags_text(v_item_id);
  END LOOP;

  RETURN NEW;
END;
$$;

CREATE TRIGGER trg_tags_rename_sync
  AFTER UPDATE OF name ON tags
  FOR EACH ROW
  EXECUTE FUNCTION trg_fn_sync_tag_rename();

-- 4. Search & Browse Indexes on items
CREATE INDEX idx_items_search_tsv
  ON items USING GIN (search_tsv);

CREATE INDEX idx_items_platform_metadata
  ON items USING GIN (platform_metadata jsonb_path_ops);

CREATE INDEX idx_items_hinglish_trgm
  ON items USING GIN (normalize_hinglish(hinglish_search_text) gin_trgm_ops);

CREATE INDEX idx_items_embedding_hnsw
  ON items USING hnsw (embedding vector_cosine_ops)
  WITH (m = 16, ef_construction = 64);

CREATE INDEX idx_items_category_created
  ON items (media_category, created_at DESC);

CREATE INDEX idx_items_created_at
  ON items (created_at DESC);

CREATE INDEX idx_items_favorites
  ON items (created_at DESC)
  WHERE is_favorite = TRUE;

CREATE INDEX idx_items_pinned_offline
  ON items (updated_at DESC)
  WHERE is_pinned_offline = TRUE;
