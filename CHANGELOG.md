# Changelog

## v1.0.1
- **In-App One-Click Auto-Updater:** Tenths now quietly checks GitHub Releases on startup (and via **Settings -> Updates & Version**), shows a clean banner with release notes, downloads `Tenths-Setup-vX.Y.Z.exe` with live progress, verifies its `SHA256SUMS.txt` hash, upgrades silently without touching setups or `.ibt` telemetry, and relaunches automatically.
- **Release Tooling:** Added `SHA256SUMS.txt` checksum generation to CI & `packaging/build-release.ps1`, plus `packaging/bump-release.ps1` for one-command version releases.

## v1.0.0
- **Telemetry Workbench:** MoTeC-style synchronized channel strips with zoomed `Min / Max` readouts, click-to-pin delta ruler, 2D GPS track map, Car-Spatial Setup Blueprint with O-M-I temps & diffs, Practice/Qual/Race run tagging, and a physical 2×2 **Shocks** velocity histogram tab (`sign_version=2`).
- **Lean Engineer Workspace:** Uncluttered `[ Telemetry ] [ Engineer ] [ Settings ]` navigation with `Next Move`, `4-Corner Setup Pad`, `Test Plan` (Smart Diagnostic DOE), and dedicated `Tech Limits` (`Car Default` / `This Track`).
- **Car-Wide 4-Corner Digital Twin & Cross-Track Playbook:** Hard class-gated cross-track similarity (`Short / 1-Mile Oval`, `1.5-Mile Intermediate`, `Big / 2+ Mile Speedway`, `Superspeedway`, `Dirt Oval`, `Road Course`), setup philosophy comparisons, and Tech-Rule-enforced 1-step setup seeding.
- **Physics & Perch Polarity Fixes:** Corrected iRacing `ShockVel` sign (`+` Rebound / `-` Bump), Next Gen `1/64"` (`0.3969 mm`) perch direction (`+ShockCollarOffset` drops ride height), `P1–P5` ARB bounds, and spin-abort detection.
- **Windows Desktop Installer:** Packaged as `Tenths-Setup-v1.0.0.exe` and `Tenths-Portable-v1.0.0-win64.zip` via PyInstaller + Inno Setup.
