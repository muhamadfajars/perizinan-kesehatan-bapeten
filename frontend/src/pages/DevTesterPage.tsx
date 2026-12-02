import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Clock,
  Code2,
  Eye,
  FlaskConical,
  Layers,
  LoaderCircle,
  Play,
  RefreshCw,
  Trash2,
} from 'lucide-react';
import {
  devClearCache,
  devFetchSampleFile,
  devJobStatus as devGetJob,
  devLatestJob,
  devListSamples,
  devCreateJob as devStartJob,
  type DevJob,
  type DevJobResult,
  type DevSampleBatch,
  type DevSampleFile,
} from '../devApi';
import { SectionHeading } from '../components/Common';
import { MatchingSection } from '../components/MatchingSection';
import { SourceDocumentViewer } from '../components/SourceDocumentViewer';
import { CATEGORIES, categoryById } from '../data/categories';
import { sizeLabel } from '../lib/presentation';
import type { CategoryId, MatchRow, MatchSection } from '../types/models';
import { PERSONNEL_TYPES } from '../types/models';

const DEV_JOB_STORAGE_KEY = 'bapeten_dev_job_id';

type Props = {
  onSelectDetail: (row: MatchRow, section: MatchSection) => void;
  announce: (tone: 'success' | 'warning' | 'info', message: string) => void;
};

