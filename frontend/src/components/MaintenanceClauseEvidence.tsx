import { AlertCircle, CheckCircle2 } from 'lucide-react';
import type { MatchRow } from '../types/models';
import { SourceActionButton } from './ProtectionEvidence';

const PERIOD_OR_METRIC_RE =
  /(\b(?:setiap|tiap|minimal|maksimal|maks\.?|min\.?)\s+\d+(?:[.,]\d+)?\s*(?:kali\s*(?:\/\s*|per\s+))?(?:tahun|thn\.?|bulan|bln\.?|minggu|hari)(?:\s+sekali)?\b|\b\d+(?:[.,]\d+)?\s*(?:%|tahun|bulan|minggu|hari|kali(?:\s+per\s+tahun)?)\b)/gi;

const CLAUSE_LABEL_RE =
  /^(Tujuan|Pelaksana|Frekuensi|Parameter yang diuji(?:\s+meliputi)?|Hasil dan Evaluasi|Prosedur|Dokumentasi)\s*:\s*(.*)$/i;

function highlightPeriodsAndNumbers(text: string) {
  return text.split(PERIOD_OR_METRIC_RE).map((part, idx) =>
    idx % 2 === 1 ? (
      <mark className="dose-highlight" key={idx}>
        {part}
      </mark>
    ) : (
      part
    ),
  );
}

/** Display complete BAB IV Uji Kesesuaian (Constancy Test) clause cleanly with period highlights. */
export function MaintenanceClauseCard({
  row,
  open,
}: {
  row: MatchRow;
  open: (page: number) => void;
}) {
  const pages = [...new Set(row.detail?.pages ?? [])];
  const primaryPage = pages[0];
  const hasPages = pages.length > 0;
  const isReview = Boolean(row.detail?.review_required);
  const found = hasPages && !isReview;
  const statement = (
    row.detail?.evidence?.find((item) => Boolean(item.quote))?.quote ??
    row.observed ??
    ''
  ).trim();
  const lines = statement
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);

  const pageLabel =
    pages.length > 1
      ? `${pages[0]}–${pages[pages.length - 1]}`
      : primaryPage
        ? String(primaryPage)
        : undefined;

  return (
    <div className="law-ledger">
      <article className="info-evidence-card">
        <div className={`info-evidence-head ${found ? '' : 'is-attention'}`.trim()}>
          <div className="info-evidence-title">
            <span
              className={`law-item-icon ${found ? 'is-found' : 'is-missing'}`}
              aria-hidden="true"
            >
              {found ? <CheckCircle2 size={17} /> : <AlertCircle size={17} />}
            </span>
            <h4>Subbab Uji Kesesuaian (Constancy Test)</h4>
            <span className={found ? 'law-status-found' : 'law-status-missing'}>
              {found ? 'Ditemukan' : isReview ? 'Perlu diperiksa' : 'Belum ditemukan'}
            </span>
          </div>
        </div>
        <div className="info-evidence-body">
          {isReview && row.detail?.review_reason && (
            <p className="law-item-reason">{row.detail.review_reason}</p>
          )}
          <div className={`maintenance-clause-box ${found ? '' : 'is-attention'}`.trim()}>
            {lines.length > 0 ? (
              lines.map((line, idx) => {
                if (idx === 0 && /uji\s+kesesuaian/i.test(line) && !CLAUSE_LABEL_RE.test(line)) {
                  return (
                    <div key={idx} className="maintenance-clause-heading">
                      {line}
                    </div>
                  );
                }
                const labelMatch = line.match(CLAUSE_LABEL_RE);
                if (labelMatch) {
                  return (
                    <div key={idx} className="maintenance-clause-field">
                      <strong>{labelMatch[1]}:</strong>
                      {labelMatch[2] ? <span> {highlightPeriodsAndNumbers(labelMatch[2])}</span> : null}
                    </div>
                  );
                }
                if (/^(?:[•▪\-*]|\d+\.)\s+/.test(line)) {
                  return (
                    <div key={idx} className="maintenance-clause-item">
                      {highlightPeriodsAndNumbers(line)}
                    </div>
                  );
                }
                return (
                  <p key={idx} className="maintenance-clause-paragraph">
                    {highlightPeriodsAndNumbers(line)}
                  </p>
                );
              })
            ) : (
              <p className="maintenance-clause-paragraph">
                Subbab Uji Kesesuaian (Constancy Test) belum ditemukan otomatis.
              </p>
            )}
          </div>
          {row.note && <p className="info-evidence-hint">{row.note}</p>}
          {(hasPages || row.document_id) && (
            <div className="info-evidence-actions">
              <SourceActionButton
                documentId={row.document_id}
                page={primaryPage ?? 1}
                pageLabel={pageLabel}
                found={found}
                hasPages={hasPages}
                onOpen={(_docId, pageNum) => open(pageNum ?? 1)}
              />
            </div>
          )}
        </div>
      </article>
    </div>
  );
}
