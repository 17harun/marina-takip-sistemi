# Liman sistemini yeni bilgisayara taşımak için paket hazırlar (BU bilgisayarda çalıştırılır).
#   Pakete girer : kod, configs, models, data\media (eğitim kareleri), data\outputs, iki veritabanının yedeği,
#                  Python paket listesi, bağlantı ayarları (tasima\baglanti.env: Luxriot, Telegram, veritabanı
#                  parolası; yeni bilgisayarda yeniden girilmez)
#   Pakete GİRMEZ: .venv (yeni bilgisayarda kurulur), data\videos (ham video)
#   DİKKAT: paket parolalar içerir. Güvenli taşıyın (şifreli USB), kurulum bitince tasima klasörünü silin.
# Kullanım:  powershell -ExecutionPolicy Bypass -File tasima_paketle.ps1 [-Hedef D:\liman-paket] [-GorevleriDurdur]
param([string]$Hedef = "", [switch]$GorevleriDurdur)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
if (-not $Hedef) { $Hedef = Join-Path ([Environment]::GetFolderPath("Desktop")) ("liman-paket-" + (Get-Date -Format "yyyyMMdd-HHmm")) }
$dst = Join-Path $Hedef "liman-sistem"
$tas = Join-Path $dst "tasima"

$running = Get-ScheduledTask -TaskPath "\Liman\" -ErrorAction SilentlyContinue | Where-Object State -eq "Running"
if ($running -and $GorevleriDurdur) {
    $running | ForEach-Object { Stop-ScheduledTask -TaskPath "\Liman\" -TaskName $_.TaskName; "durduruldu: $($_.TaskName)" }
} elseif ($running) {
    Write-Warning ("Çalışan görevler var: " + (($running | ForEach-Object TaskName) -join ", ") +
        ". Yedek yine tutarlı alınır, ancak bundan sonra burada oluşan kayıtlar pakete girmez. Taşıma günü -GorevleriDurdur ile çalıştırın.")
}

# 1) Dosyalar
"Dosyalar kopyalanıyor -> $dst"
$xd = @(".venv", "__pycache__", ".pytest_cache", ".ruff_cache", (Join-Path $root "data\videos"), (Join-Path $root "data\gunluk"))
robocopy $root $dst /E /NFL /NDL /NJH /NP /XD @xd /XF ".env" "*.pyc" | Out-Null
if ($LASTEXITCODE -ge 8) { throw "robocopy hata kodu $LASTEXITCODE" }
New-Item -ItemType Directory -Force (Join-Path $dst "data\gunluk"), $tas | Out-Null

# 2) Veritabanı yedekleri (parola .env'den okunur, ekrana yazılmaz)
$envFile = Join-Path $root "backend\.env"
$envMap = @{}
foreach ($ln in (Get-Content $envFile -Encoding UTF8)) { if ($ln -cmatch '^\s*([A-Z_]+)=(.*)$') { $envMap[$Matches[1]] = $Matches[2] } }
$pgbin = Get-ChildItem "C:\Program Files\PostgreSQL\*\bin\pg_dump.exe" | Sort-Object FullName -Descending | Select-Object -First 1
foreach ($k in "LIMAN_DB_URL", "LIMAN_EGITIM_DB_URL") {
    if ($envMap[$k] -notmatch '^postgresql\+?\w*://([^:]+):([^@]+)@([^:/]+):(\d+)/(\w+)') { throw "$k okunamadı" }
    $u, $pw, $h, $port, $db = $Matches[1..5]
    $env:PGPASSWORD = $pw
    & $pgbin.FullName -h $h -p $port -U $u -Fc -f (Join-Path $tas "$db.dump") $db
    if ($LASTEXITCODE) { throw "pg_dump $db başarısız" }
    "yedeklendi: $db"
}
Remove-Item Env:PGPASSWORD
(& $pgbin.FullName --version) | Set-Content (Join-Path $tas "pg_surumu.txt") -Encoding UTF8

# 3) Parolasız ayar örneği
$lines = foreach ($k in "LUXRIOT_URL", "LUXRIOT_USER") { if ($envMap[$k]) { "$k=$($envMap[$k])" } }
$lines += "# LUXRIOT_PASS kurulumda sorulur; veritabanı adresi 'liman-api veritabani-kur' ile oluşturulur"
$lines | Set-Content (Join-Path $tas "env.ornek") -Encoding UTF8

# 3b) Bağlantı ayarlarının tamamı (Luxriot, Telegram, veritabanı adresi ve parolası): tasima_kur.ps1 bunu
#     backend\.env olarak yerleştirir; yeni bilgisayarda bağlantı bilgisi yeniden sorulmaz.
Copy-Item $envFile (Join-Path $tas "baglanti.env") -Force
"bağlantı ayarları pakete alındı (tasima\baglanti.env)"

# 4) Python paket listesi (torch ayrı kurulur: ekran kartına göre)
$freeze = & (Join-Path $root ".venv\Scripts\python.exe") -m pip freeze --exclude-editable
$freeze | Where-Object { $_ -notmatch '^(torch|torchvision|torchaudio)==' -and $_ -notmatch '^-e ' -and $_ -notmatch ' @ file:' } |
    Set-Content (Join-Path $tas "gereksinimler.txt") -Encoding UTF8

$mb = [math]::Round((Get-ChildItem $Hedef -Recurse -File | Measure-Object Length -Sum).Sum / 1MB)
""
"Paket hazır: $Hedef  ($mb MB)"
"İçinde bağlantı parolaları, kullanıcı parola özetleri ve geçiş kayıtları var: güvenli taşıyın, iş bitince silin."