export function DevTesterPage({ onSelectDetail, announce }: Props) {
  const [batches, setBatches] = useState<DevSampleBatch[]>([]);
  const [loadingBatches, setLoadingBatches] = useState(false);
  const [selectedBatch, setSelectedBatch] = useState('');
  const [crossCategory, setCrossCategory] = useState<string>('proteksi');
  const [categoryFilter, setCategoryFilter] = useState<string>('ALL');
  const [search, setSearch] = useState('');
  const [overrides, setOverrides] = useState<
    Record<string, { category: CategoryId; subtype?: string }>
  >({});
  const [useCache, setUseCache] = useState(true);
  const [useLlm, setUseLlm] = useState(false);
  const [useVision, setUseVision] = useState(false);
  const [activeJob, setActiveJob] = useState<DevJob | null>(null);
  const [result, setResult] = useState<DevJobResult | null>(null);
  const [viewMode, setViewMode] = useState<'ui' | 'json'>('ui');
  const [previewDoc, setPreviewDoc] = useState<{ relpath: string; title: string; page?: number } | null>(
    null,
  );
  const pollTimer = useRef<number | null>(null);

  const isRunning = activeJob?.status === 'running';

  const stopPolling = useCallback(() => {
    if (pollTimer.current !== null) {
      window.clearTimeout(pollTimer.current);
      pollTimer.current = null;
    }
  }, []);

  const pollJob = useCallback(
    async (jobId: string, silentRestore = false) => {
      stopPolling();
      try {
        const job = await devGetJob(jobId);
        setActiveJob(job);
        if (job.result) {
          setResult(job.result);
        }
        if (job.status === 'completed' && job.result) {
          if (!silentRestore) {
            const totalErrors = job.result.batch_results.reduce((acc, b) => acc + b.errors.length, 0);
            if (totalErrors) {
              announce('warning', `Selesai (${job.result.total_seconds} dtk) dengan ${totalErrors} error.`);
            } else {
              announce(
                'success',
                `Selesai dalam ${job.result.total_seconds} dtk (${job.result.batch_results.length} batch).`,
              );
            }
          }
          return;
        }
        if (job.status === 'failed') {
          if (!silentRestore) {
            announce('warning', job.error || 'Pengujian gagal.');
          }
          return;
        }
        pollTimer.current = window.setTimeout(() => void pollJob(jobId, silentRestore), 750);
      } catch (err) {
        if (!silentRestore) {
          announce('warning', err instanceof Error ? err.message : 'Gagal memantau status job dev.');
        }
      }
    },
    [announce, stopPolling],
  );

  const loadBatches = useCallback(async () => {
    setLoadingBatches(true);
    try {
      const data = await devListSamples();
      setBatches(data.batches);
      setSelectedBatch((prev) =>
        prev && data.batches.some((b) => b.batch === prev) ? prev : data.batches[0]?.batch ?? '',
      );
    } catch (err) {
      announce('warning', err instanceof Error ? err.message : 'Gagal memuat daftar sample dev.');
    } finally {
      setLoadingBatches(false);
    }
  }, [announce]);

  useEffect(() => {
    void loadBatches();
    const savedId = sessionStorage.getItem(DEV_JOB_STORAGE_KEY);
    if (savedId) {
      void pollJob(savedId, true);
    } else {
      devLatestJob()
        .then(({ job }) => {
          if (job?.job_id) {
            sessionStorage.setItem(DEV_JOB_STORAGE_KEY, job.job_id);
            void pollJob(job.job_id, true);
          }
        })
        .catch(() => {});
    }
    return () => stopPolling();
  }, [loadBatches, pollJob, stopPolling]);

  const currentBatch = useMemo(
    () => batches.find((b) => b.batch === selectedBatch) ?? null,
    [batches, selectedBatch],
  );

  const effectiveCategory = useCallback(
    (doc: DevSampleFile): CategoryId | 'unknown' => overrides[doc.relpath]?.category ?? doc.category,
    [overrides],
  );

  const effectiveSubtype = useCallback(
    (doc: DevSampleFile) => overrides[doc.relpath]?.subtype ?? doc.subtype ?? undefined,
    [overrides],
  );

  const availableCategories = useMemo(() => {
    if (!currentBatch) return [];
    const counts = new Map<string, number>();
    for (const d of currentBatch.documents) {
      const cat = effectiveCategory(d);
      counts.set(cat, (counts.get(cat) ?? 0) + 1);
    }
    return [...counts.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  }, [currentBatch, effectiveCategory]);

  const visibleDocs = useMemo(() => {
    if (!currentBatch) return [];
    const q = search.trim().toLowerCase();
    return currentBatch.documents.filter((d) => {
      const cat = effectiveCategory(d);
      if (categoryFilter !== 'ALL' && cat !== categoryFilter) return false;
      if (q && !d.filename.toLowerCase().includes(q) && !cat.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [currentBatch, categoryFilter, search, effectiveCategory]);

  const runDocs = async (docs: DevSampleFile[]) => {
    if (!currentBatch || !docs.length) return;
    try {
      const single = docs.length === 1 ? docs[0] : null;
      const singleOverride = single ? overrides[single.relpath] : undefined;
      const job = await devStartJob({
        all_batches: false,
        batch: currentBatch.batch,
        relpaths: docs.map((d) => d.relpath),
        category_override: singleOverride?.category ?? null,
        subtype_override: singleOverride?.subtype ?? null,
        use_cache: useCache,
        use_llm: useLlm,
        use_vision: useVision,
      });
      sessionStorage.setItem(DEV_JOB_STORAGE_KEY, job.job_id);
      setResult(null);
      setActiveJob(job);
      void pollJob(job.job_id, false);
    } catch (err) {
      announce('warning', err instanceof Error ? err.message : 'Gagal memulai uji sample.');
    }
  };

  const runCrossBatchCategory = async () => {
    if (!crossCategory) return;
    try {
      const job = await devStartJob({
        all_batches: true,
        category: crossCategory,
        use_cache: useCache,
        use_llm: useLlm,
        use_vision: useVision,
      });
      sessionStorage.setItem(DEV_JOB_STORAGE_KEY, job.job_id);
      setResult(null);
      setActiveJob(job);
      void pollJob(job.job_id, false);
    } catch (err) {
      announce('warning', err instanceof Error ? err.message : 'Gagal memulai uji lintas batch.');
    }
  };

  const handleClearCache = async (includeOcr: boolean) => {
    try {
      const res = await devClearCache(includeOcr);
      announce(
        'info',
        `Cache dibersihkan (${res.removed} entri${includeOcr ? ', termasuk OCR cache' : ''}).`,
      );
    } catch (err) {
      announce('warning', err instanceof Error ? err.message : 'Gagal membersihkan cache.');
    }
  };

  const openSampleExternal = useCallback(
    async (relpath: string, page?: number) => {
      try {
        const blob = await devFetchSampleFile(relpath);
        const url = URL.createObjectURL(blob) + (page ? `#page=${page}` : '');
        window.open(url, '_blank', 'noopener');
      } catch (err) {
        announce('warning', err instanceof Error ? err.message : 'Gagal membuka berkas.');
      }
    },
    [announce],
  );

  return (
    <section className="page-section dev-tester-section" id="dev">
      <SectionHeading
        eyebrow="MODE DEVELOPER · PENGUJIAN CEPAT"
        title="Dev Sample Tester"
        description="Uji per dokumen, per kategori, atau serentak lintas semua 6 batch langsung dari backend/samples/. Proses tetap berjalan dan pulih otomatis jika halaman di-refresh."
        action={
          <div className="dev-header-actions">
            <button
              type="button"
              className="button button-secondary"
              disabled={loadingBatches || isRunning}
              onClick={() => void loadBatches()}
            >
              <RefreshCw size={15} />
              Muat Ulang Sample
            </button>
            <button
              type="button"
              className="button button-secondary"
              disabled={isRunning}
              onClick={() => void handleClearCache(false)}
              title="Hapus cache formulir dan hasil evaluasi; cache OCR halaman tetap disimpan"
            >
              <Trash2 size={15} />
              Hapus Cache Eval
            </button>
            <button
              type="button"
              className="button button-secondary"
              disabled={isRunning}
              onClick={() => void handleClearCache(true)}
              title="Hapus seluruh cache termasuk cache OCR halaman"
            >
              Reset Semua Cache
            </button>
          </div>
        }
      />

      <div className="surface dev-cross-batch-bar">
        <div className="dev-cross-batch-left">
          <Layers size={18} />
          <div>
            <strong>Uji 1 Kategori Lintas Semua Batch ({batches.length} Batch)</strong>
            <div className="dev-doc-meta">
              Menjalankan evaluasi kategori terpilih pada seluruh batch (tetap lanjut jika di-refresh).
            </div>
          </div>
        </div>
        <div className="dev-cross-batch-actions">
          <select
            aria-label="Kategori untuk uji lintas semua batch"
            className="dev-select"
            value={crossCategory}
            disabled={isRunning}
            onChange={(e) => setCrossCategory(e.target.value)}
          >
            {CATEGORIES.filter((c) => c.id !== 'formulir').map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
          <button
            type="button"
            className="button button-primary"
            disabled={isRunning || !batches.length}
            onClick={() => void runCrossBatchCategory()}
          >
            {isRunning ? <LoaderCircle className="analysis-spinner" size={16} /> : <Play size={15} />}
            Uji di Semua {batches.length} Batch
          </button>
        </div>
      </div>

      {isRunning && activeJob && (
        <div className="surface dev-progress-banner" role="status">
          <div className="dev-progress-head">
            <LoaderCircle className="analysis-spinner" size={16} />
            <strong>{activeJob.message}</strong>
            <span>{activeJob.progress}%</span>
          </div>
          <div className="dev-progress-track">
            <div className="dev-progress-fill" style={{ width: `${activeJob.progress}%` }} />
          </div>
        </div>
      )}

      <div className="surface dev-controls-bar">
        <div className="dev-batch-picker">
          <label htmlFor="dev-batch-select">Batch Sample ({batches.length})</label>
          <select
            id="dev-batch-select"
            className="dev-select"
            value={selectedBatch}
            disabled={loadingBatches || isRunning}
            onChange={(e) => {
              setSelectedBatch(e.target.value);
              setCategoryFilter('ALL');
            }}
          >
            {batches.map((b) => (
              <option key={b.batch} value={b.batch}>
                {b.batch} ({b.documents.length} dok)
              </option>
            ))}
          </select>
          {currentBatch?.form && (
            <span className="dev-form-pill" title={currentBatch.form.filename}>
              Acuan: {currentBatch.form.filename}
            </span>
          )}
        </div>

        <div className="dev-toggles">
          <label className="dev-toggle">
            <input
              type="checkbox"
              checked={useCache}
              disabled={isRunning}
              onChange={(e) => setUseCache(e.target.checked)}
            />
            <span>Cache Evaluasi</span>
          </label>
          <label className="dev-toggle">
            <input
              type="checkbox"
              checked={useLlm}
              disabled={isRunning}
              onChange={(e) => setUseLlm(e.target.checked)}
            />
            <span>LLM (Qwen)</span>
          </label>
          <label className="dev-toggle">
            <input
              type="checkbox"
              checked={useVision}
              disabled={isRunning}
              onChange={(e) => setUseVision(e.target.checked)}
            />
            <span>Vision OCR</span>
          </label>
        </div>
      </div>

      <div className="surface dev-docs-card">
        <div className="dev-docs-toolbar">
          <div className="dev-cat-pills" role="group" aria-label="Filter kategori sample">
            <button
              type="button"
              className={`dev-pill ${categoryFilter === 'ALL' ? 'active' : ''}`}
              onClick={() => setCategoryFilter('ALL')}
            >
              Semua ({currentBatch?.documents.length ?? 0})
            </button>
            {availableCategories.map(([cat, count]) => (
              <button
                key={cat}
                type="button"
                className={`dev-pill ${categoryFilter === cat ? 'active' : ''}`}
                onClick={() => setCategoryFilter(cat)}
              >
                {categoryById(cat)?.name ?? cat} ({count})
              </button>
            ))}
          </div>

          <div className="dev-docs-search-row">
            <input
              type="search"
              className="dev-search-input"
              placeholder="Cari nama berkas..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
            {categoryFilter !== 'ALL' && visibleDocs.length > 0 && (
              <button
                type="button"
                className="button button-primary"
                disabled={isRunning}
                onClick={() => void runDocs(visibleDocs)}
              >
                <Play size={15} />
                Uji {visibleDocs.length} Dokumen ({categoryFilter})
              </button>
            )}
          </div>
        </div>

        <div className="table-scroll">
          <table className="dev-docs-table">
            <thead>
              <tr>
                <th scope="col">Berkas Sample</th>
                <th scope="col">Kategori (Override Opsional)</th>
                <th scope="col" className="dev-col-actions">
                  Aksi
                </th>
              </tr>
            </thead>
            <tbody>
              {visibleDocs.map((doc) => {
                const cat = effectiveCategory(doc);
                const sub = effectiveSubtype(doc);
                return (
                  <tr key={doc.relpath}>
                    <td>
                      <div className="dev-doc-name">{doc.filename}</div>
                      <div className="dev-doc-meta">
                        {sizeLabel(doc.size)}
                        {sub ? ` · ${sub}` : ''}
                      </div>
                    </td>
                    <td>
                      <div className="dev-override-controls">
                        <select
                          aria-label={`Kategori untuk ${doc.filename}`}
                          className="dev-select dev-select-sm"
                          value={cat}
                          disabled={isRunning}
                          onChange={(e) => {
                            const nextCat = e.target.value as CategoryId;
                            setOverrides((prev) => ({
                              ...prev,
                              [doc.relpath]: {
                                category: nextCat,
                                subtype: nextCat === 'personel' ? PERSONNEL_TYPES[0] : undefined,
                              },
                            }));
                          }}
                        >
                          {cat === 'unknown' && <option value="unknown">Auto (baca isi saat uji)</option>}
                          {CATEGORIES.filter((c) => c.id !== 'formulir').map((c) => (
                            <option key={c.id} value={c.id}>
                              {c.name}
                            </option>
                          ))}
                        </select>
                        {cat === 'personel' && (
                          <select
                            aria-label={`Subjenis personel untuk ${doc.filename}`}
                            className="dev-select dev-select-sm"
                            value={sub ?? PERSONNEL_TYPES[0]}
                            disabled={isRunning}
                            onChange={(e) =>
                              setOverrides((prev) => ({
                                ...prev,
                                [doc.relpath]: { category: 'personel', subtype: e.target.value },
                              }))
                            }
                          >
                            {PERSONNEL_TYPES.map((pt) => (
                              <option key={pt} value={pt}>
                                {pt}
                              </option>
                            ))}
                          </select>
                        )}
                      </div>
                    </td>
                    <td className="dev-col-actions">
                      <button
                        type="button"
                        className="button button-primary dev-btn-sm"
                        disabled={isRunning}
                        onClick={() => void runDocs([doc])}
                      >
                        <Play size={14} />
                        Uji
                      </button>
                      <button
                        type="button"
                        className="button button-secondary dev-btn-sm"
                        onClick={() => setPreviewDoc({ relpath: doc.relpath, title: doc.filename })}
                      >
                        <Eye size={14} />
                        Lihat
                      </button>
                    </td>
                  </tr>
                );
              })}
              {!visibleDocs.length && (
                <tr>
                  <td colSpan={3} className="dev-empty-cell">
                    {loadingBatches ? 'Memuat daftar sample...' : 'Tidak ada dokumen yang cocok dengan filter.'}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      </div>

      {result && (
        <div className="dev-results-wrap">
          <div className="surface dev-timing-bar">
            <div className="dev-timing-summary">
              <Clock size={16} />
              <strong>Total: {result.total_seconds.toFixed(2)} dtk</strong>
              {result.category && (
                <span>· {categoryById(result.category)?.name ?? result.category}</span>
              )}
              <span>· {result.batch_results.length} batch</span>
              <span>
                · LLM: {result.llm_enabled ? 'ON' : 'OFF'} · Vision: {result.vision_enabled ? 'ON' : 'OFF'}
              </span>
            </div>
            <div className="dev-view-switch" role="tablist" aria-label="Mode tampilan hasil">
              <button
                type="button"
                role="tab"
                aria-selected={viewMode === 'ui'}
                className={`dev-pill ${viewMode === 'ui' ? 'active' : ''}`}
                onClick={() => setViewMode('ui')}
              >
                <FlaskConical size={14} />
                Tampilan Evaluator
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={viewMode === 'json'}
                className={`dev-pill ${viewMode === 'json' ? 'active' : ''}`}
                onClick={() => setViewMode('json')}
              >
                <Code2 size={14} />
                Raw JSON
              </button>
            </div>
          </div>

          {viewMode === 'ui' ? (
            <div className="dev-batch-results-list">
              {result.batch_results.map((br) => (
                <details key={br.batch} className="surface dev-batch-result-card" open>
                  <summary className="dev-batch-result-summary">
                    <div>
                      <strong>{br.batch}</strong>
                      <span className="dev-doc-meta">
                        {' '}
                        · {br.total_seconds.toFixed(2)} dtk (Form: {br.form_seconds.toFixed(2)} dtk{' '}
                        {br.form_cached ? 'cache' : 'fresh'})
                      </span>
                    </div>
                    <div className="dev-batch-badges">
                      {br.timings.map((t, idx) => (
                        <span key={`${t.filename}-${idx}`} className="dev-mini-badge">
                          {t.seconds.toFixed(2)}s {t.cache_hit ? 'cache' : 'fresh'}
                        </span>
                      ))}
                      {br.errors.length > 0 && (
                        <span className="dev-mini-badge is-error">{br.errors.length} error</span>
                      )}
                    </div>
                  </summary>
                  <div className="dev-batch-result-body">
                    {br.note && <p className="dev-doc-meta">{br.note}</p>}
                    {br.errors.length > 0 && (
                      <div className="dev-error-box">
                        {br.errors.map((e, idx) => (
                          <div key={`${e.document_id}-${idx}`}>
                            <strong>{e.filename}</strong> ({e.category}): {e.error}
                          </div>
                        ))}
                      </div>
                    )}
                    <div className="matching-sections-list">
                      {br.matching_sections.map((section) => (
                        <MatchingSection
                          key={`${br.batch}-${section.id}`}
                          section={section}
                          search=""
                          filter="ALL"
                          expandedByDefault={true}
                          onRowClick={(r, s) => onSelectDetail(r, s)}
                          openEvidence={(docId, page) => void openSampleExternal(docId, page)}
                          loadSourceDocument={(docId) => devFetchSampleFile(docId)}
                        />
                      ))}
                    </div>
                  </div>
                </details>
              ))}
            </div>
          ) : (
            <pre className="surface dev-json-pre">{JSON.stringify(result, null, 2)}</pre>
          )}
        </div>
      )}

      {previewDoc && (
        <SourceDocumentViewer
          documentId={previewDoc.relpath}
          page={previewDoc.page}
          title={previewDoc.title}
          loadDocument={(docId) => devFetchSampleFile(docId)}
          openExternal={(docId, page) => void openSampleExternal(docId, page)}
          close={() => setPreviewDoc(null)}
        />
      )}
    </section>
  );
}
