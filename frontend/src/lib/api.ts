import type {
  DiscoverSimilarResponse,
  ExportImportResponse,
  ExportSourceOption,
  FavoriteToggleResponse,
  FilterChipKey,
  HealthResponse,
  ItemCard,
  ItemDetail,
  ItemsListResponse,
  JobActionResponse,
  JobsResponse,
  JobStatus,
  MediaCategory,
  PocketDeckResponse,
  SearchResponse,
  SharedTelemetryResponse,
  ShareIngestResponse,
  SimilarItemsResponse,
  SourceChannel,
  StatsResponse,
  TextIngestResponse,
  TrendingActionResponse,
  TrendingListResponse,
  TrendingRefreshResponse,
  TrendingStatus,
  UploadIngestResponse,
  UrlIngestResponse,
  VaultSortMode,
  WatchInboxScanResponse,
} from '../types/api';

export const API_BASE = '/api/v1';

export class ApiError extends Error {
  status: number;
  errorCode?: string;
  detail: string;

  constructor(status: number, detail: string, errorCode?: string) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
    this.errorCode = errorCode;
  }
}

export class NetworkOfflineError extends Error {
  constructor(message = 'Network unavailable — switched to offline mode') {
    super(message);
    this.name = 'NetworkOfflineError';
  }
}

export interface ChipSearchMapping {
  categories?: string;
  favorites_only?: boolean;
}

export function chipToSearchParams(chip: FilterChipKey): ChipSearchMapping {
  switch (chip) {
    case 'all':
      return {};
    case 'memes':
      return { categories: 'meme,image' };
    case 'gifs':
      return { categories: 'gif' };
    case 'shayaris':
      return { categories: 'shayari' };
    case 'videos':
      return { categories: 'video_clip' };
    case 'tunes':
      return { categories: 'bgm_tune,voice_clip' };
    case 'favorites':
      return { favorites_only: true };
  }
}

export function resolveMediaUrl(item: Pick<ItemCard, 'media_url' | 'media_id'>): string | null {
  if (item.media_url) return item.media_url;
  if (item.media_id) return `${API_BASE}/media/${item.media_id}`;
  return null;
}

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, init);
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      throw err;
    }
    if (err instanceof Error && err.name === 'AbortError') {
      throw err;
    }
    throw new NetworkOfflineError();
  }

  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    let errorCode: string | undefined;
    try {
      const body = (await response.json()) as {
        detail?: string;
        message?: string;
        error_code?: string;
      };
      if (typeof body.detail === 'string') detail = body.detail;
      else if (typeof body.message === 'string') detail = body.message;
      if (typeof body.error_code === 'string') errorCode = body.error_code;
    } catch {
      // Non-JSON error body
    }
    throw new ApiError(response.status, detail, errorCode);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

export interface SearchVaultParams {
  q?: string;
  chip?: FilterChipKey;
  categories?: string;
  favoritesOnly?: boolean;
  sort?: VaultSortMode;
  limit?: number;
  offset?: number;
  signal?: AbortSignal;
}

export async function searchVault(params: SearchVaultParams = {}): Promise<SearchResponse> {
  const qs = new URLSearchParams();
  if (params.q && params.q.trim()) {
    qs.set('q', params.q.trim());
  }

  const chipMap = params.chip ? chipToSearchParams(params.chip) : {};
  const categories = params.categories ?? chipMap.categories;
  const favoritesOnly = params.favoritesOnly ?? chipMap.favorites_only;

  if (categories) qs.set('categories', categories);
  if (favoritesOnly) qs.set('favorites_only', 'true');
  if (params.sort && params.sort !== 'recent') qs.set('sort', params.sort);
  qs.set('limit', String(params.limit ?? 24));
  qs.set('offset', String(params.offset ?? 0));

  return apiFetch<SearchResponse>(`/search?${qs.toString()}`, {
    signal: params.signal,
  });
}

export async function listItems(params?: {
  categories?: string;
  favoritesOnly?: boolean;
  pinnedOffline?: boolean;
  limit?: number;
  offset?: number;
  signal?: AbortSignal;
}): Promise<ItemsListResponse> {
  const qs = new URLSearchParams();
  if (params?.categories) qs.set('categories', params.categories);
  if (params?.favoritesOnly) qs.set('favorites_only', 'true');
  if (params?.pinnedOffline) qs.set('pinned_offline', 'true');
  qs.set('limit', String(params?.limit ?? 24));
  qs.set('offset', String(params?.offset ?? 0));

  return apiFetch<ItemsListResponse>(`/items?${qs.toString()}`, {
    signal: params?.signal,
  });
}

export async function getItemDetail(itemId: string, signal?: AbortSignal): Promise<ItemDetail> {
  return apiFetch<ItemDetail>(`/items/${encodeURIComponent(itemId)}`, { signal });
}

export async function getSimilarItems(
  itemId: string,
  limit = 8,
  signal?: AbortSignal
): Promise<SimilarItemsResponse> {
  return apiFetch<SimilarItemsResponse>(
    `/items/${encodeURIComponent(itemId)}/similar?limit=${limit}`,
    { signal }
  );
}

export async function discoverSimilarItems(
  itemId: string,
  limit = 8,
  signal?: AbortSignal
): Promise<DiscoverSimilarResponse> {
  return apiFetch<DiscoverSimilarResponse>(
    `/items/${encodeURIComponent(itemId)}/discover?limit=${limit}`,
    { signal }
  );
}

