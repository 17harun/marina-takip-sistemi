@echo off
rem Marina Takip Sistemi - Windows Server kurulumu (cift tiklayin).
rem   1) tasima_kur.ps1  : Python ortami, veritabanlari, Luxriot baglantisi, testler, gorevler
rem      (yonetici olarak calistigi icin gorevler sunucu acilinca oturum acilmadan baslar)
rem   2) iis_kur.ps1     : IIS, URL Rewrite, ARR, ters vekil ayarlari (marina.example.com)
rem Once kurulu olmali: Python 3.11 ve PostgreSQL. Bittikten sonra IIS'te siteyi olusturun (TASIMA.md).
setlocal
cd /d "%~dp0"
net session >nul 2>&1
if errorlevel 1 (
  echo Yonetici izni isteniyor...
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
echo.
echo ===== 1/2 Sistem kurulumu =====
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tasima_kur.ps1"
if errorlevel 1 goto hata
echo.
echo ===== 2/2 IIS =====
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0iis_kur.ps1"
if errorlevel 1 goto hata
echo.
echo Kurulum tamam. Simdi IIS Yoneticisi'nde siteyi olusturun (TASIMA.md, "IIS ile yayin").
echo Site olusturulduktan sonra bu dosyayi tekrar calistirmak siteyi de denetler.
pause
exit /b 0
:hata
echo.
echo HATA: kurulum yarida kaldi. Yukaridaki mesaji okuyun; sorunu giderip bu dosyayi tekrar calistirin.
pause
exit /b 1
