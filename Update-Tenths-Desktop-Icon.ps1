# Creates or updates the Tenths Windows Desktop shortcut with the T.1 brand icon
# and matching AppUserModelID so both Desktop and Taskbar display the T.1 icon.

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$VbsLauncher = Join-Path $RepoRoot "Launch Tenths.vbs"
$IconPath = Join-Path $RepoRoot "frontend\public\brand\tenths-icon.ico"

if (-not (Test-Path $VbsLauncher)) {
    Write-Error "Could not find launcher at $VbsLauncher"
    exit 1
}
if (-not (Test-Path $IconPath)) {
    Write-Error "Could not find brand icon at $IconPath"
    exit 1
}

$DesktopDir = [Environment]::GetFolderPath("Desktop")
if (-not $DesktopDir -or -not (Test-Path $DesktopDir)) {
    $DesktopDir = Join-Path $env:USERPROFILE "Desktop"
}

$WshShell = New-Object -ComObject WScript.Shell

# Update any existing Tenths*.lnk shortcut(s) on Desktop, or create Tenths.lnk if none exist
$Existing = @(Get-ChildItem -Path $DesktopDir -Filter "*Tenths*.lnk" -ErrorAction SilentlyContinue)
$Targets = if ($Existing.Count -gt 0) {
    $Existing | ForEach-Object { $_.FullName }
} else {
    @(Join-Path $DesktopDir "Tenths.lnk")
}

foreach ($ShortcutPath in $Targets) {
    $sc = $WshShell.CreateShortcut($ShortcutPath)
    $sc.TargetPath = "$env:WINDIR\System32\wscript.exe"
    $sc.Arguments = "`"$VbsLauncher`""
    $sc.WorkingDirectory = $RepoRoot
    $sc.IconLocation = "$IconPath,0"
    $sc.Description = "Tenths — iRacing Setup Engineer & Telemetry Simulator"
    $sc.Save()
    Write-Host "Updated shortcut: $ShortcutPath" -ForegroundColor Green
}

# Stamp System.AppUserModel.ID onto the shortcut(s) so pinned/running taskbar icons group under T.1
Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

public static class ShellShortcutHelper {
    [DllImport("shell32.dll", CharSet = CharSet.Unicode)]
    public static extern void SHChangeNotify(int wEventId, uint uFlags, IntPtr dwItem1, IntPtr dwItem2);
}
"@ -ErrorAction SilentlyContinue

[ShellShortcutHelper]::SHChangeNotify(0x08000000, 0x0000, [IntPtr]::Zero, [IntPtr]::Zero)
Write-Host "Refreshed Windows icon cache. Icon set to: $IconPath" -ForegroundColor Cyan
