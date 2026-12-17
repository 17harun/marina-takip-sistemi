# Liman sistemini elle baslatir: Panel ve Canli sayim gorevlerini (calismiyorsa) baslatir,
# panel yanit verince tarayicida acar. "Marina Takip Sistemi" kisayolu bunu cagirir; kisayol nereye
# tasinirsa tasinsin calisir (hedefi bu dosyanin tam yoludur).
# Gorevler kayitli degilse once gorevleri_kur.ps1 ile kaydedilir.
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
$url = "http://127.0.0.1:8780/"
$log = Join-Path $root "data\gunluk\baslat.log"

function Write-Log($m) { try { Add-Content $log ("{0} {1}" -f (Get-Date -Format "dd.MM HH:mm:ss"), $m) } catch {} }
function Show-Error($m) {
    Add-Type -AssemblyName System.Windows.Forms
    [System.Windows.Forms.MessageBox]::Show($m, "Marina Takip Sistemi", "OK", "Error") | Out-Null
}
function Test-Panel {
    try { (Invoke-WebRequest -UseBasicParsing $url -TimeoutSec 3).StatusCode -eq 200 } catch { $false }
}

try {
    if (-not (Get-ScheduledTask -TaskPath "\Liman\" -TaskName "Panel" -ErrorAction SilentlyContinue)) {
        Write-Log "gorevler kayitli degil; gorevleri_kur.ps1 calisiyor"
        & (Join-Path $root "gorevleri_kur.ps1") | Out-Null
    }
    foreach ($name in "Panel", "Canli sayim") {
        $t = Get-ScheduledTask -TaskPath "\Liman\" -TaskName $name
        if ($t.State -ne "Running") {
            Start-ScheduledTask -TaskPath "\Liman\" -TaskName $name
            Write-Log "$name baslatildi"
        }
    }
    $deadline = (Get-Date).AddSeconds(90)
    while (-not (Test-Panel)) {
        if ((Get-Date) -gt $deadline) {
            Write-Log "panel 90 sn icinde yanit vermedi"
            Show-Error "Panel 90 saniye içinde açılmadı.`nAyrıntı: $root\data\gunluk\panel.log"
            exit 1
        }
        Start-Sleep -Seconds 2
    }
    Start-Process $url
    Write-Log "tarayici acildi"
} catch {
    Write-Log ("hata: " + $_.Exception.Message)
    Show-Error ("Sistem başlatılamadı:`n" + $_.Exception.Message)
    exit 1
}
