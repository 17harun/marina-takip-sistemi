# Panel sunucusunu calistirir; kapanirsa 10 sn sonra yeniden baslatir.
# Gorev Zamanlayici: \Liman\Panel (oturum acilinca baslar).
Set-Location $PSScriptRoot
$log = Join-Path $PSScriptRoot "data\gunluk\panel.log"
# Gorev durdurulunca yalnizca bu betik kapanir; panel bu numarayi izler ve kendisi de kapanir
# (8780 portu bosalir). Bkz. backend\liman_api\ebeveyn.py
# Gorev conhost --headless ile baslar (pencere acilmasin); durdurulunca yalnizca conhost kapanir.
# Bu yuzden izlenen surec conhost'tur: kapaninca servis de bu betik de kapanir.
$ust = Get-CimInstance Win32_Process -Filter "ProcessId=$PID"
$izle = $PID
if ($ust -and (Get-Process -Id $ust.ParentProcessId -ErrorAction SilentlyContinue).ProcessName -eq "conhost") { $izle = $ust.ParentProcessId }
$env:LIMAN_EBEVEYN_PID = $izle
while ($true) {
    if ($izle -ne $PID -and -not (Get-Process -Id $izle -ErrorAction SilentlyContinue)) { break }   # gorev durduruldu
    if (Get-NetTCPConnection -LocalPort 8780 -State Listen -ErrorAction SilentlyContinue) {
        # Port baska bir panel tarafindan tutuluyor; onun kapanmasini bekle.
        Start-Sleep -Seconds 30; continue
    }
    # Gunluk 5 MB'i asinca bir oncekine (.1) tasinir: disk dolmaz, son kayitlar kalir.
    if ((Test-Path $log) -and (Get-Item $log).Length -gt 5MB) { Move-Item $log "$log.1" -Force }
    Add-Content $log ("{0} panel baslatiliyor" -f (Get-Date -Format "dd.MM HH:mm:ss"))
    & cmd /c ".venv\Scripts\liman-api.exe calistir >> data\gunluk\panel.log 2>&1"
    Add-Content $log ("{0} panel kapandi (kod {1}); 10 sn sonra yeniden" -f (Get-Date -Format "dd.MM HH:mm:ss"), $LASTEXITCODE)
    Start-Sleep -Seconds 10
}
