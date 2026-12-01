# Launch DevSetup AI Streamlit Dashboard on http://127.0.0.1:8501
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path $VenvPython)) {
    Write-Error "Virtual environment not found at $VenvPython. Run 'python -m venv .venv' first."
}

Set-Location $Root
& $VenvPython -m streamlit run frontend\streamlit_app.py --server.address 127.0.0.1 --server.port 8501
