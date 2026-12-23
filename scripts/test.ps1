# Run all automated tests. Backend tests need a PostgreSQL database they may wipe:
#   set TWIGGY_TEST_DATABASE_URL (default postgresql+asyncpg://postgres@127.0.0.1:5432/twiggy_test)
$ErrorActionPreference = "Stop"
Push-Location backend; .\.venv\Scripts\python -m pytest -q; Pop-Location
Push-Location frontend; npm test; npm run build; Pop-Location
