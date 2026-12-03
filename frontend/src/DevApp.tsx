import { useCallback, useState } from 'react';
import { AlertCircle, Check, FlaskConical, Info, X } from 'lucide-react';
import { DetailPanel } from './components/DetailPanel';
import { devFetchSampleFile } from './devApi';
import { DevTesterPage } from './pages/DevTesterPage';
import type { MatchRow, MatchSection } from './types/models';
import type { Toast } from './types/workspace';

export default function DevApp() {
  const [selectedDetail, setSelectedDetail] = useState<{
    row: MatchRow;
    section: MatchSection;
  } | null>(null);
  const [toast, setToast] = useState<Toast>(null);

  const announce = useCallback((tone: 'success' | 'warning' | 'info', message: string) => {
    setToast({ tone, message });
  }, []);

  const openEvidence = useCallback(
    async (documentId: string, page?: number) => {
      try {
        const blob = await devFetchSampleFile(documentId);
        const url = URL.createObjectURL(blob) + (page ? `#page=${page}` : '');
        window.open(url, '_blank', 'noopener');
      } catch (err) {
        announce('warning', err instanceof Error ? err.message : 'Gagal membuka dokumen.');
      }
    },
    [announce],
  );

  return (
    <div className="dev-shell">
      <header className="dev-topbar">
        <div className="dev-topbar-inner">
          <div className="dev-topbar-brand">
            <FlaskConical size={18} aria-hidden="true" />
            <strong>BAPETEN Kesehatan</strong>
            <span className="dev-topbar-badge">Dev · Port 8012</span>
          </div>
          <div className="dev-topbar-hint">
            Lingkungan uji sample (terpisah dari evaluator utama di port 8010)
          </div>
        </div>
      </header>

      <main className="dev-main">
        <DevTesterPage
          onSelectDetail={(row, section) => setSelectedDetail({ row, section })}
          announce={announce}
        />
      </main>

      <DetailPanel
        selected={selectedDetail}
        close={() => setSelectedDetail(null)}
        openEvidence={openEvidence}
        loadSourceDocument={devFetchSampleFile}
      />

      {toast && (
        <div className={`toast toast-${toast.tone}`} role="status">
          <span className="toast-icon">
            {toast.tone === 'success' ? (
              <Check size={18} />
            ) : toast.tone === 'warning' ? (
              <AlertCircle size={18} />
            ) : (
              <Info size={18} />
            )}
          </span>
          <p>{toast.message}</p>
          <button className="icon-button" onClick={() => setToast(null)} aria-label="Tutup pesan">
            <X size={16} />
          </button>
        </div>
      )}
    </div>
  );
}
