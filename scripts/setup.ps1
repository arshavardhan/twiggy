# One-time local setup on Windows (PowerShell). Run from the repo root:  .\scripts\setup.ps1
# Needs: Python 3.12+, Node 20+, and PostgreSQL 16 (or: docker compose up -d db)
$ErrorActionPreference = "Stop"
if (-not (Test-Path .env)) { Copy-Item .env.example .env; Write-Host "Created .env from .env.example" }

Push-Location backend
python -m venv .venv
.\.venv\Scripts\python -m pip install --upgrade pip
.\.venv\Scripts\pip install -r requirements-dev.txt
.\.venv\Scripts\alembic upgrade head
# --reset replaces a catalogue loaded from an older dataset (it clears old carts/orders only in that case)
.\.venv\Scripts\python -m app.ingest --reset
.\.venv\Scripts\python -m app.seed_demo
Pop-Location

Push-Location frontend
npm install
Pop-Location
Write-Host "Setup complete. Start with .\scripts\dev.ps1"
