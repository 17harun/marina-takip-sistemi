# Liman sistemini YENİ bilgisayarda kurar (paketteki liman-sistem klasöründe çalıştırılır).
# Önce kurulu olmalı: Python 3.11, PostgreSQL (eski bilgisayardaki sürüm ya da daha yenisi),
#                     ekran kartı varsa güncel NVIDIA sürücüsü.
# Kullanım:  powershell -ExecutionPolicy Bypass -File tasima_kur.ps1 [-TestleriAtla] [-IslemciIle]
# Tekrar çalıştırmak güvenlidir: yapılmış adımları atlar.
param([switch]$TestleriAtla, [switch]$IslemciIle)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root
$tas = Join-Path $root "tasima"
$envFile = Join-Path $root "backend\.env"
$py = Join-Path $root ".venv\Scripts\python.exe"
$api = Join-Path $root ".venv\Scripts\liman-api.exe"
function Step($t) { ""; "=== $t" }
function Read-Env { $m = @{}; if (Test-Path $envFile) { foreach ($ln in (Get-Content $envFile -Encoding UTF8)) { if ($ln -cmatch '^\s*([A-Z_]+)=(.*)$') { $m[$Matches[1]] = $Matches[2] } } }; $m }

Step "1/8 Ön koşullar"
$sysPy = $null
foreach ($c in @(@("py", "-3.11"), @("python"))) {
    try { $v = & $c[0] $c[1..9] --version 2>&1; if ("$v" -match "3\.11\.") { $sysPy = $c; break } } catch {}
}
if (-not $sysPy) { throw "Python 3.11 bulunamadı. python.org'dan 3.11 kurun ('Add to PATH' işaretli)." }
"Python: $(& $sysPy[0] $sysPy[1..9] --version)"
$pgbin = (Get-ChildItem "C:\Program Files\PostgreSQL\*\bin\pg_restore.exe" -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1)
if (-not $pgbin) { throw "PostgreSQL bulunamadı. postgresql.org'dan kurun (kurulumda belirlediğiniz 'postgres' parolası birazdan sorulacak)." }
$pgbin = $pgbin.DirectoryName
"PostgreSQL: $(& "$pgbin\pg_restore.exe" --version)   (yedek: $(Get-Content "$tas\pg_surumu.txt" -ErrorAction SilentlyContinue))"
$gpu = $false
if (-not $IslemciIle -and (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
    $gpu = $true; "Ekran kartı: " + ((nvidia-smi --query-gpu=name,memory.total --format=csv,noheader) -join "; ")
} else { "Ekran kartı: yok/kullanılmayacak -> işlemci ile çalışacak (yavaş)" }

Step "2/8 Python ortamı"
if (-not (Test-Path $py)) { & $sysPy[0] $sysPy[1..9] -m venv .venv }
& $py -m pip install --upgrade pip -q
if ($gpu) { & $py -m pip install torch==2.7.1 torchvision==0.22.1 --index-url https://download.pytorch.org/whl/cu126 -q }
else { & $py -m pip install torch==2.7.1 torchvision==0.22.1 --index-url https://download.pytorch.org/whl/cpu -q }
if ($LASTEXITCODE) { throw "torch kurulamadı" }
& $py -m pip install -r "$tas\gereksinimler.txt" -q
& $py -m pip install --no-deps -e vision -e backend -q
if ($LASTEXITCODE) { throw "paketler kurulamadı" }
& $py -c "import torch; print('torch', torch.__version__, '| CUDA:', torch.cuda.is_available(), torch.cuda.get_device_name(0) if torch.cuda.is_available() else '')"

Step "3/8 Kamera ayarı (işlemci/ekran kartı)"
$cfg = Join-Path $root "configs\cameras.yaml"
$y = [IO.File]::ReadAllText($cfg)
if ($gpu -and (& $py -c "import torch; print(torch.cuda.is_available())") -eq "True") {
    $y2 = [regex]::Replace($y, '(?m)^(\s*device:\s*)"cpu"', '${1}0'); "device: 0 (ekran kartı)"
} else {
    $y2 = [regex]::Replace($y, '(?m)^(\s*device:\s*)0\b', '${1}"cpu"'); 'device: "cpu"'
}
if ($y2 -ne $y) { [IO.File]::WriteAllText($cfg, $y2, (New-Object Text.UTF8Encoding $false)) }

Step "4/8 Veritabanları"
# Bağlantı ayarları paketten gelir (Luxriot, Telegram, veritabanı): yeniden girilmez.
if (-not (Test-Path $envFile) -and (Test-Path "$tas\baglanti.env")) {
    Copy-Item "$tas\baglanti.env" $envFile
    "Bağlantı ayarları (Luxriot, Telegram, veritabanı) paketten alındı"
}
$env:PATH = "$pgbin;$env:PATH"
$e = Read-Env
if (-not $e["LIMAN_DB_URL"]) {
    & $api veritabani-kur
    if ($LASTEXITCODE) { throw "veritabani-kur başarısız" }
} else {
    # Paketten gelen adresle bağlanılamıyorsa (bu bilgisayarda liman kullanıcısı/veritabanı yok) aynı parolayla
    # oluşturulur. PostgreSQL yönetici (postgres) parolası bir kez sorulur.
    if ($e["LIMAN_DB_URL"] -notmatch '^postgresql\+?\w*://([^:]+):([^@]+)@([^:/]+):(\d+)/(\w+)') { throw "LIMAN_DB_URL okunamadı" }
    $u, $pw, $h, $port, $db = $Matches[1..5]
    $env:PGPASSWORD = $pw
    $eap = $ErrorActionPreference; $ErrorActionPreference = "Continue"
    & "$pgbin\psql.exe" -w -h $h -p $port -U $u -d $db -tAc "select 1" 2>&1 | Out-Null
    $ok = ($LASTEXITCODE -eq 0)
    $ErrorActionPreference = $eap
    Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
    if ($ok) { "Veritabanı bağlantısı hazır" }
    else {
        "liman kullanıcısı ve veritabanları bu bilgisayarda oluşturuluyor (paketteki parolayla)"
        & $api veritabani-kur --mevcut-parola --host $h --port $port
        if ($LASTEXITCODE) { throw "veritabani-kur başarısız" }
    }
}
$e = Read-Env
foreach ($k in "LIMAN_DB_URL", "LIMAN_EGITIM_DB_URL") {
    if ($e[$k] -notmatch '^postgresql\+?\w*://([^:]+):([^@]+)@([^:/]+):(\d+)/(\w+)') { throw "$k okunamadı" }
    $u, $pw, $h, $port, $db = $Matches[1..5]
    $env:PGPASSWORD = $pw
    $n = & "$pgbin\psql.exe" -h $h -p $port -U $u -d $db -tAc "select count(*) from information_schema.tables where table_schema='public'"
    if ([int]$n -gt 0) { "${db}: zaten dolu ($n tablo), geri yükleme atlandı" }
    elseif (Test-Path "$tas\$db.dump") {
        & "$pgbin\pg_restore.exe" -h $h -p $port -U $u -d $db --no-owner --no-acl "$tas\$db.dump"
        if ($LASTEXITCODE) { throw "$db geri yüklenemedi" }
        "${db}: geri yüklendi"
    } else { "${db}: yedek yok, boş kurulacak" }
}
Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue
& $api kur
if ($LASTEXITCODE) { throw "liman-api kur başarısız" }

Step "5/8 Kayıt cihazı (Luxriot) bağlantısı"
$e = Read-Env
if (-not $e["LUXRIOT_PASS"]) {
    $add = Get-Content "$tas\env.ornek" | Where-Object { $_ -cmatch '^[A-Z_]+=' -and -not $e[($_ -split '=')[0]] }
    $sec = Read-Host "Luxriot parolasını girin ($((Get-Content "$tas\env.ornek" | Select-String 'LUXRIOT_USER=').Line))" -AsSecureString
    $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
    Add-Content $envFile ($add + "LUXRIOT_PASS=$plain") -Encoding UTF8
    $plain = $null
    "Luxriot ayarları backend\.env dosyasına yazıldı"
} else { "Luxriot parolası zaten var" }

Step "6/8 Testler"
if ($TestleriAtla) { "atlandı" } else {
    & $py -m pytest backend\tests vision\tests -q -p no:cacheprovider
    if ($LASTEXITCODE) { Write-Warning "Bazı testler başarısız. Çıktıyı saklayın; kurulum sürüyor." }
}

Step "7/8 Görev Zamanlayıcı"
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root "gorevleri_kur.ps1")
Start-ScheduledTask -TaskPath "\Liman\" -TaskName "Panel"
Start-ScheduledTask -TaskPath "\Liman\" -TaskName "Canli sayim"
# Masaüstü kısayolu: sistemi elle başlatır ve paneli tarayıcıda açar (pencere açmadan).
$lnk = Join-Path ([Environment]::GetFolderPath("Desktop")) "Marina Takip Sistemi.lnk"
$sc = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$sc.TargetPath = Join-Path $env:WINDIR "System32\conhost.exe"
$sc.Arguments = "--headless powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$root\sistemi_baslat.ps1`""
$sc.WorkingDirectory = $root
$sc.IconLocation = "$root\frontend\app\img\liman.ico,0"
$sc.Save()
"Masaüstü kısayolu: $lnk"

Step "8/8 Kontrol"
$t = (Get-Date).AddSeconds(120)
while ((Get-Date) -lt $t -and -not (Get-NetTCPConnection -LocalPort 8780 -State Listen -ErrorAction SilentlyContinue)) { Start-Sleep 3 }
try { $c = (Invoke-WebRequest http://127.0.0.1:8780/ -UseBasicParsing -TimeoutSec 10).StatusCode } catch { $c = $_.Exception.Message }
"Panel: http://127.0.0.1:8780  -> $c"
& $py -c "from liman_api.db import get_databases; from liman_api.models import Passage, User; s=get_databases().ops().__enter__(); print('geçiş:', s.query(Passage).count(), '| kullanıcı:', s.query(User).count())"
""
"Kurulum bitti. Canlı sayım anahtarları eski bilgisayardaki gibi geldi; panelde Yönetim > Canlı sayım'dan kontrol edin."
"Paketteki tasima klasörü parolalar ve veritabanı yedekleri içerir: kontrol ettikten sonra silin."
"Gözetimsiz çalışma için gorevleri_kur.ps1 betiğini YÖNETİCİ olarak bir kez daha çalıştırın (görevler açılışta, oturum açılmadan başlar)."
