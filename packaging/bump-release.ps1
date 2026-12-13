param(
    [Parameter(Mandatory = $true)]
    [string]$Version,
    [switch]$Push
)

$ErrorActionPreference = "Stop"
$CleanVer = $Version.Trim().TrimStart("v")
if ($CleanVer -notmatch "^\d+\.\d+\.\d+$") {
    throw "Version must follow X.Y.Z format (e.g., 1.0.2). Got: $Version"
}

$RepoRoot = Resolve-Path (Join-Path $PSScriptRoot "..")
Set-Location $RepoRoot

# 1. Update VERSION file
Set-Content -Path (Join-Path $RepoRoot "VERSION") -Value $CleanVer -Encoding Ascii

# 2. Update frontend/package.json
$PkgPath = Join-Path $RepoRoot "frontend\package.json"
$PkgJson = Get-Content -Path $PkgPath -Raw
$PkgJson = [regex]::Replace($PkgJson, '"version"\s*:\s*"[^"]+"', "`"version`": `"$CleanVer`"", 1)
Set-Content -Path $PkgPath -Value $PkgJson -NoNewline -Encoding UTF8

# 3. Update frontend/src/utils/version.ts
Set-Content -Path (Join-Path $RepoRoot "frontend\src\utils\version.ts") -Value "export const APP_VERSION = `"$CleanVer`";`n" -NoNewline -Encoding UTF8

Write-Host "Updated Tenths version to v$CleanVer in VERSION, frontend/package.json, and frontend/src/utils/version.ts." -ForegroundColor Green

if ($Push) {
    git add VERSION frontend/package.json frontend/src/utils/version.ts CHANGELOG.md
    git commit -m "Release v$CleanVer"
    if ($LASTEXITCODE -ne 0) { throw "git commit failed." }
    git tag -a "v$CleanVer" -m "Tenths v$CleanVer"
    if ($LASTEXITCODE -ne 0) { throw "git tag failed." }
    git push origin main "v$CleanVer"
    if ($LASTEXITCODE -ne 0) { throw "git push failed." }
    Write-Host "Pushed v$CleanVer — GitHub Actions is now building & publishing the installer!" -ForegroundColor Cyan
} else {
    Write-Host "Next step: update CHANGELOG.md if needed, then run:" -ForegroundColor Yellow
    Write-Host "  git add VERSION frontend/package.json frontend/src/utils/version.ts CHANGELOG.md"
    Write-Host "  git commit -m `"Release v$CleanVer`""
    Write-Host "  git tag -a v$CleanVer -m `"Tenths v$CleanVer`""
    Write-Host "  git push origin main v$CleanVer"
}
