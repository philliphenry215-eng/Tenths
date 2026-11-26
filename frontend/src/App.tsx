import { BrainCircuit, FolderPlus, Gauge, GitCompare, Moon, Sparkles, Sun, Wrench } from "lucide-react";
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
import { CompareSessionsView } from "./components/CompareSessionsView";
import { CornerBreakdownBar } from "./components/CornerBreakdownBar";
import { GarageChangeSheetCard } from "./components/GarageChangeSheetCard";
import { RsiCalibrationView } from "./components/RsiCalibrationView";
import { SessionImportPanel } from "./components/SessionImportPanel";
import { SetupEngineerView } from "./components/SetupEngineerView";
import { TelemetryCharts } from "./components/TelemetryCharts";
import { VirtualGaragePanel } from "./components/VirtualGaragePanel";
import type {
  BaselineResponse,
  CornerImpactItem,
  LocalIbtFile,
  SessionListItem,
  SimulateResponse,
} from "./types/api";

type WorkspaceTab = "engineer" | "simulator" | "compare" | "rsi";
export type ThemeId = "S4SGoldBlue" | "StealthDark" | "S4SGoldBlueLight";

const THEMES: ReadonlyArray<{ id: ThemeId; label: string; shortLabel: string }> = [
  { id: "S4SGoldBlue", label: "S4S Gold & Blue (Dark)", shortLabel: "Gold/Blue" },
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
  { id: "engineer", label: "Setup Engineer" },
  { id: "simulator", label: "Virtual Garage & Simulator" },
  { id: "compare", label: "Compare Sessions (A/B)" },
  { id: "rsi", label: "RSI Calibration" },
];

