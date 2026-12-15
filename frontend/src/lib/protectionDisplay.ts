import type { MatchRow, MatchStatus } from '../types/models';

export function fieldExplanation(row: MatchRow): string {
  const rawNote = row.note ?? '';
  if (row.detail?.type === 'personnel' && row.status === 'REVIEW') {
    if (/nama penerima.*belum terbaca/i.test(rawNote)) {
      return 'Nama petugas pada dokumen belum terbaca dengan jelas. Periksa nama pada dokumen sumber dan bandingkan dengan formulir.';
    }
    if (/blok penugasan/i.test(rawNote)) {
      return 'Nama penerima tugas sudah terbaca. Periksa kembali kesesuaiannya dengan petugas pada formulir.';
    }
    if (/LLM|pemilik tunggal.*belum terverifikasi/i.test(rawNote)) {
      return 'Pemilik dokumen belum dapat dipastikan. Periksa nama penerima atau pemegang dokumen pada sumber, lalu bandingkan dengan formulir.';
    }
  }
  if (row.status === 'MATCH' && row.score === 100) return 'Nilai sesuai dengan formulir.';
  if (row.status === 'REVIEW' && row.detail?.field_label === 'Nama' && row.observed !== 'Belum terbaca') {
    return `Nama pada formulir “${row.expected}”, sedangkan dokumen tertulis “${row.observed}”.`;
  }
  const note = (row.note ?? '')
    .replaceAll('v43_address_components', 'Pemeriksaan komponen alamat')
    .replace(/\s*\(skor aturan [\d.,]+%\)/g, '');
  return (
    note
      .split(/(?<=[.!?])\s+(?=[A-Z])/)
      .slice(0, 2)
      .join(' ') || 'Periksa bukti pada halaman sumber.'
  );
}

export function orderProtectionRows(rows: MatchRow[]) {
  const priority: Record<string, number> = {
    'Nama Instansi': 0,
    Alamat: 1,
    'Alamat Proyek / Lokasi Pemanfaatan': 1,
    'Nomor Dokumen': 2,
    'Tanggal Dokumen': 3,
  };
  return [...rows].sort((a, b) => (priority[a.field] ?? 4) - (priority[b.field] ?? 4));
}

export function protectionFieldLabel(row: MatchRow) {
  if (row.detail?.type === 'protection' && row.detail.group === 'Pengesahan') return 'Pengesahan';
  if (row.detail?.type === 'protection' && row.field === 'Daerah Pengawasan / Supervisi') {
    return 'Daerah Supervisi';
  }
  return row.detail?.type === 'protection' && row.field === 'Alamat Proyek / Lokasi Pemanfaatan'
    ? 'Alamat'
    : row.field;
}

export function isSupportingInformation(row: MatchRow) {
  return (
    row.detail?.type === 'protection' &&
    ['Dasar hukum', 'Isi program', 'Pengesahan'].includes(row.detail.group ?? '')
  );
}

export function isAdditionalLocation(row: MatchRow) {
  return (
    row.detail?.type === 'protection' &&
    ['Petugas tambahan / lokasi lain', 'Pesawat tambahan / lokasi lain'].includes(row.field)
  );
}

export function personnelGroups(rows: MatchRow[]) {
  const groups = new Map<string, { id: string; name: string; rows: MatchRow[] }>();
  for (const row of rows) {
    if (row.detail?.type !== 'protection' || row.detail.group !== 'Petugas' || isAdditionalLocation(row))
      continue;
    const name =
      row.detail.person_name ?? row.field.match(/^Petugas (.*): (?:Nama|Profesi \/ Keahlian)$/)?.[1] ?? '';
    const id = row.detail.person_id ?? name;
    if (!groups.has(id)) groups.set(id, { id, name, rows: [] });
    groups.get(id)!.rows.push(row);
  }
  return [...groups.values()];
}

