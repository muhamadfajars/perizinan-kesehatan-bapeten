import { request } from './api';
import type { CategoryId, FormReference, MatchSection } from './types/models';

export type DevSampleFile = {
  relpath: string;
  filename: string;
  size: number;
  category: CategoryId | 'unknown';
  subtype?: string | null;
};

export type DevSampleBatch = {
  batch: string;
  form: DevSampleFile | null;
  documents: DevSampleFile[];
};

export type DevRunTiming = {
  category: string;
  filename: string;
  seconds: number;
  cache_hit: boolean;
};

export type DevBatchResult = {
  batch: string;
  form_reference: FormReference | null;
  matching_sections: MatchSection[];
  timings: DevRunTiming[];
  form_seconds: number;
  form_cached: boolean;
  total_seconds: number;
  llm_enabled: boolean;
  vision_enabled: boolean;
  warnings: string[];
  errors: Array<{ document_id: string; category: string; filename: string; error: string }>;
  note?: string;
};

export type DevJobResult = {
  mode: 'single_batch' | 'all_batches';
  category?: string | null;
  batch_results: DevBatchResult[];
  total_seconds: number;
  llm_enabled: boolean;
  vision_enabled: boolean;
};

export type DevJob = {
  job_id: string;
  status: 'running' | 'completed' | 'failed';
  progress: number;
  message: string;
  result?: DevJobResult | null;
  error?: string | null;
};

export function devListSamples() {
  return request<{ samples_dir: string; batches: DevSampleBatch[] }>('/api/v1/dev/samples');
}

export function devCreateJob(payload: {
  batch?: string | null;
  relpaths?: string[];
  all_batches?: boolean;
  category?: string | null;
  category_override?: string | null;
  subtype_override?: string | null;
  overrides?: Record<string, { category: string; subtype?: string }>;
  use_cache: boolean;
  use_llm: boolean;
  use_vision: boolean;
}) {
  return request<DevJob>('/api/v1/dev/jobs', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

export function devJobStatus(jobId: string) {
  return request<DevJob>(`/api/v1/dev/jobs/${encodeURIComponent(jobId)}`);
}

export function devLatestJob() {
  return request<{ job: DevJob | null }>('/api/v1/dev/jobs/latest');
}

export function devClearCache(clearOcrCache = false) {
  return request<{ removed: number; cleared_ocr_cache: boolean }>('/api/v1/dev/clear-cache', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ clear_ocr_cache: clearOcrCache }),
  });
}

export async function devFetchSampleFile(relpath: string): Promise<Blob> {
  const token = (() => {
    try {
      const p = new URLSearchParams(window.location.search).get('token');
      return p?.trim() || localStorage.getItem('bapeten_api_token') || '';
    } catch {
      return '';
    }
  })();
  const headers: HeadersInit = token ? { Authorization: `Bearer ${token}` } : {};
  const base = window.location.pathname.replace(/\/+$/, '');
  const r = await fetch(`${base}/api/v1/dev/file?relpath=${encodeURIComponent(relpath)}`, {
    headers,
    cache: 'no-store',
  });
  if (!r.ok) throw new Error('Berkas sample tidak bisa dibuka');
  return await r.blob();
}