export async function toggleFavorite(
  itemId: string,
  isFavorite?: boolean
): Promise<FavoriteToggleResponse> {
  const body = isFavorite === undefined ? undefined : JSON.stringify({ is_favorite: isFavorite });
  return apiFetch<FavoriteToggleResponse>(`/items/${encodeURIComponent(itemId)}/favorite`, {
    method: 'POST',
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body,
  });
}

export async function togglePinOffline(
  itemId: string,
  isPinnedOffline?: boolean
): Promise<FavoriteToggleResponse> {
  const body =
    isPinnedOffline === undefined
      ? undefined
      : JSON.stringify({ is_pinned_offline: isPinnedOffline });
  return apiFetch<FavoriteToggleResponse>(`/items/${encodeURIComponent(itemId)}/pin-offline`, {
    method: 'POST',
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body,
  });
}

export async function deleteItem(itemId: string): Promise<void> {
  await apiFetch<void>(`/items/${encodeURIComponent(itemId)}`, {
    method: 'DELETE',
  });
}

export async function recordItemShared(itemId: string): Promise<SharedTelemetryResponse | null> {
  try {
    return await apiFetch<SharedTelemetryResponse>(
      `/items/${encodeURIComponent(itemId)}/shared`,
      { method: 'POST' }
    );
  } catch {
    // Telemetry is strictly fire-and-forget and must never disrupt sharing UX
    return null;
  }
}

export async function getPocketDeck(signal?: AbortSignal): Promise<PocketDeckResponse> {
  return apiFetch<PocketDeckResponse>('/pocket-deck', { signal });
}

export async function ingestShare(formData: FormData): Promise<ShareIngestResponse> {
  return apiFetch<ShareIngestResponse>('/ingest/share', {
    method: 'POST',
    body: formData,
  });
}

export async function ingestUrl(payload: {
  url: string;
  user_note?: string;
  collection_id?: string;
}): Promise<UrlIngestResponse> {
  return apiFetch<UrlIngestResponse>('/ingest/url', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export async function ingestUpload(
  file: File,
  opts?: { title?: string; user_note?: string; media_category?: MediaCategory }
): Promise<UploadIngestResponse> {
  const formData = new FormData();
  formData.append('file', file);
  if (opts?.title) formData.append('title', opts.title);
  if (opts?.user_note) formData.append('user_note', opts.user_note);
  if (opts?.media_category) formData.append('media_category', opts.media_category);

  return apiFetch<UploadIngestResponse>('/ingest/upload', {
    method: 'POST',
    body: formData,
  });
}

export async function ingestText(payload: {
  text: string;
  title?: string;
  media_category?: MediaCategory;
  user_note?: string;
}): Promise<TextIngestResponse> {
  return apiFetch<TextIngestResponse>('/ingest/text', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export async function importExportBacklog(
  file: File,
  source: ExportSourceOption = 'auto',
  paceSeconds?: number
): Promise<ExportImportResponse> {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('source', source);
  if (paceSeconds != null) {
    formData.append('pace_seconds', String(paceSeconds));
  }
  return apiFetch<ExportImportResponse>('/imports/export', {
    method: 'POST',
    body: formData,
  });
}

export async function getJobs(params?: {
  status?: JobStatus;
  source_channel?: SourceChannel;
  limit?: number;
  offset?: number;
  signal?: AbortSignal;
}): Promise<JobsResponse> {
  const qs = new URLSearchParams();
  if (params?.status) qs.set('status', params.status);
  if (params?.source_channel) qs.set('source_channel', params.source_channel);
  qs.set('limit', String(params?.limit ?? 50));
  qs.set('offset', String(params?.offset ?? 0));

  return apiFetch<JobsResponse>(`/jobs?${qs.toString()}`, {
    signal: params?.signal,
  });
}

export async function retryJob(jobId: string): Promise<JobActionResponse> {
  return apiFetch<JobActionResponse>(`/jobs/${encodeURIComponent(jobId)}/retry`, {
    method: 'POST',
  });
}

export async function cancelJob(jobId: string): Promise<JobActionResponse> {
  return apiFetch<JobActionResponse>(`/jobs/${encodeURIComponent(jobId)}/cancel`, {
    method: 'POST',
  });
}

export async function scanWatchInbox(): Promise<WatchInboxScanResponse> {
  return apiFetch<WatchInboxScanResponse>('/watch-inbox/scan', {
    method: 'POST',
  });
}

export async function getStats(signal?: AbortSignal): Promise<StatsResponse> {
  return apiFetch<StatsResponse>('/stats', { signal });
}

export async function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return apiFetch<HealthResponse>('/health', { signal });
}

export async function getTrendingDrops(params?: {
  status?: TrendingStatus | 'all';
  limit?: number;
  signal?: AbortSignal;
}): Promise<TrendingListResponse> {
  const qs = new URLSearchParams();
  if (params?.status) qs.set('status', params.status);
  qs.set('limit', String(params?.limit ?? 20));
  return apiFetch<TrendingListResponse>(`/trending?${qs.toString()}`, {
    signal: params?.signal,
  });
}

export async function refreshTrendingDrops(): Promise<TrendingRefreshResponse> {
  return apiFetch<TrendingRefreshResponse>('/trending/refresh', {
    method: 'POST',
  });
}

export async function keepTrendingDrop(dropId: string): Promise<TrendingActionResponse> {
  return apiFetch<TrendingActionResponse>(`/trending/${encodeURIComponent(dropId)}/keep`, {
    method: 'POST',
  });
}

export async function dismissTrendingDrop(dropId: string): Promise<TrendingActionResponse> {
  return apiFetch<TrendingActionResponse>(`/trending/${encodeURIComponent(dropId)}/dismiss`, {
    method: 'POST',
  });
}
