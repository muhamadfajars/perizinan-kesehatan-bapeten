# Perbaikan aksesibilitas prioritas 4

Tanggal: 14 Desember 2026. Mode antislop: after, pilihan sesi pengguna.
Pengguna menyetujui empat temuan pada prioritas 4.
Branch: `codex/fix-interface-accessibility`, dibuat langsung dari `main`.
Perbaikan prioritas 1 dan 3 tidak menjadi bagian branch ini.

## Hasil perbaikan

1. **Panel detail:** menggunakan dialog native dengan `showModal()`.
   Browser membatasi interaksi halaman belakang; Escape menutup panel.
   Fokus kembali ke elemen pemicu yang masih tersedia. Klik backdrop atau
   tombol Tutup detail berukuran 44 piksel juga menutup panel. Handler cancel mengabaikan event
   dari dialog pratinjau sumber yang berada di dalamnya, sehingga Escape
   pada pratinjau tidak ikut menutup panel detail.

2. **Navigasi ponsel:** sidebar menjadi dialog native pada breakpoint ponsel
   yang sudah digunakan aplikasi. Menu tertutup tidak masuk urutan Tab atau
   navigasi aksesibel. Menu terbuka memiliki tombol tutup, penanganan Escape,
   backdrop, dan pengembalian fokus. Tombol pembuka menyampaikan status terbuka
   melalui `aria-expanded`. Pergantian ke desktop menutup modal dan memulihkan
   scroll; navigasi desktop tetap tersedia sebagai sidebar biasa.

3. **Kontras sumber:** `.detail-origin` memakai token `--muted` yang sudah ada,
   `#475569` pada putih. Rasio terhitung **7,58:1**, memenuhi batas 4,5:1 untuk
   teks normal. Nama sumber panjang dapat membungkus tanpa keluar dari panel.

4. **Layar sempit:** batas global minimum 340 piksel pada body dihapus.
   Panel detail dan menu mengikuti ruang viewport; tabel tetap memakai area
   gulirnya sendiri. Preferensi reduced motion menonaktifkan transisi sidebar.

Acuan visual mengikuti antarmuka evaluator yang sudah ada, dengan ENERGY 1,
RHYTHM 1, MOTION 1. Lebar panel dan palet mempertahankan struktur aplikasi;
dialog native dipilih untuk perilaku modal dan pembatasan fokus; warna sumber
memakai token tema untuk keterbacaan. Tidak ada aset visual baru.

## Verifikasi

- `npm test`: 37 tes lulus.
- `npm run test:static`: lulus.
- `npm run test:a11y`: lima tes browser lulus. Perintah ini juga menjalankan
  TypeScript dan build Vite ke direktori sementara, tanpa mengganti `dist`
  operasional atau menghubungi API/model operasional.
- Tes browser mencakup Enter, Tab, Shift+Tab, Escape, tombol tutup, backdrop,
  pengembalian fokus, pemulihan scroll, dan pratinjau sumber di atas panel detail.
- Menu tertutup tidak menerima fokus keyboard. Pergantian ponsel ke desktop
  dan kembali tidak meninggalkan modal atau penguncian scroll.
- Lima halaman diperiksa pada lebar 320, 390, 720, 721, 1000, dan 1280 piksel,
  dengan keadaan kosong maupun hasil sintetis dan nama berkas panjang.
- Pembesaran tata letak 200% melalui CSS zoom diperiksa pada lima halaman
  dan panel detail. Ini bukan pengujian pembaca layar atau sertifikasi WCAG.
- Preferensi gerakan normal dan reduced motion diperiksa pada menu.
- Warna teks sumber diperiksa dari computed style browser dan dengan skrip
  contrast-check antislop; tidak ada error runtime browser pada alur tes.
- Perbandingan Git memastikan backend, API frontend, utilitas matching, dan
  model data tetap sama dengan `main`. Pengujian memakai respons API sintetis
  dengan ID/nilai bervariasi, tanpa ketergantungan pada dokumen batch lokal.

Tangkapan layar verifikasi lokal berada di
`logs/checks/accessibility/detail-desktop.png`, `detail-320.png`,
`detail-zoom-200.png`, dan `menu-mobile.png`. Folder log diabaikan Git.

## Delivery Gate sesuai cakupan

| Aturan | Hasil dan bukti |
|---|---|
| R-03 | PASS: lima halaman tanpa overflow horizontal global pada enam lebar; panel dan pembesaran tata letak 200% diperiksa. |
| R-24, R-26 | PASS: kelima tujuan navigasi dibuka, modal dibuka dan ditutup lewat kontrol serta backdrop. |
| R-25 | PASS: teks sumber 7,58:1 terhadap putih; warna berasal dari token tema yang sudah ada. |
| R-27 | PASS sesuai perubahan: keadaan kosong dan hasil tetap dapat dinavigasi; tidak ada perubahan pembacaan data/loading/error. |
| R-32 | PASS: Tab/Shift+Tab tidak masuk ke menu tertutup atau kontrol halaman belakang modal; Escape dan pengembalian fokus diuji. |
| R-35 | PASS: build, tes unit/statis, pemeriksaan browser Chromium, serta pemeriksaan tangkapan layar dijalankan. |
| R-39 | PASS: dialog/tombol native, nama aksesibel, status menu, fokus terlihat, tombol tutup menu 44 piksel, dan reduced motion tersedia. |

Blok lain di luar perubahan ini: N/A. Laporan ini menyatakan hasil empat
perbaikan yang disetujui, bukan audit ulang seluruh antarmuka atau klaim
bahwa seluruh aplikasi memenuhi WCAG.

## Menjalankan kembali

```bash
cd frontend
npm ci
npx playwright install chromium
npm test
npm run test:static
npm run test:a11y
```

Tes Chromium membangun aset sementara dan menjalankan server lokal pada port
yang dipilih sistem. Browser dan direktori build sementara dibersihkan sesudah tes.
