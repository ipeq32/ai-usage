# AI Usage installer for Windows (PowerShell 5+).
#   powershell -ExecutionPolicy Bypass -File install.ps1               install (or update), start at sign-in
#   powershell -ExecutionPolicy Bypass -File install.ps1 -NoAutostart
#   powershell -ExecutionPolicy Bypass -File install.ps1 -Uninstall    remove the app; data is kept
param([switch]$NoAutostart, [switch]$Uninstall)
$ErrorActionPreference = 'Stop'

$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$appDir = Join-Path $env:LOCALAPPDATA 'ai-usage-app'
$venv = Join-Path $appDir 'venv'
$scripts = Join-Path $venv 'Scripts'

if ($Uninstall) {
    $cli = Join-Path $scripts 'ai-usage-cli.exe'
    if (Test-Path $cli) { & $cli uninstall }
    Get-Process -Name 'ai-usage' -ErrorAction SilentlyContinue | Stop-Process
    if (Test-Path $appDir) { Remove-Item -Recurse -Force $appDir }
    Write-Host 'AI Usage kaldırıldı. Kayıtlı geçmiş ve ayarlar duruyor (%LOCALAPPDATA%\ai-usage).'
    exit 0
}

# Python 3.10+ from the py launcher or PATH
$python = $null
foreach ($candidate in @(@('py', '-3'), @('python'), @('python3'))) {
    try {
        $exe = $candidate[0]; $rest = @($candidate | Select-Object -Skip 1)
        & $exe @rest -c 'import sys, venv; sys.exit(sys.version_info < (3, 10))' 2>$null
        if ($LASTEXITCODE -eq 0) { $python = $candidate; break }
    } catch { }
}
if (-not $python) {
    Write-Error 'Python 3.10 veya yenisi gerekli: https://www.python.org/downloads/ (kurarken "Add to PATH" seçin) ya da: winget install Python.Python.3.13'
}
$exe = $python[0]; $rest = @($python | Select-Object -Skip 1)

if (Test-Path $venv) { Remove-Item -Recurse -Force $venv }
New-Item -ItemType Directory -Force -Path $appDir | Out-Null
Write-Host 'Sanal ortam hazırlanıyor, PySide6-Essentials indiriliyor (bir kereye mahsus, ~100 MB)…'
& $exe @rest -m venv $venv
# build from a clean copy so stale build folders can never leak old files into the install
$src = Join-Path ([IO.Path]::GetTempPath()) ('ai-usage-src-' + [guid]::NewGuid())
New-Item -ItemType Directory -Path $src | Out-Null
Copy-Item -Recurse (Join-Path $here 'ai_usage'), (Join-Path $here 'pyproject.toml'), (Join-Path $here 'README.md') $src
try {
    & (Join-Path $scripts 'python.exe') -m pip install --quiet --disable-pip-version-check $src
    if ($LASTEXITCODE -ne 0) { Write-Error 'Kurulum başarısız oldu.' }
} finally { Remove-Item -Recurse -Force $src }

$cli = Join-Path $scripts 'ai-usage-cli.exe'
if ($NoAutostart) { & $cli install --no-autostart } else { & $cli install }
Start-Process (Join-Path $scripts 'ai-usage.exe') -ArgumentList '--tray'
Write-Host 'Kuruldu ve tepside başlatıldı. Başlat menüsünde: AI Usage. Komut satırı:' $cli 'status'
