# One-time production database setup for the Vercel deployment (run on your PC).
# Usage:  .\scripts\vercel-db-setup.ps1 "postgres://user:pass@ep-xxx.neon.tech/neondb?sslmode=require"
# Use the UNPOOLED/direct connection string here (Neon: DATABASE_URL_UNPOOLED) for migrations.
param([Parameter(Mandatory = $true)][string]$DatabaseUrl)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
Push-Location "$root\backend"
$env:TWIGGY_DATABASE_URL = $DatabaseUrl
.\.venv\Scripts\alembic upgrade head
# official dataset only (test fixtures never go to a real database); --reset drops rows of an older dataset
.\.venv\Scripts\python -m app.ingest --reset
.\.venv\Scripts\python -m app.seed_demo        # the public demo logins listed in the README
Remove-Item Env:\TWIGGY_DATABASE_URL
Pop-Location
Write-Host "Production database ready (schema + 120 restaurants / 3,000 dishes)."
