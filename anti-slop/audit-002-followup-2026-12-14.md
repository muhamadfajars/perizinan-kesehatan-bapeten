# Perbaikan unggah dan pemeriksaan dokumen sumber

Tanggal: 14 Desember 2026.
Branch: `codex/fix-document-intake-and-source-viewer`.
Dasar branch: `d3eaab3`, perbaikan aksesibilitas yang sebelumnya sudah selesai.
Branch prioritas 1 dan 3 tidak digabungkan ke branch ini.
Pengguna menyetujui empat temuan pada `audit-002-2026-12-14.md`.

## Perubahan

1. **Identitas berkas berdasarkan isi.** Nama dan ukuran yang sama tidak lagi
   cukup untuk melewatkan berkas sebagai duplikat. SHA-256 dipakai ketika
   Web Crypto tersedia, termasuk untuk membandingkan fingerprint berkas yang
   sudah tersimpan di server. Pada intranet HTTP tanpa Web Crypto, berkas lokal
   dibandingkan per potongan byte. Identitas yang tidak dapat dipastikan tidak
   menyebabkan berkas lain dibuang. Salinan identik mendapat pemberitahuan;
   kategori tambahan tetap dapat dipilih melalui daftar dokumen.
   Pemeriksaan masuk antrean agar pemilihan berkas berulang tidak menghasilkan
   kondisi balapan. Analisis ditahan sampai pemeriksaan selesai. Kosongkan dan
   Mulai Evaluasi Baru membatalkan penerimaan tertunda; pembatalan diperiksa
   di antara pembacaan dan perbandingan, sehingga sisa antrean tidak terus dibaca.
   Klasifikasi setelah penerimaan tetap menggunakan fungsi yang sebelumnya ada.

2. **Pratinjau BMP/TIF/TIFF.** Gambar satu halaman dikonversi ke PNG sementara;
   TIFF dengan beberapa halaman dikonversi ke PDF dengan semua halaman dalam
   urutan aslinya. Pemilihan format mengikuti isi dokumen, bukan batch tertentu.
   Berkas asli dan hash penyimpanan tidak diganti. Konversi yang gagal memiliki
   respons 422; berkas sementara dibersihkan setelah respons maupun kegagalan.
   Pemeriksaan kepemilikan dokumen dan header cache privat tetap berlaku.

3. **Respons pencarian usang diabaikan.** Pergantian kata, penutupan pencarian,
   pergantian dokumen, dan pelepasan komponen membatalkan permintaan sebelumnya.
   Validasi identitas permintaan serta dokumen juga mengabaikan respons lama
   bila transport masih mengirimkannya. Kesalahan jaringan/API tampil sebagai
   kegagalan pencarian, sehingga tidak disamakan dengan hasil kosong.
   Tombol hasil berikutnya dan pencarian ulang tetap berfungsi.

4. **Pratinjau diperkecil menjadi nonmodal.** Jendela penuh memakai `showModal()`;
   keadaan diperkecil memakai `show()`. Panel detail di belakangnya dapat
   digunakan. Jika tidak ada panel modal induk, halaman kembali dapat digunakan
   dan scroll dipulihkan. Memperbesar mengaktifkan pembatasan fokus kembali;
   menutup memulihkan fokus ke pemicu yang masih tersedia. Escape pada jendela
   kecil yang sedang menerima fokus menutup jendela tersebut. Kontrol tetap
   terlihat pada layar sempit dan tombol ikon memiliki ukuran 44 piksel.

Tampilan mempertahankan arah evaluator yang sudah ada: ENERGY 1, RHYTHM 1,
MOTION 1. Palet, tipografi, navigasi, dan ikon mengikuti aplikasi sebelumnya.
Perubahan ukuran header bertujuan menjaga kontrol tetap dapat dijangkau pada
layar sempit; tidak ada aset atau animasi baru.

## Verifikasi

- **40 tes unit frontend lulus**, termasuk identitas isi, nama/ukuran sama,
  fingerprint server, fallback tanpa Web Crypto, dan pembacaan lintas potongan.
- **6 tes browser alur dokumen lulus.** Mencakup unggah otomatis/manual,
  pemilihan cepat, pembatalan saat pembacaan tertunda, respons pencarian dengan
  urutan terbalik, pencarian ditutup, respons 503, hasil kosong, navigasi hasil,
  serta jendela sumber mandiri dan di dalam panel detail. Transport pada tes
  pencarian sengaja mengabaikan abort untuk menguji penjagaan respons usang.
- **5 tes browser aksesibilitas sebelumnya tetap lulus**, termasuk build
  TypeScript/Vite di direktori sementara, lima halaman pada enam lebar,
  keyboard, menu ponsel, fokus, kontras sumber, dan pembesaran tata letak 200%.
- Perilaku jendela diperkecil diperiksa pada lebar **320, 390, dan 1280** piksel,
  termasuk dua siklus perkecil/perbesar, tombol tutup, Escape, interaksi panel
  induk, dan pemulihan scroll. Tangkapan layar 320 piksel juga diperiksa visual.
