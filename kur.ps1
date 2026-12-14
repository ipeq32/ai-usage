# AI Usage: one-line install of the ready-made Windows package (Windows 10/11, Windows PowerShell
# 5.1 or PowerShell 7). install.ps1 next to this file installs from the source code instead.
#
#   irm https://raw.githubusercontent.com/ipeq32/ai-usage/main/kur.ps1 | iex
#
# Reads update.json of the newest release, downloads the Windows installer, checks its size and
# SHA-256 against update.json, installs it for this user without the wizard (no admin rights; the
# "start at sign-in" option stays on, as in the wizard) and starts AI Usage in the tray. Running it
# again updates or repairs the installation.
# A file PowerShell downloads carries no "downloaded from the internet" mark, so Windows does not
# show the SmartScreen prompt that a browser download of the same, still unsigned, installer gets.
# AI_USAGE_INSTALL_FEED points it at another folder with update.json and the installer (tests).
& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'   # Windows PowerShell downloads crawl with the progress bar on
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    $tr = (Get-UICulture).TwoLetterISOLanguageName -eq 'tr' -or (Get-Culture).TwoLetterISOLanguageName -eq 'tr'
    function Say([string]$turkish, [string]$english) { if ($tr) { Write-Host $turkish } else { Write-Host $english } }

    $releases = 'https://github.com/ipeq32/ai-usage/releases'
    $feed = if ($env:AI_USAGE_INSTALL_FEED) { $env:AI_USAGE_INSTALL_FEED.TrimEnd('/') } else { "$releases/latest/download" }
    $work = Join-Path ([IO.Path]::GetTempPath()) ('ai-usage-kur-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $work | Out-Null
    try {
        $json = Join-Path $work 'update.json'
        Invoke-WebRequest -UseBasicParsing -Uri "$feed/update.json" -OutFile $json
        $info = [IO.File]::ReadAllText($json) | ConvertFrom-Json
        $version = $info.version
        $pick = $info.files.windows
        if (-not $version -or -not $pick -or -not $pick.name -or -not $pick.sha256) {
            throw $(if ($tr) { 'update.json içinde Windows kurulum dosyası yok' } else { 'update.json lists no Windows installer' })
        }

        # the release named in update.json, so a release published meanwhile cannot swap the file
        $base = if ($env:AI_USAGE_INSTALL_FEED) { $feed } else { "$releases/download/v$version" }
        Say "AI Usage $version indiriliyor ($($pick.name), $([math]::Round($pick.size / 1MB)) MB)..." "Downloading AI Usage $version ($($pick.name), $([math]::Round($pick.size / 1MB)) MB)..."
        $setup = Join-Path $work $pick.name
        Invoke-WebRequest -UseBasicParsing -Uri "$base/$($pick.name)" -OutFile $setup
        $digest = (Get-FileHash -Algorithm SHA256 -LiteralPath $setup).Hash
        if ((Get-Item -LiteralPath $setup).Length -ne [long]$pick.size -or $digest -ne $pick.sha256) {
            throw $(if ($tr) { 'indirilen dosya update.json ile tutmuyor (boyut ya da SHA-256)' } else { 'the download does not match update.json (size or SHA-256)' })
        }

        Say 'Kuruluyor...' 'Installing...'
        $proc = Start-Process -FilePath $setup -ArgumentList '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/SP-' -PassThru
        $null = $proc.Handle   # Windows PowerShell only keeps the exit code with a handle open
        $proc.WaitForExit()
        if ($proc.ExitCode -ne 0) { throw $(if ($tr) { "kurulum programı $($proc.ExitCode) koduyla bitti" } else { "the installer exited with code $($proc.ExitCode)" }) }

        # Inno Setup's uninstall entry: AppId from packaging/windows.iss plus _is1
        $entry = Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\{8C0CE827-DE02-4F1E-9BA0-48CB655F06C0}_is1' -ErrorAction SilentlyContinue
        $dir = if ($entry -and $entry.InstallLocation) { $entry.InstallLocation } else { Join-Path $env:LOCALAPPDATA 'Programs\AI Usage' }
        $app = Join-Path $dir 'ai-usage.exe'
        if (-not (Test-Path -LiteralPath $app)) { throw $(if ($tr) { "kurulumdan sonra $app bulunamadı" } else { "$app is missing after the install" }) }
        Start-Process -FilePath $app -ArgumentList '--tray'
        Say "AI Usage $version kuruldu; görev çubuğunun sağındaki simgelerde çalışıyor. Başlat menüsünde de var." "AI Usage $version is installed and running in the notification area. It is in the Start menu too."
    } catch {
        throw $(if ($tr) { "AI Usage kurulamadı: $($_.Exception.Message)" } else { "AI Usage could not be installed: $($_.Exception.Message)" })
    } finally {
        Remove-Item -LiteralPath $work -Recurse -Force -ErrorAction SilentlyContinue
    }
}
