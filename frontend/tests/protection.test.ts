import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  buildSectionTopicTabs,
  fieldThresholdLabel,
  isAdditionalLocation,
  isExposureInformation,
  isMaintenanceInformation,
  isManagementInformation,
  isSupportingInformation,
  personnelGroups,
  splitRegulationTitle,
} from '../src/lib/protectionDisplay.ts';
import { administrationDocuments } from '../src/lib/presentation.ts';
import type { MatchRow } from '../src/types/models.ts';

const row = (field: string, group: string, extra = {}): MatchRow => ({
  id: field,
  field,
  expected: 'A',
  observed: 'A',
  score: 100,
  status: 'MATCH',
  detail: { type: 'protection', group, ...extra },
});

test('person groups pair name and role and preserve identity when filtering', () => {
  const name = row('Petugas A: Nama', 'Petugas', { person_id: '2', person_name: 'A', field_label: 'Nama' });
  const role = row('Petugas A: Profesi / Keahlian', 'Petugas', {
    person_id: '2',
    person_name: 'A',
    field_label: 'Profesi / Keahlian',
  });
  assert.equal(personnelGroups([name, role]).length, 1);
  assert.equal(personnelGroups([name, role])[0].rows.length, 2);
  assert.equal(personnelGroups([role])[0].id, '2');
  assert.equal(personnelGroups([row('Petugas B: Nama', 'Petugas')])[0].name, 'B');
});

test('supporting information contains only laws, program content and approval', () => {
  for (const group of ['Dasar hukum', 'Isi program', 'Pengesahan'])
    assert.equal(isSupportingInformation(row('Info', group)), true);
  for (const group of ['Petugas', 'Pesawat Sinar-X', 'Data acuan', 'Catatan pembacaan'])
    assert.equal(isSupportingInformation(row('Info', group)), false);
  const extra = row('Petugas tambahan / lokasi lain', 'Petugas');
  assert.equal(isAdditionalLocation(extra), true);
  assert.deepEqual(personnelGroups([extra]), []);
});

test('administrationDocuments resolves explicit entries and falls back to protection/management', () => {
  assert.deepEqual(
    administrationDocuments({
      facility: 'PT Contoh',
      address: 'Jl. Contoh',
      administrationDocuments: [
        { document: 'Dokumen Program Proteksi', number: 'PPR-01', date: '19/07/2026' },
        { document: 'Dokumen Sistem Manajemen', number: 'SM-02', date: '20/07/2026' },
      ],
      personnel: [],
      equipment: [],
    }),
    [
      { document: 'Dokumen Program Proteksi', number: 'PPR-01', date: '19/07/2026' },
      { document: 'Dokumen Sistem Manajemen', number: 'SM-02', date: '20/07/2026' },
    ],
  );
  assert.deepEqual(
    administrationDocuments({
      facility: 'PT Contoh',
      address: 'Jl. Contoh',
      protectionDocument: { number: 'PPR-01', date: '19/07/2026' },
      managementDocument: { number: 'SM-02', date: '20/07/2026' },
      personnel: [],
      equipment: [],
    }),
    [
      {
        document: 'Dokumen Program Proteksi dan Keselamatan Radiasi',
        number: 'PPR-01',
        date: '19/07/2026',
      },
      { document: 'Dokumen Sistem Manajemen', number: 'SM-02', date: '20/07/2026' },
    ],
  );
});

