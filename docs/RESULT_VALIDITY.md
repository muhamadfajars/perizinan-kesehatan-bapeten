# Validitas hasil analisis

Hasil analisis berlaku untuk kumpulan dokumen saat analisis dijalankan.
Penambahan, penghapusan, dan perubahan kategori dokumen membatalkan payload
hasil semua pekerjaan selesai dalam permohonan tersebut. Metadata pekerjaan
tetap disimpan. Perubahan yang ditolak sebelum tersimpan tidak membatalkan hasil.

Kedua endpoint hasil, `/results` dan `/jobs/{jid}/results`, memeriksa dokumen
sebelum mengirim hasil. Ketidakcocokan menghasilkan HTTP 404 dan petunjuk analisis
ulang. Tidak ada pengalihan otomatis ke hasil pekerjaan lama lainnya.

`document_fingerprint` tetap berisi pasangan ID dan SHA-256 agar kompatibel
dengan klien sebelumnya. Hasil baru juga menyimpan `document_snapshot` yang
mencakup kategori, subjenis, dan kategori tambahan. Hasil lama yang mempunyai
fingerprint masih dapat dibuka jika dokumen cocok; perubahan kategori melalui
API membatalkan hasil lama tersebut. Hasil tanpa fingerprint yang bisa diverifikasi
memerlukan analisis ulang.

Unggah memeriksa ulang pekerjaan aktif dan batas jumlah dokumen setelah menerima
berkas. Penyimpanan unggahan, penghapusan, dan perubahan kategori menggunakan
lock yang sama dengan pengajuan analisis. Deployment tetap menggunakan satu
worker Uvicorn sebagaimana dijelaskan di README.

Browser menunggu konfirmasi server sebelum menghapus berkas dari daftar.
Penghapusan yang gagal mempertahankan berkas dan hasil yang masih berlaku.
Pada penghapusan massal, hanya berkas yang berhasil dihapus yang dikeluarkan
dari daftar. Hasil dibersihkan jika setidaknya satu berkas berhasil dihapus.
Pemulihan sesi dengan hasil tidak berlaku menampilkan petunjuk analisis ulang.

## Verifikasi 13 Desember 2026

- Sepuluh tes regresi baru di `backend/tests/test_result_validity.py` mencakup
  invalidasi, perubahan kategori/subjenis/kategori tambahan, hasil lama,
  pembacaan melalui kedua endpoint, pembatasan permohonan, kegagalan mutasi,
  pekerjaan aktif, dan unggahan yang berpapasan dengan dimulainya analisis.
- Tes pemulihan pekerjaan dan koreksi kategori yang sudah ada lulus.
- Tes alur analisis PDF sintetis memeriksa snapshot dokumen pada hasil pipeline.
- Frontend: 37 tes, pemeriksaan statis, dan build TypeScript/Vite lulus.
- Chromium dengan respons API sintetis: pemulihan hasil tidak berlaku,
  penghapusan tertunda/gagal/berhasil, refresh, penghapusan massal parsial,
  penghapusan melalui keyboard pada halaman Dokumen, dan alur kosong pada
  viewport 390 piksel lulus; tidak ada error runtime browser.
- Pemeriksaan backend menyeluruh dengan model teks/vision dinonaktifkan:
  17/25 kelompok lulus. Semua 14 kasus gagal/error direproduksi pada sumber
  `main` commit `49ba6f7` dengan konfigurasi yang sama. Salah satunya merupakan
  tes retry vision yang mengharuskan vision aktif. Kegagalan di luar cakupan
  perbaikan ini tidak diubah. Ruff pada berkas backend yang diubah lulus;
  pemeriksaan seluruh engine masih menemukan dua referensi `Any` tanpa import
  pada `label_document_ocr.py` yang tidak diubah.

Delivery Gate untuk perubahan ini: R-02/R-15 PASS, pesan menyebut tindakan
analisis ulang; R-26/R-27 PASS, penghapusan sukses/gagal/sebagian dan pemulihan
sesi diuji di browser; R-32/R-39 PASS untuk kontrol yang diubah, tombol native
tetap memiliki nama aksesibel dan dinonaktifkan selama mutasi, aktivasi keyboard
diuji; R-35 PASS, build dan uji browser berjalan. Layout, warna, aset, serta
temuan aksesibilitas lama di luar perubahan ini tidak dinilai ulang.
