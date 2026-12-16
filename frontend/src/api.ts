import type { CategoryId, ExtraCategory, FormReference, MatchSection } from './types/models';
const API_BASE = (() => {
  const envUrl = (import.meta.env.VITE_API_URL as string | undefined)?.replace(/\/$/, '');
  if (envUrl) return envUrl;
  const path = window.location.pathname.replace(/\/+$/, '');
  return path || '';
})();
let authToken = (() => {
  try {
    const params = new URLSearchParams(window.location.search);
    const queryToken = params.get('token');
    if (queryToken && queryToken.trim()) {
      return queryToken.trim();
    }
    return localStorage.getItem('bapeten_api_token') || '';
  } catch {
    return '';
  }
})();
const previewBlobCache = new Map<string, Promise<Blob>>();
const evidencePageCache = new Map<string, Promise<Blob>>();

function cachedBlobFetch(
  cache: Map<string, Promise<Blob>>,
  key: string,
  maxEntries: number,
  url: string,
  errorMessage: string,
): Promise<Blob> {
  const existing = cache.get(key);
  if (existing) {
    // Refresh LRU order.
    cache.delete(key);
    cache.set(key, existing);
    return existing;
  }
  const headers: HeadersInit = authToken ? { Authorization: `Bearer ${authToken}` } : {};
  const pending = fetch(url, { headers, cache: 'no-store' })
    .then((r) => {
      if (!r.ok) throw new Error(errorMessage);
      return r.blob();
    })
    .catch((err) => {
      cache.delete(key);
      throw err;
    });
  if (cache.size >= maxEntries) {
    const oldestKey = cache.keys().next().value;
    if (oldestKey !== undefined) cache.delete(oldestKey);
  }
  cache.set(key, pending);
  return pending;
}

