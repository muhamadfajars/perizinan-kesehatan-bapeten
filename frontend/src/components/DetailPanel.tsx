import { Info, X } from 'lucide-react';
import { matchingSectionTitle } from '../lib/matchingDisplay';
import type { MatchRow, MatchSection } from '../types/models';
import { FieldSourceEvidence } from './FieldSourceEvidence';
import { DataPair, ScoreBadge } from './Common';
import {
  protectionFieldLabel,
  fieldExplanation,
  fieldThresholdLabel,
  fieldStatusCriteria,
  fieldGuardNotice,
  fieldSourceQuote,
} from '../lib/protectionDisplay';
import { isPersonnelInformation } from '../lib/matching';
import { useModalDialog } from '../hooks/useModalDialog';

export function DetailPanel({
  selected,
  close,
  openEvidence,
  loadSourceDocument,
}: {
  selected: { row: MatchRow; section: MatchSection } | null;
  close: () => void;
  loadSourceDocument: (documentId: string) => Promise<Blob>;
  openEvidence: (documentId: string, page?: number) => void;
}) {
  const dialog = useModalDialog(selected !== null);
  if (!selected) return null;
  const { row, section } = selected;
  const personnelInformation = row.detail?.type === 'personnel' && isPersonnelInformation(row);
  const thresholdLabel = fieldThresholdLabel(row);
  const statusCriteria = fieldStatusCriteria(row);
  const guardNotice = fieldGuardNotice(row);
  const sourceQuote = fieldSourceQuote(row);
  const pages = [...new Set(row.detail?.pages?.length ? row.detail.pages : row.page ? [row.page] : [])];
  const personName =
    row.detail?.person_name ??
    (section.name.startsWith('Dokumen Personel — ')
      ? section.name.replace('Dokumen Personel — ', '')
      : 'Petugas belum teridentifikasi');
  return (
    <dialog
      ref={dialog}
      className="detail-panel"
      aria-label="Detail matching"
      onCancel={(event) => {
        if (event.target !== event.currentTarget) return;
        event.preventDefault();
        close();
      }}
      onClick={(event) => {
        if (event.target !== event.currentTarget) return;
        const bounds = event.currentTarget.getBoundingClientRect();
        if (
          event.clientX < bounds.left ||
          event.clientX > bounds.right ||
          event.clientY < bounds.top ||
          event.clientY > bounds.bottom
        )
          close();
      }}
    >
      <div className="detail-panel-header">
        <span className="eyebrow">RINCIAN EVALUASI FIELD</span>
        <button className="icon-button" type="button" onClick={close} aria-label="Tutup detail" autoFocus>
          <X size={20} />
        </button>
      </div>
      <h3>
        {row.detail?.type === 'personnel'
          ? `${personName} — ${row.field}`
          : row.detail?.person_id
            ? `Petugas ${row.detail.person_id} — ${row.detail.field_label}`
            : protectionFieldLabel(row)}
      </h3>
      <p className="detail-origin">
        {[row.detail?.source_label, row.detail?.source_filename].filter(Boolean).join(' · ') ||
          matchingSectionTitle(section)}
      </p>
      <div className="detail-status-strip">
        <ScoreBadge status={row.status} />
        {pages.length > 0 && (
          <div className="detail-meta-chips">
            <span className="detail-meta-chip">Halaman {pages.join(', ')}</span>
          </div>
        )}
      </div>
      {personnelInformation ? (
        <DataPair label="Informasi dokumen" value={row.observed || 'Tidak tersedia'} />
      ) : (
        <>
          <div className="detail-compare-grid" aria-label="Perbandingan nilai formulir dan dokumen">
            <div className="detail-compare-card">
              <span className="detail-compare-label">Acuan Formulir</span>
              <span className="detail-compare-value">{row.expected || 'Tidak tersedia'}</span>
            </div>
            <div className="detail-compare-card">
              <span className="detail-compare-label">Hasil Dokumen</span>
              <span className="detail-compare-value">{row.observed || 'Tidak tersedia'}</span>
            </div>
          </div>
          {sourceQuote && (
            <div className="detail-quote-box" aria-label="Kutipan teks sumber">
              <span className="detail-quote-label">Kutipan teks pada dokumen</span>
              <blockquote className="detail-quote-text">{sourceQuote}</blockquote>
            </div>
          )}
          <div className="detail-metrics-grid">
            <DataPair
              label="Skor kemiripan"
              value={row.score == null ? 'Tidak tersedia' : `${row.score}%`}
            />
            {thresholdLabel && <DataPair label="Ambang batas (threshold)" value={thresholdLabel} />}
          </div>
        </>
      )}
      <div className="detail-note" aria-label="Alasan hasil">
        <Info size={17} />
        <div className="detail-note-body">
          <span>{fieldExplanation(row)}</span>
          {guardNotice && <span className="detail-guard-notice">{guardNotice}</span>}
        </div>
      </div>
      {statusCriteria && (
        <div className="detail-criteria" aria-label="Kriteria status field">
          <div className="detail-criteria-title">
            Kriteria Status Field ({statusCriteria.tierLabel})
          </div>
          <ul className="detail-criteria-list">
            <li>
              <span className="detail-criteria-badge is-match">MATCH</span>
              <span>{statusCriteria.match}</span>
            </li>
            <li>
              <span className="detail-criteria-badge is-review">REVIEW</span>
              <span>{statusCriteria.review}</span>
            </li>
            <li>
              <span className="detail-criteria-badge is-mismatch">MISMATCH</span>
              <span>{statusCriteria.mismatch}</span>
            </li>
          </ul>
        </div>
      )}
      <div className="detail-divider" />
      <FieldSourceEvidence
        key={row.id}
        row={row}
        openDocument={openEvidence}
        loadDocument={loadSourceDocument}
      />
    </dialog>
  );
}
