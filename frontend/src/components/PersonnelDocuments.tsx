import { useState } from 'react';
import { AlertCircle, CheckCircle2, ChevronDown, FileText, Users } from 'lucide-react';
import type { MatchRow, MatchSection, MatchStatus, PersonnelRosterEntry } from '../types/models';
import { isPersonnelInformation, matchingTotals } from '../lib/matching';
import {
  extractUsagePeriods,
  stripUploadTimestamp,
} from '../lib/matchingDisplay';
import { SourceActionButton } from './ProtectionEvidence';
import { SourceDocumentViewer } from './SourceDocumentViewer';

interface DocGroup {
  id: string;
  documentId?: string;
  docType: string;
  filename?: string;
  shortFilename?: string;
  isShared: boolean;
  coOwners: string[];
  status: MatchStatus;
  comparisonRows: MatchRow[];
  informationRows: MatchRow[];
}

interface PersonGroup {
  id: string;
  name: string;
  roles: string[];
  group: 'ppr' | 'other' | 'unmapped';
  expectedDocs: string[];
  missingDocs: string[];
  docs: DocGroup[];
  status: MatchStatus;
}

function normalizePersonKey(name?: string): string {
  return (name ?? '')
    .toLowerCase()
    .replace(/\b(?:dr\.?|ir\.?|h\.?|hj\.?|sp\.?\s*rad|m\.?\s*kes|a\.?\s*md\.?(?:\s*rad|\s*kes)?|s\.?\s*si|s\.?\s*tr\.?(?:\s*kes)?)\b/gi, ' ')
    .replace(/[^a-z0-9]/g, '');
}

function aggregateStatus(rows: MatchRow[], fallback: MatchStatus = 'REVIEW'): MatchStatus {
  if (rows.length === 0) return fallback;
  if (rows.some((r) => r.status === 'MISMATCH')) return 'MISMATCH';
  if (rows.some((r) => r.status === 'REVIEW' || r.detail?.review_required)) return 'REVIEW';
  if (rows.some((r) => r.status === 'MATCH')) return 'MATCH';
  return 'INFO';
}

const RAW_DOC_TYPE_LABELS: Record<string, string> = {
  SIB: 'Surat Izin Bekerja (SIB)',
  SIP: 'SIP / SIPR / SIKR',
  STR: 'STR (Surat Tanda Registrasi)',
  ASSIGNMENT: 'Surat Penugasan / Keterangan Kerja',
  WORK_LETTER: 'Surat Penugasan / Keterangan Kerja',
  SPRINT: 'Surat Penugasan / Keterangan Kerja',
  COMPETENCE: 'Sertifikat Kompetensi PPR',
  PPR_TRAINING: 'Sertifikat Pelatihan PPR',
  DOSE: 'Evaluasi Dosis / Zero Check',
  OTHER: 'Dokumen Personel',
  UNKNOWN: 'Dokumen Personel',
};

function formatDocTypeLabel(raw?: string): string {
  const cleaned = (raw ?? '').trim();
  if (!cleaned) return 'Dokumen Personel';
  return RAW_DOC_TYPE_LABELS[cleaned.toUpperCase()] ?? cleaned;
}

function buildPersonDocs(personRows: MatchRow[], sharedDocInfoByDocKey: Map<string, MatchRow[]>): DocGroup[] {
  const byDoc = new Map<string, MatchRow[]>();
  for (const row of personRows) {
    if (row.field === 'Jenis Dokumen') continue;
    const docKey = row.document_id ?? row.id;
    const labelKey = row.detail?.source_label?.trim() || '';
    const key = labelKey ? `${docKey}::${labelKey}` : docKey;
    byDoc.set(key, [...(byDoc.get(key) ?? []), row]);
  }
  return [...byDoc].map(([id, docRows]) => {
    const first = docRows[0];
    const docType = formatDocTypeLabel(first.detail?.source_label);
    const filename = first.detail?.source_filename;
    const shortFilename = stripUploadTimestamp(filename);
    const comparisonRows = docRows.filter((r) => !isPersonnelInformation(r));
    const localInfo = docRows.filter(isPersonnelInformation);
    const seenInfoIds = new Set(localInfo.map((r) => `${r.field}::${r.observed}`));
    const extraSharedInfo = (sharedDocInfoByDocKey.get(id) ?? []).filter((r) => {
      const k = `${r.field}::${r.observed}`;
      if (seenInfoIds.has(k)) return false;
      seenInfoIds.add(k);
      return true;
    });
    const informationRows = [...localInfo, ...extraSharedInfo];
    const coOwners = first.detail?.co_owners ?? [];
    const isShared = Boolean(first.detail?.shared_document || coOwners.length > 0);
    return {
      id,
      documentId: first.document_id,
      docType,
      filename,
      shortFilename,
      isShared,
      coOwners,
      status: aggregateStatus(docRows, 'INFO'),
      comparisonRows,
      informationRows,
    };
  });
}

