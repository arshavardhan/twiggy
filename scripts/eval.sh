#!/usr/bin/env bash
# Reproducible evaluation (macOS/Linux). Same as scripts/eval.ps1.
set -euo pipefail
cd "$(dirname "$0")/../backend"
export TWIGGY_CLOCK_START="2026-12-21T13:00:00+05:30"
export TWIGGY_MCP_INTERNAL_URL="http://127.0.0.1:8001/mcp/"
export TWIGGY_WEATHER_OVERRIDE="rainy,24"   # reproducible suggestions (no live weather call)
python -m app.ingest --reset > /dev/null
uvicorn app.main:app --port 8001 & SRV=$!
trap 'kill $SRV' EXIT
sleep 5
python -m evals.run --base-url http://localhost:8001
