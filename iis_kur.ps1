# Marina Takip Sistemi: IIS ters vekil kurulumu (marina.example.com). YONETICI olarak, tasima_kur.ps1'den SONRA calistirin.
#
#   1. IIS yoksa kurar (Windows Server).
#   2. URL Rewrite ve ARR modullerini yoksa indirip kurar.
#   3. Sunucu duzeyi: ARR vekili acar (Host korunur, yanit arabellegi 0, zaman asimi 10 dk),
#      X-Forwarded-For / X-Forwarded-Proto degiskenlerine izin verir, httpErrors bolumunu acar.
#   4. backend\.env: LIMAN_ALLOWED_HOSTS'a site adini ekler, LIMAN_SECURE_COOKIE=true, LIMAN_HOST=127.0.0.1.
#   5. IIS'in web.config'i okuyabilmesi icin klasore okuma izni verir, guvenlik duvarinda 80/443'u acar.
#   6. Panel gorevini yeniden baslatir ve denetler.
#
# IIS sitesini (New Website) siz olusturursunuz; once bu betik calismali (moduller yokken IIS web.config'i okuyamaz):
#   Site adi: marina.example.com   Fiziksel yol: bu klasor
#   Baglama: https, 443, Ana bilgisayar adi marina.example.com, sertifika: marina.example.com
# Betik siteyi olusturmaz; varsa denetler. Tekrar calistirmak guvenlidir.
#
# Kullanim: powershell -ExecutionPolicy Bypass -File iis_kur.ps1 [-SiteAdi marina.example.com]
param([string]$SiteAdi = "marina.example.com")
$ErrorActionPreference = "Stop"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12   # site denetimi icin
$root = $PSScriptRoot
$envFile = Join-Path $root "backend\.env"
$appcmd = Join-Path $env:windir "system32\inetsrv\appcmd.exe"

function Step($m) { "`n== $m" }
function Fail($m) { Write-Host "HATA: $m" -ForegroundColor Red; exit 1 }
function Ok($m) { Write-Host "  tamam: $m" -ForegroundColor Green }

$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) { Fail "Betigi yonetici olarak calistirin (PowerShell'e sag tik > Yonetici olarak calistir)." }
if (-not (Test-Path (Join-Path $root "web.config"))) { Fail "web.config bulunamadi: $root" }
if (-not (Test-Path $envFile)) { Fail "backend\.env yok. Once tasima_kur.ps1 ile kurulumu yapin." }
if ($root -like "$env:SystemDrive\Users\*") {
    Write-Warning "Klasor bir kullanici profilinin icinde ($root). IIS buraya erisemeyebilir; C:\liman-sistem gibi bir yere tasiyin."
}

# ------------------------------------------------------------------ 1. IIS
Step "IIS"
if (Get-Command Get-WindowsFeature -ErrorAction SilentlyContinue) {
    $f = Get-WindowsFeature Web-Server
    if (-not $f.Installed) {
        "IIS kuruluyor (birkac dakika surer)..."
        Install-WindowsFeature Web-Server, Web-Mgmt-Console | Out-Null
    }
}
if (-not (Test-Path $appcmd)) { Fail "IIS kurulu degil (appcmd.exe yok). Sunucu Yoneticisi > Rol ekle > Web Sunucusu (IIS)." }
Ok "IIS kurulu"

# ------------------------------------------------------------------ 2. Moduller
# Yoksa Microsoft'tan indirilip sessizce kurulur. Sunucuda internet yoksa ayni MSI dosyalarini bu klasordeki
# kurulum\ altina koyun (rewrite_amd64_en-US.msi, requestRouter_amd64.msi); once oraya bakilir.
Step "URL Rewrite ve Application Request Routing (ARR)"
function Test-Section($sec) { & $appcmd list config -section:$sec *> $null; return ($LASTEXITCODE -eq 0) }
$mods = @(
    @{ Ad = "URL Rewrite 2.1"; Bolum = "system.webServer/rewrite/allowedServerVariables"; Dosya = "rewrite_amd64_en-US.msi"
       Url = "https://download.microsoft.com/download/1/2/8/128E2E22-C1B9-44A4-BE2A-5859ED1D4592/rewrite_amd64_en-US.msi" },
    @{ Ad = "ARR 3.0"; Bolum = "system.webServer/proxy"; Dosya = "requestRouter_amd64.msi"
       Url = "https://download.microsoft.com/download/E/9/8/E9849D6A-020E-47E4-9FD0-A023E99B54EB/requestRouter_amd64.msi" })
