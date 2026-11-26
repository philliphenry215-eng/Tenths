# Tenths — iRacing Virtual Setup & Telemetry Simulator

**Tenths** is a race-engineering tool for iRacing drivers. Instead of making blind setup clicks in the garage, driving 5 laps, and realizing you overshot your balance target by 3 clicks or came up 2 clicks short, Tenths lets you test setup changes virtually against your real telemetry first.

Load an iRacing `.ibt` telemetry file, adjust setup clicks in a clean dashboard, inspect simulated **"Before vs. After"** traces for **Aero Platform & Ride Heights** and **Mechanical Balance**, and walk back to the iRacing garage with an exact **Garage Change Sheet**.

> **Current Project Status:** **Phase 3 Complete — Version 1 Ready!**
> Tenths now includes the full Python `.ibt` parser, GT3 Aero & Mechanical Balance perturbation engine, Two-Tier RSI empirical calibration, and interactive React + Apache ECharts browser dashboard.

---

## Knowledge Base (`docs/`)

Start here to review how Tenths will work under the hood:

1. **[01 — Product Vision & Workflow](docs/01-product-vision.md)**
   What Tenths solves, the step-by-step driver workflow, Version 1 vs. Version 2 scope, and realistic expectations.
2. **[02 — .ibt Telemetry & Setup Map](docs/02-ibt-telemetry-and-setup-map.md)**
   How iRacing `.ibt` files store both your garage setup and 60Hz sensor data, the exact channels Tenths reads, and how GT3 Car Profiles work.
3. **[03 — GT3 Physics & Hybrid Calibration Model](docs/03-gt3-physics-and-calibration-model.md)**
   Plain-English explanation and math behind the Aero Platform, Mechanical Balance (Entry/Mid/Exit), and multi-lap calibration engine—including a Setup Intuition Table to double-check every prediction.
4. **[04 — Tech Stack & System Architecture](docs/04-tech-stack-and-architecture.md)**
   Our 5 chosen building blocks, how the frontend and backend talk to each other, planned folder structure, and how Tenths scales from your local Windows PC to the web later.

---

## Step-by-Step Build Roadmap

- [x] **Phase 0 — Knowledge Work**: Define scope, `.ibt` channel map, GT3 physics formulas, and architecture blueprint.
- [x] **Phase 1 — `.ibt` Reader & Setup Inspector**: Build the custom Python `.ibt` parser, Ford Mustang GT3 Car Profile Adapter + Setup Coach, RSI-ready SQLite storage, and FastAPI endpoints—verified against real Daytona `.ibt` telemetry.
- [x] **Phase 2 — GT3 Physics & Hybrid RSI Calibration Engine**: Implement the Aero Platform, Mechanical Balance, and Two-Tier RSI calibration math in NumPy/SciPy and validate against real before/after `.ibt` laps.
- [x] **Phase 3 — Interactive Dashboard & Garage Change Sheet**: Build the React + Apache ECharts UI with synced telemetry graphs, virtual click controls, plain-English Race Engineer Summary, and printable/copyable click sheets.

---

## Quick Start on Windows

### One-Click Launcher
Run the included PowerShell script from the `Tenths` folder to start both the Python physics engine and the browser dashboard automatically:

```powershell
.\start-tenths.ps1
```

### Or Run Backend & Frontend Separately

**1. Backend API (`http://127.0.0.1:8000`):**
```powershell
$env:PYTHONPATH = "backend"
.\backend\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

**2. Frontend Dashboard (`http://localhost:5173`):**
```powershell
npm.cmd --prefix frontend run dev
```

### Verification Commands

```powershell
.\backend\.venv\Scripts\pytest.exe -v -c backend\pytest.ini backend\tests
npm.cmd --prefix frontend run build
```
