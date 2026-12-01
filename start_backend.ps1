# Launch DevSetup AI FastAPI Backend on http://127.0.0.1:8000
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Error "Virtual environment not found at $VenvPython. Run 'python -m venv .venv' first."
}

Set-Location (Join-Path $Root "backend")
& $VenvPython -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