test('buildSectionTopicTabs organizes protection and management views for split navigation', () => {
  const protComparison = [
    row('Nama Instansi', 'Data acuan'),
    { ...row('Nomor Dokumen', 'Data acuan'), status: 'REVIEW' as const },
  ];
  const protInfo = [
    {
      ...row('Dasar hukum: UU No. 10', 'Dasar hukum', { required: true, pages: [2] }),
      status: 'INFO' as const,
    },
    {
      ...row('Dasar hukum: PP No. 45', 'Dasar hukum', { required: true, pages: [] }),
      status: 'INFO' as const,
    },
    { ...row('Daerah Pengendalian', 'Isi program', { pages: [5] }), status: 'INFO' as const },
    { ...row('Pembatas Dosis', 'Isi program', { pages: [7] }), status: 'INFO' as const },
    { ...row('Lembar Pengesahan', 'Pengesahan', { pages: [1] }), status: 'INFO' as const },
  ];
  const protTabs = buildSectionTopicTabs('proteksi', protComparison, protInfo);
  assert.deepEqual(
    protTabs.map((t) => [t.key, t.label, t.status, t.subtitle]),
    [
      ['perbandingan', 'Perbandingan Field', 'REVIEW', '1/2 sesuai formulir'],
      ['dasar-hukum', 'Dasar Hukum', 'REVIEW', '1/2 dasar hukum wajib'],
      ['zonasi', 'Pembagian Daerah Kerja', 'MATCH', 'Ditemukan (Opsional)'],
      ['pembatas-dosis', 'Penetapan Pembatas Dosis', 'MATCH', 'Ditemukan'],
      ['pengesahan', 'Lembar Pengesahan', 'MATCH', 'Halaman ditemukan'],
    ],
  );

  const optionalZoneTabs = buildSectionTopicTabs('proteksi', [], [
    { ...row('Daerah Pengendalian', 'Isi program', { pages: [] }), status: 'INFO' as const },
    {
      ...row('Daerah Pengawasan / Supervisi', 'Isi program', { pages: [], review_required: true }),
      status: 'INFO' as const,
    },
  ]);
  assert.deepEqual(
    optionalZoneTabs.map((t) => [t.key, t.label, t.status, t.subtitle]),
    [['zonasi', 'Pembagian Daerah Kerja', 'INFO', 'Opsional']],
  );

  const mgmtComparison: MatchRow[] = [
    {
      id: 'm1',
      field: 'Nama Instansi',
      expected: 'PT X',
      observed: 'PT X',
      score: 100,
      status: 'MATCH',
      detail: { type: 'management', group: 'Data acuan' },
    },
  ];
  const mgmtInfo: MatchRow[] = [
    {
      id: 'm2',
      field: 'Budaya Keselamatan dan Keamanan',
      expected: '—',
      observed: 'Ditemukan',
      score: null,
      status: 'INFO',
      detail: {
        type: 'management',
        group: 'Budaya',
        pages: [4],
        topics: [
          { label: 'Budaya Keselamatan', found: true },
          { label: 'Budaya Keamanan', found: false },
        ],
      },
    },
    {
      id: 'm3',
      field: 'Lembar Pengesahan',
      expected: '—',
      observed: 'Halaman ditemukan',
      score: null,
      status: 'INFO',
      detail: { type: 'management', group: 'Pengesahan', pages: [1] },
    },
  ];
  assert.equal(isManagementInformation(mgmtInfo[0]), true);
  assert.equal(isManagementInformation(mgmtComparison[0]), false);
  const mgmtTabs = buildSectionTopicTabs('manajemen', mgmtComparison, mgmtInfo);
  assert.deepEqual(
    mgmtTabs.map((t) => [t.key, t.label, t.status, t.subtitle]),
    [
      ['perbandingan', 'Perbandingan Field', 'MATCH', '1/1 sesuai formulir'],
      ['budaya', 'Budaya Keselamatan', 'REVIEW', 'Belum lengkap'],
      ['pengesahan', 'Lembar Pengesahan', 'MATCH', 'Halaman ditemukan'],
    ],
  );

  const maintComparison: MatchRow[] = [
    {
      id: 'mw1',
      field: 'Nama Instansi',
      expected: 'PT X',
      observed: 'PT X',
      score: 100,
      status: 'MATCH',
      detail: { type: 'maintenance', group: 'Data acuan' },
    },
  ];
  const maintInfo: MatchRow[] = [
    {
      id: 'mw2',
      field: 'Klausul Uji Kesesuaian',
      expected: '—',
      observed: '4.4.3. Uji Kesesuaian (Constancy Test)',
      score: null,
      status: 'INFO',
      detail: { type: 'maintenance', group: 'Uji Kesesuaian', pages: [26] },
    },
    {
      id: 'mw3',
      field: 'Lembar Pengesahan',
      expected: '—',
      observed: 'Halaman pengesahan ditemukan',
      score: null,
      status: 'INFO',
      detail: { type: 'maintenance', group: 'Pengesahan', pages: [2] },
    },
  ];
  assert.equal(isMaintenanceInformation(maintInfo[0]), true);
  assert.equal(isMaintenanceInformation(maintComparison[0]), false);
  const maintTabs = buildSectionTopicTabs('perawatan', maintComparison, maintInfo);
  assert.deepEqual(
    maintTabs.map((t) => [t.key, t.label, t.status, t.subtitle]),
    [
      ['perbandingan', 'Perbandingan Field', 'MATCH', '1/1 sesuai formulir'],
      ['uji-kesesuaian', 'Klausul Uji Kesesuaian', 'MATCH', 'Ditemukan'],
      ['pengesahan', 'Lembar Pengesahan', 'MATCH', 'Halaman ditemukan'],
    ],
  );
});

