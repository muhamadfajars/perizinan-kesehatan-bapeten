import type { CategoryId, MatchRow, MatchSection } from '../types/models';

export function isPersonnelInformation(row: MatchRow): boolean {
  if (row.field === 'Nama') return false;
  if (row.field === 'Profesi / Keahlian' || row.field === 'Alamat Praktik') {
    return row.status === 'INFO' && !row.detail?.review_required;
  }
  return (
    ['Masa Berlaku', 'Pengesahan', 'Jenis Dokumen', 'Informasi Pelatihan', 'Klasifikasi'].includes(
      row.field,
    ) ||
    !row.expected?.trim() ||
    ['—', '-'].includes(row.expected.trim()) ||
    row.status === 'INFO'
  );
}

const MATCHING_CATEGORY_ORDER: readonly CategoryId[] = [
  'proteksi',
  'manajemen',
  'perawatan',
  'teknis',
  'personel',
  'spesifikasi',
  'label',
  'impor',
  'fungsi',
  'kesesuaian',
  'paparan',
  'kebocoran',
  'kalibrasi',
];
const categoryRank = new Map(MATCHING_CATEGORY_ORDER.map((category, index) => [category, index]));

export function sortMatchingSections(sections: readonly MatchSection[]): MatchSection[] {
  // Keep the server result intact, including row order and sections within each category.
  return [...sections].sort(
    (a, b) =>
      (categoryRank.get(a.category) ?? MATCHING_CATEGORY_ORDER.length) -
      (categoryRank.get(b.category) ?? MATCHING_CATEGORY_ORDER.length),
  );
}

export function matchingTotals(sections: MatchSection[]) {
  const allRows = sections.flatMap((x) =>
    x.rows.filter(
      (r) =>
        r.field !== 'Catatan pembacaan' &&
        (x.category !== 'personel' || r.field !== 'Jenis Dokumen'),
    ),
  );
  const comparedRows = sections.flatMap((x) =>
    x.rows.filter(
      (r) =>
        r.field !== 'Catatan pembacaan' &&
        (x.category !== 'personel' || !isPersonnelInformation(r)),
    ),
  );
  const match = comparedRows.filter((x) => x.status === 'MATCH').length;
  const review = allRows.filter((x) => x.status === 'REVIEW').length;
  const extraInfoReviews = review - comparedRows.filter((x) => x.status === 'REVIEW').length;
  const mismatch = comparedRows.filter((x) => x.status === 'MISMATCH').length;
  const missing = comparedRows.filter((x) => x.status === 'MISSING').length;
  const info =
    allRows.length - comparedRows.filter((x) => x.status !== 'INFO').length - extraInfoReviews;
  const compared = comparedRows.filter((x) => x.status !== 'INFO').length;
  return {
    match,
    review,
    mismatch,
    missing,
    info,
    compared,
    total: allRows.length,
    percentage: compared ? Math.round((match / compared) * 1000) / 10 : 0,
  };
}

export function isSectionExpanded(
  openMap: Record<string, boolean>,
  sectionId: string,
  index: number,
): boolean {
  return openMap[sectionId] ?? index === 0;
}

export function nextToggleAllSections(
  sections: readonly Pick<MatchSection, 'id'>[],
  openMap: Record<string, boolean>,
): Record<string, boolean> {
  const allOpen = sections.length > 0 && sections.every((s, i) => isSectionExpanded(openMap, s.id, i));
  const target = !allOpen;
  return Object.fromEntries(sections.map((s) => [s.id, target]));
}