export function getVerificationHint(row: MatchRow): string {
  if (row.detail?.group === 'Dasar hukum') {
    const hasEvidence =
      (row.detail?.pages?.length ?? 0) > 0 ||
      (row.observed && !row.observed.toLowerCase().includes('belum ditemukan'));
    return hasEvidence
      ? 'Pastikan peraturan ini tercantum sebagai rujukan dalam dokumen.'
      : 'Peraturan belum terdeteksi otomatis; periksa bab dasar hukum.';
  }
  if (
    row.field.includes('Daerah Pengendalian') ||
    row.field.includes('Daerah Pengawasan') ||
    row.field.includes('Supervisi')
  ) {
    return 'Opsional (template standar fasilitas medik); tidak memengaruhi kelulusan validasi.';
  }
  if (row.field === 'Pembatas Dosis' || row.field.includes('Dosis')) {
    return 'Pastikan angka batas dosis tidak melebihi Nilai Batas Dosis (NBD) ketentuan BAPETEN.';
  }
  if (row.detail?.group === 'Pengesahan' || row.field.includes('Pengesahan')) {
    return 'Periksa keberadaan tanda tangan pimpinan atau penanggung jawab pada gambar.';
  }
  return row.note || 'Periksa kesesuaian dokumen sumber.';
}

/** Compact regulation names without changing the subject after “tentang”. */
export function regulationDisplayTitle(field: string): string {
  return field
    .replace(/^Dasar hukum:\s*/, '')
    .replace(/^Undang-Undang Nomor /, 'UU No. ')
    .replace(/^Peraturan Pemerintah Nomor /, 'PP No. ')
    .replace(/^Peraturan (?:Badan Pengawas Tenaga Nuklir|BAPETEN) Nomor /, 'Perba No. ');
}

export function splitRegulationTitle(field: string): { code: string; subject: string } {
  const title = regulationDisplayTitle(field).trim();
  const match = title.match(/^(.*?)\s+(tentang\s+.+)$/i);
  if (!match) return { code: title, subject: '' };
  return {
    code: match[1].trim(),
    subject: match[2].trim().replace(/^tentang\b/i, 'Tentang'),
  };
}

export function isManagementInformation(row: MatchRow): boolean {
  return row.detail?.type === 'management' && ['Pengesahan', 'Budaya'].includes(row.detail.group ?? '');
}

export function isMaintenanceInformation(row: MatchRow): boolean {
  return (
    row.detail?.type === 'maintenance' &&
    ['Uji Kesesuaian', 'Pengesahan'].includes(row.detail.group ?? '')
  );
}

export function isExposureInformation(row: MatchRow): boolean {
  return (
    ((row.detail?.type === 'exposure' || row.detail?.type === 'technical') &&
      row.detail.group === 'Pengesahan') ||
    (row.detail?.type === 'conformity' && row.detail.group === 'Keterangan')
  );
}

export type ProtectionTabKey = 'dasar-hukum' | 'zonasi' | 'pembatas-dosis' | 'pengesahan';

export function getProtectionTabKey(row: MatchRow): ProtectionTabKey {
  if (row.detail?.group === 'Dasar hukum') return 'dasar-hukum';
  if (row.detail?.group === 'Pengesahan' || row.field.includes('Pengesahan')) return 'pengesahan';
  if (row.field === 'Pembatas Dosis' || row.field.includes('Dosis')) return 'pembatas-dosis';
  return 'zonasi';
}

export interface SectionTopicTab {
  key: string;
  label: string;
  headerTitle: string;
  subtitle: string;
  status: MatchStatus;
  group?: 'comparison' | 'content';
  badgeLabel?: string;
  rows: MatchRow[];
}

function summarizeComparisonStatus(rows: MatchRow[]): MatchStatus {
  if (rows.some((r) => r.status === 'MISMATCH')) return 'MISMATCH';
  if (rows.some((r) => r.status === 'REVIEW' || r.detail?.review_required)) return 'REVIEW';
  if (rows.some((r) => r.status === 'MATCH')) return 'MATCH';
  return 'INFO';
}

