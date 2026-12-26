# Perbaikan konteks dokumen dan personel Program Proteksi

Tanggal: 21 Desember 2026. Mode antislop: after, pilihan sesi pengguna.
Branch: `codex/fix-protection-document-context`, dibuat dari `2bd8705`
pada `feat/personnel-str-and-ppr-training`. Pengguna menyetujui empat
perbaikan, kebijakan konservatif nama, dan pengujian lintas batch.

## Perubahan

1. Tanggal dikaitkan dengan nomor dokumen dan judul bagian sumber. Tanggal
   SOP yang disisipkan tidak menggantikan tanggal dokumen induk, termasuk
   ketika nomor SOP tidak terbaca. Parser formulir mempertahankan jenis
   tanggal, termasuk label tabel yang terbungkus atau berisi literal `\n`.
   Pengesahan, penerbitan, pembuatan, dan tanggal efektif dibedakan. Jika
   bukti jenis tanggal yang diminta belum ditemukan, status REVIEW dengan
   alternatif tanggal, kutipan, dan halaman sumber tetap tersedia.
2. Profesi pada judul kelompok berlaku untuk beberapa nama dalam kelompok
   yang sama. Konteks berhenti pada bagian atau halaman baru. Satu orang
   dapat memiliki beberapa record peran; pencocokan menggunakan peran yang
   didukung sumber untuk setiap entri formulir.
3. Rangkaian gelar dipisahkan sampai stabil, dengan pengenalan `F.Med`
   sebagai gelar dalam kosakata gelar. Inisial dan akhiran yang tidak
   dikenal tetap dipertahankan. Perbedaan nama inti tetap REVIEW/MISMATCH
   sesuai aturan sebelumnya. Nama asli tetap ditampilkan.
4. Bacaan OCR terpotong pada logo hanya dikesampingkan sebagai konflik
   apabila nama lengkap yang sama mendukungnya pada halaman tersebut.
   Label identitas eksplisit, variasi yang tidak memiliki bukti pendamping,
   serta cabang berbeda tetap diperiksa. Tambahan wilayah yang seluruhnya
   didukung alamat proyek dapat diperlakukan sebagai penjelas nama fasilitas.

Aturan memakai struktur, label, nomor dokumen, konteks bagian, kosakata
gelar, dan hubungan bukti. Kode produksi tidak memuat nama orang, rumah
sakit, tanggal, nomor halaman, atau identitas batch sebagai pengecualian.
Model, prompt, ambang perbandingan nama, aturan alat, dan serial tidak diubah.
Perubahan pada keputusan field yang bermasalah memang disengaja; laporan
ini tidak menjanjikan seluruh skor atau status akan tetap sama.

## Hasil batch pada gambar pengguna

- Nama instansi Program Proteksi: REVIEW menjadi MATCH, skor 100.
- Nama dengan `S.Si, F.Med`: REVIEW 80 menjadi MATCH 98.
- Orang yang merangkap Radiografer/PPR: kedua peran cocok dengan record
  sumber masing-masing; peran Radiografer tidak lagi memakai bukti PPR.
- Tanggal Program Proteksi, Manajemen, dan Perawatan: memakai `01/12/2026`
  pada dokumen induk, menggantikan tanggal SOP `25 September 2026`.
  Status REVIEW dipertahankan karena label tanggal yang dipilih belum
  memastikan pengesahan. Skor 100 menunjukkan kesamaan nilai tanggal,
  bukan verifikasi jenis tanggal atau keabsahan pengesahan.
- Perbedaan ejaan nama dokter tetap REVIEW 95,5 sesuai sumber.

## Verifikasi

- Backend sebelum: 432 lulus, 10 gagal, 0 error, 2 dilewati, 46 modul.
  Sesudah: 451 lulus, 10 gagal, 0 error, 2 dilewati, 47 modul.
  Seluruh 444 kasus lama mempertahankan status pengujiannya. Tambahan
  19 tes regresi lulus, mencakup 32 subtest. Dua ekspektasi tes lama
  diperbarui untuk field tambahan `date_kind` yang kini dipertahankan.
