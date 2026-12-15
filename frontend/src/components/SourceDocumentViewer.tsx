import { useEffect, useId, useRef, useState } from 'react';
import { InlineSourcePreview } from './Evidence';
import { ExternalLink, Maximize2, Minimize2, X } from 'lucide-react';

export function SourceDocumentViewer({
  documentId,
  imageOnly = false,
  enableMinimize = true,
  showSubtitle = true,
  title,
  page,
  loadDocument,
  openExternal,
  close,
}: {
  documentId: string;
  imageOnly?: boolean;
  enableMinimize?: boolean;
  showSubtitle?: boolean;
  title: string;
  page?: number;
  loadDocument: (documentId: string) => Promise<Blob>;
  openExternal: (documentId: string, page?: number) => void;
  close: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const previousFocus = useRef<HTMLElement | null>(null);
  const minimizeButton = useRef<HTMLButtonElement>(null);
  const loadDocRef = useRef(loadDocument);
  loadDocRef.current = loadDocument;
  const [url, setUrl] = useState('');
  const [isImageBlob, setIsImageBlob] = useState(false);
  const [error, setError] = useState('');
  const [activePage, setActivePage] = useState(page ?? 1);
  const [minimized, setMinimized] = useState(false);

  useEffect(() => {
    setActivePage(page ?? 1);
  }, [page, documentId]);

  useEffect(() => {
    const element = dialog.current;
    previousFocus.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    return () => {
      element?.close();
      const target = previousFocus.current;
      if (target?.isConnected && target.getClientRects().length) target.focus({ preventScroll: true });
    };
  }, []);

  useEffect(() => {
    const element = dialog.current;
    if (!element) return;
    const previousOverflow = document.body.style.overflow;
    element.close();
    if (minimized) {
      element.show();
      const target = previousFocus.current;
      if (target?.isConnected && target.getClientRects().length) target.focus({ preventScroll: true });
    } else {
      element.showModal();
      document.body.style.overflow = 'hidden';
      minimizeButton.current?.focus({ preventScroll: true });
    }
    return () => {
      element.close();
      document.body.style.overflow = previousOverflow;
    };
  }, [minimized]);

  useEffect(() => {
    if (imageOnly) return;
    let disposed = false;
    let objectUrl = '';
    setUrl('');
    setIsImageBlob(false);
    setError('');
    loadDocRef
      .current(documentId)
      .then((blob) => {
        if (disposed) return;
        objectUrl = URL.createObjectURL(blob);
        setIsImageBlob(blob.type.startsWith('image/'));
        setUrl(objectUrl);
      })
      .catch(() => {
        if (!disposed)
          setError('Dokumen sumber belum dapat dimuat. Tutup dan coba kembali, atau buka di tab baru.');
      });
    return () => {
      disposed = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [documentId, imageOnly]);

  return (
    <dialog
      ref={dialog}
      className={`source-viewer ${minimized ? 'source-viewer-minimized' : ''}`}
      aria-labelledby={titleId}
      aria-modal={!minimized}
      onCancel={close}
      onKeyDown={(event) => {
        if (minimized && event.key === 'Escape') {
          event.preventDefault();
          event.stopPropagation();
          close();
        }
      }}
    >
      <div className="source-viewer-layout">
        <header className="source-viewer-header">
          <div className="source-viewer-caption">
            <h3 id={titleId} title={title}>
              {title}
            </h3>
            {showSubtitle && <span>Dokumen sumber{activePage ? ` — Halaman ${activePage}` : ''}</span>}
          </div>
          <div className="source-viewer-actions">
            {!minimized && (
              <button className="button button-source" onClick={() => openExternal(documentId, activePage)}>
                <ExternalLink size={16} /> Buka di tab baru
              </button>
            )}
            {enableMinimize && (
              <button
                className="icon-button"
                type="button"
                ref={minimizeButton}
                aria-label={minimized ? 'Perbesar dokumen sumber' : 'Perkecil dokumen sumber'}
                title={minimized ? 'Perbesar' : 'Perkecil (Minimize)'}
                onClick={() => setMinimized(!minimized)}
              >
                {minimized ? <Maximize2 size={18} /> : <Minimize2 size={18} />}
              </button>
            )}
            <button className="icon-button" aria-label="Tutup dokumen sumber" title="Tutup" onClick={close}>
              <X size={22} />
            </button>
          </div>
        </header>
        {!minimized && (
          <>
            {imageOnly ? (
              <div className="source-viewer-image">
                <InlineSourcePreview documentId={documentId} page={activePage} />
              </div>
            ) : error ? (
              <p className="source-viewer-message" role="alert">
                {error}
              </p>
            ) : url ? (
              isImageBlob ? (
                <div className="source-viewer-image">
                  <img src={url} alt={title} />
                </div>
              ) : (
                <iframe
                  key={`${url}-${activePage}`}
                  title="Pratinjau dokumen sumber"
                  src={`${url}#page=${activePage}`}
                />
              )
            ) : (
              <p className="source-viewer-message" role="status">
                Memuat dokumen sumber…
              </p>
            )}
          </>
        )}
      </div>
    </dialog>
  );
}