function isInfoRowFound(row: MatchRow): boolean {
  const topics = row.detail?.topics;
  if (topics?.length) return topics.every((t) => t.found);
  return (row.detail?.pages?.length ?? 0) > 0;
}

export function buildSectionTopicTabs(
  category: 'proteksi' | 'manajemen' | 'perawatan',
  comparisonRows: MatchRow[],
  infoRows: MatchRow[],
): SectionTopicTab[] {
  const tabs: SectionTopicTab[] = [];

  const comparisonTab: SectionTopicTab | null =
    comparisonRows.length > 0
      ? (() => {
          const compared = comparisonRows.filter((r) => r.status !== 'INFO');
          const matched = compared.filter((r) => r.status === 'MATCH').length;
          return {
            key: 'perbandingan',
            label: 'Perbandingan Field',
            headerTitle: 'Perbandingan Field dengan Formulir',
            subtitle:
              compared.length > 0
                ? `${matched}/${compared.length} sesuai formulir`
                : `${comparisonRows.length} field`,
            status: summarizeComparisonStatus(comparisonRows),
            group: 'comparison',
            rows: comparisonRows,
          };
        })()
      : null;

  if (category === 'proteksi') {
    const buildTopicTab = (
      def: { key: ProtectionTabKey; label: string; headerTitle: string },
      groupRows: MatchRow[],
    ): SectionTopicTab => {
      if (def.key === 'dasar-hukum') {
        const required = groupRows.filter((r) => r.detail?.required);
        const target = required.length > 0 ? required : groupRows;
        const foundCount = target.filter((r) => (r.detail?.pages?.length ?? 0) > 0).length;
        const hasReview =
          foundCount < target.length ||
          groupRows.some((r) => r.detail?.review_required || r.status === 'REVIEW');
        return {
          key: def.key,
          label: def.label,
          headerTitle: def.headerTitle,
          subtitle: required.length
            ? `${foundCount}/${required.length} dasar hukum wajib`
            : `${foundCount}/${groupRows.length} ditemukan`,
          status: hasReview ? 'REVIEW' : 'MATCH',
          group: 'content',
          badgeLabel: foundCount < target.length ? 'Belum Lengkap' : hasReview ? 'Review' : undefined,
          rows: groupRows,
        };
      }

      const foundCount = groupRows.filter(isInfoRowFound).length;
      if (def.key === 'zonasi') {
        const subtitle =
          groupRows.length === 1 && foundCount === 1
            ? 'Ditemukan (Opsional)'
            : foundCount > 0
              ? `${foundCount}/${groupRows.length} ditemukan (Opsional)`
              : 'Opsional';
        return {
          key: def.key,
          label: def.label,
          headerTitle: def.headerTitle,
          subtitle,
          status: foundCount > 0 ? 'MATCH' : 'INFO',
          group: 'content',
          rows: groupRows,
        };
      }

      const hasReview =
        foundCount < groupRows.length ||
        groupRows.some((r) => r.detail?.review_required || r.status === 'REVIEW');
      const subtitle =
        groupRows.length === 1
          ? def.key === 'pengesahan'
            ? foundCount === 1
              ? 'Halaman ditemukan'
              : 'Perlu diperiksa'
            : foundCount === 1
              ? 'Ditemukan'
              : 'Belum ditemukan'
          : `${foundCount}/${groupRows.length} ditemukan`;
      return {
        key: def.key,
        label: def.label,
        headerTitle: def.headerTitle,
        subtitle,
        status: hasReview ? 'REVIEW' : 'MATCH',
        group: 'content',
        badgeLabel: hasReview ? 'Review' : undefined,
        rows: groupRows,
      };
    };

    const byKey = new Map<ProtectionTabKey, MatchRow[]>();
    for (const row of infoRows) {
      const key = getProtectionTabKey(row);
      const list = byKey.get(key) ?? [];
      list.push(row);
      byKey.set(key, list);
    }

    const babDefs: Array<
      { key: 'perbandingan' } | { key: ProtectionTabKey; label: string; headerTitle: string }
    > = [
      { key: 'perbandingan' },
      { key: 'dasar-hukum', label: 'Dasar Hukum', headerTitle: 'Dasar Hukum' },
      { key: 'zonasi', label: 'Pembagian Daerah Kerja', headerTitle: 'Pembagian Daerah Kerja' },
      {
        key: 'pembatas-dosis',
        label: 'Penetapan Pembatas Dosis',
        headerTitle: 'Penetapan Pembatas Dosis',
      },
      { key: 'pengesahan', label: 'Lembar Pengesahan', headerTitle: 'Lembar Pengesahan' },
    ];
    for (const def of babDefs) {
      if (def.key === 'perbandingan') {
        if (comparisonTab) tabs.push(comparisonTab);
        continue;
      }
      const groupRows = byKey.get(def.key) ?? [];
      if (groupRows.length) tabs.push(buildTopicTab(def, groupRows));
    }
    return tabs;
  }

  if (comparisonTab) tabs.push(comparisonTab);

  const defs =
    category === 'perawatan'
      ? [
          {
            key: 'uji-kesesuaian',
            group: 'Uji Kesesuaian',
            label: 'Klausul Uji Kesesuaian',
            headerTitle: 'Klausul Uji Kesesuaian',
          },
          {
            key: 'pengesahan',
            group: 'Pengesahan',
            label: 'Lembar Pengesahan',
            headerTitle: 'Lembar Pengesahan',
          },
        ]
      : [
          {
            key: 'budaya',
            group: 'Budaya',
            label: 'Budaya Keselamatan',
            headerTitle: 'Budaya Keselamatan',
          },
          {
            key: 'pengesahan',
            group: 'Pengesahan',
            label: 'Lembar Pengesahan',
            headerTitle: 'Lembar Pengesahan',
          },
        ];

  for (const def of defs) {
    const groupRows = infoRows.filter((r) => r.detail?.group === def.group);
    if (!groupRows.length) continue;
    const foundCount = groupRows.filter(isInfoRowFound).length;
    const hasReview =
      foundCount < groupRows.length ||
      groupRows.some((r) => r.detail?.review_required || r.status === 'REVIEW');
    const firstTopics = groupRows[0]?.detail?.topics;
    const subtitle =
      def.key === 'budaya'
        ? foundCount === 1 && !hasReview
          ? 'Ditemukan'
          : firstTopics?.some((t) => t.found)
            ? 'Belum lengkap'
            : 'Belum ditemukan'
        : def.key === 'uji-kesesuaian'
          ? foundCount === 1
            ? 'Ditemukan'
            : 'Belum ditemukan'
          : groupRows.length === 1
            ? foundCount === 1
              ? 'Halaman ditemukan'
              : 'Perlu diperiksa'
            : `${foundCount}/${groupRows.length} ditemukan`;
    tabs.push({
      key: def.key,
      label: def.label,
      headerTitle: def.headerTitle,
      subtitle,
      status: hasReview ? 'REVIEW' : 'MATCH',
      group: 'content',
      badgeLabel: hasReview ? 'Review' : undefined,
      rows: groupRows,
    });
  }

  return tabs;
}

