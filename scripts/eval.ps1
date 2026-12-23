# Reproducible evaluation. Starts a backend with a fixed clock (Mon 21 Dec 2026, 13:00 IST) on port 8001,
# runs the 40 official intents (data/intents.json) plus the extended and bonus scenarios, writes reports\eval_report.json and reports\eval_report.md, then stops the server.
$root = Split-Path -Parent $PSScriptRoot
Push-Location "$root\backend"
$env:TWIGGY_CLOCK_START = "2026-12-21T13:00:00+05:30"
$env:TWIGGY_MCP_INTERNAL_URL = "http://127.0.0.1:8001/mcp/"
$env:TWIGGY_WEATHER_OVERRIDE = "rainy,24"   # reproducible suggestions (no live weather call)
.\.venv\Scripts\python -m app.ingest --reset | Out-Null
$srv = Start-Process -PassThru -NoNewWindow .\.venv\Scripts\uvicorn -ArgumentList "app.main:app", "--port", "8001"
Start-Sleep -Seconds 5
.\.venv\Scripts\python -m evals.run --base-url http://localhost:8001
Stop-Process -Id $srv.Id
Pop-Location
