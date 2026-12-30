export type MediaCategory =
  | 'meme'
  | 'shayari'
  | 'video_clip'
  | 'gif'
  | 'voice_clip'
  | 'bgm_tune'
  | 'image';

export type SourceChannel =
  | 'share_target'
  | 'direct_upload'
  | 'watch_inbox'
  | 'instagram_export'
  | 'reddit_export'
  | 'telegram'
  | 'manual_url'
  | 'seed';

export type AIStatus = 'pending' | 'enriched' | 'failed';

export type JobStatus =
  | 'queued'
  | 'running'
  | 'completed'
  | 'failed'
  | 'dead_letter'
  | 'cancelled';

export type JobType =
  | 'url_ingest'
  | 'file_ingest'
  | 'watch_file'
  | 'text_ingest'
  | 'ai_enrich'
  | 'reembed';

export type MediaRole = 'original' | 'playable' | 'thumbnail' | 'keyframe' | 'audio';

export type FilterChipKey =
  | 'all'
  | 'memes'
  | 'gifs'
  | 'shayaris'
  | 'videos'
  | 'tunes'
  | 'favorites';

export type VaultSortMode = 'recent' | 'most_shared' | 'random';

export interface ItemCard {
  id: string;
  title: string;
  media_category: MediaCategory;
  source_channel: SourceChannel;
  source_url: string | null;
  is_favorite: boolean;
  is_pinned_offline: boolean;
  share_count: number;
  ai_status: AIStatus;
  ocr_text: string;
  spoken_transcript: string;
  romanized_hinglish: string;
  original_script: string;
  scene_description: string;
  meme_template: string;
  user_note: string;
  mood_tags: string[];
  situation_triggers: string[];
  platform_metadata: Record<string, unknown>;
  media_id: string | null;
  media_url: string | null;
  thumbnail_url: string | null;
  mime_type: string | null;
  file_size_bytes: number;
  duration_ms: number | null;
  width: number | null;
  height: number | null;
  created_at: string;
  updated_at: string;
}

export interface ItemMediaVariant {
  id: string;
  role: MediaRole;
  mime_type: string;
  file_size_bytes: number;
  url: string;
  width: number | null;
  height: number | null;
  duration_ms: number | null;
}

export interface TagDTO {
  id: string;
  name: string;
  slug: string;
  kind: 'mood' | 'situation' | 'user' | 'platform';
  item_count?: number;
}

export interface NearDuplicateEntry {
  item: ItemCard;
  hamming_distance: number;
}

export interface ItemDetail extends ItemCard {
  media: ItemMediaVariant[];
  tags: TagDTO[];
  near_duplicates: NearDuplicateEntry[];
}

export interface RRFConfig {
  k: number;
  w_semantic: number;
  w_fts: number;
  w_trgm: number;
}

export interface XRayBreakdown {
  rrf_score: number;
  semantic_rank: number | null;
  semantic_score: number | null;
  fts_rank: number | null;
  fts_score: number | null;
  trgm_rank: number | null;
  trgm_score: number | null;
}

export interface SearchResultRow {
  item: ItemCard;
  xray: XRayBreakdown;
}

export interface SearchResponse {
  query: string;
  normalized_query: string;
  mode: 'hybrid_rrf' | 'browse';
  sql_latency_ms: number;
  rrf_config: RRFConfig;
  total: number;
  results: SearchResultRow[];
}

export interface ItemsListResponse {
  items: ItemCard[];
  total: number;
}

export interface FavoriteToggleResponse {
  id: string;
  is_favorite: boolean;
  is_pinned_offline: boolean;
}

export interface SharedTelemetryResponse {
  id: string;
  share_count: number;
}

export interface SimilarItemEntry {
  item: ItemCard;
  similarity: number;
}

export interface SimilarItemsResponse {
  source_item_id: string;
  sql_latency_ms: number;
  items: SimilarItemEntry[];
}

