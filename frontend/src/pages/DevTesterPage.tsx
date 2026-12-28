import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ChevronDown,
  Clock,
  Code2,
  Eye,
  FileText,
  FlaskConical,
  FolderOpen,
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
import { MatchingSection } from '../components/MatchingSection';
import { SourceDocumentViewer } from '../components/SourceDocumentViewer';
import { CATEGORIES, categoryById } from '../data/categories';
import { sortMatchingSections } from '../lib/matching';
import { sizeLabel } from '../lib/presentation';
import type { CategoryId, MatchRow, MatchSection } from '../types/models';
import { PERSONNEL_TYPES } from '../types/models';

const DEV_JOB_STORAGE_KEY = 'bapeten_dev_job_id';
const DEV_MODE_STORAGE_KEY = 'bapeten_dev_test_mode';

type TestMode = 'cross' | 'batch';

type Props = {
  onSelectDetail: (row: MatchRow, section: MatchSection) => void;
  announce: (tone: 'success' | 'warning' | 'info', message: string) => void;
};

export function DevTesterPage({ onSelectDetail, announce }: Props) {
  const [testMode, setTestMode] = useState<TestMode>(() => {
    const saved = sessionStorage.getItem(DEV_MODE_STORAGE_KEY);
    return saved === 'batch' ? 'batch' : 'cross';
  });
  const [batches, setBatches] = useState<DevSampleBatch[]>([]);
  const [loadingBatches, setLoadingBatches] = useState(false);
  const [selectedBatch, setSelectedBatch] = useState('');
  const [crossCategory, setCrossCategory] = useState<string>('proteksi');
  const [categoryFilter, setCategoryFilter] = useState<string>('ALL');
  const [search, setSearch] = useState('');
  const [overrides, setOverrides] = useState<
    Record<string, { category: CategoryId; subtype?: string }>
  >({});
  const [excludedDocs, setExcludedDocs] = useState<Record<string, boolean>>(() => {
    try {
      const raw = window.localStorage.getItem('bapeten.devExcludedDocs');
      const parsed = raw ? JSON.parse(raw) : null;
      return parsed && typeof parsed === 'object' ? (parsed as Record<string, boolean>) : {};
    } catch {
      return {};
    }
  });
  const toggleExcluded = useCallback((relpath: string, include: boolean) => {
    setExcludedDocs((prev) => {
      const next = { ...prev };
      if (include) {
        delete next[relpath];
      } else {
        next[relpath] = true;
      }
      try {
        window.localStorage.setItem('bapeten.devExcludedDocs', JSON.stringify(next));
      } catch {
        // Ignore storage errors in restricted contexts.
      }
      return next;
    });
  }, []);
  const toggleAllVisible = useCallback((docs: DevSampleFile[], include: boolean) => {
    setExcludedDocs((prev) => {
      const next = { ...prev };
      for (const d of docs) {
        if (include) {
          delete next[d.relpath];
        } else {
          next[d.relpath] = true;
        }
      }
      try {
        window.localStorage.setItem('bapeten.devExcludedDocs', JSON.stringify(next));
      } catch {
        // Ignore storage errors in restricted contexts.
      }
      return next;
    });
  }, []);
  const [useCache, setUseCache] = useState(true);
  const [useLlm, setUseLlm] = useState(true);
  const [useVision, setUseVision] = useState(true);
  const [activeJob, setActiveJob] = useState<DevJob | null>(null);
  const [result, setResult] = useState<DevJobResult | null>(null);
  const [viewMode, setViewMode] = useState<'ui' | 'json'>('ui');
  const [expandedBatches, setExpandedBatches] = useState<Record<string, boolean>>({});
  const [previewDoc, setPreviewDoc] = useState<{ relpath: string; title: string; page?: number } | null>(
    null,
  );
  const pollTimer = useRef<number | null>(null);

  const isRunning = activeJob?.status === 'running';

  const switchMode = useCallback((mode: TestMode) => {
    setTestMode(mode);
    sessionStorage.setItem(DEV_MODE_STORAGE_KEY, mode);
  }, []);

  const stopPolling = useCallback(() => {
    if (pollTimer.current !== null) {
      window.clearTimeout(pollTimer.current);
      pollTimer.current = null;
    }
  }, []);

  const applyResult = useCallback((nextResult: DevJobResult) => {
    setResult(nextResult);
    setExpandedBatches((prev) => {
      const next: Record<string, boolean> = {};
      for (const br of nextResult.batch_results) {
        next[br.batch] = prev[br.batch] ?? true;
      }
      return next;
    });
  }, []);

  const pollJob = useCallback(
    async (jobId: string, silentRestore = false) => {
      stopPolling();
      try {
        const job = await devGetJob(jobId);
        setActiveJob(job);
        if (job.result) {
          applyResult(job.result);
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
    [announce, applyResult, stopPolling],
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

  const selectedVisibleDocs = useMemo(
    () => visibleDocs.filter((d) => !excludedDocs[d.relpath]),
    [visibleDocs, excludedDocs],
  );
  const excludedVisibleCount = visibleDocs.length - selectedVisibleDocs.length;
  const allVisibleSelected = visibleDocs.length > 0 && excludedVisibleCount === 0;
  const someVisibleSelected = selectedVisibleDocs.length > 0 && excludedVisibleCount > 0;

  const runDocs = async (docs: DevSampleFile[]) => {
    if (!currentBatch || !docs.length) return;
    try {
      const single = docs.length === 1 ? docs[0] : null;
      const singleOverride = single ? overrides[single.relpath] : undefined;
      const batchOverrides: Record<string, { category: string; subtype?: string }> = {};
      for (const d of docs) {
        const ov = overrides[d.relpath];
        if (ov) batchOverrides[d.relpath] = ov;
      }
      const job = await devStartJob({
        all_batches: false,
        batch: currentBatch.batch,
        relpaths: docs.map((d) => d.relpath),
        category_override: singleOverride?.category ?? null,
        subtype_override: singleOverride?.subtype ?? null,
        overrides: batchOverrides,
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
      const res = await devClearCache({ clearOcrCache: includeOcr });
      announce(
        'info',
        `Cache dibersihkan (${res.removed} entri${includeOcr ? ', termasuk OCR cache' : ''}).`,
      );
    } catch (err) {
      announce('warning', err instanceof Error ? err.message : 'Gagal membersihkan cache.');
    }
  };

  const handleClearBatchCache = async (batchName: string) => {
    if (!batchName) return;
    try {
      const res = await devClearCache({ batches: [batchName] });
      announce(
        'info',
        `Cache batch "${batchName}" dibersihkan (${res.removed} entri; cache OCR dan batch lain tetap disimpan).`,
      );
    } catch (err) {
      announce('warning', err instanceof Error ? err.message : 'Gagal membersihkan cache batch.');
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

  const allBatchesExpanded = useMemo(() => {
    if (!result?.batch_results.length) return false;
    return result.batch_results.every((br) => expandedBatches[br.batch] !== false);
  }, [result, expandedBatches]);

  const toggleAllBatches = () => {
    if (!result) return;
    const nextOpen = !allBatchesExpanded;
    const next: Record<string, boolean> = {};
    for (const br of result.batch_results) {
      next[br.batch] = nextOpen;
    }
    setExpandedBatches(next);
  };

  return (
    <section className="dev-tester-section" id="dev">
      <div className="dev-page-header">
        <div className="dev-page-heading">
          <h1>Dev Sample Tester</h1>
          <p>
            Jalankan evaluasi langsung dari <code>backend/samples/</code> tanpa unggah manual. Proses
            tetap berjalan dan pulih otomatis jika halaman dimuat ulang.
          </p>
        </div>
        <div className="dev-header-actions">
          <button
            type="button"
            className="button button-secondary dev-util-btn"
            disabled={loadingBatches || isRunning}
            onClick={() => void loadBatches()}
          >
            <RefreshCw size={14} aria-hidden="true" />
            Muat Ulang
          </button>
          <button
            type="button"
            className="button button-secondary dev-util-btn"
            disabled={isRunning}
            onClick={() => void handleClearCache(false)}
            title="Hapus cache formulir dan hasil evaluasi; cache OCR halaman tetap disimpan"
          >
            <Trash2 size={14} aria-hidden="true" />
            Hapus Cache Eval
          </button>
          <button
            type="button"
            className="button button-secondary dev-util-btn"
            disabled={isRunning}
            onClick={() => void handleClearCache(true)}
            title="Hapus seluruh cache termasuk cache OCR halaman"
          >
            Reset Semua Cache
          </button>
        </div>
      </div>

      <div className="surface dev-control-panel">
        <div className="dev-panel-top">
          <div className="dev-mode-tabs" role="tablist" aria-label="Mode pengujian sample">
            <button
              type="button"
              role="tab"
              aria-selected={testMode === 'cross'}
              className={`dev-mode-tab ${testMode === 'cross' ? 'active' : ''}`}
              onClick={() => switchMode('cross')}
            >
              <Layers size={15} aria-hidden="true" />
              <span>Uji Lintas Batch ({batches.length})</span>
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={testMode === 'batch'}
              className={`dev-mode-tab ${testMode === 'batch' ? 'active' : ''}`}
              onClick={() => switchMode('batch')}
            >
              <FolderOpen size={15} aria-hidden="true" />
              <span>Uji per Batch &amp; Berkas</span>
            </button>
          </div>

          <div className="dev-engine-strip" aria-label="Opsi mesin evaluasi">
            <span className="dev-engine-label">Opsi mesin:</span>
            <label
              className="dev-toggle"
              title="Gunakan hasil cache evaluasi sebelumnya agar eksekusi lebih cepat"
            >
              <input
                type="checkbox"
                checked={useCache}
                disabled={isRunning}
                onChange={(e) => setUseCache(e.target.checked)}
              />
              <span>Cache Evaluasi</span>
            </label>
            <label className="dev-toggle" title="Aktifkan verifikasi/ekstraksi berbasis LLM (Qwen)">
              <input
                type="checkbox"
                checked={useLlm}
                disabled={isRunning}
                onChange={(e) => setUseLlm(e.target.checked)}
              />
              <span>LLM (Qwen)</span>
            </label>
            <label className="dev-toggle" title="Aktifkan Vision OCR untuk dokumen scan">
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

        {testMode === 'cross' ? (
          <div className="dev-panel-body dev-cross-body" role="tabpanel">
            <p className="dev-panel-desc">
              Pilih 1 kategori dokumen untuk diuji serentak di seluruh {batches.length} batch sample.
            </p>
            <div className="dev-cross-row">
              <label htmlFor="dev-cross-category" className="dev-field-label">
                Kategori Dokumen
              </label>
              <select
                id="dev-cross-category"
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
        ) : (
          <div className="dev-panel-body dev-batch-body" role="tabpanel">
            <div className="dev-batch-row">
              <div className="dev-batch-picker">
                <label htmlFor="dev-batch-select" className="dev-field-label">
                  Batch Sample
                </label>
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
              </div>

              {currentBatch?.form && (
                <button
                  type="button"
                  className="dev-form-chip"
                  title={`Lihat formulir acuan: ${currentBatch.form.filename}`}
                  onClick={() =>
                    currentBatch.form &&
                    setPreviewDoc({
                      relpath: currentBatch.form.relpath,
                      title: currentBatch.form.filename,
                    })
                  }
                >
                  <FileText size={14} aria-hidden="true" />
                  <span>Acuan: {currentBatch.form.filename}</span>
                </button>
              )}

              <button
                type="button"
                className="button button-secondary dev-util-btn"
                disabled={isRunning || !selectedBatch}
                onClick={() => void handleClearBatchCache(selectedBatch)}
                title={`Hapus cache formulir dan hasil evaluasi khusus untuk batch ${selectedBatch}; cache OCR dan batch lain tetap disimpan`}
              >
                <Trash2 size={14} aria-hidden="true" />
                Hapus Cache Batch Ini
              </button>
            </div>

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
                  placeholder="Cari nama berkas dalam batch..."
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                />
                {visibleDocs.length > 0 && (
                  <>
                    {excludedVisibleCount > 0 && (
                      <span className="dev-excluded-note">
                        {excludedVisibleCount} dilewati
                      </span>
                    )}
                    <button
                      type="button"
                      className="button button-primary"
                      disabled={isRunning || selectedVisibleDocs.length === 0}
                      onClick={() => void runDocs(selectedVisibleDocs)}
                    >
                      {isRunning ? (
                        <LoaderCircle className="analysis-spinner" size={16} />
                      ) : (
                        <Play size={15} />
                      )}
                      {categoryFilter === 'ALL'
                        ? excludedVisibleCount > 0
                          ? `Uji ${selectedVisibleDocs.length}/${visibleDocs.length} Dokumen`
                          : `Uji Semua ${selectedVisibleDocs.length} Dokumen`
                        : excludedVisibleCount > 0
                          ? `Uji ${selectedVisibleDocs.length}/${visibleDocs.length} Dokumen (${categoryById(categoryFilter)?.name ?? categoryFilter})`
                          : `Uji ${selectedVisibleDocs.length} Dokumen (${categoryById(categoryFilter)?.name ?? categoryFilter})`}
                    </button>
                  </>
                )}
              </div>
            </div>

            <div className="dev-table-scroll">
              <table className="dev-docs-table">
                <thead>
                  <tr>
                    <th scope="col" className="dev-col-check">
                      <input
                        type="checkbox"
                        aria-label={
                          allVisibleSelected
                            ? 'Kecualikan semua dokumen yang tampil'
                            : 'Ikutkan semua dokumen yang tampil'
                        }
                        title={
                          allVisibleSelected
                            ? 'Kecualikan semua dokumen'
                            : 'Ikutkan semua dokumen'
                        }
                        checked={allVisibleSelected}
                        ref={(el) => {
                          if (el) el.indeterminate = someVisibleSelected;
                        }}
                        disabled={isRunning || visibleDocs.length === 0}
                        onChange={(e) => toggleAllVisible(visibleDocs, e.target.checked)}
                      />
                    </th>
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
                    const isExcluded = Boolean(excludedDocs[doc.relpath]);
                    return (
                      <tr key={doc.relpath} className={isExcluded ? 'dev-doc-excluded' : undefined}>
                        <td className="dev-col-check">
                          <input
                            type="checkbox"
                            aria-label={`Ikutkan ${doc.filename} dalam analisis`}
                            title={
                              isExcluded
                                ? 'Tidak ikut analisis batch — centang untuk mengikutkan'
                                : 'Ikut analisis batch — hilangkan centang untuk melewati'
                            }
                            checked={!isExcluded}
                            disabled={isRunning}
                            onChange={(e) => toggleExcluded(doc.relpath, e.target.checked)}
                          />
                        </td>
                        <td>
                          <div className="dev-doc-name">{doc.filename}</div>
                          <div className="dev-doc-meta">
                            {sizeLabel(doc.size)}
                            {sub ? ` · ${sub}` : ''}
                            {isExcluded ? ' · Dilewati saat uji batch' : ''}
                          </div>
                        </td>
                        <td>
                          <div className="dev-override-controls">
                            <select
                              aria-label={`Kategori untuk ${doc.filename}`}
                              className="dev-select dev-select-sm"
                              value={
                                cat === 'personel'
                                  ? `personel:${sub ?? PERSONNEL_TYPES[0]}`
                                  : cat
                              }
                              disabled={isRunning}
                              onChange={(e) => {
                                const val = e.target.value;
                                if (val.startsWith('personel:')) {
                                  const nextSub = val.slice('personel:'.length);
                                  setOverrides((prev) => ({
                                    ...prev,
                                    [doc.relpath]: { category: 'personel', subtype: nextSub },
                                  }));
                                } else {
                                  const nextCat = val as CategoryId;
                                  setOverrides((prev) => ({
                                    ...prev,
                                    [doc.relpath]: {
                                      category: nextCat,
                                      subtype:
                                        nextCat === 'personel' ? PERSONNEL_TYPES[0] : undefined,
                                    },
                                  }));
                                }
                              }}
                            >
                              {cat === 'unknown' && (
                                <option value="unknown">Auto (baca isi saat uji)</option>
                              )}
                              {CATEGORIES.filter((c) => c.id !== 'formulir').map((c) =>
                                c.requiresSubtype ? (
                                  <optgroup key={c.id} label={c.name}>
                                    {cat === 'personel' &&
                                      sub &&
                                      !(PERSONNEL_TYPES as readonly string[]).includes(sub) && (
                                        <option value={`personel:${sub}`}>
                                          Personel: {sub}
                                        </option>
                                      )}
                                    {PERSONNEL_TYPES.map((pt) => (
                                      <option key={pt} value={`personel:${pt}`}>
                                        Personel: {pt}
                                      </option>
                                    ))}
                                  </optgroup>
                                ) : (
                                  <option key={c.id} value={c.id}>
                                    {c.name}
                                  </option>
                                ),
                              )}
                            </select>
                          </div>
                        </td>
                        <td className="dev-col-actions">
                          <button
                            type="button"
                            className="button button-primary dev-btn-sm"
                            disabled={isRunning}
                            onClick={() => void runDocs([doc])}
                          >
                            <Play size={13.5} />
                            Uji
                          </button>
                          <button
                            type="button"
                            className="button button-secondary dev-btn-sm"
                            onClick={() => setPreviewDoc({ relpath: doc.relpath, title: doc.filename })}
                          >
                            <Eye size={13.5} />
                            Lihat
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                  {!visibleDocs.length && (
                    <tr>
                      <td colSpan={4} className="dev-empty-cell">
                        {loadingBatches
                          ? 'Memuat daftar sample...'
                          : 'Tidak ada dokumen yang cocok dengan filter.'}
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>
        )}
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

      {result ? (
        <div className="dev-results-wrap">
          <div className="surface dev-results-header">
            <div className="dev-results-meta">
              <h2>Hasil Pengujian</h2>
              <div className="dev-timing-summary">
                <span className="dev-stat-chip">
                  <Clock size={13.5} aria-hidden="true" />
                  <strong>{result.total_seconds.toFixed(2)} dtk</strong>
                </span>
                {result.category && (
                  <span className="dev-stat-chip">
                    {categoryById(result.category)?.name ?? result.category}
                  </span>
                )}
                <span className="dev-stat-chip">{result.batch_results.length} batch</span>
                <span className="dev-stat-chip">
                  LLM {result.llm_enabled ? 'ON' : 'OFF'} · Vision {result.vision_enabled ? 'ON' : 'OFF'}
                </span>
              </div>
            </div>

            <div className="dev-results-controls">
              {viewMode === 'ui' && result.batch_results.length > 1 && (
                <button
                  type="button"
                  className="button button-secondary dev-util-btn"
                  onClick={toggleAllBatches}
                >
                  {allBatchesExpanded ? 'Tutup Semua Batch' : 'Buka Semua Batch'}
                </button>
              )}
              <div className="dev-view-switch" role="tablist" aria-label="Mode tampilan hasil">
                <button
                  type="button"
                  role="tab"
                  aria-selected={viewMode === 'ui'}
                  className={`dev-switch-btn ${viewMode === 'ui' ? 'active' : ''}`}
                  onClick={() => setViewMode('ui')}
                >
                  <FlaskConical size={14} aria-hidden="true" />
                  Evaluator
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={viewMode === 'json'}
                  className={`dev-switch-btn ${viewMode === 'json' ? 'active' : ''}`}
                  onClick={() => setViewMode('json')}
                >
                  <Code2 size={14} aria-hidden="true" />
                  Raw JSON
                </button>
              </div>
            </div>
          </div>

          {viewMode === 'ui' ? (
            <div className="dev-batch-results-list">
              {result.batch_results.map((br) => {
                const isOpen = expandedBatches[br.batch] !== false;
                return (
                  <section key={br.batch} className="surface dev-batch-result-card">
                    <button
                      type="button"
                      className="dev-batch-result-head"
                      aria-expanded={isOpen}
                      onClick={() =>
                        setExpandedBatches((prev) => ({
                          ...prev,
                          [br.batch]: !(prev[br.batch] !== false),
                        }))
                      }
                    >
                      <div className="dev-batch-result-title">
                        <ChevronDown
                          size={16}
                          aria-hidden="true"
                          className={`dev-batch-chevron ${isOpen ? 'is-open' : ''}`}
                        />
                        <strong>{br.batch}</strong>
                        <span className="dev-batch-timing-text">
                          {br.total_seconds.toFixed(2)} dtk · Form {br.form_seconds.toFixed(2)} dtk (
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
                    </button>

                    {isOpen && (
                      <div className="dev-batch-result-body">
                        {br.note && <p className="dev-batch-note">{br.note}</p>}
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
                          {sortMatchingSections(br.matching_sections).map((section) => (
                            <MatchingSection
                              key={`${br.batch}-${section.id}`}
                              section={section}
                              search=""
                              filter="ALL"
                              expandedByDefault={true}
                              onRowClick={(r, s) => onSelectDetail(r, s)}
                              openEvidence={(docId, page) => void openSampleExternal(docId, page)}
                              loadSourceDocument={devFetchSampleFile}
                            />
                          ))}
                        </div>
                      </div>
                    )}
                  </section>
                );
              })}
            </div>
          ) : (
            <pre className="surface dev-json-pre">{JSON.stringify(result, null, 2)}</pre>
          )}
        </div>
      ) : (
        !isRunning && (
          <div className="surface dev-empty-results">
            <strong>Belum ada hasil pengujian</strong>
            <p>
              Pilih kategori pada tab <strong>Uji Lintas Batch</strong> atau pilih berkas pada{' '}
              <strong>Uji per Batch &amp; Berkas</strong>, lalu klik tombol <strong>Uji</strong>.
            </p>
          </div>
        )
      )}

      {previewDoc && (
        <SourceDocumentViewer
          documentId={previewDoc.relpath}
          page={previewDoc.page}
          title={previewDoc.title}
          loadDocument={devFetchSampleFile}
          openExternal={(docId, page) => void openSampleExternal(docId, page)}
          close={() => setPreviewDoc(null)}
        />
      )}
    </section>
  );
}
