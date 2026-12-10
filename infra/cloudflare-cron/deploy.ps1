<#
.SYNOPSIS
    Interactive one-step deployment for Career Platform V2 JIT 08:00 AM WAT Cloudflare Worker.
.DESCRIPTION
    1. Verifies Node.js & Wrangler CLI (installs wrangler if missing).
    2. Checks Cloudflare authentication (launches `wrangler login` browser OAuth if needed).
    3. Securely stores your Fine-Grained GitHub PAT via `wrangler secret put GITHUB_PAT` (never echoed or written to disk).
    4. Deploys `career-platform-jit-cron` with `48 6 * * *` (07:48 WAT) & `55 6 * * *` (07:55 WAT) cron triggers.
#>

[CmdletBinding()]
param(
    [switch]$WithAlertWebhook
)

$ErrorActionPreference = "Stop"
$WorkerDir = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $WorkerDir

Write-Host "=== Career Platform V2 — JIT 08:00 AM WAT Cloudflare Worker Deploy ===" -ForegroundColor Cyan

# 1. Verify Node.js & Wrangler
if (-not (Get-Command node -ErrorAction SilentlyContinue)) {
    throw "Node.js 18+ is required. Install from https://nodejs.org/ and re-run."
}
node --check .\src\index.js
Write-Host "[OK] Worker syntax verified (src/index.js)." -ForegroundColor Green

$wranglerCmd = Get-Command wrangler -ErrorAction SilentlyContinue
if (-not $wranglerCmd) {
    Write-Host "[INFO] Installing Wrangler CLI globally..." -ForegroundColor Yellow
    npm install -g wrangler
    $wranglerCmd = Get-Command wrangler -ErrorAction Stop
}
Write-Host ("[OK] Wrangler ready: " + (& wrangler --version)) -ForegroundColor Green

# 2. Authenticate with Cloudflare
Write-Host "`nChecking Cloudflare login status..." -ForegroundColor Cyan
$whoamiOut = & wrangler whoami 2>&1 | Out-String
if ($LASTEXITCODE -ne 0 -or $whoamiOut -match "not authenticated|login") {
    Write-Host "Opening Cloudflare OAuth login in your browser..." -ForegroundColor Yellow
    & wrangler login
    if ($LASTEXITCODE -ne 0) {
        throw "Cloudflare login did not complete. Please retry."
    }
}
Write-Host "[OK] Authenticated with Cloudflare." -ForegroundColor Green

# 3. Store Fine-Grained GitHub PAT as encrypted Cloudflare secret
Write-Host "`nSetting encrypted Worker secret GITHUB_PAT..." -ForegroundColor Cyan
Write-Host "(Paste your Fine-Grained PAT scoped ONLY to Nice-Major/Nice-Major -> Actions: Read and write, then press Enter)" -ForegroundColor Gray
& wrangler secret put GITHUB_PAT
if ($LASTEXITCODE -ne 0) {
    throw "Failed to set GITHUB_PAT secret."
}

if ($WithAlertWebhook) {
    Write-Host "`nSetting optional encrypted secret ALERT_WEBHOOK_URL..." -ForegroundColor Cyan
    & wrangler secret put ALERT_WEBHOOK_URL
}

# 4. Deploy Worker & Cron Triggers
Write-Host "`nDeploying career-platform-jit-cron (crons: 06:48 UTC / 07:48 WAT and 06:55 UTC / 07:55 WAT)..." -ForegroundColor Cyan
& wrangler deploy
if ($LASTEXITCODE -ne 0) {
    throw "wrangler deploy failed."
}

Write-Host "`n[DONE] Cloudflare Worker deployed! Next 07:48 AM WAT run will trigger daily_dispatch.yml directly via workflow_dispatch." -ForegroundColor Green
Write-Host "Optional: verify in Cloudflare Dashboard -> Workers & Pages -> career-platform-jit-cron -> Triggers -> Cron Triggers." -ForegroundColor Gray
