import { AlertCircle, CheckCircle2, FileText } from 'lucide-react';
import type { MatchRow } from '../types/models';

const DOSE_HIGHLIGHT_RE =
  /(\d+(?:[.,]\d+)?\s*(?:mSv|µSv|μSv|uSv|Sv)(?:\s*\([^()]{1,40}\))?(?:\s*(?:\/\s*(?:tahun|thn\.?|th\.?)|per\s*tahun))?)/gi;

const CLAUSE_HEADING_RE =
  /^(?:Tabel\s+\d+(?:\.\d+)?\s*[.:]?\s*(?:Nilai\s+)?(?:Pembatas(?:an)?|Batas|Kendala)\s+Dosis|BAB\s+[IVXLCDM\d]+\b)/i;

const CLAUSE_ITEM_RE = /^(?:[•▪\-*]|[a-z]\.|\d+\.)\s+/;

function highlightDoseValues(text: string) {
  return text.split(DOSE_HIGHLIGHT_RE).map((part, index, parts) => {
    if (index % 2 === 0) return part;
    const trailing = parts.slice(index + 1, index + 3).join('');
    if (/^\s*=\s*\d/.test(trailing)) return part;
    return (
      <mark className="dose-highlight" key={index}>
        {part}
      </mark>
    );
  });
}

/** Break dense table/clause quotes into readable lines and bullet items without altering content. */
function formatDoseClauseLines(statement: string): string[] {
  const normalized = statement
    .replace(/\r\n/g, '\n')
    // Separate leading table title (e.g. "Tabel 5. Nilai Pembatas Dosis ...") from body/headers
    .replace(
      /^\s*(Tabel\s+\d+(?:\.\d+)?\s*[.:]?\s*(?:Nilai\s+)?(?:Pembatas(?:an)?|Batas|Kendala)\s+Dosis)\s+(?=\S)/i,
      '$1\n',
    )
    // Separate flattened table prose from a following capitalized "Untuk anggota masyarakat / pekerja..." sentence
    .replace(/\s+(?=Untuk\s+(?:anggota\s+masyarakat|masyarakat|pekerja(?:\s+radiasi)?)\b)/g, '\n')
    // Separate colon-introduced list header from its first enumerated item
    .replace(/:\s+(?=(?:[a-z]\.|[1-9]\.)\s+[A-Z])/g, ':\n')
    // Separate enumerated items ("a. ...; b. ...; dan c. ...") onto their own lines
    .replace(/(?:;\s*(?:dan\s+)?|\s+)(?=(?:[a-z]\.|[1-9]\.)\s+[A-Z])/g, '\n')
    // Separate sentence boundaries (avoiding abbreviations like "No.", "Dr.", "Tk.", "a.", "1.")
    .replace(/(?<!\b(?:No|Dr|Ir|Pt|Cv|Tk|Jl|dsb|dll|tsb|\d|[a-zA-Z]))([.!?])\s+(?=[A-Z])/g, '$1\n');

  return normalized
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);
}

/** The operating statement has one rendering location, outside the image viewer. */
export function DoseEvidence({
  row,
  openEvidence,
}: {
  row: MatchRow;
  openEvidence: (documentId: string, page?: number) => void;
}) {
  const pages = [...new Set(row.detail?.pages ?? [])];
  const page = pages[0];
  const hasPages = pages.length > 0;
  const isReview = Boolean(row.detail?.review_required);
  const found = hasPages && !isReview;
  const statement = row.detail?.evidence?.find((item) => item.page === page)?.quote ?? row.observed;
  const lines = formatDoseClauseLines(statement);
  const actionLabel = found
    ? `Lihat sumber · Halaman ${page}`
    : hasPages
      ? `Periksa sumber · Halaman ${page}`
      : 'Periksa dokumen sumber';

  return (
    <div className="law-ledger">
      <article className="info-evidence-card">
        <div className={`info-evidence-head ${found ? '' : 'is-attention'}`.trim()}>
          <div className="info-evidence-title">
            <span className={`law-item-icon ${found ? 'is-found' : 'is-missing'}`} aria-hidden="true">
              {found ? <CheckCircle2 size={17} /> : <AlertCircle size={17} />}
            </span>
            <h4>Pernyataan pada Dokumen</h4>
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
                if (idx === 0 && CLAUSE_HEADING_RE.test(line)) {
                  return (
                    <div key={idx} className="maintenance-clause-heading">
                      {line}
                    </div>
                  );
                }
                if (CLAUSE_ITEM_RE.test(line)) {
                  return (
                    <div key={idx} className="maintenance-clause-item">
                      {highlightDoseValues(line)}
                    </div>
                  );
                }
                return (
                  <p key={idx} className="maintenance-clause-paragraph">
                    {highlightDoseValues(line)}
                  </p>
                );
              })
            ) : (
              <p className="maintenance-clause-paragraph">{statement}</p>
            )}
          </div>
          <p className="info-evidence-hint">
            Pastikan angka pembatas dosis tidak melebihi Nilai Batas Dosis (NBD) ketentuan BAPETEN.
          </p>
          {(hasPages || row.document_id) && (
            <div className="info-evidence-actions">
              {row.document_id ? (
                <button
                  type="button"
                  className="law-source-link"
                  onClick={() => openEvidence(row.document_id!, page ?? 1)}
                >
                  <FileText size={13.5} aria-hidden="true" />
                  <span>{actionLabel}</span>
                </button>
              ) : (
                <span className="law-page-static">Halaman {page}</span>
              )}
            </div>
          )}
        </div>
      </article>
    </div>
  );
}
