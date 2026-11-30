@echo off
title Tutup BAPETEN Evaluator Kesehatan
color 0c
cls
echo ================================================================
echo     MENUTUP KONEKSI BAPETEN EVALUATOR KESEHATAN
echo ================================================================
echo.
echo Menghentikan koneksi tunnel ke HPC...

:: Cari PID proses yang listening di port 8010 lalu hentikan
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":8010" ^| findstr "LISTENING"') do (
    taskkill /F /PID %%a >nul 2>&1
)

echo.
echo [OK] Koneksi telah ditutup.
timeout /t 2 >nul
exit