export interface ExternalGiphyItem {
  giphy_id: string;
  title: string;
  preview_url: string;
  mp4_url: string | null;
  gif_url: string | null;
  source_url: string;
}

export interface DiscoverSimilarResponse {
  source: 'giphy' | 'internal_pgvector';
  giphy_enabled: boolean;
  query_used: string;
  fallback_reason: string | null;
  external_items: ExternalGiphyItem[];
  internal_items: SimilarItemEntry[];
}

export interface PocketDeckResponse {
  items: ItemCard[];
  total: number;
  total_media_bytes: number;
}

export interface ShareIngestResponse {
  status: 'queued' | 'deduplicated' | 'created';
  job_ids: string[];
  item_id: string | null;
  deduplicated: boolean;
  detected_channel: 'file' | 'url' | 'text';
}

export interface UrlIngestResponse {
  job_id: string | null;
  status: string;
  deduplicated: boolean;
  existing_item_id: string | null;
}

export interface UploadIngestResponse {
  job_id: string | null;
  item_id: string | null;
  status: string;
  deduplicated: boolean;
  near_duplicate_item_id: string | null;
}

export interface TextIngestResponse {
  item: ItemCard;
  job_id: string | null;
  deduplicated: boolean;
}

export type ExportSourceOption = 'auto' | 'instagram' | 'reddit';

export interface ExportImportResponse {
  source_detected: string;
  parsed_total: number;
  enqueued: number;
  duplicates_skipped: number;
  invalid_skipped: number;
  job_ids_sample: string[];
}

export interface IngestJob {
  id: string;
  job_type: JobType;
  source_channel: SourceChannel;
  status: JobStatus;
  priority: number;
  source_url: string | null;
  domain: string;
  dedup_key: string | null;
  payload: Record<string, unknown>;
  item_id: string | null;
  attempts: number;
  max_attempts: number;
  run_after: string;
  locked_at: string | null;
  locked_by: string | null;
  error_code: string | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
  completed_at: string | null;
}

export interface WatchInboxStatus {
  dir: string;
  pending_files: number;
  processed_total: number;
  last_scan_at: string | null;
}

export interface JobsResponse {
  counts_by_status: Record<JobStatus, number>;
  jobs: IngestJob[];
  watch_inbox: WatchInboxStatus;
}

export interface JobActionResponse {
  job_id: string;
  status: JobStatus;
}

export interface WatchInboxScanResponse {
  scanned: number;
  enqueued: number;
  duplicates_skipped: number;
  ignored: number;
}

export interface HealthResponse {
  status: string;
  db_ok: boolean;
  pgvector_version: string | null;
  pg_trgm_ok: boolean;
  ai_provider: string;
  downloader_mode: string;
  storage_backend: string;
  giphy_enabled: boolean;
  telegram_enabled: boolean;
}

export interface StatsResponse {
  total_items: number;
  by_category: Record<MediaCategory, number>;
  favorites_count: number;
  pinned_offline_count: number;
  queue_pending_count: number;
}

export type TrendingSource = 'reddit' | 'giphy' | 'mock';
export type TrendingStatus = 'pending' | 'kept' | 'dismissed';

export interface TrendingDrop {
  id: string;
  source: TrendingSource;
  source_label: string;
  external_id: string;
  canonical_url: string;
  title: string;
  media_category: MediaCategory;
  preview_url: string | null;
  media_url: string | null;
  score: number;
  status: TrendingStatus;
  ingest_job_id: string | null;
  fetched_at: string | null;
  reviewed_at: string | null;
}

export interface TrendingListResponse {
  drops: TrendingDrop[];
  pending_count: number;
  last_refreshed_at: string | null;
}

export interface TrendingRefreshResponse {
  fetched: number;
  added: number;
  skipped: number;
  pending_count: number;
}

export interface TrendingActionResponse {
  drop_id: string;
  status: TrendingStatus;
  job_id?: string | null;
}