- Tes terarah empat modul: 84 lulus dan satu kegagalan lama pada kebijakan
  pembandingan instansi/alat. Kegagalan itu juga ada pada baseline.
- Replay 10 batch dengan isi Program Proteksi unik berdasarkan hash,
  mencakup 28 dokumen Proteksi, Manajemen, dan Perawatan serta 390 baris.
  Sebanyak 362 baris mempertahankan nilai, status, skor, dan halaman.
  Sebanyak 28 baris berubah: 25 tanggal, satu instansi, satu nama, satu peran.
  Jumlah baris tetap sama. Semua perubahan termasuk cakupan yang disetujui.
- Tanggal pada batch pembanding yang berubah dari MATCH menjadi MISMATCH
  diperiksa terhadap sumber: lembar pengesahan mencantumkan `12/09/2026`,
  sedangkan formulir mencantumkan `01/09/2026`. Perbedaan itu dipertahankan.
  Sebagian MATCH menjadi REVIEW karena bukti pengesahan belum jelas.
- Panggilan model baru dicoba dalam uji terisolasi dengan batas 60 detik,
  tetapi beberapa timeout. Perbandingan lengkap memakai salinan OCR dan
  respons model yang tersimpan; delapan permintaan tanpa respons cache
  ditolak dengan cara sama pada kedua versi. Ini pengujian replay evaluator,
  bukan benchmark akurasi seluruh pipeline dengan inferensi model baru.
- Frontend: 39/40 unit test lulus pada baseline maupun sesudah. Tes lama
  menganggap kategori kalibrasi sudah dihapus, sementara branch asal telah
  menambahkannya kembali. Static check juga masih mengasumsikan 13 kategori
  dan gagal identik pada baseline. Keduanya tidak diubah dalam pekerjaan ini.
- Lima tes browser aksesibilitas lulus, termasuk build TypeScript/Vite ke
  direktori sementara, lima halaman, keyboard, dialog, viewport kecil, dan
  zoom 200%. Tidak ada runtime error pada tes tersebut.
- Ruff untuk file Python yang diubah dan `git diff --check` lulus.

Artefak lokal di `logs/checks/protection-context/`: `before.json`,
`after.json`, `regression-comparison.json`, `replay-before.json`,
`replay-after.json`, `batch-comparison.json`, `batch-detail-diff.json`,
`final-targeted.json`, serta log backend/frontend/browser. Data batch dan
hasil replay disimpan pada direktori pengujian, tidak dimasukkan ke Git.

## Delivery Gate terbatas

- R-26/R-27 PASS: keputusan empat field diuji dengan kasus positif dan
  negatif; tanggal yang jenisnya belum terverifikasi menyertakan penjelasan
  dan bukti, tanpa menjadikan kemiripan sebagai pengesahan otomatis.
- R-35 PASS untuk cakupan ini: 19 tes baru lulus; build sementara dan lima
  tes interaksi browser lulus. Kegagalan pemeriksaan lama dicatat di atas;
  tidak ada pernyataan seluruh repositori lulus pemeriksaan.
- R-02/R-16/R-36/R-38 PASS: pesan menjelaskan keterbatasan bukti tanpa klaim
  akurasi yang tidak diukur, tanpa kata promosi atau data sumber buatan.
- R-31 dan pemeriksaan komentar PASS: perubahan memakai konteks sumber yang
  dapat diperiksa; tidak ada komentar dekoratif atau pengecualian batch.
- Blok visual, layout, warna, aset, dan motion: N/A untuk perubahan backend ini.

Dokumen asli dan hasil operasional sebelumnya dipertahankan. Pengujian
menggunakan salinan penyimpanan terisolasi. Cache ekstraksi memakai digest
kode yang sudah tersedia, sehingga analisis baru memakai implementasi baru.
Hasil lama tidak ditulis ulang. Server operasional belum direstart dan
build operasional tidak diganti. Perubahan tampak pada hasil baru setelah
backend menjalankan kode baru dan analisis dijalankan ulang.
