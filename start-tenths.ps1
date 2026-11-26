# Tenths One-Click Local Launcher (Windows PowerShell)
# Default: opens Tenths in its native Windows desktop window (no browser or URL bar).
# Pass -Browser to launch the Vite development server + default browser instead.

param(
    [switch]$Browser
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$BackendPython = Join-Path $RepoRoot "backend\.venv\Scripts\python.exe"
$DesktopScript = Join-Path $RepoRoot "backend\desktop_app.py"
$FrontendDir = Join-Path $RepoRoot "frontend"
$ViteBin = Join-Path $FrontendDir "node_modules\vite\bin\vite.js"

if (-not (Test-Path $BackendPython)) {
    Write-Error "Backend virtual environment not found at $BackendPython. Run Phase 1 setup first."
    exit 1
}

if (-not $Browser) {
    $DistIndex = Join-Path $FrontendDir "dist\index.html"
    if (-not (Test-Path $DistIndex)) {
        Write-Host "Building Tenths desktop UI bundle..." -ForegroundColor Cyan
        npm.cmd --prefix $FrontendDir run build
    }
    Write-Host "Starting Tenths native Windows desktop app..." -ForegroundColor Cyan
    & $BackendPython $DesktopScript
    exit $LASTEXITCODE
}

if (-not (Test-Path $ViteBin)) {
    Write-Error "Frontend packages not installed. Run 'npm.cmd --prefix frontend install' first."
    exit 1
}

Write-Host "Starting Tenths Python physics server on http://127.0.0.1:8000 ..." -ForegroundColor Cyan
$env:PYTHONPATH = Join-Path $RepoRoot "backend"
$backendProc = Start-Process -FilePath $BackendPython `
    -ArgumentList "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000" `
    -WorkingDirectory $RepoRoot -PassThru -NoNewWindow

Write-Host "Starting Tenths dashboard on http://localhost:5173 ..." -ForegroundColor Cyan
$frontendProc = Start-Process -FilePath "node" `
    -ArgumentList $ViteBin, "--port", "5173" `
    -WorkingDirectory $FrontendDir -PassThru -NoNewWindow

try {
    Start-Sleep -Seconds 3
    Start-Process "http://localhost:5173"
    Write-Host "Tenths is running! Press Ctrl+C in this window to stop both servers." -ForegroundColor Green
    while (-not $backendProc.HasExited -and -not $frontendProc.HasExited) {
        Start-Sleep -Seconds 1
    }
}
finally {
    Write-Host "`nStopping Tenths servers..." -ForegroundColor Yellow
    if ($frontendProc -and -not $frontendProc.HasExited) {
        Stop-Process -Id $frontendProc.Id -Force -ErrorAction SilentlyContinue
    }
    if ($backendProc -and -not $backendProc.HasExited) {
        Stop-Process -Id $backendProc.Id -Force -ErrorAction SilentlyContinue
    }
}