- **4 tes backend pratinjau lulus**, dengan subkasus BMP/TIF/TIFF, RGB/grayscale,
  TIFF 2 dan 4 halaman, gambar rusak, kegagalan konversi, kepemilikan dokumen,
  pembersihan sementara, serta kesamaan byte dan hash berkas asli.
- Pemeriksaan statis frontend, TypeScript, kompilasi modul Python yang berubah,
  pemeriksaan Ruff untuk layanan konversi baru, dan `git diff --check` lulus.

## Perlindungan akurasi dan perbandingan dengan kode awal

Perbandingan Git terhadap `d3eaab3` memastikan tidak ada perubahan pada seluruh
`backend/engine`, classifier/rules backend, konfigurasi analisis, layanan job,
endpoint analisis, classifier frontend, utilitas matching/skor, model data,
atau daftar kategori. Satu-satunya perubahan endpoint backend adalah cabang
pratinjau raster. API frontend yang berubah hanya fungsi pencarian sumber.

Seluruh modul tes backend dijalankan secara terpisah dengan runner prioritas 3
yang dibaca sementara dari Git, tanpa menggabungkan branch atau mengubah runner
di branch ini. Baseline memakai salinan sementara kode `d3eaab3`. Kedua proses
memakai penyimpanan sementara dan endpoint model loopback yang tidak aktif;
tidak ada analisis terhadap dokumen atau layanan model operasional.

| Hasil | Sebelum | Sesudah |
|---|---:|---:|
| Modul tes | 43 | 44 |
| Kasus lulus | 403 | 407 |
| Kasus gagal | 13 | 13 |
| Error | 0 | 0 |
| Dilewati | 2 | 2 |

Status masing-masing dari **418 kasus lama identik**. Empat kasus baru lulus;
tidak ada kasus lama yang hilang atau berubah status. Tiga belas kegagalan lama
tetap dicatat, bukan disembunyikan atau diperbaiki dengan mengubah algoritme.
Jumlah ini berbeda dari laporan branch prioritas 3 karena branch tersebut juga
memperbaiki stub tes lama; perbaikan tes itu belum digabungkan di sini.

Ini bukti bahwa algoritme tidak berubah dan tes regresi tidak menemukan
penurunan baru. Ini bukan pengukuran ulang persentase akurasi untuk seluruh
dokumen nyata atau jaminan bahwa semua dokumen baru akan berhasil diekstraksi.
Nomor 1 memperbaiki kelengkapan masukan, sehingga dokumen berbeda yang dahulu
terlewat kini dapat ikut dianalisis.

## Delivery Gate sesuai cakupan

| Aturan | Status dan bukti |
|---|---|
| R-02, R-15, R-16, R-36, R-38 | PASS: pesan tambahan menyatakan hasil pemeriksaan atau kegagalan operasi; tidak ada klaim pemasaran, angka akurasi, atau konten pengguna rekaan dalam aplikasi. |
| R-03 | PASS: kontrol diperkecil berada di viewport pada 320/390/1280; tes tata letak enam lebar dan zoom sebelumnya tetap lulus. |
| R-26 | PASS: keempat pemicu bug yang disetujui memiliki pemeriksaan regresi; unggah, pratinjau, pencarian, perkecil/perbesar, serta penutupan berfungsi dalam cakupan tes. |
| R-27 | PASS: respons pencarian tertunda, error 503, dan hasil kosong dibedakan; preview rusak menghasilkan error terkendali dan membersihkan berkas sementara. |
| R-32 | PASS: fokus sumber penuh dibatasi, sumber kecil melepas pembatasannya, Escape dan penutupan panel induk diperiksa, fokus kembali ke pemicu yang masih tersedia. |
| R-35 | PASS: aplikasi dijalankan dalam Chromium; build, tes unit/statis/backend, klik kontrol terkait, dan pemeriksaan visual dijalankan. |
| R-39 | PASS: kontrol native memiliki nama aksesibel; status ARIA sesuai keadaan modal/nonmodal; tombol ikon sumber 44 piksel; tidak ada gerakan atau aset baru. |

Blok di luar perubahan ini: N/A. Status PASS berlaku untuk cakupan empat
perbaikan yang disetujui, bukan pernyataan bahwa seluruh aplikasi atau semua
tes backend sudah lulus.

## Artefak lokal dan menjalankan ulang

Log dan tangkapan layar diabaikan Git, tersedia pada workspace ini:

- `logs/checks/documents/browser.log`, `unit.log`, `accessibility.log`.
- `logs/checks/documents/backend-regression.log`, `backend-before.json`,
  `backend-after.json`, `backend-comparison.json`.
- `logs/checks/documents/minimized-320.png`, `minimized-390.png`,
  `minimized-1280.png`.

```bash
cd frontend
npm ci
npx playwright install chromium
npm test
npm run test:documents
npm run test:a11y
npm run test:static
cd ..
backend/.venv/bin/python -m unittest discover -s backend/tests -p test_document_preview.py -v
```

Tes dokumen menjalankan Vite lokal dan respons API sintetis; tes aksesibilitas
membangun aset ke direktori sementara. Keduanya tidak mengubah `dist`
operasional. Perbaikan ini belum diterapkan dengan restart/deploy server.
