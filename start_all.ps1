# Launch both FastAPI Backend and Streamlit Frontend in separate PowerShell windows
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "Starting DevSetup AI Backend (http://127.0.0.1:8000)..." -ForegroundColor Cyan
Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-File", "`"$Root\start_backend.ps1`""

Start-Sleep -Seconds 2

Write-Host "Starting DevSetup AI Frontend (http://127.0.0.1:8501)..." -ForegroundColor Green
Start-Process powershell -ArgumentList "-NoExit", "-ExecutionPolicy", "Bypass", "-File", "`"$Root\start_frontend.ps1`""
