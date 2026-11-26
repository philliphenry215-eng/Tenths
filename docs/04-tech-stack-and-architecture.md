# 04 — Tech Stack & System Architecture

## Approved Building Blocks

Here are the 5 core technical elements chosen for Tenths, why each was selected, and how they fit together:

| Element | Chosen Technology | Why It's Our Pick | Pros | Cons / Trade-offs |
| :--- | :--- | :--- | :--- | :--- |
| **1. Physics & Calibration Engine** | **Python (FastAPI + NumPy / SciPy)** | Industry standard for telemetry math, signal processing, and regression calibration. | Fast array math via NumPy; clean Ridge regression in SciPy; very readable code; easy to move to a cloud server later. | Requires a Python environment locally (easy to automate with one startup script). |
| **2. Interactive Dashboard UI** | **React + TypeScript (Vite)** | Gives instant, snappy feedback as you click `+1 / -1` on setup values without page reloads. | Responsive UI; runs in your local browser today; ready to publish as a hosted web app in V2 without rewriting. | Separate frontend folder alongside the Python backend. |
| **3. Telemetry Graphing** | **Apache ECharts** | Smoothly draws tens of thousands of 60Hz points with **linked crosshairs** across stacked charts. | Hovering Turn 1 on the ride-height graph automatically syncs the balance, speed, and input graphs; crisp zoom & tooltips. | Slightly larger bundle than basic chart tools (imperceptible on desktop). |
| **4. `.ibt` File Reader** | **Custom Lightweight Python Parser** | iRacing's `.ibt` binary format is compact and stable; owning the parser avoids unmaintained third-party wrappers. | Zero-copy `numpy.memmap` loading (~150 lines of clean Python); extracts both YAML setup and 60Hz channels in one pass. | We maintain the parser ourselves (low risk—the SDK layout rarely changes). |
| **5. Local Memory & Storage** | **SQLite** | Stores imported lap summaries, GT3 car profiles, and calibration multipliers in one local file. | Zero database server setup; fast filtering by car & track; simple migration path to PostgreSQL when sharing online later. | Local to one machine in V1 (ideal for single-driver PC workflow). |

---

## System Architecture

```mermaid
flowchart LR
    IBT["iRacing .ibt File\n(60Hz Telemetry + Setup YAML)"] --> Parser["Custom Python .ibt Reader"]
    Parser --> DB["SQLite Local Database\n(Laps, Car Profiles, Calibration)"]
    Parser --> Engine["Hybrid Physics & Calibration Engine\n(Python + NumPy/SciPy)"]
    DB <--> Engine
    UI["Interactive Dashboard\n(React + TypeScript + Apache ECharts)"] <-->|"Setup Click Changes\n& Simulated Traces"| Engine
    UI --> Sheet["Garage Change Sheet\n(Exact Clicks for iRacing)"]
```

---

## Planned Folder Structure

When we move into Phases 1–3, the `Tenths` folder will be organized cleanly into four directories:

```text
Tenths/
├── README.md                 # Project overview & quick-start guide
├── docs/                     # Phase 0 knowledge base (specs & physics docs)
├── backend/                  # Python FastAPI server, .ibt parser, physics & calibration
│   ├── app/
│   │   ├── parser/           # Custom .ibt binary & YAML reader + clean-lap filter
│   │   ├── cars/             # GT3 Car Profile Adapters (click sizes, motion ratios, limits)
│   │   ├── physics/          # Aero Platform, Mechanical Balance & Hybrid Calibration
│   │   ├── db/               # SQLite models & storage helpers
│   │   └── api/              # FastAPI REST routes
│   └── tests/                # Automated pytest physics & parser verification
├── frontend/                 # React + TypeScript + Apache ECharts dashboard
└── data/                     # Local SQLite database & cached telemetry sessions (gitignored)
```

---

## How Frontend & Backend Talk (API Design)

Keeping a clean boundary between the **Dashboard (React)** and the **Brain (Python FastAPI)** is what allows Tenths to run on your local Windows PC in Version 1 and easily deploy as a shareable web app in Version 2:

- `POST /api/sessions/import` — Parses a `.ibt` file (by local file path or drag-and-drop upload), identifies clean laps, extracts the baseline setup using the matching Car Profile Adapter, and saves metadata to SQLite.
- `GET /api/sessions/{id}/baseline` — Returns the baseline setup, car limits/click steps, clean lap list, and downsampled 60Hz baseline telemetry for graphing.
- `POST /api/simulate` — Takes a baseline session/lap ID plus proposed setup click changes, runs the Aero Platform + Mechanical Balance perturbation engine (using calibrated weights if available), and returns simulated traces, bottoming metrics, phase balance deltas, Race Engineer Summary bullets, and the **Garage Change Sheet**.
- `POST /api/calibrate` — Compares two or more imported `.ibt` sessions on the same car and track, updates the bounded Ridge calibration weights in SQLite, and returns before/after fit error metrics.
- `GET /api/cars` — Lists supported GT3 Car Profile Adapters and their garage click definitions.

---

## Upcoming Build Phases

1. **Phase 1 — `.ibt` Reader & Setup Inspector:** Build the custom parser, Car Profile schema, clean-lap selector, SQLite persistence, and API endpoints, verified against real GT3 `.ibt` files.
2. **Phase 2 — GT3 Physics & Hybrid Calibration Engine:** Implement Module A (Aero Platform), Module B (Mechanical Balance), and Module C (Hybrid Calibration), backed by automated unit tests and real A/B `.ibt` validation.
3. **Phase 3 — Interactive Dashboard & Garage Change Sheet:** Build the React + Apache ECharts interface with linked multi-channel charts, instant virtual click controls, bottoming highlight zones, plain-English Engineer Summary, and exportable Garage Change Sheet.
