import { Info, X } from 'lucide-react';
import { matchingSectionTitle } from '../lib/matchingDisplay';
import type { MatchRow, MatchSection } from '../types/models';
import { FieldSourceEvidence } from './FieldSourceEvidence';
import { DataPair, ScoreBadge } from './Common';
import { protectionFieldLabel, fieldExplanation, fieldThresholdLabel } from '../lib/protectionDisplay';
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
        <span className="eyebrow">DETAIL BUKTI</span>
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
      <ScoreBadge status={row.status} />
      {personnelInformation ? (
        <DataPair label="Informasi dokumen" value={row.observed || 'Tidak tersedia'} />
      ) : (
        <>
          <DataPair label="Acuan dari formulir" value={row.expected || 'Tidak tersedia'} />
          <DataPair label="Hasil pembacaan dokumen" value={row.observed || 'Tidak tersedia'} />
          <DataPair
            label="Kemiripan karakter / skor field"
            value={row.score == null ? 'Tidak tersedia' : `${row.score}%`}
          />
          {thresholdLabel && <DataPair label="Ambang batas (threshold)" value={thresholdLabel} />}
        </>
      )}
      <div className="detail-note" aria-label="Alasan hasil">
        <Info size={17} />
        {fieldExplanation(row)}
      </div>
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
