# Canli sayim servisini calistirir; kapanirsa 30 sn sonra yeniden baslatir.
# Servis yalnizca panelde anahtari acik kameralari sayar (Yonetim > Canli sayim).
# Gorev Zamanlayici: \Liman\Canli sayim (oturum acilinca baslar).
Set-Location $PSScriptRoot
$log = Join-Path $PSScriptRoot "data\gunluk\canli-sayim.log"
# Gorev durdurulunca yalnizca bu betik kapanir; servis bu numarayi izler ve kendisi de kapanir
# (yoksa eski servis acik kalir, yeni gorevle iki servis ayni anda sayar). Bkz. backend\liman_api\ebeveyn.py
# Gorev conhost --headless ile baslar (pencere acilmasin); durdurulunca yalnizca conhost kapanir.
# Bu yuzden izlenen surec conhost'tur: kapaninca servis de bu betik de kapanir.
$ust = Get-CimInstance Win32_Process -Filter "ProcessId=$PID"
$izle = $PID
if ($ust -and (Get-Process -Id $ust.ParentProcessId -ErrorAction SilentlyContinue).ProcessName -eq "conhost") { $izle = $ust.ParentProcessId }
$env:LIMAN_EBEVEYN_PID = $izle
while ($true) {
    if ($izle -ne $PID -and -not (Get-Process -Id $izle -ErrorAction SilentlyContinue)) { break }   # gorev durduruldu
    # Gunluk 5 MB'i asinca bir oncekine (.1) tasinir: disk dolmaz, son kayitlar kalir.
    if ((Test-Path $log) -and (Get-Item $log).Length -gt 5MB) { Move-Item $log "$log.1" -Force }
    Add-Content $log ("{0} canli sayim servisi baslatiliyor" -f (Get-Date -Format "dd.MM HH:mm:ss"))
    & cmd /c ".venv\Scripts\liman-api.exe canli-sayim --fps 3 --imgsz 960 --is-parcacigi 4 >> data\gunluk\canli-sayim.log 2>&1"
    Add-Content $log ("{0} servis kapandi (kod {1}); 30 sn sonra yeniden" -f (Get-Date -Format "dd.MM HH:mm:ss"), $LASTEXITCODE)
    Start-Sleep -Seconds 30
}
