$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot

while ($true) {
    python scripts\auto_resume_upload.py --print-next-check

    $config = Get-Content .\config.json | ConvertFrom-Json
    $minutes = 60
    if ($null -ne $config.auto_upload_check_minutes) {
        $minutes = [int]$config.auto_upload_check_minutes
    }

    Write-Host "Next automatic check in $minutes minute(s)..."
    Start-Sleep -Seconds ($minutes * 60)
}
