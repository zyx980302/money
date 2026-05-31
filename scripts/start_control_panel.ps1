$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$stdoutLog = Join-Path $projectRoot "output\control_panel_stdout.log"
$stderrLog = Join-Path $projectRoot "output\control_panel_stderr.log"
$panelUrl = "http://127.0.0.1:8787"
$python = (Get-Command python).Source

Set-Location $projectRoot

function Test-ControlPanel {
    param(
        [string]$Url
    )

    try {
        $null = Invoke-WebRequest -UseBasicParsing -Uri "$Url/api/status" -TimeoutSec 3
        return $true
    } catch {
        return $false
    }
}

function Get-ControlPanelProcess {
    Get-CimInstance Win32_Process |
        Where-Object { $_.CommandLine -match 'src\\control_panel\.py' } |
        Select-Object -First 1
}

if (-not (Test-Path (Split-Path $stdoutLog -Parent))) {
    New-Item -ItemType Directory -Path (Split-Path $stdoutLog -Parent) -Force | Out-Null
}

if (-not (Test-ControlPanel -Url $panelUrl)) {
    $existing = Get-ControlPanelProcess
    if (-not $existing) {
        Start-Process -FilePath $python `
            -ArgumentList 'src\control_panel.py' `
            -WorkingDirectory $projectRoot `
            -WindowStyle Hidden `
            -RedirectStandardOutput $stdoutLog `
            -RedirectStandardError $stderrLog | Out-Null
    }

    $ready = $false
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 1
        if (Test-ControlPanel -Url $panelUrl) {
            $ready = $true
            break
        }
    }

    if (-not $ready) {
        Write-Host "Control panel failed to start. Opening stderr log..." -ForegroundColor Red
        if (Test-Path $stderrLog) {
            Start-Process notepad.exe $stderrLog
        }
        exit 1
    }
}

Start-Process $panelUrl