/** Return the similarity threshold string ('100%', '≥ 90%', '≥ 85%') for a compared field, or null. */
export function fieldThresholdLabel(row: MatchRow): string | null {
  if (row.status === 'INFO') return null;
  if (row.detail?.threshold) return row.detail.threshold;
  const label = `${row.detail?.field_label ?? ''} ${row.field ?? ''}`.toLowerCase();
  if (/masa berlaku|periode|pengesahan|kelulusan|dasar hukum|isi program/.test(label)) {
    return null;
  }
  if (
    /seri|serial|nomor dokumen|no\.?\s*dokumen|nomor surat|no\.?\s*surat|nomor sertifikat|no\.?\s*sertifikat|nomor lhu|no\.?\s*lhu|tanggal/.test(
      label,
    )
  ) {
    return '100%';
  }
  if (
    /(?:^|\b)(?:nama\s+(?:instansi|fasilitas|perusahaan|pemohon|rumah sakit|klinik)|instansi|pemohon|alamat|lokasi)\b/.test(
      label,
    )
  ) {
    return '≥ 85%';
  }
  if (/(?:nama|petugas|keahlian|profesi|kualifikasi|jabatan|merk|merek|tipe|model)/.test(label)) {
    return '≥ 90%';
  }
  return null;
}

export interface FieldStatusCriteria {
  tierLabel: string;
  match: string;
  review: string;
  mismatch: string;
}

