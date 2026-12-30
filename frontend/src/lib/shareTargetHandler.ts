import type { ShareIngestResponse } from '../types/api';
import { addPendingShare, type PendingShareFile, type PendingShareRecord } from './pocketDeckDb';

export interface ExtractedSharePayload {
  title: string;
  text: string;
  url: string;
  files: File[];
}

export interface ShareTargetDeps {
  fetchFn?: typeof fetch;
  savePendingShare?: (rec: Omit<PendingShareRecord, 'local_id'>) => Promise<number>;
  apiEndpoint?: string;
}

const URL_EXTRACT_RE = /https?:\/\/[^\s<>"{}|\\^`[\]]+/i;
const TRAILING_PUNCT_RE = /[.,)!;:'"]+$/;

export function isShareTargetPostRequest(request: Request): boolean {
  if (request.method.toUpperCase() !== 'POST') return false;
  try {
    const parsed = new URL(request.url);
    return parsed.pathname === '/share-target';
  } catch {
    return false;
  }
}

/**
 * Extracts the first HTTP(S) URL across Android share candidates (`url`, `text`, `title`).
 * Handles the common Android Instagram/Reddit/YouTube quirk where the URL arrives inside `text`.
 */
export function extractFirstUrl(...candidates: Array<string | null | undefined>): string {
  for (const candidate of candidates) {
    if (!candidate) continue;
    const match = candidate.match(URL_EXTRACT_RE);
    if (match?.[0]) {
      return match[0].replace(TRAILING_PUNCT_RE, '');
    }
  }
  return '';
}

export function extractShareFormData(formData: FormData): ExtractedSharePayload {
  const title = String(formData.get('title') ?? '').trim();
  const text = String(formData.get('text') ?? '').trim();
  const url = String(formData.get('url') ?? '').trim();

  const files: File[] = [];
  for (const fieldName of ['media', 'files']) {
    for (const entry of formData.getAll(fieldName)) {
      if (
        entry != null &&
        typeof entry !== 'string' &&
        typeof entry.size === 'number' &&
        entry.size > 0
      ) {
        files.push(entry as File);
      }
    }
  }

  return { title, text, url, files };
}

export function createSeeOtherRedirect(requestUrl: string, targetPath: string): Response {
  const absoluteTarget = new URL(targetPath, requestUrl).toString();
  return new Response(null, {
    status: 303,
    headers: {
      Location: absoluteTarget,
    },
  });
}

/**
 * Handles Android Web Share Target v2 `POST /share-target` with zero mandatory tagging.
 * Forwards to `POST /api/v1/ingest/share` when online, or persists to IndexedDB `pending_shares`
 * when offline or experiencing a 5xx outage, always returning an HTTP 303 See Other redirect.
 */
export async function handleShareTargetPost(
  request: Request,
  deps?: ShareTargetDeps
): Promise<Response> {
  const fetchFn = deps?.fetchFn ?? globalThis.fetch.bind(globalThis);
  const savePendingShare = deps?.savePendingShare ?? addPendingShare;
  const apiEndpoint = deps?.apiEndpoint ?? '/api/v1/ingest/share';

  let extracted: ExtractedSharePayload;
  try {
    const formData = await request.formData();
    extracted = extractShareFormData(formData);
  } catch {
    return createSeeOtherRedirect(request.url, '/share-target?status=error&reason=invalid_form');
  }

  const { title, text, url, files } = extracted;
  if (!title && !text && !url && files.length === 0) {
    return createSeeOtherRedirect(request.url, '/share-target?status=error&reason=empty_payload');
  }

  const effectiveUrl = extractFirstUrl(url, text, title);

  const forwardData = new FormData();
  if (title) forwardData.append('title', title);
  if (text) forwardData.append('text', text);
  if (effectiveUrl) forwardData.append('url', effectiveUrl);
  for (const file of files) {
    forwardData.append('media', file, file.name);
  }

  let shouldSaveOffline = false;
  const timeoutMs = files.length > 0 ? 45_000 : 12_000;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const endpointUrl = new URL(apiEndpoint, request.url).toString();
    const res = await fetchFn(endpointUrl, {
      method: 'POST',
      body: forwardData,
      signal: controller.signal,
    });

    if (res.ok) {
      const params = new URLSearchParams({ status: 'queued' });
      try {
        const body = (await res.json()) as Partial<ShareIngestResponse>;
        if (body.deduplicated) params.set('deduplicated', '1');
        if (body.detected_channel) params.set('channel', body.detected_channel);
        if (Array.isArray(body.job_ids) && body.job_ids[0]) {
          params.set('job_id', body.job_ids[0]);
        }
      } catch {
        // Non-JSON 2xx still counts as queued
      }
      return createSeeOtherRedirect(request.url, `/share-target?${params.toString()}`);
    }

    if (res.status >= 400 && res.status < 500) {
      return createSeeOtherRedirect(request.url, `/share-target?status=error&code=${res.status}`);
    }

    // 5xx backend outage -> queue offline so user share is never lost
    shouldSaveOffline = true;
  } catch {
    // Offline or unreachable network -> queue offline
    shouldSaveOffline = true;
  } finally {
    clearTimeout(timer);
  }

  if (shouldSaveOffline) {
    try {
      const serializedFiles: PendingShareFile[] = files.map((file) => ({
        name: file.name || 'shared-media',
        type: file.type || 'application/octet-stream',
        blob: file,
      }));
      await savePendingShare({
        title,
        text,
        url: effectiveUrl,
        files: serializedFiles,
        created_at: new Date().toISOString(),
      });
      return createSeeOtherRedirect(request.url, '/share-target?status=offline_queued');
    } catch {
      return createSeeOtherRedirect(
        request.url,
        '/share-target?status=error&reason=storage_failed'
      );
    }
  }

  return createSeeOtherRedirect(request.url, '/share-target?status=error');
}
