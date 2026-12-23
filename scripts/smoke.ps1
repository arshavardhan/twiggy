# End-to-end smoke test of a running Twiggy Genie: health, dataset, MCP, Genie (2-restaurant order), safety, SSE.
# Usage:
#   .\scripts\smoke.ps1 https://<your-app>.vercel.app          # nothing is ordered
#   .\scripts\smoke.ps1 https://<your-app>.vercel.app -Place   # also places and cancels one real order
#   .\scripts\smoke.ps1 http://localhost:8000                  # your local backend
param([Parameter(Mandatory = $true)][string]$BaseUrl, [switch]$Place)
$root = Split-Path -Parent $PSScriptRoot
Push-Location "$root\backend"
if ($Place) { .\.venv\Scripts\python -m evals.smoke --base-url $BaseUrl --place } else { .\.venv\Scripts\python -m evals.smoke --base-url $BaseUrl }
$code = $LASTEXITCODE
Pop-Location
exit $code
