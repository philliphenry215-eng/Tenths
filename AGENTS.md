# AGENTS.md — Instructions for AI Agents Working on Tenths

## 1. Project Overview & Current Stage

**Tenths** is an iRacing virtual setup and telemetry simulator. Drivers load an `.ibt` telemetry recording, adjust setup clicks virtually, inspect predicted **"Before vs. After"** telemetry traces, and export an exact **Garage Change Sheet** of clicks to apply in iRacing—with a **Hybrid Physics + Multi-Lap Calibration** engine that improves as additional `.ibt` laps are added.

- **Current Stage:** **Phase 3 Complete (V1 Ready)** — Backend (`backend/`), React + TypeScript + Apache ECharts UI (`frontend/`), and one-click launcher (`start-tenths.ps1`) are built and verified. Keep V2 expansion work (Dampers, Tires & Alignment, additional GT3 car profiles, hosted web deployment) scoped carefully with the user before building.
- **Roadmap:**
  - **Phase 0:** Knowledge Work (`docs/`) *(Done)*
  - **Phase 1:** `.ibt` Reader & Setup Inspector (`backend/` parser, Ford Mustang GT3 adapter, RSI SQLite schema, FastAPI routes) *(Done)*
  - **Phase 2:** GT3 Physics & Hybrid RSI Calibration Engine (`backend/` Aero Platform, Mechanical Balance, Ridge calibration) *(Done)*
  - **Phase 3:** Interactive Dashboard & Garage Change Sheet (`frontend/` React + TypeScript + Apache ECharts) *(Done)*

---

## 2. Working With the User

- The user is an iRacing driver who **does not have a coding background**.
- Always communicate in **plain, approachable English**—avoid unnecessary coding jargon, or briefly explain it when technical concepts matter.
- Proceed **step by step**: align on goals, physics intuition, and design trade-offs before making major changes or moving between phases.
- Keep explanations honest about simulation limits (Tenths provides race-engineering direction and click magnitude guidance, not magic lap-time guarantees).

---

## 3. Source-of-Truth Documentation (Read First)

Before proposing or implementing changes, read the relevant knowledge docs in `docs/`:

- [`docs/01-product-vision.md`](docs/01-product-vision.md) — Driver workflow, V1 vs. V2 scope, and design guardrails.
- [`docs/02-ibt-telemetry-and-setup-map.md`](docs/02-ibt-telemetry-and-setup-map.md) — Binary `.ibt` format spec, V1 60Hz channel list, live telemetry overrides, clean-lap filtering, and Car Profile Adapters.
- [`docs/03-gt3-physics-and-calibration-model.md`](docs/03-gt3-physics-and-calibration-model.md) — Delta-based perturbation math, Aero Platform, Mechanical Balance (Entry / Mid-Corner / Exit), Setup Change Intuition Table, and Hybrid Ridge calibration loop.
- [`docs/04-tech-stack-and-architecture.md`](docs/04-tech-stack-and-architecture.md) — Approved 5-part tech stack, folder structure, and REST API contract.

---

## 4. Locked-In Tech Stack & Planned Layout

Do not swap core technologies unless the user asks to revisit them:

- **Backend / Physics Engine:** Python (`FastAPI` + `NumPy` / `SciPy`)
- **Frontend UI:** React + TypeScript (`Vite`)
- **Telemetry Charts:** Apache ECharts (synced crosshairs across stacked traces)
- **`.ibt` Parser:** Custom lightweight Python binary + YAML reader (`numpy.memmap`)
- **Storage:** SQLite (local file in `data/`)
- **Deployment Target:** Local Windows PC first (`localhost`, easy access to `Documents\iRacing\telemetry\`), with clean API separation so it can be hosted as a shareable web app in V2.

Planned repository layout (for Phases 1–3):

```text
Tenths/
├── AGENTS.md
├── README.md
├── docs/          # Phase 0 knowledge base
├── backend/       # FastAPI server, .ibt parser, car profiles, physics & calibration, pytest tests
├── frontend/      # React + TypeScript + Apache ECharts dashboard
└── data/          # Local SQLite DB & cached sessions (never commit)
```

---

## 5. Domain & Engineering Rules (Must Follow)

1. **Never touch `.sto` files:** iRacing `.sto` setup files are encrypted. Always extract baseline setups from `.ibt` Session Info YAML (`CarSetup:`) and output a human-readable **Garage Change Sheet** of exact clicks.
2. **Respect live in-car overrides & sensor fallbacks:**
   - Read live `dcBrakeBias` telemetry over static `CarSetup` YAML brake bias when present (drivers click brake bias on the wheel mid-stint).
   - Support `LFshockDefl` / `RFshockDefl` / `LRshockDefl` / `RRshockDefl` fallback reconstruction if a car masks or clamps direct ride-height channels.
3. **Isolate car specifics in Car Profile Adapters + Setup Coach:** Never hardcode car dimensions, motion ratios, YAML key names, or click limits inside general physics or parser logic. Keep them in per-car adapters under `backend/app/cars/` (starting with **Ford Mustang GT3**, `fordmustanggt3`, ID `185`) alongside plain-English **Setup Coach** explanations so Tenths helps beginners learn while never suggesting illegal garage values.
4. **Keep simulation delta-based, RSI-backed & physically bounded:**
   - Compute setup changes as perturbations ($\Delta$) on top of the driver's real `.ibt` lap so track bumps, curbs, and inputs are preserved.
   - Maintain **Two-Tier RSI Empirical Memory** (Car-Global + Car+Track `calibration_profiles` + `prediction_audits` anti-degradation checks) in SQLite so Tenths learns *iRacing's actual simulated responses* over time as more `.ibt` pairs are imported.
   - Constrain multi-lap Ridge calibration multipliers within safe physical bounds (e.g., `0.4×` to `2.5×`) so noisy data can never flip a setup click's physical sign (e.g., stiffer front ARB must never predict more oversteer).
   - Always surface whether a prediction is **`Physics Estimate (Uncalibrated)`** or **`Calibrated`** (with lap count and fit error).
5. **Honor V1 vs. V2 boundaries:** Keep V1 laser-focused on **GT3 / Sports Cars** with **Aero Platform & Ride Heights** and **Mechanical Balance (Entry / Mid-Corner / Exit)**. Leave clean extension points for V2 (Dampers, Tires & Alignment, other disciplines, hosted web sharing) without overbuilding them early.
6. **Keep binary telemetry & local DB files out of source control:** Never commit `.ibt` files (`Telemetry Files/` is gitignored and read-only for local testing) or `data/` SQLite databases to git. (Small synthetic binary fixtures in `backend/tests/` are fine for automated tests.)

---

## 6. Verification Standards (Phases 1–3)

Whenever code exists and is modified:

- **Backend (`backend/`):** Run `pytest` covering:
  - `.ibt` binary header, `windows-1252` YAML `CarSetup` parsing, and clean-lap filtering.
  - Physics directional sanity tests matching the Setup Change Intuition Table in `docs/03-gt3-physics-and-calibration-model.md`.
  - Calibration convergence tests verifying prediction error drops when consistent multi-lap `.ibt` deltas are supplied.
- **Frontend (`frontend/`):** Run `npm run build` (TypeScript check + Vite production bundle) after UI edits.
- **Real-world check:** Verify extracted setups and simulated telemetry against real user-supplied GT3 `.ibt` files whenever available.