export function App() {
  const [theme, setTheme] = useState<ThemeId>(readStoredTheme);
  const [autoWatch, setAutoWatch] = useState<boolean>(readStoredAutoWatch);
  const [activeTab, setActiveTab] = useState<WorkspaceTab>("engineer");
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
  const [busyImport, setBusyImport] = useState<boolean>(false);
  const [loadingBaseline, setLoadingBaseline] = useState<boolean>(false);
  const [simulating, setSimulating] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const tabRefs = useRef<Record<WorkspaceTab, HTMLButtonElement | null>>({
    engineer: null,
    simulator: null,
    compare: null,
    rsi: null,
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
    const onStorage = (e: StorageEvent) => {
      if (e.key === "tenths-theme") {
        setTheme(readStoredTheme());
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
        setActiveTab("engineer");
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
            if (lf.is_ready === false) continue; // wait until iRacing stops writing the file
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

  // Debounced live simulation whenever baseline, targetValues, or calibration toggle changes
  useEffect(() => {
    if (!baseline || Object.keys(targetValues).length === 0) return;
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
          setSimData(res);
          setError(null);
        })
        .catch((err: unknown) => {
          if ((err as { name?: string })?.name === "AbortError") return;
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
      setActiveTab("engineer");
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

  const activeBadge = simData?.calibration ?? baseline?.calibration;

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <div className="brand-mark">10s</div>
            <div>
              <h1 className="brand-title">Tenths</h1>
              <p className="brand-sub">iRacing Virtual Setup &amp; Telemetry Simulator</p>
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
                    {s.car_name} @ {s.track_display_name} — {s.file_name}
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
                    Lap {l.lap_number} • {l.duration_sec.toFixed(3)}s{" "}
                    {l.is_clean ? "(Clean)" : `(Excluded: ${l.exclusion_reason})`}
                  </option>
                ))}
              </select>
            )}

            {activeBadge && (
              <span className={`badge ${activeBadge.status === "uncalibrated" ? "badge-blue" : "badge-green"}`}>
                {activeBadge.badge}
              </span>
            )}

            <div className="theme-switcher" role="group" aria-label="Color theme">
              {THEMES.map((item) => {
                const isActive = theme === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    className="theme-btn"
                    title={item.label}
                    aria-pressed={isActive}
                    onClick={() => setTheme(item.id)}
                  >
                    {item.id === "S4SGoldBlueLight" ? <Sun size={12} /> : <Moon size={12} />}
                    {item.shortLabel}
                  </button>
                );
              })}
            </div>

            <button type="button" className="btn btn-primary" onClick={() => setShowImport((v) => !v)}>
              <FolderPlus size={15} /> Load .ibt File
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
                {tab.id === "engineer" && <Wrench size={15} />}
                {tab.id === "simulator" && <Gauge size={15} />}
                {tab.id === "compare" && <GitCompare size={15} />}
                {tab.id === "rsi" && <BrainCircuit size={15} />}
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

        {/* Tab 1: Setup Engineer */}
        <div
          role="tabpanel"
          aria-labelledby="tab-engineer"
          hidden={activeTab !== "engineer"}
          tabIndex={activeTab === "engineer" ? 0 : undefined}
        >
          <div className="panel-body">
            {sessions.length === 0 && (workspaceLocalFiles.length > 0 || localFiles.length > 0) && (
              <div className="card no-print">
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
                  Click above to import your recent telemetry in one click, or pick an individual file in the loader panel.
                </p>
              </div>
            )}

            <SetupEngineerView
              sessionId={selectedSessionId}
              lapNumber={selectedLap}
              localFiles={localFiles}
              busyImport={busyImport}
              onImportPath={handleImportPath}
              onApplyToGarage={(sid, lapNum, targetVals) => {
                pendingOverrideRef.current = targetVals;
                setSelectedSessionId(sid);
                setSelectedLap(lapNum);
                setActiveTab("simulator");
                if (selectedSessionId === sid && selectedLap === lapNum) {
                  void loadSessionBaseline(sid, lapNum);
                }
              }}
            />
          </div>
        </div>

        {/* Tab 2: Virtual Garage & Simulator */}
        <div
          role="tabpanel"
          aria-labelledby="tab-simulator"
          hidden={activeTab !== "simulator"}
          tabIndex={activeTab === "simulator" && !baseline ? 0 : undefined}
        >
          <div className="panel-body">
            {sessions.length === 0 && localFiles.length > 0 && (
              <div className="card no-print">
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
                    Import All {localFiles.length} Local .ibt Files
                  </button>
                </div>
                <p style={{ margin: 0, fontSize: "0.86rem", color: "var(--text-muted)" }}>
                  Click above to import your telemetry in one click, or pick an individual file in the loader panel.
                </p>
              </div>
            )}

            {loadingBaseline && <div className="card">Loading lap telemetry &amp; garage setup...</div>}

            {baseline && !loadingBaseline && (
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
                        <CarFeelPanel simData={simData} />
                        <CornerBreakdownBar
                          corners={simData.corners}
                          selectedCornerNumber={selectedCornerNum}
                          onSelectCorner={(corner: CornerImpactItem | null) =>
                            setSelectedCornerNum(corner ? corner.corner_number : null)
                          }
                        />
                        <TelemetryCharts
                          simData={simData}
                          selectedCorner={
                            simData.corners.find((c) => c.corner_number === selectedCornerNum) ?? null
                          }
                          onClearCorner={() => setSelectedCornerNum(null)}
                          hasChanges={simData.garage_change_sheet.changes.length > 0}
                          theme={theme}
                        />
                        <GarageChangeSheetCard
                          simData={simData}
                          carName={baseline.session.car_name}
                          trackName={baseline.session.track_display_name}
                        />
                      </>
                    )}
                  </div>
                </div>
              </>
            )}
          </div>
        </div>

        {/* Tab 2: Compare Sessions (A/B) */}
        <div
          role="tabpanel"
          aria-labelledby="tab-compare"
          hidden={activeTab !== "compare"}
          tabIndex={activeTab === "compare" ? 0 : undefined}
        >
          <div className="panel-body">
            <CompareSessionsView
              sessions={sessions}
              onLoadDiffInGarage={(baseSessionId, baseLapNum, targetVals) => {
                pendingOverrideRef.current = targetVals;
                setSelectedSessionId(baseSessionId);
                setSelectedLap(baseLapNum);
                setActiveTab("simulator");
                if (selectedSessionId === baseSessionId && selectedLap === baseLapNum) {
                  void loadSessionBaseline(baseSessionId, baseLapNum);
                }
              }}
            />
          </div>
        </div>

        {/* Tab 3: RSI Calibration */}
        <div
          role="tabpanel"
          aria-labelledby="tab-rsi"
          hidden={activeTab !== "rsi"}
          tabIndex={activeTab === "rsi" ? 0 : undefined}
        >
          <div className="panel-body">
            <RsiCalibrationView
              carPath={baseline?.session.car_path ?? "fordmustanggt3"}
              trackName={baseline?.session.track_name}
              onCalibrated={() => {
                if (selectedSessionId != null) {
                  void loadSessionBaseline(selectedSessionId, selectedLap);
                }
              }}
            />
          </div>
        </div>
      </main>
    </div>
  );
}
export default App;