test('splitRegulationTitle separates compact law code from tentang subject', () => {
  assert.deepEqual(
    splitRegulationTitle('Dasar hukum: Undang-Undang Nomor 10 Tahun 1997 tentang Ketenaganukliran'),
    {
      code: 'UU No. 10 Tahun 1997',
      subject: 'Tentang Ketenaganukliran',
    },
  );
  assert.deepEqual(
    splitRegulationTitle(
      'Dasar hukum: Perba Nomor 1 Tahun 2026 tentang Sistem Proteksi Fisik Instalasi Nuklir dan Bahan Nuklir',
    ),
    {
      code: 'Perba Nomor 1 Tahun 2026',
      subject: 'Tentang Sistem Proteksi Fisik Instalasi Nuklir dan Bahan Nuklir',
    },
  );
  assert.deepEqual(
    splitRegulationTitle(
      'Dasar hukum: Perba Nomor 7 Tahun 2020 tentang Perubahan atas Peraturan BAPETEN Nomor 15 Tahun 2014 tentang Keselamatan Radiasi dalam Produksi Pesawat Sinar-X',
    ),
    {
      code: 'Perba Nomor 7 Tahun 2020',
      subject:
        'Tentang Perubahan atas Peraturan BAPETEN Nomor 15 Tahun 2014 tentang Keselamatan Radiasi dalam Produksi Pesawat Sinar-X',
    },
  );
  assert.deepEqual(splitRegulationTitle('Dasar hukum: PP Nomor 5 Tahun 2021'), {
    code: 'PP Nomor 5 Tahun 2021',
    subject: '',
  });
});

test('isExposureInformation identifies exposure approval rows for inline display below the table', () => {
  const exposureComparison: MatchRow = {
    id: 'e1',
    field: 'Alat 1: No. seri unit',
    expected: 'CD0719',
    observed: 'CD0719',
    score: 100,
    status: 'MATCH',
  };
  const exposureApproval: MatchRow = {
    id: 'e2',
    field: 'Lembar Pengesahan',
    expected: '—',
    observed: 'Halaman 1',
    score: null,
    status: 'INFO',
    page: 1,
    detail: { type: 'exposure', group: 'Pengesahan', pages: [1] },
  };
  const unrelatedExposure: MatchRow = {
    id: 'e3',
    field: 'Ringkasan Dokumen',
    expected: '—',
    observed: 'Belum terbaca',
    score: null,
    status: 'REVIEW',
    detail: { type: 'exposure', group: 'Ringkasan' },
  };
  assert.equal(isExposureInformation(exposureApproval), true);
  assert.equal(isExposureInformation(exposureComparison), false);
  assert.equal(isExposureInformation(unrelatedExposure), false);
});

test('fieldThresholdLabel maps compared fields to clean threshold values', () => {
  assert.equal(fieldThresholdLabel(row('Alat 1: No. seri unit', 'Alat')), '100%');
  assert.equal(fieldThresholdLabel(row('Tanggal Dokumen', 'Identitas')), '100%');
  assert.equal(fieldThresholdLabel(row('Nama', 'Petugas')), '≥ 90%');
  assert.equal(fieldThresholdLabel(row('Merk Tabung', 'Alat')), '≥ 90%');
  assert.equal(fieldThresholdLabel(row('Nama Instansi', 'Identitas')), '≥ 85%');
  assert.equal(fieldThresholdLabel(row('Alamat Praktik', 'Identitas')), '≥ 85%');
  assert.equal(
    fieldThresholdLabel({ ...row('Custom Field', 'Lainnya'), detail: { type: 'protection', threshold: '≥ 90%' } }),
    '≥ 90%',
  );
  assert.equal(fieldThresholdLabel({ ...row('Masa Berlaku', 'Info'), status: 'INFO' }), null);
});
