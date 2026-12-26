# Kalp Dijital İkizi – kullanıcı klasörüne kurulu PostgreSQL 19'u başlatır / durdurur (yönetici gerekmez).
#   powershell -ExecutionPolicy Bypass -File tools\postgres_baslat.ps1            # başlat
#   powershell -ExecutionPolicy Bypass -File tools\postgres_baslat.ps1 -Durdur    # durdur
# Farklı bir dizin için: $env:CT_PG_HOME = "D:\PostgreSQL\19"
param([switch]$Durdur)

$PG = if ($env:CT_PG_HOME) { $env:CT_PG_HOME } else { Join-Path $env:USERPROFILE "PostgreSQL\19" }
$Ctl = Join-Path $PG "bin\pg_ctl.exe"
$Veri = Join-Path $PG "data"
if (-not (Test-Path $Ctl) -or -not (Test-Path $Veri)) { Write-Host "PostgreSQL bulunamadi: $PG"; exit 1 }

& $Ctl status -D $Veri | Out-Null
$calisiyor = ($LASTEXITCODE -eq 0)

if ($Durdur) {
    if ($calisiyor) { & $Ctl stop -D $Veri -m fast } else { Write-Host "PostgreSQL zaten kapali." }
    exit $LASTEXITCODE
}
if ($calisiyor) { Write-Host "PostgreSQL zaten calisiyor."; exit 0 }

# Ayrı gizli süreçte başlatılır; böylece bu pencere kapanınca sunucu kapanmaz.
Start-Process -FilePath $Ctl -WindowStyle Hidden -ArgumentList @(
    "start", "-D", "`"$Veri`"", "-l", "`"$(Join-Path $PG 'sunucu.log')`"")
$Hazir = Join-Path $PG "bin\pg_isready.exe"
foreach ($i in 1..30) {
    & $Hazir -h localhost -q
    if ($LASTEXITCODE -eq 0) { Write-Host "PostgreSQL hazir (localhost)."; exit 0 }
    Start-Sleep -Seconds 1
}
Write-Host "PostgreSQL 30 sn icinde hazir olmadi. Gunluk: $(Join-Path $PG 'sunucu.log')"
exit 1
