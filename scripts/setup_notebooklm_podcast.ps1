param(
    [string]$ProjectId = "",
    [string]$Location = "global",
    [switch]$SkipRoleBinding
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$ConfigPath = Join-Path $RepoRoot "config.json"
$GcloudRoot = "C:\Users\busuz\AppData\Local\Google\CloudSDKArchive\google-cloud-sdk"
$GcloudCmd = Join-Path $GcloudRoot "bin\gcloud.cmd"

function Write-Step($Message) {
    Write-Host ""
    Write-Host "[NotebookLM Setup] $Message" -ForegroundColor Cyan
}

function Save-ConfigValue($Key, $Value) {
    $config = Get-Content -Path $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $config | Add-Member -Force -NotePropertyName $Key -NotePropertyValue $Value
    $json = $config | ConvertTo-Json -Depth 10
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($ConfigPath, $json, $utf8NoBom)
}

if (-not (Test-Path $GcloudCmd)) {
    throw "gcloud.cmd not found at $GcloudCmd. Re-run the Codex setup step first."
}

Save-ConfigValue -Key "gcloud_sdk_path" -Value $GcloudRoot
Save-ConfigValue -Key "notebooklm_location" -Value $Location

Write-Step "Checking Google Cloud authentication"
$accountsJson = & $GcloudCmd auth list --format=json
$accounts = @()
if ($accountsJson) {
    $accounts = $accountsJson | ConvertFrom-Json
}
$activeAccount = ($accounts | Where-Object { $_.status -eq "ACTIVE" } | Select-Object -ExpandProperty account -First 1)

if (-not $activeAccount) {
    Write-Step "Opening browser login for gcloud auth"
    & $GcloudCmd auth login --update-adc
    $accountsJson = & $GcloudCmd auth list --format=json
    $accounts = @()
    if ($accountsJson) {
        $accounts = $accountsJson | ConvertFrom-Json
    }
    $activeAccount = ($accounts | Where-Object { $_.status -eq "ACTIVE" } | Select-Object -ExpandProperty account -First 1)
}

if (-not $activeAccount) {
    throw "No active gcloud account found after login."
}

Write-Host "Active account: $activeAccount" -ForegroundColor Green

if (-not $ProjectId) {
    $ProjectId = (Get-Content -Path $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json).google_cloud_project
}

if (-not $ProjectId) {
    Write-Step "Fetching available Google Cloud projects"
    $projectsJson = & $GcloudCmd projects list --format=json
    if ($projectsJson) {
        $projects = $projectsJson | ConvertFrom-Json
        if ($projects) {
            $projects | Select-Object projectId, name | Format-Table -AutoSize
        }
    }
    $ProjectId = Read-Host "Enter the Google Cloud project id to use for NotebookLM Podcast API"
}

if (-not $ProjectId) {
    throw "Project id is required."
}

Write-Step "Setting active project to $ProjectId"
& $GcloudCmd config set project $ProjectId | Out-Null
Save-ConfigValue -Key "google_cloud_project" -Value $ProjectId
Save-ConfigValue -Key "notebooklm_project_id" -Value $ProjectId

Write-Step "Ensuring Application Default Credentials are available"
& $GcloudCmd auth application-default login

Write-Step "Enabling Discovery Engine API"
& $GcloudCmd services enable discoveryengine.googleapis.com --project $ProjectId

if (-not $SkipRoleBinding) {
    $memberPrefix = if ($activeAccount -like "*gserviceaccount.com") { "serviceAccount" } else { "user" }
    $member = "$memberPrefix`:$activeAccount"
    Write-Step "Attempting to grant roles/discoveryengine.podcastApiUser to $member"
    try {
        & $GcloudCmd projects add-iam-policy-binding $ProjectId --member=$member --role=roles/discoveryengine.podcastApiUser | Out-Null
        Write-Host "Podcast API role binding applied." -ForegroundColor Green
    } catch {
        Write-Warning "Could not grant roles/discoveryengine.podcastApiUser automatically. You may need Owner or IAM Admin on the project."
    }
}

Write-Step "Final verification"
& $GcloudCmd auth list
& $GcloudCmd config list
& $GcloudCmd services list --enabled --project $ProjectId --filter=config.name:discoveryengine.googleapis.com

Write-Host ""
Write-Host "NotebookLM Podcast API setup script finished." -ForegroundColor Green
Write-Host "Config updated at: $ConfigPath" -ForegroundColor Green