export function setApiToken(token: string) {
  authToken = token.trim();
  previewBlobCache.clear();
  evidencePageCache.clear();
}
export type StoredDocument = {
  id: string;
  category: CategoryId;
  subtype?: string;
  extra_categories?: Array<{ category: CategoryId; subtype?: string | null }>;
  filename: string;
  size: number;
  sha256: string;
  uploaded: number;
};
export type AnalysisResult = {
  application_id: string;
  job_id: string;
  result_version: string;
  source: 'backend';
  form_reference: FormReference;
  matching_sections: MatchSection[];
  errors: Array<{ document_id: string; category: CategoryId; filename: string; error: string }>;
  warnings: string[];
  total_documents: number;
  analyzed_documents: number;
  finished_at: number;
  document_fingerprint: [string, string][];
};
export type AnalysisJob = {
  id: string;
  status: 'queued' | 'running' | 'completed' | 'failed';
  progress: number;
  message: string;
  error: string | null;
};
export class ApiError extends Error {
  constructor(
    message: string,
    public status: number,
  ) {
    super(message);
  }
}
export async function request<T>(path: string, options: RequestInit = {}): Promise<T> {
  const headers = new Headers(options.headers);
  if (authToken) headers.set('Authorization', `Bearer ${authToken}`);
  const response = await fetch(API_BASE + path, { ...options, headers, cache: 'no-store' });
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: string } | null;
    throw new ApiError(body?.detail || `HTTP ${response.status}: ${response.statusText}`, response.status);
  }
  if (response.status === 204) return null as T;
  return response.json() as Promise<T>;
}
export function newApplication() {
  return request<{ application_id: string }>('/api/v1/applications', { method: 'POST' });
}
async function monitoringRequest<T>(path: string, signal?: AbortSignal): Promise<T> {
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (signal?.aborted) controller.abort();
  signal?.addEventListener('abort', abort, { once: true });
  const timer = window.setTimeout(abort, 15000);
  try {
    return await request<T>(path, { signal: controller.signal });
  } finally {
    window.clearTimeout(timer);
    signal?.removeEventListener('abort', abort);
  }
}
export function listFiles(aid: string, signal?: AbortSignal) {
  return monitoringRequest<{ documents: StoredDocument[] }>(`/api/v1/applications/${aid}/documents`, signal);
}
export function uploadFile(
  aid: string,
  category: CategoryId | string,
  file: File,
  subtype?: string,
  extraCategories?: ExtraCategory[],
) {
  const data = new FormData();
  if (category && category !== 'auto') data.append('category', category);
  if (subtype) data.append('subtype', subtype);
  if (extraCategories?.length) {
    data.append(
      'extra_categories',
      JSON.stringify(
        extraCategories.map((item) => ({ category: item.category, subtype: item.subtype ?? null })),
      ),
    );
  }
  data.append('file', file);
  return request<{ document: StoredDocument }>(`/api/v1/applications/${aid}/documents`, {
    method: 'POST',
    body: data,
  });
}
export type ClassifyResponse = {
  filename: string;
  category: CategoryId | 'unknown';
  subtype?: string;
  extra_categories?: Array<{ category: CategoryId; subtype?: string | null }>;
  layer: 1 | 2 | 0;
  reason: string;
  confidence: number;
};
export async function classifyFile(file: File, signal?: AbortSignal) {
  const controller = new AbortController();
  const abort = () => controller.abort(signal?.reason);
  if (signal?.aborted) abort();
  else signal?.addEventListener('abort', abort, { once: true });
  const timer = window.setTimeout(
    () => controller.abort(new DOMException('signal timed out', 'TimeoutError')),
    90000,
  );
  const data = new FormData();
  data.append('file', file);
  try {
    return await request<ClassifyResponse>('/api/v1/classify', {
      method: 'POST',
      body: data,
      signal: controller.signal,
    });
  } finally {
    window.clearTimeout(timer);
    signal?.removeEventListener('abort', abort);
  }
}
export function deleteFile(aid: string, did: string) {
  return request<{ deleted: boolean }>(`/api/v1/applications/${aid}/documents/${did}`, { method: 'DELETE' });
}
export function updateFileCategory(
  aid: string,
  did: string,
  category: CategoryId,
  subtype?: string,
  extraCategories?: ExtraCategory[],
) {
  return request<{ document: StoredDocument }>(`/api/v1/applications/${aid}/documents/${did}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      category,
      subtype: subtype ?? null,
      extra_categories: (extraCategories ?? []).map((item) => ({
        category: item.category,
        subtype: item.subtype ?? null,
      })),
    }),
  });
}
export function analyze(aid: string) {
  return request<{ job_id: string; status: string; progress: number }>(
    `/api/v1/applications/${aid}/analyses`,
    { method: 'POST' },
  );
}
export function jobStatus(aid: string, jid: string, signal?: AbortSignal) {
  return monitoringRequest<AnalysisJob>(`/api/v1/applications/${aid}/jobs/${jid}`, signal);
}
export function latestJob(aid: string, signal?: AbortSignal) {
  return monitoringRequest<{ job: AnalysisJob | null }>(`/api/v1/applications/${aid}/jobs/latest`, signal);
}
export function jobResults(aid: string, jid: string, signal?: AbortSignal) {
  return monitoringRequest<AnalysisResult>(`/api/v1/applications/${aid}/jobs/${jid}/results`, signal);
}
export function fetchResults(aid: string) {
  return request<AnalysisResult>(`/api/v1/applications/${aid}/results`);
}
export async function fetchFile(aid: string, did: string) {
  const headers: HeadersInit = authToken ? { Authorization: `Bearer ${authToken}` } : {};
  const r = await fetch(`${API_BASE}/api/v1/applications/${aid}/documents/${did}/file`, {
    headers,
    cache: 'no-store',
  });
  if (!r.ok) throw new Error('Dokumen tidak bisa dibuka');
  return await r.blob();
}

export function fetchPreviewFile(aid: string, did: string) {
  return cachedBlobFetch(
    previewBlobCache,
    `${aid}:${did}`,
    24,
    `${API_BASE}/api/v1/applications/${aid}/documents/${did}/preview`,
    'Pratinjau bukti tidak dapat ditampilkan',
  );
}

export function fetchEvidencePage(aid: string, did: string, page: number) {
  return cachedBlobFetch(
    evidencePageCache,
    `${aid}:${did}:${page}`,
    60,
    `${API_BASE}/api/v1/applications/${aid}/documents/${did}/evidence-page/${page}`,
    `Halaman ${page} tidak bisa ditampilkan`,
  );
}

export type DocumentSearchMatch = { page: number; snippet: string };

export async function searchDocumentText(did: string, query: string, signal?: AbortSignal): Promise<DocumentSearchMatch[]> {
  const aid = sessionStorage.getItem('bapeten_application_id');
  const q = query.trim();
  if (!aid || q.length < 2) return [];
  const data = await request<{ matches?: DocumentSearchMatch[] }>(
    `/api/v1/applications/${aid}/documents/${did}/search?q=${encodeURIComponent(q)}`,
    { signal },
  );
  return Array.isArray(data.matches) ? data.matches : [];
}