foreach ($m in $mods) {   # sira onemli: ARR, URL Rewrite'tan sonra kurulur
    if (Test-Section $m.Bolum) { Ok "$($m.Ad) kurulu"; continue }
    $msi = Join-Path $root "kurulum\$($m.Dosya)"
    if (-not (Test-Path $msi)) {
        $msi = Join-Path $env:TEMP $m.Dosya
        "  $($m.Ad) indiriliyor..."
        try { Invoke-WebRequest -UseBasicParsing $m.Url -OutFile $msi }
        catch { Fail "$($m.Ad) indirilemedi ($($_.Exception.Message)). Dosyayi $($m.Url) adresinden indirip $root\kurulum\ altina koyun ve betigi yeniden calistirin." }
    }
    "  $($m.Ad) kuruluyor..."
    $p = Start-Process msiexec.exe -ArgumentList "/i `"$msi`" /qn /norestart" -Wait -PassThru
    if ($p.ExitCode -notin 0, 3010) { Fail "$($m.Ad) kurulamadi (msiexec kodu $($p.ExitCode))." }
    if (-not (Test-Section $m.Bolum)) { Fail "$($m.Ad) kuruldu ama IIS'te gorunmuyor. Sunucuyu yeniden baslatip betigi tekrar calistirin." }
    Ok "$($m.Ad) kuruldu"
}

# ------------------------------------------------------------------ 3. Sunucu duzeyi ayarlar
Step "Sunucu duzeyi IIS ayarlari"
& $appcmd set config -section:system.webServer/proxy /enabled:"True" /preserveHostHeader:"True" `
    /reverseRewriteHostInResponseHeaders:"False" /responseBufferLimit:"0" /timeout:"00:10:00" `
    /includePortInXForwardedFor:"False" /commit:apphost | Out-Null   # IP'ye port eklenmesin (panel IP'yi boyle okur)
if ($LASTEXITCODE) { Fail "ARR vekil ayari yapilamadi." }
Ok "ARR vekil acik (Host korunur, arabellek 0, zaman asimi 10 dk)"
$vars = (& $appcmd list config -section:system.webServer/rewrite/allowedServerVariables) -join "`n"
foreach ($v in "HTTP_X_FORWARDED_FOR", "HTTP_X_FORWARDED_PROTO") {
    if ($vars -notmatch "name=`"$v`"") {
        & $appcmd set config -section:system.webServer/rewrite/allowedServerVariables /+"[name='$v']" /commit:apphost | Out-Null
        if ($LASTEXITCODE) { Fail "$v izni eklenemedi." }
    }
}
Ok "X-Forwarded-For / X-Forwarded-Proto izinli"
& $appcmd unlock config -section:system.webServer/httpErrors | Out-Null
Ok "httpErrors bolumu site duzeyinde ayarlanabilir"

# ------------------------------------------------------------------ 4. backend\.env
Step "backend\.env"
$lines = [System.Collections.Generic.List[string]]([IO.File]::ReadAllLines($envFile))
function Get-EnvVal($k) { foreach ($l in $lines) { if ($l -match "^\s*$k\s*=(.*)$") { return $Matches[1].Trim() } }; return $null }
function Set-EnvVal($k, $v) {
    for ($i = 0; $i -lt $lines.Count; $i++) { if ($lines[$i] -match "^\s*$k\s*=") { $lines[$i] = "$k=$v"; return } }
    $lines.Add("$k=$v")
}
$hosts = @((Get-EnvVal "LIMAN_ALLOWED_HOSTS") -split "," | ForEach-Object { $_.Trim() } | Where-Object { $_ })
$hosts = @($SiteAdi.ToLower(), "localhost", "127.0.0.1") + $hosts | Select-Object -Unique
Set-EnvVal "LIMAN_ALLOWED_HOSTS" ($hosts -join ",")
Set-EnvVal "LIMAN_SECURE_COOKIE" "true"
Set-EnvVal "LIMAN_HOST" "127.0.0.1"   # panel yalnizca IIS'ten erisilir; 8780 disariya kapali
[IO.File]::WriteAllLines($envFile, $lines, (New-Object Text.UTF8Encoding($false)))   # BOM'suz: panel boyle okur
Ok "LIMAN_ALLOWED_HOSTS=$($hosts -join ','), LIMAN_SECURE_COOKIE=true, LIMAN_HOST=127.0.0.1"

# ------------------------------------------------------------------ 5. Izinler ve guvenlik duvari
Step "Klasor izni ve guvenlik duvari"
icacls $root /grant "*S-1-5-32-568:(RX)" | Out-Null                      # IIS_IUSRS: yalnizca klasor
icacls (Join-Path $root "web.config") /grant "*S-1-5-32-568:(R)" | Out-Null
Ok "IIS_IUSRS web.config'i okuyabilir (diger dosyalara izin verilmedi)"
foreach ($r in "IIS-WebServerRole-HTTP-In-TCP", "IIS-WebServerRole-HTTPS-In-TCP") {
    if (Get-NetFirewallRule -Name $r -ErrorAction SilentlyContinue) { Enable-NetFirewallRule -Name $r }
}
Ok "guvenlik duvari: 80 ve 443 acik (8780 kapali kalir)"

# ------------------------------------------------------------------ 6. Panel
Step "Panel gorevi"
if (-not (Get-ScheduledTask -TaskPath "\Liman\" -TaskName "Panel" -ErrorAction SilentlyContinue)) {
    & (Join-Path $root "gorevleri_kur.ps1")
}
Stop-ScheduledTask -TaskPath "\Liman\" -TaskName "Panel"
$deadline = (Get-Date).AddSeconds(60)
while ((Get-NetTCPConnection -LocalPort 8780 -State Listen -ErrorAction SilentlyContinue) -and (Get-Date) -lt $deadline) { Start-Sleep 2 }
Start-ScheduledTask -TaskPath "\Liman\" -TaskName "Panel"
$deadline = (Get-Date).AddSeconds(120); $up = $false
while (-not $up -and (Get-Date) -lt $deadline) {
    Start-Sleep 3
    try { $up = (Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:8780/" -TimeoutSec 3).StatusCode -eq 200 } catch {}
}
if (-not $up) { Fail "Panel 120 sn icinde yanit vermedi. Ayrinti: $root\data\gunluk\panel.log" }
Ok "panel 127.0.0.1:8780'de calisiyor"

# ------------------------------------------------------------------ 7. Site
Step "IIS sitesi"
$site = [xml]((& $appcmd list site /xml) -join "")
$s = $site.appcmd.SITE | Where-Object { $_.'bindings' -match [regex]::Escape($SiteAdi) -or $_.'SITE.NAME' -eq $SiteAdi } | Select-Object -First 1
if (-not $s) {
    Write-Warning "IIS'te '$SiteAdi' sitesi henuz yok. IIS Yoneticisi > Siteler > Web Sitesi Ekle:"
    "    Site adi      : $SiteAdi"
    "    Fiziksel yol  : $root"
    "    Baglama       : https, tum atanmamis, 443, Ana bilgisayar adi: $SiteAdi, SNI gerekli, sertifika: $SiteAdi"
    "  Sonra bu betigi yeniden calistirin (denetim icin)."
    exit 0
}
"  site: $($s.'SITE.NAME')  baglamalar: $($s.bindings)  durum: $($s.state)"
$vdir = (& $appcmd list vdir "$($s.'SITE.NAME')/" /text:physicalPath) | Select-Object -First 1
if ($vdir -and ([IO.Path]::GetFullPath([Environment]::ExpandEnvironmentVariables($vdir)).TrimEnd('\') -ne $root.TrimEnd('\'))) {
    Write-Warning "Sitenin fiziksel yolu ($vdir) bu klasor degil ($root)."
}
if ($s.bindings -notmatch "https/") { Write-Warning "Sitede https baglamasi yok. Sertifikali 443 baglamasi ekleyin." }
if ($s.state -ne "Started") { & $appcmd start site "$($s.'SITE.NAME')" | Out-Null }
try {
    $r = Invoke-WebRequest -UseBasicParsing "https://$SiteAdi/" -TimeoutSec 10
    Ok "https://$SiteAdi/ yanit verdi ($($r.StatusCode))"
} catch {
    Write-Warning ("https://$SiteAdi/ bu sunucudan acilamadi: " + $_.Exception.Message)
    "  DNS kaydinin bu sunucuyu gosterdigini ve sertifikanin gecerli oldugunu kontrol edin."
}
"`nKurulum bitti: https://$SiteAdi/"
