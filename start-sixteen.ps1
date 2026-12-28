param([switch]$WithVoice)

$ErrorActionPreference = 'Stop'
$repoRoot = $PSScriptRoot
$pythonExe = @(
    (Join-Path $repoRoot '.venv-local\Scripts\python.exe'),
    (Join-Path $repoRoot '.venv311\Scripts\python.exe')
) | Where-Object { Test-Path $_ } | Select-Object -First 1
$desktopExe = @(
    (Join-Path $repoRoot 'julie-ui\src-tauri\target\sixteen-live\release\app.exe'),
    (Join-Path $repoRoot 'julie-ui\src-tauri\target\release\app.exe')
) | Where-Object { Test-Path $_ } | Select-Object -First 1

if (-not $pythonExe) { throw 'Install Python dependencies in .venv-local or .venv311 first.' }
if (-not (Test-Path $desktopExe)) { throw 'Build the desktop app with npm run tauri build -- --no-bundle first.' }
if ($WithVoice -and (-not (Test-Path (Join-Path $repoRoot 'kokoro-v1.0.onnx')) -or
                      -not (Test-Path (Join-Path $repoRoot 'voices-v1.0.bin')))) {
    throw 'Local Kokoro model files are missing from the repository root.'
}

$backend = $null
$backendOwned = $false
$backendServerPid = $null
$backendStartedAt = $null
$voice = $null
function Test-SixteenBackend {
    try {
        $health = Invoke-RestMethod 'http://127.0.0.1:8766/health' -TimeoutSec 2
        $config = Invoke-RestMethod 'http://127.0.0.1:8766/config' -TimeoutSec 2
        return ($health.status -eq 'ok' -and $config.http_port -eq 8766 -and
                $config.ws_port -eq 8766)
    } catch {
        return $false
    }
}

try {
    $ready = Test-SixteenBackend
    if ($ready) {
        Write-Host 'Reusing the Sixteen backend already running on port 8766.'
    } else {
        $backendLog = Join-Path $repoRoot 'data\backend-stderr.log'
        $backendOutput = Join-Path $repoRoot 'data\backend-stdout.log'
        New-Item -ItemType Directory -Force (Join-Path $repoRoot 'data') | Out-Null
        $backend = Start-Process -FilePath $pythonExe -ArgumentList @(
            '-m', 'uvicorn', 'julie.core.main:app', '--host', '127.0.0.1', '--port', '8766'
        ) -WorkingDirectory $repoRoot -WindowStyle Hidden -PassThru `
            -RedirectStandardError $backendLog -RedirectStandardOutput $backendOutput
        $backendOwned = $true

        for ($attempt = 0; $attempt -lt 40; $attempt++) {
            if (Test-SixteenBackend) { $ready = $true; break }
            Start-Sleep -Milliseconds 250
        }
        if (-not $ready -and (Test-SixteenBackend)) { $ready = $true }
        if (-not $ready) {
            throw "Port 8766 is unavailable or the backend failed. See $backendLog"
        }
        $startedLine = Get-Content -LiteralPath $backendLog | Where-Object {
            $_ -match 'Started server process \[(\d+)\]'
        } | Select-Object -Last 1
        $pidMatch = [regex]::Match([string]$startedLine, 'Started server process \[(\d+)\]')
        if (-not $pidMatch.Success) {
            throw "Could not identify the backend process. See $backendLog"
        }
        $backendServerPid = [int]$pidMatch.Groups[1].Value
        $backendStartedAt = (Get-Process -Id $backendServerPid -ErrorAction Stop).StartTime
    }

    if ($WithVoice) {
        $voice = Start-Process -FilePath $pythonExe -ArgumentList @('julie\start_voice.py') `
            -WorkingDirectory $repoRoot -WindowStyle Hidden -PassThru
    }

    $desktop = Start-Process -FilePath $desktopExe -WorkingDirectory $repoRoot -PassThru
    if ($backendOwned) { Write-Host "Sixteen is running. Backend PID $backendServerPid; desktop PID $($desktop.Id)." }
    else { Write-Host "Sixteen is running with the existing backend. Desktop PID $($desktop.Id)." }
    if ($WithVoice) { Write-Host "Voice listener PID $($voice.Id)." }
    Write-Host 'Close the desktop window to stop this session.'
    Wait-Process -Id $desktop.Id
} finally {
    if ($voice -and -not $voice.HasExited) { Stop-Process -Id $voice.Id -ErrorAction SilentlyContinue }
    if ($backendOwned -and $backendServerPid) {
        $current = Get-Process -Id $backendServerPid -ErrorAction SilentlyContinue
        if ($current -and $current.StartTime -eq $backendStartedAt) {
            Stop-Process -Id $backendServerPid -ErrorAction SilentlyContinue
        }
    }
}
