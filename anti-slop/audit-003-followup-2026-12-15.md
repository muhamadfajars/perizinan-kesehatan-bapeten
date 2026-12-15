# Pembatalan antrean klasifikasi

Tanggal: 15 Desember 2026. Mode antislop: after, pilihan sesi pengguna.
Branch: `codex/fix-classification-cancellation`, dari `839addd`.
Cakupan: temuan nomor 1 dalam `audit-003-2026-12-15.md`, disetujui pengguna.

## Perubahan

- Kosongkan, Mulai Evaluasi Baru, dan pelepasan komponen membatalkan
  controller klasifikasi seluruh batch lama serta menaikkan versi penerimaan.
- Worker memeriksa pembatalan dan versi batch sebelum mengirim dokumen
  berikutnya. Item yang sudah dihapus atau selesai dikategorikan secara manual
  dilewati. Respons batch lama diabaikan sebelum pembaruan state dan di dalam
  pembaruan state, termasuk bila transport masih mengirim respons setelah abort.
- Sinyal pembatalan diteruskan sampai `fetch`. Batas waktu 90 detik yang sudah
  ada tetap tersedia; timer dan listener dibersihkan setelah permintaan selesai.
- Batch baru memiliki controller sendiri sehingga pembatalan atau penyelesaian
  batch lama tidak membatalkan batch baru. Pembatalan tidak diubah menjadi hasil
  kategori unknown. Kegagalan biasa tetap meminta peninjauan kategori.

Solusi mengikuti versi batch, identitas item, dan status permintaan. Tidak ada
nama dokumen, jumlah berkas, kategori khusus sampel, atau respons batch tertentu
yang dijadikan syarat produksi. Batas dua worker per batch tetap digunakan.

Browser dapat membatalkan pengiriman atau penantian respons dan menghentikan
pengiriman antrean berikutnya. Pekerjaan yang sudah dimulai di server mungkin
tetap berjalan sampai selesai; perbaikan ini tidak menambahkan penghentian
paksa proses OCR/model di server.

## Verifikasi

- **10 tes browser alur dokumen lulus.** Empat tes baru mencakup abort
  permintaan aktif setelah Kosongkan, batch baru setelah pembatalan, respons
  terlambat setelah Kosongkan maupun Mulai Evaluasi Baru, pembatalan konfirmasi
  Kosongkan, penghapusan item yang masih mengantre, respons 503, dan timeout.
  Pengujian respons terlambat sengaja mempertahankan transport meski sinyal
  dibatalkan, agar pemeriksaan versi batch diuji secara terpisah.
- Reproduksi memakai batch berukuran berbeda serta nama dan byte acak. Setelah
  dua permintaan pertama dibatalkan, sisa dokumen lama tidak dikirim, sedangkan
  dokumen batch baru selesai dikategorikan. Tidak ada error runtime browser.
- **40 tes unit frontend lulus**, termasuk pengenalan nama, klasifikasi terlambat
  setelah pemilihan manual, dan aturan matching/persentase yang sudah ada.
- **5 tes aksesibilitas sebelumnya lulus**, termasuk build TypeScript/Vite
  ke direktori sementara, keyboard, dialog, navigasi ponsel, enam lebar layar,
  dan pembesaran tata letak 200%.
- TypeScript, pemeriksaan statis frontend, dan `git diff --check` lulus.

Perbandingan otomatis terhadap `839addd` memastikan aturan nama berkas,
pemetaan respons klasifikasi yang berhasil, dan pemetaan kegagalan biasa tetap
identik. Seluruh backend, data kategori/model, utilitas matching/skor, dan
workspace analisis juga identik. Hanya pengendalian pembatalan klasifikasi yang
berubah. Ini verifikasi regresi kode dan perilaku; persentase akurasi pada seluruh
dokumen nyata tidak diukur ulang pada perbaikan ini.

Tes memakai Vite/Chromium lokal dan API tiruan. Build tidak mengganti `dist`
operasional, dan tes tidak menghubungi layanan model atau dokumen operasional.
Backend tidak diubah dan rangkaian tes backend tidak dijalankan ulang.
Temuan nomor 2 tentang PDF rusak tetap menjadi pekerjaan terpisah.

## Delivery Gate sesuai cakupan

| Aturan | Status dan bukti |
|---|---|
| R-26 | PASS: Kosongkan membatalkan penantian permintaan aktif dan menghentikan pengiriman item antrean berikutnya; konfirmasi yang dibatalkan mempertahankan pekerjaan. |
| R-27 | PASS: pembatalan, error 503, timeout, dan batch baru diuji; pembatalan tidak menampilkan hasil klasifikasi yang salah pada batch baru. |
| R-35 | PASS: aplikasi dijalankan dalam Chromium; 40 tes unit, 10 tes alur dokumen, 5 tes aksesibilitas, build, TypeScript, dan pemeriksaan statis lulus. |

Blok visual, copy, layout, dan aksesibilitas yang tidak diubah: N/A. Antarmuka
mengikuti arah evaluator sebelumnya; tidak ada perubahan tampilan, teks produk,
aset, atau animasi. Laporan ini mencakup temuan nomor 1 yang disetujui.

## Menjalankan ulang

```bash
cd frontend
npm test
npm run test:documents
npm run test:a11y
npm run test:static
```

Artefak lokal yang diabaikan Git:
`logs/checks/classification-cancellation/integrity.json` dan `accessibility.log`.
Perubahan tersedia di branch lokal; server belum di-restart/deploy.
