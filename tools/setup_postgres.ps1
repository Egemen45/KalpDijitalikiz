# Kalp Dijital İkizi – PostgreSQL 19 + pgvector kurulumu
# YÖNETİCİ (Administrator) PowerShell'de çalıştırın:
#   powershell -ExecutionPolicy Bypass -File tools\setup_postgres.ps1
# Adımlar:
#   1) Derlenmiş pgvector 0.8.7 dosyalarını PostgreSQL 19 dizinine kopyalar (yönetici yetkisi gerekir)
#   2) .env içindeki proje kullanıcısını ve veritabanını oluşturur, 'vector' eklentisini etkinleştirir
#      (psql 'postgres' süper kullanıcı şifrenizi soracaktır; şifre hiçbir yere kaydedilmez)

$ErrorActionPreference = "Stop"
$PG = "C:\Program Files\PostgreSQL\19"
$Here = Split-Path -Parent $MyInvocation.MyCommand.Path
Start-Transcript -Path (Join-Path $Here "setup_log.txt") -Force | Out-Null
trap { Write-Host "HATA: $_" -ForegroundColor Red; Stop-Transcript | Out-Null; break }
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
Write-Host "Yonetici: $isAdmin"
if (-not $isAdmin) { throw "Bu betik yonetici (Run as administrator) PowerShell'de calistirilmalidir." }
$Src = Join-Path $Here "pgvector-0.8.7"
$Root = Split-Path -Parent $Here

Write-Host "[1/2] pgvector dosyalari kopyalaniyor..."
Copy-Item (Join-Path $Src "vector.dll") (Join-Path $PG "lib") -Force
Copy-Item (Join-Path $Src "vector.control") (Join-Path $PG "share\extension") -Force
Copy-Item (Join-Path $Src "sql\vector--*.sql") (Join-Path $PG "share\extension") -Force

$envVars = @{}
Get-Content (Join-Path $Root ".env") | Where-Object { $_ -match "^\s*CT_PG_\w+=" } | ForEach-Object {
    $k, $v = $_ -split "=", 2; $envVars[$k.Trim()] = $v.Trim()
}
$db = $envVars["CT_PG_DB"]; $user = $envVars["CT_PG_USER"]; $pw = $envVars["CT_PG_PASSWORD"]

$sql = @"
DO `$`$ BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$user') THEN
    CREATE ROLE $user LOGIN PASSWORD '$pw';
  ELSE
    ALTER ROLE $user LOGIN PASSWORD '$pw';
  END IF;
END `$`$;
SELECT 'CREATE DATABASE $db OWNER $user ENCODING ''UTF8'''
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = '$db') \gexec
\c $db
CREATE EXTENSION IF NOT EXISTS vector;
GRANT ALL ON SCHEMA public TO $user;
SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';
"@
$tmp = New-TemporaryFile
Set-Content -Path $tmp -Value $sql -Encoding utf8
Write-Host "[2/2] Veritabani olusturuluyor (postgres sifresi istenecek)..."
& (Join-Path $PG "bin\psql.exe") -h localhost -U postgres -d postgres -v ON_ERROR_STOP=1 -f $tmp
$rc = $LASTEXITCODE
Remove-Item $tmp
if ($rc -ne 0) { throw "psql hata kodu $rc (sifre yanlis olabilir)" }
Write-Host "Tamamlandi."
Stop-Transcript | Out-Null