export function fieldStatusCriteria(row: MatchRow): FieldStatusCriteria | null {
  const threshold = fieldThresholdLabel(row);
  if (!threshold) return null;
  if (threshold === '100%') {
    return {
      tierLabel: 'Tier I',
      match: '100% (identik setelah penyesuaian format)',
      review:
        'Awalan nomor dokumen sama namun akhiran berbeda, tipe alat tertulis sebagian, perbedaan karakter pindaian (0/O, 1/I), atau belum terbaca',
      mismatch: '< 100% (perbedaan huruf/angka di luar pengecualian di atas)',
    };
  }
  if (threshold === '≥ 90%') {
    return {
      tierLabel: 'Tier II',
      match: '≥ 90% (atau setara sesuai aturan gelar/profesi)',
      review: '65% – 89,9% (atau bila ada aturan verifikasi khusus yang terpicu)',
      mismatch: '< 65%',
    };
  }
  if (threshold === '≥ 85%') {
    return {
      tierLabel: 'Tier III',
      match: '≥ 85% (dan identitas utama sesuai)',
      review: '60% – 84,9% (atau bila ada aturan verifikasi khusus yang terpicu)',
      mismatch: '< 60%',
    };
  }
  return null;
}

export function fieldGuardNotice(row: MatchRow): string | null {
  if (row.status !== 'REVIEW') return null;
  const threshold = fieldThresholdLabel(row);
  if (
    row.score != null &&
    ((threshold === '≥ 85%' && row.score >= 85) || (threshold === '≥ 90%' && row.score >= 90))
  ) {
    return 'Status ditahan ke REVIEW meskipun skor tinggi karena terdapat aturan verifikasi khusus (misalnya perbedaan huruf pada kata identitas atau karakter rawan pindaian) yang perlu dipastikan di dokumen asli.';
  }
  if (
    row.score == null &&
    /identitas|generik|spesifik|homoglyph|0\/o|1\/i/i.test(row.note || '')
  ) {
    return 'Status ditahan oleh penjaga (guard) verifikasi agar identitas spesifik dipastikan langsung pada dokumen sumber.';
  }
  return null;
}

export function fieldSourceMethodLabel(row: MatchRow): string | null {
  const method = String(row.detail?.method ?? '').toLowerCase();
  if (!method) return null;
  if (method.includes('ocr') || method.includes('vision')) return 'Pindaian Gambar (OCR)';
  if (method.includes('llm')) return 'Pembacaan Cerdas';
  if (method.includes('layout') || method.includes('rule') || method.includes('deterministic')) {
    return 'Teks Dokumen';
  }
  return 'Pembacaan Otomatis';
}

export function fieldSourceQuote(row: MatchRow): string | null {
  const direct = (row.quote ?? '').trim();
  if (direct && direct !== '—') return direct;
  const evQuote = row.detail?.evidence?.find((e) => e.quote && e.quote.trim() !== '—')?.quote?.trim();
  return evQuote || null;
}
