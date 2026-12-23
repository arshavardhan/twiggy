# Check (and with -Fix, prepare) the database the app uses - e.g. Neon. Credentials are never printed.
# Usage:
#   .\scripts\verify-neon.ps1                      # uses TWIGGY_DATABASE_URL from .env
#   .\scripts\verify-neon.ps1 -Fix                 # + migrations and the official dataset if needed
#   .\scripts\verify-neon.ps1 "postgresql://...neon.tech/neondb?sslmode=require" -Fix   # a specific URL
param([string]$DatabaseUrl = "", [switch]$Fix)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Push-Location "$root\backend"
try {
  if ($DatabaseUrl) { $env:TWIGGY_DATABASE_URL = $DatabaseUrl }
  if ($Fix) { .\.venv\Scripts\python -m app.verify_db --fix } else { .\.venv\Scripts\python -m app.verify_db }
  $code = $LASTEXITCODE
} finally {
  if ($DatabaseUrl) { Remove-Item Env:\TWIGGY_DATABASE_URL -ErrorAction SilentlyContinue }
  Pop-Location
}
exit $code