export function PersonnelDocuments({
  section,
  rows,
  onRowClick,
  openEvidence,
  loadSourceDocument,
}: {
  section: MatchSection;
  rows: MatchRow[];
  onRowClick: (row: MatchRow, section: MatchSection) => void;
  openEvidence: (id: string, page?: number) => void;
  loadSourceDocument: (id: string) => Promise<Blob>;
}) {
  const [activePersonId, setActivePersonId] = useState<string | null>(null);
  const [source, setSource] = useState<{
    documentId: string;
    title: string;
    page?: number;
  } | null>(null);

  const visibleRows = rows.filter((r) => r.field !== 'Jenis Dokumen');

  // Collect known owners per doc key from ALL section rows (so filtering doesn't orphan collective docs)
  const sharedDocInfoByDocKey = new Map<string, MatchRow[]>();
  const docOwnersByDocKey = new Map<string, Set<string>>();
  const getDocKey = (row: MatchRow) => {
    const docKey = row.document_id ?? row.id;
    const labelKey = row.detail?.source_label?.trim() || '';
    return labelKey ? `${docKey}::${labelKey}` : docKey;
  };
  const getRowPid = (row: MatchRow) =>
    row.detail?.person_id ||
    normalizePersonKey(row.detail?.person_name || (row.field === 'Nama' ? row.observed : ''));

  for (const row of section.rows) {
    if (row.field === 'Jenis Dokumen' || row.field === 'Catatan pembacaan') continue;
    const key = getDocKey(row);
    const pid = getRowPid(row);
    if (pid) {
      const owners = docOwnersByDocKey.get(key) ?? new Set<string>();
      owners.add(pid);
      docOwnersByDocKey.set(key, owners);
    }
  }

  for (const row of visibleRows) {
    if (!isPersonnelInformation(row)) continue;
    const key = getDocKey(row);
    if (
      row.field === 'Periode Pemakaian' ||
      row.field === 'Pengesahan' ||
      row.detail?.group === 'Pengesahan'
    ) {
      sharedDocInfoByDocKey.set(key, [...(sharedDocInfoByDocKey.get(key) ?? []), row]);
    }
  }

  const roster: PersonnelRosterEntry[] = section.personnel_roster ?? [];
  const rosterIds = new Set(roster.map((p) => p.person_id));
  const rowsByPersonId = new Map<string, MatchRow[]>();
  const unmappedRows: MatchRow[] = [];

  for (const row of visibleRows) {
    const pid = getRowPid(row);
    if (pid) {
      rowsByPersonId.set(pid, [...(rowsByPersonId.get(pid) ?? []), row]);
      continue;
    }
    const key = getDocKey(row);
    const docOwners = docOwnersByDocKey.get(key);
    if (docOwners && docOwners.size > 0) {
      if (isPersonnelInformation(row)) {
        if (!sharedDocInfoByDocKey.has(key)) {
          sharedDocInfoByDocKey.set(key, [row]);
        }
        // Ensure filtered views still attach this shared info row to each mapped owner
        for (const ownerPid of docOwners) {
          const existing = rowsByPersonId.get(ownerPid) ?? [];
          if (!existing.some((r) => getDocKey(r) === key)) {
            rowsByPersonId.set(ownerPid, [...existing, row]);
          }
        }
        continue;
      }
      if (docOwners.size === 1) {
        const [onlyPid] = [...docOwners];
        rowsByPersonId.set(onlyPid, [...(rowsByPersonId.get(onlyPid) ?? []), row]);
        continue;
      }
    }
    unmappedRows.push(row);
  }

  const isFiltered =
    rows.length < section.rows.filter((r) => r.field !== 'Catatan pembacaan').length;

  const personGroups: PersonGroup[] = [];
  for (const entry of roster) {
    const pRows = rowsByPersonId.get(entry.person_id) ?? [];
    const docs = buildPersonDocs(pRows, sharedDocInfoByDocKey);
    if (isFiltered && docs.length === 0) continue;
    const statusRows = docs.flatMap((d) => [...d.comparisonRows, ...d.informationRows]);
    personGroups.push({
      id: entry.person_id,
      name: entry.name,
      roles: entry.roles,
      group: entry.group,
      expectedDocs: entry.expected_docs,
      missingDocs: entry.missing_docs,
      docs,
      status: statusRows.length > 0 ? aggregateStatus(statusRows) : 'REVIEW',
    });
  }

  // Add any extra person_id discovered in documents that wasn't in the form roster
  for (const [pid, pRows] of rowsByPersonId) {
    if (rosterIds.has(pid)) continue;
    const first = pRows.find((r) => r.detail?.person_name) ?? pRows[0];
    const name = first?.detail?.person_name || 'Personel Lainnya';
    const docs = buildPersonDocs(pRows, sharedDocInfoByDocKey);
    const statusRows = docs.flatMap((d) => [...d.comparisonRows, ...d.informationRows]);
    personGroups.push({
      id: pid,
      name,
      roles: [],
      group: 'unmapped',
      expectedDocs: [],
      missingDocs: [],
      docs,
      status: aggregateStatus(statusRows),
    });
  }

  if (unmappedRows.length > 0) {
    const docs = buildPersonDocs(unmappedRows, sharedDocInfoByDocKey);
    personGroups.push({
      id: '__unmapped__',
      name: 'Dokumen Belum Terpetakan',
      roles: [],
      group: 'unmapped',
      expectedDocs: [],
      missingDocs: [],
      docs,
      status: aggregateStatus(unmappedRows),
    });
  }

  if (!personGroups.length) {
    return <p className="matching-filter-empty">Tidak ada field yang sesuai pencarian atau filter.</p>;
  }

  const pprList = personGroups.filter((p) => p.group === 'ppr');
  const otherList = personGroups.filter((p) => p.group === 'other');
  const unmappedList = personGroups.filter((p) => p.group === 'unmapped');
  const orderedPeople = [...otherList, ...pprList, ...unmappedList];
  const openPersonId =
    activePersonId && orderedPeople.some((p) => p.id === activePersonId)
      ? activePersonId
      : null;

  const renderPersonAccordion = (person: PersonGroup) => {
    const isOpen = person.id === openPersonId;
    const personRows = person.docs.flatMap((d) => [...d.comparisonRows, ...d.informationRows]);
    const uniquePersonRows = [...new Map(personRows.map((r) => [r.id, r])).values()];
    const totals = matchingTotals([{ ...section, rows: uniquePersonRows }]);

    return (
      <article
        key={person.id}
        className={`personnel-accordion ${isOpen ? 'is-open' : ''}`}
      >
        <button
          id={`person-acc-${person.id}`}
          type="button"
          className="personnel-accordion-head"
          aria-expanded={isOpen}
          aria-controls={`person-panel-${person.id}`}
          title={
            person.missingDocs.length > 0
              ? `${person.name} — Belum ditemukan: ${person.missingDocs.join(', ')}`
              : person.name
          }
          onClick={() => setActivePersonId(isOpen ? null : person.id)}
        >
          <div className="personnel-accordion-left">
            <span
              className={`doc-tab-status-dot status-dot-${person.status.toLowerCase()}`}
              aria-hidden="true"
            />
            <span className="personnel-accordion-name">{person.name}</span>
            {person.roles.length > 0 && (
              <div className="personnel-role-badges">
                {person.roles.map((role) => (
                  <span key={role} className="personnel-role-badge">
                    {role}
                  </span>
                ))}
              </div>
            )}
          </div>
          <div className="personnel-accordion-right">
            <div className="personnel-accordion-pills">
              {totals.match > 0 && <span className="pill green">{totals.match} Match</span>}
              {totals.review > 0 && <span className="pill amber">{totals.review} Review</span>}
              {totals.mismatch > 0 && <span className="pill red">{totals.mismatch} Mismatch</span>}
              {totals.info > 0 && (
                <span className="pill personnel-pill-info">{totals.info} Informasi</span>
              )}
              <span className="pill personnel-pill-docs">{person.docs.length} dokumen</span>
            </div>
            <ChevronDown
              size={17}
              className={`match-chevron ${isOpen ? 'rotated' : ''}`}
              aria-hidden="true"
            />
          </div>
        </button>

        <div
          id={`person-panel-${person.id}`}
          role="region"
          aria-labelledby={`person-acc-${person.id}`}
          aria-hidden={!isOpen}
          className={`personnel-accordion-panel ${isOpen ? 'is-open' : ''}`}
        >
          <div className="personnel-accordion-panel-inner">
            <div className="personnel-accordion-body">
              {person.docs.length > 1 && (
                <div className="personnel-doc-inventory personnel-accordion-inventory">
                  <span className="personnel-doc-inventory-label">Dokumen terlampir:</span>
                  <div className="personnel-checklist" aria-label="Dokumen Terlampir Personel">
                    {person.docs.map((docGroup, idx) => (
                      <button
                        key={docGroup.id}
                        type="button"
                        className="personnel-doc-jump-chip"
                        title={`Lihat ${docGroup.docType}`}
                        onClick={() => {
                          document
                            .getElementById(`person-doc-${person.id}-${idx}`)
                            ?.scrollIntoView({ behavior: 'smooth', block: 'start' });
                        }}
                      >
                        <FileText size={13} aria-hidden="true" />
                        <span>{docGroup.docType}</span>
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {person.docs.length === 0 ? (
                <p className="matching-filter-empty">
                  Belum ada dokumen personel yang terpetakan ke {person.name}.
                </p>
              ) : (
                <div className="personnel-doc-cards">
                  {person.docs.map((docGroup, idx) => (
                    <article
                      className="personnel-doc-card"
                      key={docGroup.id}
                      id={`person-doc-${person.id}-${idx}`}
                    >
                      <div className="personnel-doc-card-head">
                        <h4 className="personnel-doc-card-title">
                          <FileText
                            size={15}
                            className="personnel-doc-card-icon"
                            aria-hidden="true"
                          />
                          <span>{docGroup.docType}</span>
                        </h4>
                        {docGroup.isShared && (
                          <div className="doc-tab-badges">
                            <span
                              className="doc-tab-badge-shared"
                              title={
                                docGroup.coOwners.length > 0
                                  ? `Dokumen kolektif: juga memuat ${docGroup.coOwners.join(', ')}`
                                  : 'Dokumen kolektif'
                              }
                            >
                              <Users size={12} aria-hidden="true" /> Kolektif
                            </span>
                          </div>
                        )}
                      </div>

                      {docGroup.comparisonRows.length > 0 && (
                        <div
                          className="table-scroll matching-table-scroll"
                          tabIndex={0}
                          role="region"
                          aria-label={`Tabel ${docGroup.docType} untuk ${person.name}`}
                        >
                          <table className="matching-table">
                            <thead>
                              <tr>
                                <th scope="col">Field</th>
                                <th scope="col">Formulir</th>
                                <th scope="col">Dokumen</th>
                                <th scope="col">Skor</th>
                                <th scope="col">Status</th>
                              </tr>
                            </thead>
                            <tbody>
                              {docGroup.comparisonRows.map((row) => (
                                <tr
                                  key={row.id}
                                  className={`matching-row-${(row.status || 'review').toLowerCase()}`}
                                  onClick={() => onRowClick(row, section)}
                                >
                                  <td className="field-column">
                                    <button
                                      type="button"
                                      className="field-detail-button"
                                      aria-label={`Lihat detail ${row.field}`}
                                      onClick={(event) => {
                                        event.stopPropagation();
                                        onRowClick(row, section);
                                      }}
                                    >
                                      {row.field}
                                    </button>
                                  </td>
                                  <td>{row.expected || '—'}</td>
                                  <td className={row.observed === '—' ? 'empty-observed' : ''}>
                                    {row.observed}
                                  </td>
                                  <td className="score-column">
                                    {row.score == null ? '—' : `${row.score.toFixed(1)}%`}
                                  </td>
                                  <td>
                                    <span
                                      className={`matching-status status-text-${(row.status || 'review').toLowerCase()}`}
                                    >
                                      {row.status}
                                    </span>
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        </div>
                      )}

                      {docGroup.informationRows.length > 0 && (
                        <div
                          className="law-group law-group-personnel personnel-doc-info-footer"
                          aria-label="Informasi Pendukung Dokumen"
                        >
                          <div className="law-group-header">
                            <h5 className="law-group-title">Informasi Pendukung Dokumen</h5>
                          </div>
                          <ul className="law-list">
                            {docGroup.informationRows.map((row) => (
                              <PersonnelEvidenceCard
                                key={row.id}
                                row={row}
                                documentId={row.document_id || docGroup.documentId}
                                openSource={(documentId, page) =>
                                  setSource({
                                    documentId,
                                    title: `${docGroup.docType} — ${person.name} — ${row.field}`,
                                    page,
                                  })
                                }
                              />
                            ))}
                          </ul>
                        </div>
                      )}
                    </article>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      </article>
    );
  };

  return (
    <div className="personnel-accordion-groups">
      {otherList.length > 0 && (
        <section className="personnel-accordion-group" aria-label="Petugas Lainnya / Pelaksana Radiasi">
          <div className="personnel-accordion-heading">
            Petugas Lainnya / Pelaksana Radiasi ({otherList.length})
          </div>
          {otherList.map(renderPersonAccordion)}
        </section>
      )}
      {pprList.length > 0 && (
        <section className="personnel-accordion-group" aria-label="Petugas Proteksi Radiasi (PPR)">
          <div className="personnel-accordion-heading">
            Petugas Proteksi Radiasi (PPR) ({pprList.length})
          </div>
          {pprList.map(renderPersonAccordion)}
        </section>
      )}
      {unmappedList.length > 0 && (
        <section className="personnel-accordion-group" aria-label="Belum Terpetakan">
          <div className="personnel-accordion-heading">
            Belum Terpetakan ({unmappedList.length})
          </div>
          {unmappedList.map(renderPersonAccordion)}
        </section>
      )}

      {/* Modal Penampil Dokumen Sumber */}
      {source?.documentId && (
        <SourceDocumentViewer
          documentId={source.documentId}
          page={source.page}
          title={source.title}
          loadDocument={loadSourceDocument}
          openExternal={openEvidence}
          close={() => setSource(null)}
        />
      )}
    </div>
  );
}

function PersonnelEvidenceCard({
  row,
  documentId,
  openSource,
}: {
  row: MatchRow;
  documentId?: string;
  openSource: (documentId: string, page?: number) => void;
}) {
  const rawPages = row.detail?.pages ?? (row.page != null ? [row.page] : []);
  const pages = [...new Set(rawPages)];

  const isPengesahan = row.field === 'Pengesahan' || row.detail?.group === 'Pengesahan';
  const isMasaBerlaku = row.field === 'Masa Berlaku';
  const isPeriodePemakaian = row.field === 'Periode Pemakaian';
  const isKlasifikasi = row.field === 'Klasifikasi';

  const review = Boolean(row.detail?.review_required || row.status === 'REVIEW');
  const found = pages.length > 0 && !row.observed?.startsWith('Belum');
  const confirmed = found && !review;
  const periodItems = isPeriodePemakaian && found ? extractUsagePeriods(row) : [];
  const hideGenericPeriodNote =
    isPeriodePemakaian &&
    found &&
    !review &&
    row.note === 'Periode pemakaian ditampilkan sebagai informasi dokumen.';

  const defaultNote = isPengesahan
    ? 'Periksa keberadaan tanda tangan pada dokumen sumber.'
    : isMasaBerlaku
      ? 'Pastikan masa berlaku dokumen masih aktif saat permohonan diajukan.'
      : isKlasifikasi
        ? 'Pastikan klasifikasi sesuai dengan lingkup kegiatan pada permohonan.'
        : isPeriodePemakaian && found
          ? 'Pastikan periode pemantauan dosis sesuai dengan waktu pengajuan permohonan.'
          : undefined;

  const targetDocId = row.document_id || documentId;
  const hasPerPeriodActions =
    periodItems.length > 0 && Boolean(targetDocId) && periodItems.every((item) => item.page != null);

  return (
    <li className={`law-item ${confirmed ? '' : 'law-item-missing'}`.trim()}>
      <span
        className={`law-item-icon ${confirmed ? 'is-found' : 'is-missing'}`}
        aria-hidden="true"
      >
        {confirmed ? <CheckCircle2 size={17} /> : <AlertCircle size={17} />}
      </span>
      <div className="law-item-body">
        <div className="law-item-head">
          <span className="law-item-code">{row.field}</span>
          {!confirmed && (
            <span className="law-status-missing">
              {review ? 'Perlu diperiksa' : 'Belum ditemukan'}
            </span>
          )}
        </div>

        {!isPengesahan &&
          (periodItems.length === 1 ? (
            <p className="law-item-value">{periodItems[0].value}</p>
          ) : periodItems.length === 0 && row.observed && row.observed !== '—' ? (
            <p className="law-item-value">{row.observed}</p>
          ) : null)}

        {row.detail?.review_required && row.detail.review_reason && (
          <p className="law-item-reason">{row.detail.review_reason}</p>
        )}

        {isPengesahan ? (
          <p className="law-item-subject">{defaultNote}</p>
        ) : row.field !== 'Klasifikasi' &&
          !hideGenericPeriodNote &&
          row.note &&
          row.note !== row.observed &&
          row.note !== row.detail?.review_reason ? (
          <p className="law-item-subject">{row.note}</p>
        ) : defaultNote ? (
          <p className="law-item-subject">{defaultNote}</p>
        ) : null}

        {!isPengesahan && periodItems.length > 1 && (
          <ul className="personnel-period-list">
            {periodItems.map((item, idx) => (
              <li key={`${item.page ?? 'p'}-${idx}`} className="personnel-period-item">
                <span className="personnel-period-value">{item.value}</span>
                {targetDocId && item.page != null ? (
                  <button
                    type="button"
                    className="law-source-link law-source-link-compact"
                    onClick={() => openSource(targetDocId, item.page)}
                  >
                    <FileText size={13} aria-hidden="true" />
                    <span>{confirmed ? `Lihat sumber · Halaman ${item.page}` : `Periksa · Halaman ${item.page}`}</span>
                  </button>
                ) : (
                  item.page != null && <span className="personnel-period-page">Hal. {item.page}</span>
                )}
              </li>
            ))}
          </ul>
        )}

        {(!hasPerPeriodActions || periodItems.length === 1) && (pages.length > 0 || targetDocId) && (
          <div className="law-item-actions">
            {pages.length > 1 ? (
              pages.map((pageNum) => (
                <SourceActionButton
                  key={pageNum}
                  documentId={targetDocId}
                  page={pageNum}
                  found={confirmed}
                  hasPages
                  onOpen={openSource}
                />
              ))
            ) : (
              <SourceActionButton
                documentId={targetDocId}
                page={pages[0] ?? 1}
                found={confirmed}
                hasPages={pages.length > 0}
                onOpen={openSource}
              />
            )}
          </div>
        )}
      </div>
    </li>
  );
}
