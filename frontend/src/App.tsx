import {
  BrainCircuit,
  FileSpreadsheet,
  Flame,
  FolderPlus,
  Gauge,
  Moon,
  Sparkles,
  Sun,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import {
  fetchBaseline,
  fetchLocalFiles,
  fetchSessions,
  importSessionByPath,
  runSimulationApi,
  uploadSessionFile,
} from "./api/client";
import { CarFeelPanel } from "./components/CarFeelPanel";
import { CornerBreakdownBar } from "./components/CornerBreakdownBar";
import { FindSpeedView } from "./components/FindSpeedView";
import { GarageChangeSheetCard } from "./components/GarageChangeSheetCard";
import { IbtReaderView } from "./components/IbtReaderView";
import { MemoryDrawer } from "./components/MemoryDrawer";
import { SessionImportPanel } from "./components/SessionImportPanel";
import { TelemetryCharts } from "./components/TelemetryCharts";
import { VirtualGaragePanel } from "./components/VirtualGaragePanel";
import {
  formatLapTime,
  readStoredUnits,
  saveStoredUnits,
  type UnitSystem,
} from "./utils/units";
import type {
  BaselineResponse,
  CornerImpactItem,
  LocalIbtFile,
  SessionListItem,
  SimulateResponse,
} from "./types/api";

type WorkspaceTab = "speed" | "setup" | "reader";
export type ThemeId = "S4SGoldBlue" | "StealthDark" | "S4SGoldBlueLight";

const THEMES: ReadonlyArray<{ id: ThemeId; label: string; shortLabel: string }> = [
  { id: "S4SGoldBlue", label: "S4S Gold & Blue (Dark)", shortLabel: "Dark" },
  { id: "StealthDark", label: "Stealth Dark", shortLabel: "Stealth" },
  { id: "S4SGoldBlueLight", label: "S4S Daylight (Light)", shortLabel: "Light" },
];

function readStoredTheme(): ThemeId {
  try {
    const val = localStorage.getItem("tenths-theme");
    if (val === "S4SGoldBlue" || val === "StealthDark" || val === "S4SGoldBlueLight") {
      return val;
    }
  } catch {
    // ignore storage access errors
  }
  return "S4SGoldBlue";
}

function applyThemeToDom(theme: ThemeId): void {
  document.documentElement.dataset.theme = theme;
  const meta = document.querySelector('meta[name="color-scheme"]');
  if (meta) {
    meta.setAttribute("content", theme === "S4SGoldBlueLight" ? "light" : "dark");
  }
}

function readStoredAutoWatch(): boolean {
  try {
    const val = localStorage.getItem("tenths-auto-watch");
    if (val === "false") return false;
  } catch {
    // ignore storage errors
  }
  return true;
}

const TABS: ReadonlyArray<{ id: WorkspaceTab; label: string }> = [
  { id: "speed", label: "Find Speed" },
  { id: "setup", label: "Test Setup" },
  { id: "reader", label: "IBT Reader" },
];

export function App() {
  const [theme, setTheme] = useState<ThemeId>(readStoredTheme);
  const [units, setUnits] = useState<UnitSystem>(readStoredUnits);
  const [autoWatch, setAutoWatch] = useState<boolean>(readStoredAutoWatch);
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("speed");
  const [sessions, setSessions] = useState<SessionListItem[]>([]);
  const [localFiles, setLocalFiles] = useState<LocalIbtFile[]>([]);
  const [watchedFolders, setWatchedFolders] = useState<string[]>([]);
  const [selectedSessionId, setSelectedSessionId] = useState<number | null>(null);
  const [selectedLap, setSelectedLap] = useState<number | undefined>(undefined);
  const [baseline, setBaseline] = useState<BaselineResponse | null>(null);
  const [targetValues, setTargetValues] = useState<Record<string, number>>({});
  const [useCalibration, setUseCalibration] = useState<boolean>(true);
  const [simData, setSimData] = useState<SimulateResponse | null>(null);
  const [selectedCornerNum, setSelectedCornerNum] = useState<number | null>(null);
  const [showImport, setShowImport] = useState<boolean>(false);
  const [showMemory, setShowMemory] = useState<boolean>(false);
  const [busyImport, setBusyImport] = useState<boolean>(false);
  const [loadingBaseline, setLoadingBaseline] = useState<boolean>(false);
  const [simulating, setSimulating] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const tabRefs = useRef<Record<WorkspaceTab, HTMLButtonElement | null>>({
    speed: null,
    setup: null,
    reader: null,
  });
  const pendingOverrideRef = useRef<Record<string, number> | null>(null);
  const seenLocalPathsRef = useRef<Set<string>>(new Set());
  const initializedLocalRef = useRef<boolean>(false);

  const refreshLists = useCallback(async (preferSessionId?: number) => {
    try {
      const [sessList, localRes] = await Promise.all([fetchSessions(), fetchLocalFiles()]);
      setSessions(sessList);
      setLocalFiles(localRes.files);
      setWatchedFolders(localRes.watched_folders ?? []);
      if (!initializedLocalRef.current) {
        for (const lf of localRes.files) {
          seenLocalPathsRef.current.add(lf.file_path.toLowerCase());
        }
        initializedLocalRef.current = true;
      }
      if (preferSessionId != null) {
        setSelectedSessionId(preferSessionId);
        setSelectedLap(undefined);
      } else if (sessList.length > 0) {
        setSelectedSessionId((prev) => prev ?? sessList[0].id);
      } else {
        setShowImport(true);
      }
      setError(null);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Unable to connect to Tenths backend.");
    }
  }, []);

  useEffect(() => {
    applyThemeToDom(theme);
    try {
      localStorage.setItem("tenths-theme", theme);
    } catch {
      // ignore storage access errors
    }
  }, [theme]);

  useEffect(() => {
    saveStoredUnits(units);
  }, [units]);

  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key === "tenths-theme") {
        setTheme(readStoredTheme());
      } else if (e.key === "tenths-units") {
        setUnits(readStoredUnits());
      }
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  useEffect(() => {
    try {
      localStorage.setItem("tenths-auto-watch", String(autoWatch));
    } catch {
      // ignore storage access errors
    }
  }, [autoWatch]);

  useEffect(() => {
    void refreshLists();
  }, [refreshLists]);

  const handleImportPath = useCallback(
    async (filePath: string) => {
      seenLocalPathsRef.current.add(filePath.toLowerCase());
      setBusyImport(true);
      setError(null);
      try {
        const res = await importSessionByPath(filePath);
        await refreshLists(res.session_id);
        setActiveTab("speed");
        setShowImport(false);
      } catch (err: unknown) {
        setError(err instanceof Error ? err.message : "Import failed.");
      } finally {
        setBusyImport(false);
      }
    },
    [refreshLists]
  );

  // Poll telemetry folders every 8s when app window is visible so new stints appear after Exiting Car in iRacing
  useEffect(() => {
    const interval = window.setInterval(() => {
      if (document.visibilityState !== "visible" || busyImport || !initializedLocalRef.current) {
        return;
      }
      void fetchLocalFiles()
        .then((localRes) => {
          setLocalFiles(localRes.files);
          setWatchedFolders(localRes.watched_folders ?? []);

          let newestReadyPath: string | null = null;
          for (const lf of localRes.files) {
            const key = lf.file_path.toLowerCase();
            if (seenLocalPathsRef.current.has(key)) continue;
            if (lf.is_ready === false) continue;
            seenLocalPathsRef.current.add(key);
            if (!lf.already_imported && newestReadyPath == null) {
              newestReadyPath = lf.file_path;
            }
          }
          if (autoWatch && newestReadyPath != null) {
            void handleImportPath(newestReadyPath);
          }
        })
        .catch(() => {
          // ignore transient polling errors
        });
    }, 8000);
    return () => window.clearInterval(interval);
  }, [autoWatch, busyImport, handleImportPath]);

  const loadSessionBaseline = useCallback(async (sessionId: number, lapNum?: number) => {
    setLoadingBaseline(true);
    setError(null);
    try {
      const res = await fetchBaseline(sessionId, lapNum);
      setBaseline(res);
      setSelectedLap(res.selected_lap.lap_number);

      const defaults: Record<string, number> = {};
      for (const spec of res.parameter_specs) {
        defaults[spec.key] = Number(res.canonical_setup[spec.key] ?? 0);
      }
      if (pendingOverrideRef.current) {
        const merged = { ...defaults, ...pendingOverrideRef.current };
        pendingOverrideRef.current = null;
        setTargetValues(merged);
      } else {
        setTargetValues(defaults);
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to load session baseline.");
    } finally {
      setLoadingBaseline(false);
    }
  }, []);

  useEffect(() => {
    if (selectedSessionId != null) {
      setSelectedCornerNum(null);
      void loadSessionBaseline(selectedSessionId, selectedLap);
    }
  }, [selectedSessionId, selectedLap, loadSessionBaseline]);

  // Debounced live simulation whenever Test Setup sliders change
  useEffect(() => {
    if (!baseline || baseline.session.has_physics_profile === false || Object.keys(targetValues).length === 0) {
      setSimData(null);
      return;
    }
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setSimulating(true);
      void runSimulationApi(
        {
          session_id: baseline.session.id,
          lap_number: baseline.selected_lap.lap_number,
          target_values: targetValues,
          use_calibration: useCalibration,
        },
        controller.signal
      )
        .then((res) => {
          if (controller.signal.aborted) return;
          setSimData(res);
          setError(null);
        })
        .catch((err: unknown) => {
          if (controller.signal.aborted || (err as { name?: string })?.name === "AbortError") return;
          setError(err instanceof Error ? err.message : "Simulation failed.");
        })
        .finally(() => {
          if (!controller.signal.aborted) setSimulating(false);
        });
    }, 75);

    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [baseline, targetValues, useCalibration]);

  const handleUploadFile = async (file: File) => {
    setBusyImport(true);
    setError(null);
    try {
      const res = await uploadSessionFile(file);
      await refreshLists(res.session_id);
      setActiveTab("speed");
      setShowImport(false);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      setBusyImport(false);
    }
  };

  const workspaceLocalFiles = localFiles.filter(
    (f) => f.source_folder === "Telemetry Files" || !f.source_folder
  );

  const handleImportAllLocal = async () => {
    setBusyImport(true);
    setError(null);
    try {
      let lastId: number | undefined;
      const targets = (workspaceLocalFiles.length > 0 ? workspaceLocalFiles : localFiles).slice(0, 10);
      for (const lf of targets) {
        seenLocalPathsRef.current.add(lf.file_path.toLowerCase());
        const res = await importSessionByPath(lf.file_path);
        if (lastId == null) lastId = res.session_id;
      }
      await refreshLists(lastId);
      setShowImport(false);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Batch import failed.");
    } finally {
      setBusyImport(false);
    }
  };

  const handleResetGarage = () => {
    if (!baseline) return;
    const defaults: Record<string, number> = {};
    for (const spec of baseline.parameter_specs) {
      defaults[spec.key] = Number(baseline.canonical_setup[spec.key] ?? 0);
    }
    setTargetValues(defaults);
  };

  const handleTabKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const idx = TABS.findIndex((t) => t.id === activeTab);
    let nextIdx = idx;
    if (e.key === "ArrowRight") nextIdx = (idx + 1) % TABS.length;
    else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + TABS.length) % TABS.length;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = TABS.length - 1;
    else return;

    e.preventDefault();
    const nextTab = TABS[nextIdx].id;
    setActiveTab(nextTab);
    const btn = tabRefs.current[nextTab];
    btn?.focus();
    btn?.scrollIntoView({ block: "nearest", inline: "nearest" });
  };

  const cycleTheme = () => {
    const idx = THEMES.findIndex((t) => t.id === theme);
    const next = THEMES[(idx + 1) % THEMES.length];
    setTheme(next.id);
  };

  const activeThemeMeta = THEMES.find((t) => t.id === theme) ?? THEMES[0];

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <div className="brand-mark">10s</div>
            <div>
              <h1 className="brand-title">Tenths</h1>
              <p className="brand-sub">iRacing Speed Coach &amp; IBT Reader</p>
            </div>
          </div>

          <div className="topbar-controls">
            {sessions.length > 0 && (
              <select
                className="select-pill"
                aria-label="Active session"
                value={selectedSessionId ?? ""}
                onChange={(e) => {
                  setSelectedSessionId(Number(e.target.value));
                  setSelectedLap(undefined);
                }}
              >
                {sessions.map((s) => (
                  <option key={s.id} value={s.id}>
                    {s.car_name} @ {s.track_display_name} ({formatLapTime(s.best_clean_lap_time_sec)}) — {s.file_name}
                  </option>
                ))}
              </select>
            )}

            {baseline && (
              <select
                className="select-pill num"
                aria-label="Active lap"
                value={selectedLap ?? baseline.selected_lap.lap_number}
                onChange={(e) => setSelectedLap(Number(e.target.value))}
              >
                {baseline.laps.map((l) => (
                  <option key={l.lap_number} value={l.lap_number}>
                    Lap {l.lap_number} • {formatLapTime(l.duration_sec)}{" "}
                    {l.is_clean
                      ? l.is_official_lap === false
                        ? "(1x)"
                        : "(Official)"
                      : `(${l.pit_samples > 0 ? "Pit" : "Excluded"})`}
                  </option>
                ))}
              </select>
            )}

            <div className="theme-switcher" role="group" aria-label="Measurement units">
              <button
                type="button"
                className="theme-btn"
                title="Metric (mm, N/mm, km/h, °C, L)"
                aria-pressed={units === "metric"}
                onClick={() => setUnits("metric")}
              >
                Metric
              </button>
              <button
                type="button"
                className="theme-btn"
                title="Standard US (in, lbs/in, mph, °F, gal)"
                aria-pressed={units === "standard"}
                onClick={() => setUnits("standard")}
              >
                Standard
              </button>
            </div>

            <button
              type="button"
              className="btn btn-sm"
              title="Open Cross-Track Memory & Physics Calibration"
              onClick={() => setShowMemory(true)}
            >
              <BrainCircuit size={14} /> Memory
            </button>

            <button
              type="button"
              className="btn btn-sm"
              title={`Theme: ${activeThemeMeta.label} (click to switch)`}
              onClick={cycleTheme}
            >
              {theme === "S4SGoldBlueLight" ? <Sun size={14} /> : <Moon size={14} />}
              {activeThemeMeta.shortLabel}
            </button>

            <button type="button" className="btn btn-primary" onClick={() => setShowImport((v) => !v)}>
              <FolderPlus size={15} /> Load .ibt
            </button>
          </div>
        </div>
      </header>

      <div className="tabs-bar-wrap">
        <div
          className="tablist"
          role="tablist"
          aria-label="Workspace views"
          onKeyDown={handleTabKeyDown}
          {...({ focusgroup: "tablist nomemory" } as Record<string, unknown>)}
        >
          {TABS.map((tab) => {
            const isSelected = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                ref={(el) => {
                  tabRefs.current[tab.id] = el;
                }}
                type="button"
                role="tab"
                id={`tab-${tab.id}`}
                aria-selected={isSelected}
                tabIndex={isSelected ? 0 : -1}
                onClick={() => setActiveTab(tab.id)}
                {...(isSelected ? ({ focusgroupstart: "" } as Record<string, unknown>) : {})}
              >
                {tab.id === "speed" && <Flame size={15} />}
                {tab.id === "setup" && <Gauge size={15} />}
                {tab.id === "reader" && <FileSpreadsheet size={15} />}
                {tab.label}
              </button>
            );
          })}
        </div>
      </div>

      <main className="main-container">
        {error && (
          <div className="alert-box alert-red" style={{ marginBottom: "1rem" }}>
            {error}
          </div>
        )}

        {showImport && (
          <SessionImportPanel
            localFiles={localFiles}
            watchedFolders={watchedFolders}
            autoWatch={autoWatch}
            onToggleAutoWatch={setAutoWatch}
            busy={busyImport}
            onImportPath={handleImportPath}
            onUploadFile={handleUploadFile}
            onClose={sessions.length > 0 ? () => setShowImport(false) : undefined}
          />
        )}

        {sessions.length === 0 && (workspaceLocalFiles.length > 0 || localFiles.length > 0) && (
          <div className="card no-print" style={{ marginBottom: "1rem" }}>
            <div className="card-header">
              <h2 className="card-title">
                <Sparkles size={17} /> Welcome to Tenths
              </h2>
              <button
                type="button"
                className="btn btn-primary"
                disabled={busyImport}
                onClick={() => void handleImportAllLocal()}
              >
                Import {(workspaceLocalFiles.length > 0 ? workspaceLocalFiles : localFiles).slice(0, 10).length} Recent Local .ibt Files
              </button>
            </div>
            <p style={{ margin: 0, fontSize: "0.86rem", color: "var(--text-muted)" }}>
              Click above to import your recent telemetry in one click, or pick an individual file above.
            </p>
          </div>
        )}

        {/* Tab 1: Find Speed (Qualifying vs Race Coach) */}
        <div
          role="tabpanel"
          aria-labelledby="tab-speed"
          hidden={activeTab !== "speed"}
          tabIndex={activeTab === "speed" ? 0 : undefined}
        >
          <div className="panel-body">
            <FindSpeedView
              sessionId={selectedSessionId}
              lapNumber={selectedLap}
              localFiles={localFiles}
              busyImport={busyImport}
              units={units}
              theme={theme}
              onImportPath={handleImportPath}
              onOpenIbtReader={() => setActiveTab("reader")}
              onApplyToGarage={(sid, lapNum, targetVals) => {
                pendingOverrideRef.current = targetVals;
                setSelectedSessionId(sid);
                setSelectedLap(lapNum);
                setActiveTab("setup");
                if (selectedSessionId === sid && selectedLap === lapNum) {
                  void loadSessionBaseline(sid, lapNum);
                }
              }}
            />
          </div>
        </div>

        {/* Tab 2: Test Setup (Virtual Garage Sandbox) */}
        <div
          role="tabpanel"
          aria-labelledby="tab-setup"
          hidden={activeTab !== "setup"}
          tabIndex={activeTab === "setup" && !baseline ? 0 : undefined}
        >
          <div className="panel-body">
            {loadingBaseline && <div className="card">Loading lap telemetry &amp; garage setup...</div>}

            {baseline && !loadingBaseline && baseline.session.has_physics_profile === false && (
              <div className="card">
                <div className="card-header">
                  <h2 className="card-title">Virtual Setup Sandbox — {baseline.session.car_name}</h2>
                  <button type="button" className="btn btn-primary" onClick={() => setActiveTab("reader")}>
                    Open Full Setup Sheet in IBT Reader
                  </button>
                </div>
                <p style={{ margin: 0, fontSize: "0.88rem", color: "var(--text-muted)" }}>
                  Virtual click simulation is currently calibrated for GT3 (Ford Mustang GT3). You can inspect every
                  setting and channel for <strong>{baseline.session.car_name}</strong> inside the{" "}
                  <strong>IBT Reader</strong> tab.
                </p>
              </div>
            )}

            {baseline && !loadingBaseline && baseline.session.has_physics_profile !== false && (
              <>
                {baseline.live_override_notes.map((note, idx) => (
                  <div key={idx} className="alert-box alert-blue no-print">
                    {note}
                  </div>
                ))}

                <div className="sim-grid">
                  <VirtualGaragePanel
                    baseSetup={baseline.canonical_setup}
                    targetValues={targetValues}
                    specs={baseline.parameter_specs}
                    observedBounds={baseline.observed_bounds}
                    useCalibration={useCalibration}
                    units={units}
                    onToggleCalibration={setUseCalibration}
                    onChangeValue={(key, nextVal) =>
                      setTargetValues((prev) => ({
                        ...prev,
                        [key]: nextVal,
                      }))
                    }
                    onResetAll={handleResetGarage}
                  />

                  <div style={{ display: "flex", flexDirection: "column", gap: "1rem", minWidth: 0 }}>
                    {simData && (
                      <>
                        {simulating && (
                          <div style={{ fontSize: "0.76rem", color: "var(--accent)" }}>
                            Updating physics traces...
                          </div>
                        )}
                        <CarFeelPanel simData={simData} units={units} />
                        <CornerBreakdownBar
                          corners={simData.corners}
                          selectedCornerNumber={selectedCornerNum}
                          onSelectCorner={(corner: CornerImpactItem | null) =>
                            setSelectedCornerNum(corner ? corner.corner_number : null)
                          }
                          units={units}
                        />
                        <TelemetryCharts
                          simData={simData}
                          selectedCorner={
                            simData.corners.find((c) => c.corner_number === selectedCornerNum) ?? null
                          }
                          onClearCorner={() => setSelectedCornerNum(null)}
                          hasChanges={simData.garage_change_sheet.changes.length > 0}
                          theme={theme}
                          units={units}
                        />
                        <GarageChangeSheetCard
                          simData={simData}
                          carName={baseline.session.car_name}
                          trackName={baseline.session.track_display_name}
                          units={units}
                        />
                      </>
                    )}
                  </div>
                </div>
              </>
            )}
          </div>
        </div>

        {/* Tab 3: Complete IBT Reader */}
        <div
          role="tabpanel"
          aria-labelledby="tab-reader"
          hidden={activeTab !== "reader"}
          tabIndex={activeTab === "reader" ? 0 : undefined}
        >
          <div className="panel-body">
            <IbtReaderView
              sessionId={selectedSessionId}
              selectedLap={selectedLap}
              sessions={sessions}
              units={units}
              theme={theme}
              onSelectLap={(lapNum) => setSelectedLap(lapNum)}
            />
          </div>
        </div>
      </main>

      <MemoryDrawer
        open={showMemory}
        onClose={() => setShowMemory(false)}
        sessionId={selectedSessionId}
        carPath={baseline?.session.car_path ?? "fordmustanggt3"}
        trackName={baseline?.session.track_name}
        units={units}
        onCalibrated={() => {
          if (selectedSessionId != null) {
            void loadSessionBaseline(selectedSessionId, selectedLap);
          }
        }}
      />
    </div>
  );
}
export default App;
