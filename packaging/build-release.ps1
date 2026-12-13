param(
    [string]$Version = ""
)

$ErrorActionPreference = "Stop"
$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $RepoRoot

if (-not $Version) {
    $Version = (Get-Content (Join-Path $RepoRoot "VERSION") -Raw).Trim()
}

Write-Host "Building Tenths v$Version..." -ForegroundColor Cyan

# 1. Frontend production build
npm.cmd --prefix frontend run build
if ($LASTEXITCODE -ne 0) { throw "Frontend build failed." }

# 2. Ensure PyInstaller in venv
$VenvPy = Join-Path $RepoRoot "backend\.venv\Scripts\python.exe"
if (-not (Test-Path $VenvPy)) {
    throw "Backend venv not found at $VenvPy"
}
& $VenvPy -c "import PyInstaller" 2>$null
if ($LASTEXITCODE -ne 0) {
    & $VenvPy -m pip install pyinstaller
    if ($LASTEXITCODE -ne 0) { throw "PyInstaller install failed." }
}

# 3. Build Tenths.exe bundle
& $VenvPy -m PyInstaller --clean --noconfirm packaging\tenths.spec
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

# 4. Headless smoke test against frozen executable (GUI subsystem needs -Wait)
$SmokeProc = Start-Process -FilePath (Join-Path $RepoRoot "dist\Tenths\Tenths.exe") -ArgumentList "--headless-smoke" -Wait -PassThru
if ($SmokeProc.ExitCode -ne 0) { throw "Frozen headless smoke check failed (exit $($SmokeProc.ExitCode))." }

# 5. Create Portable ZIP
$ReleaseDir = Join-Path $RepoRoot "release"
New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null
$ZipPath = Join-Path $ReleaseDir "Tenths-Portable-v$Version-win64.zip"
if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }
Compress-Archive -Path (Join-Path $RepoRoot "dist\Tenths\*") -DestinationPath $ZipPath

# 6. Build Inno Setup installer if ISCC is installed
$IsccCmd = Get-Command iscc -ErrorAction SilentlyContinue
if (-not $IsccCmd -and (Test-Path "C:\Program Files (x86)\Inno Setup 6\ISCC.exe")) {
    $IsccCmd = "C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
}
if ($IsccCmd) {
    & $IsccCmd "/DMyAppVersion=$Version" packaging\Tenths.iss
    if ($LASTEXITCODE -ne 0) { throw "Inno Setup build failed." }
    Write-Host "Built installer & portable zip in $ReleaseDir" -ForegroundColor Green
} else {
    Write-Host "Built portable zip in $ReleaseDir (install Inno Setup 6 to build Setup .exe locally)." -ForegroundColor Yellow
}

# 7. Write SHA256SUMS.txt for all release files
$SumLines = @()
Get-ChildItem -Path $ReleaseDir -File | Where-Object { $_.Name -ne "SHA256SUMS.txt" } | Sort-Object Name | ForEach-Object {
    $h = (Get-FileHash -Path $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
    $SumLines += "$h  $($_.Name)"
}
Set-Content -Path (Join-Path $ReleaseDir "SHA256SUMS.txt") -Value $SumLines -Encoding Ascii
