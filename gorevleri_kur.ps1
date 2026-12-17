# Liman gorevlerini Windows Gorev Zamanlayici'ya kaydeder (\Liman\ klasoru). Tekrar calistirmak guvenlidir.
#   Panel        : bilgisayar acilinca (oturum acilmasa da) baslar, kapanirsa yeniden acilir
#   Canli sayim  : bilgisayar acilinca baslar (sayim panel anahtariyla acilir/kapanir)
# Sistem gozetimsiz calisir (14.12.2026): oturum acilmadan baslamasi icin betik YONETICI olarak calistirilmali.
# Yonetici degilse eski davranis: gorevler oturum acilinca baslar.
# Arsiv Kamera 1 / Arsiv Kamera 2 gorevleri 14.12.2026'da kaldirildi; kayitliysa silinir.
$root = $PSScriptRoot
$me = "$env:USERDOMAIN\$env:USERNAME"
$admin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)

$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
$logon = New-ScheduledTaskTrigger -AtLogOn -User $me
if ($admin) {
    # S4U: parola saklanmaz, oturum acilmadan calisir. Yerel ag (Luxriot, HTTP) ve internet (Telegram) erisimi vardir.
    $principal = New-ScheduledTaskPrincipal -UserId $me -LogonType S4U -RunLevel Limited
    $boot = New-ScheduledTaskTrigger -AtStartup
    $boot.Delay = "PT1M"   # ag ve PostgreSQL hazir olsun
    $triggers = @($boot, $logon)   # ikisi birden tetiklerse MultipleInstances IgnoreNew ikinciyi yok sayar
} else {
    Write-Warning "Yonetici degil: gorevler yalnizca oturum acilinca baslar. Gozetimsiz calisma icin betigi yonetici olarak calistirin."
    $principal = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
    $triggers = @($logon)
}

# Pencere acilmasin: Windows 11'de konsol varsayilan olarak Windows Terminal'de acilir ve -WindowStyle Hidden
# yok sayilir. conhost --headless pencere olusturmaz; gorev durdurulunca konsol kapanir, bagli surecler de kapanir.
function New-PsAction($script, $args2 = "") {
    New-ScheduledTaskAction -Execute "conhost.exe" -WorkingDirectory $root `
        -Argument ("--headless powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"{0}\{1}`" {2}" -f $root, $script, $args2)
}

$tasks = @(
    @{Name = "Panel";       Action = (New-PsAction "panel_calistir.ps1")},
    @{Name = "Canli sayim"; Action = (New-PsAction "canli_sayim_calistir.ps1")}
)
foreach ($t in $tasks) {
    Register-ScheduledTask -TaskName $t.Name -TaskPath "\Liman\" -Action $t.Action -Principal $principal `
        -Settings $settings -Trigger $triggers -Force | Out-Null
    "kaydedildi: \Liman\$($t.Name)" + $(if ($admin) { " (acilista, oturum gerekmez)" } else { " (oturum acilinca)" })
}
foreach ($old in "Arsiv Kamera 1", "Arsiv Kamera 2") {
    if (Get-ScheduledTask -TaskPath "\Liman\" -TaskName $old -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskPath "\Liman\" -TaskName $old -ErrorAction SilentlyContinue
        Unregister-ScheduledTask -TaskPath "\Liman\" -TaskName $old -Confirm:$false
        "kaldirildi: \Liman\$old"
    }
}
