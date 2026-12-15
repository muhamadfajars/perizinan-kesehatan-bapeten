# Pengujian backend

Gunakan interpreter yang sama untuk memasang dependensi dan menjalankan tes:

```bash
backend/.venv/bin/python -m pip install -r backend/requirements-dev.txt
backend/.venv/bin/python backend/scripts/run_checks.py
```

`requirements-dev.txt` mencakup pytest, klien HTTP untuk TestClient FastAPI,
dan Ruff. Perintah pemasangan di atas tidak memakai `--upgrade`.
Runner memeriksa ketersediaan dependensi sebelum menjalankan modul. Jika belum
tersedia, runner berhenti dengan petunjuk pemasangan menggunakan interpreter
yang sedang dipakai.

## Pemilihan modul dan laporan

```bash
backend/.venv/bin/python backend/scripts/run_checks.py \
  --module test_check_runner.py \
  --module test_label_original_gating.py

backend/.venv/bin/python backend/scripts/run_checks.py \
  --timeout 180 \
  --json-report logs/checks/backend.json

backend/.venv/bin/python -m ruff check backend/app backend/engine/src
```

Runner mencari `test_*.py` secara rekursif di `backend/tests` dan
`backend/engine/tests`. Modul baru ikut ditemukan tanpa daftar nama manual.
`--module` menerima nama atau glob dan dapat diulang. Pilihan yang tidak cocok
dengan modul mana pun menghasilkan error, sehingga salah ketik tidak tampak
sebagai pemeriksaan yang lulus.

Pytest menjalankan kelas unittest dan fungsi tes dengan fixture seperti
`monkeypatch`. Runner lama hanya menggunakan unittest dan melewatkan 16 fungsi
tes pada perawatan, uji kesesuaian, serta dokumen teknis. Modul yang tidak
melaporkan tes lulus, termasuk modul kosong atau seluruh tes dilewati, tidak
diberi status lulus. Alasan skip dan kegagalan tetap tampil pada keluaran.
JSON menyimpan status tiap modul dan kasus, jumlah lulus/gagal/error/skip,
durasi, serta exit code proses. Jumlah kasus berasal dari laporan JUnit;
subtest unittest dapat ditampilkan terpisah oleh pytest pada log.

Exit code runner adalah 0 jika semua modul lulus, 1 jika ada modul gagal atau
timeout, dan 2 untuk kesalahan argumen atau dependensi. Tidak ada daftar
pengecualian kegagalan lama, xfail baru, atau perubahan assertion hasil domain
untuk meluluskan laporan.

## Isolasi

Setiap modul dijalankan dalam proses dan direktori data sementara tersendiri.
Token, data, cache, anggaran CPU, dan endpoint model menggunakan konfigurasi
pengujian. Pengaturan `BAPETEN_*` dan `PYTEST_*` yang diwarisi dari proses pemanggil
tidak diteruskan. Konfigurasi utama tersebut juga menimpa nilai yang sama dari
`backend/.env`; berkas `.env` tidak ditulis atau diubah.

Model teks dan vision diaktifkan pada konfigurasi tes agar cabang yang memakai
mock dapat dijalankan. Endpoint diarahkan ke port loopback 1, dengan timeout dan
waktu antrean pendek. Karena itu, runner tidak memakai layanan Ollama operasional;
panggilan model yang belum di-mock gagal tanpa menjalankan model bersama.
Tes ini tidak mengukur akurasi model asli. Dependensi OCR native yang diperlukan
tes tetap harus tersedia pada lingkungan Python/sistem.

Plugin pytest tambahan tidak dimuat otomatis. Setiap modul memiliki batas waktu
180 detik secara default; pada POSIX, seluruh grup proses modul dihentikan saat
timeout agar worker turunannya tidak terus berjalan.

Tes runner memakai modul sintetis yang dibuat sementara untuk memeriksa
pengumpulan fungsi/kelas, fixture, skip, kegagalan import/assertion, modul kosong,
isolasi data, timeout, penemuan modul baru, dan pelaporan JSON. Tes OCR label
memakai gambar dalam memori serta respons OCR sintetis, tanpa PDF sampel atau
model OCR asli. Yang diverifikasi adalah pemeliharaan bukti awal, retry bila
bukti belum lengkap, dan penghindaran retry saat enam field telah terbaca persis.

## Kegagalan yang masih dilaporkan

Hasil akhir: 44 modul diperiksa; 35 modul lulus, dengan 416 kasus lulus,
11 gagal, 0 error, dan 2 dilewati. Sepuluh kasus pengujian runner serta delapan
kasus pada modul OCR label lulus. Laporan sesi disimpan lokal di
`logs/checks/backend-standalone.json` dan `logs/checks/backend-standalone.log`.
Folder log diabaikan Git.
Perbandingan hash terhadap commit `49ba6f7` memastikan seluruh 196 berkas
tercatat di backend aplikasi, mesin ekstraksi, dan frontend tetap sama.

Pemeriksaan 14 Desember 2026 menemukan 11 kegagalan assertion pada sembilan
modul berikut. Kasus yang sama direproduksi pada commit `49ba6f7` menggunakan
runner baru dan konfigurasi yang sama. Perubahan ini tidak menyelesaikan atau
menyembunyikan perbedaan ekspektasi domain tersebut.

| Modul | Perbedaan yang perlu ditelusuri |
|---|---|
| `test_label_conflicting_fields.py` | Bukti model dari alat berbeda diharapkan oleh tes, sedangkan hasil dikosongkan. |
| `test_label_fields.py` | Tes mengharapkan dua varian ROI; kode menghasilkan empat. |
| `test_label_roi_gating.py` | Ekspektasi untuk melewati retry berbeda dari keputusan kode. |
| `test_program_documents.py` | Status pengesahan diharapkan INDIKASI, tetapi hasilnya MATCH. |
| `test_program_matching.py` | Penyebutan referensi pengesahan masih menghasilkan kandidat. |
| `test_program_robustness.py` | Dua ekspektasi status nomor seri berbeda dari hasil kode. |
| `test_api.py` | Ekspektasi kategori yang diizinkan dan bagian hasil multi-kategori berbeda dari implementasi. |
| `test_personnel_semantic.py` | Tes mengharapkan kata OCR pada catatan, tetapi kode menjelaskan singkatan nama. |
| `test_protection.py` | Ekspektasi REVIEW nama instansi berbeda dari hasil MATCH. |

Dua tes dengan dokumen lokal yang tidak tersedia dilewati secara eksplisit.
Pemeriksaan Ruff seluruh kode produksi juga masih menemukan dua referensi `Any`
tanpa import di `backend/engine/src/extraction/label_document_ocr.py`.
Kode produksi tidak diubah dalam perbaikan alat pengujian ini.
