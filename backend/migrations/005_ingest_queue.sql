-- 005_ingest_queue.sql
-- Zero-Redis PostgreSQL transactional background job queue with:
--   - Per-domain politeness throttling (domain_throttle)
--   - FOR UPDATE SKIP LOCKED atomic claims
--   - Schema-enforced single running job per external domain (unlimited concurrency for 'local')
--   - Exponential & rate-limit backoff, stale-lock recovery, dead_letter handling
--   - Transactional LISTEN/NOTIFY wakeup on channel 'mehfil_ingest_jobs'

CREATE TABLE domain_throttle (
  domain TEXT PRIMARY KEY,
  min_interval_seconds INTEGER NOT NULL DEFAULT 3 CHECK (min_interval_seconds >= 0),
  next_allowed_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  consecutive_rate_limits INTEGER NOT NULL DEFAULT 0 CHECK (consecutive_rate_limits >= 0),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TRIGGER trg_domain_throttle_set_updated_at
  BEFORE UPDATE ON domain_throttle
  FOR EACH ROW
  EXECUTE FUNCTION set_updated_at();

INSERT INTO domain_throttle (domain, min_interval_seconds) VALUES
  ('instagram.com', 12),
  ('reddit.com', 5),
  ('youtube.com', 4),
  ('local', 0)
ON CONFLICT (domain) DO NOTHING;

-- ---------------------------------------------------------------------------

CREATE TABLE ingest_jobs (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  job_type TEXT NOT NULL CHECK (
    job_type IN ('url_ingest', 'file_ingest', 'watch_file', 'text_ingest', 'ai_enrich', 'reembed')
  ),
  source_channel TEXT NOT NULL CHECK (
    source_channel IN (
      'share_target', 'direct_upload', 'watch_inbox',
      'instagram_export', 'reddit_export', 'telegram',
      'manual_url', 'seed'
    )
  ),
  status TEXT NOT NULL DEFAULT 'queued' CHECK (
    status IN ('queued', 'running', 'completed', 'failed', 'dead_letter', 'cancelled')
  ),
  priority SMALLINT NOT NULL DEFAULT 50,
  source_url TEXT,
  domain TEXT NOT NULL DEFAULT 'local',
  dedup_key TEXT,
  payload JSONB NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(payload) = 'object'),
  item_id UUID REFERENCES items(id) ON DELETE SET NULL,
  attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
  max_attempts INTEGER NOT NULL DEFAULT 5 CHECK (max_attempts > 0),
  run_after TIMESTAMPTZ NOT NULL DEFAULT now(),
  locked_at TIMESTAMPTZ,
  locked_by TEXT,
  error_code TEXT,
  last_error TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  completed_at TIMESTAMPTZ
);

-- Queue indexes
CREATE UNIQUE INDEX idx_ingest_jobs_active_dedup
  ON ingest_jobs (dedup_key)
  WHERE dedup_key IS NOT NULL AND status IN ('queued', 'running', 'completed');

CREATE UNIQUE INDEX idx_ingest_jobs_one_running_external_domain
  ON ingest_jobs (domain)
  WHERE status = 'running' AND domain <> 'local';

CREATE INDEX idx_ingest_jobs_claim
  ON ingest_jobs (priority ASC, run_after ASC, created_at ASC)
  WHERE status = 'queued';

CREATE INDEX idx_ingest_jobs_domain_running
  ON ingest_jobs (domain)
  WHERE status = 'running';

CREATE INDEX idx_ingest_jobs_stale_lock
  ON ingest_jobs (locked_at)
  WHERE status = 'running';

CREATE INDEX idx_ingest_jobs_status_created
  ON ingest_jobs (status, created_at DESC);

CREATE TRIGGER trg_ingest_jobs_set_updated_at
  BEFORE UPDATE ON ingest_jobs
  FOR EACH ROW
  EXECUTE FUNCTION set_updated_at();

-- Ensure domain_throttle row always exists for any domain (even raw SQL inserts)
CREATE OR REPLACE FUNCTION trg_fn_ensure_domain_throttle()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM domain_throttle WHERE domain = NEW.domain) THEN
    INSERT INTO domain_throttle (domain)
    VALUES (NEW.domain)
    ON CONFLICT (domain) DO NOTHING;
  END IF;
  RETURN NEW;
END;
$$;

CREATE TRIGGER trg_ingest_jobs_ensure_domain_throttle
  BEFORE INSERT OR UPDATE OF domain ON ingest_jobs
  FOR EACH ROW
  EXECUTE FUNCTION trg_fn_ensure_domain_throttle();

-- Transactional LISTEN/NOTIFY wakeup when a job enters or is rescheduled as 'queued'
CREATE OR REPLACE FUNCTION trg_fn_notify_ingest_job()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
  IF NEW.status = 'queued' AND (
    TG_OP = 'INSERT'
    OR OLD.status IS DISTINCT FROM 'queued'
    OR OLD.run_after IS DISTINCT FROM NEW.run_after
  ) THEN
    PERFORM pg_notify('mehfil_ingest_jobs', NEW.id::text);
  END IF;
  RETURN NEW;
END;
$$;

CREATE TRIGGER trg_ingest_jobs_notify
  AFTER INSERT OR UPDATE ON ingest_jobs
  FOR EACH ROW
  EXECUTE FUNCTION trg_fn_notify_ingest_job();
