import {
  Compass,
  FileSpreadsheet,
  RefreshCw,
  Settings,
  Upload,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import {
  fetchCrewContext,
  fetchSessions,
  fetchUserSettings,
  syncLibraryApi,
  updateUserSettings,
  uploadSessionFile,
} from "./api/client";
import { IbtReaderView } from "./components/IbtReaderView";
import { LeanEngineerView } from "./components/LeanEngineerView";
import { SettingsView } from "./components/SettingsView";
import { TenthsWordmark } from "./components/TenthsLogo";
import {
  applySettingsToDom,
  DEFAULT_SETTINGS,
  readCachedSettings,
  saveCachedSettings,
  SETTINGS_STORAGE_KEY,
} from "./utils/settings";
import { APP_VERSION } from "./utils/version";
import type {
  CrewContextResponse,
  SessionListItem,
  ThemeId,
  UserSettings,
} from "./types/api";

export type { ThemeId };

type WorkspaceTab = "reader" | "doe" | "settings";

const TABS: ReadonlyArray<{ id: WorkspaceTab; label: string }> = [
  { id: "reader", label: "Telemetry" },
  { id: "doe", label: "Engineer" },
  { id: "settings", label: "Settings" },
];

function clampWorkspaceTab(tab: string | undefined | null): WorkspaceTab {
  return tab === "doe" || tab === "settings" ? tab : "reader";
}

export function App() {
  const initialCacheRef = useRef<{ settings: UserSettings; hadLocalCache: boolean } | null>(null);
  if (initialCacheRef.current === null) {
    initialCacheRef.current = readCachedSettings();
  }

  const [settings, setSettings] = useState<UserSettings>(initialCacheRef.current.settings);
  const [savingSettings, setSavingSettings] = useState<boolean>(false);
  const [settingsNotice, setSettingsNotice] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<WorkspaceTab>(() =>
    clampWorkspaceTab(initialCacheRef.current?.settings.default_tab)
  );
  const userNavigatedTabRef = useRef<boolean>(false);
  const [sessions, setSessions] = useState<SessionListItem[]>([]);
  const [crewContext, setCrewContext] = useState<CrewContextResponse | null>(null);
  const [selectedSessionId, setSelectedSessionId] = useState<number | null>(null);
  const [selectedLap, setSelectedLap] = useState<number | undefined>(undefined);
  const [syncingLibrary, setSyncingLibrary] = useState<boolean>(false);
  const [syncBanner, setSyncBanner] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [telemetryCheckedSessionIds, setTelemetryCheckedSessionIds] = useState<number[]>([]);
  const [engLaunchIntent, setEngLaunchIntent] = useState<"brief" | "pad" | "debrief" | null>(null);
  const [engLaunchNonce, setEngLaunchNonce] = useState<number>(0);

  const tabRefs = useRef<Record<WorkspaceTab, HTMLButtonElement | null>>({
    reader: null,
    doe: null,
    settings: null,
  });
  const syncInFlightRef = useRef<boolean>(false);

  const theme = settings.theme;
  const units = settings.units;

  const refreshContextAndSessions = useCallback(async (preferSessionId?: number) => {
    try {
      const [sessList, ctx] = await Promise.all([fetchSessions(), fetchCrewContext()]);
      setSessions(sessList);
      setCrewContext(ctx);
      if (preferSessionId != null) {
        setSelectedSessionId(preferSessionId);
        setSelectedLap(undefined);
      } else if (sessList.length > 0) {
        setSelectedSessionId((prev) => prev ?? sessList[0].id);
      }
      setError(null);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Unable to connect to Tenths backend.");
    }
  }, []);

  const syncTelemetryInBackground = useCallback(
    async (explicit = false) => {
      if (syncInFlightRef.current) return;
      syncInFlightRef.current = true;
      if (explicit) setSyncingLibrary(true);
      try {
        const res = await syncLibraryApi();
        if (res.imported_count > 0 || res.auto_calibrated.length > 0) {
          await refreshContextAndSessions();
          if (res.imported_count > 0) {
            setSyncBanner(
              `Auto-absorbed ${res.imported_count} new run${res.imported_count === 1 ? "" : "s"} into Tenths memory.`
            );
          }
        } else if (explicit) {
          await refreshContextAndSessions();
        }
      } catch {
        // ignore transient polling errors
      } finally {
        syncInFlightRef.current = false;
        if (explicit) setSyncingLibrary(false);
      }
    },
    [refreshContextAndSessions]
  );

  useEffect(() => {
    applySettingsToDom(settings);
    saveCachedSettings(settings);
  }, [settings]);

  useEffect(() => {
    const controller = new AbortController();
    const hadLocalCache = initialCacheRef.current?.hadLocalCache ?? false;
    const cachedSettings = initialCacheRef.current?.settings ?? DEFAULT_SETTINGS;

    void fetchUserSettings(controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return;
        if (res.has_saved_settings) {
          setSettings(res.settings);
          saveCachedSettings(res.settings);
          if (!userNavigatedTabRef.current) {
            setActiveTab(clampWorkspaceTab(res.settings.default_tab));
          }
        } else if (hadLocalCache) {
          void updateUserSettings(cachedSettings);
        }
      })
      .catch(() => {
        // Offline fallback handled by cache
      });

    return () => controller.abort();
  }, []);

  useEffect(() => {
    const onStorage = (e: StorageEvent) => {
      if (e.key === SETTINGS_STORAGE_KEY || e.key === "tenths-theme" || e.key === "tenths-units") {
        setSettings(readCachedSettings().settings);
      }
    };
    window.addEventListener("storage", onStorage);
    return () => window.removeEventListener("storage", onStorage);
  }, []);

  useEffect(() => {
    void refreshContextAndSessions().then(() => syncTelemetryInBackground(true));
  }, [refreshContextAndSessions, syncTelemetryInBackground]);

  useEffect(() => {
    const interval = window.setInterval(() => {
      if (document.visibilityState === "visible") {
        void syncTelemetryInBackground(false);
      }
    }, 8000);
    return () => window.clearInterval(interval);
  }, [syncTelemetryInBackground]);

  const handleUploadFile = async (file: File) => {
    setSyncingLibrary(true);
    setError(null);
    try {
      const res = await uploadSessionFile(file);
      await refreshContextAndSessions(res.session_id);
      setSyncBanner(`Loaded ${res.file_name} and updated Tenths memory.`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Upload failed.");
    } finally {
      setSyncingLibrary(false);
    }
  };

  const handleTabKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const idx = TABS.findIndex((t) => t.id === activeTab);
    let nextIdx = idx >= 0 ? idx : 0;
    if (e.key === "ArrowRight") nextIdx = (nextIdx + 1) % TABS.length;
    else if (e.key === "ArrowLeft") nextIdx = (nextIdx - 1 + TABS.length) % TABS.length;
    else if (e.key === "Home") nextIdx = 0;
    else if (e.key === "End") nextIdx = TABS.length - 1;
    else return;

    e.preventDefault();
    const nextTab = TABS[nextIdx].id;
    userNavigatedTabRef.current = true;
    setActiveTab(nextTab);
    const btn = tabRefs.current[nextTab];
    btn?.focus();
    btn?.scrollIntoView({ block: "nearest", inline: "nearest" });
  };

  const handleUpdateSettings = useCallback((patch: Partial<UserSettings>) => {
    setSettings((prev) => {
      const next: UserSettings = { ...prev, ...patch };
      applySettingsToDom(next);
      saveCachedSettings(next);
      return next;
    });
    setSavingSettings(true);
    setSettingsNotice(null);
    void updateUserSettings(patch)
      .then((res) => {
        setSettings(res.settings);
        saveCachedSettings(res.settings);
        setSettingsNotice("Saved on this PC");
      })
      .catch(() => {
        setSettingsNotice("Saved locally (backend offline)");
      })
      .finally(() => {
        setSavingSettings(false);
      });
  }, []);

  const handleResetSettings = useCallback(() => {
    handleUpdateSettings(DEFAULT_SETTINGS);
  }, [handleUpdateSettings]);

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <div className="brand-lockup">
              <h1 className="sr-only">Tenths</h1>
              <TenthsWordmark theme={theme} className="brand-wordmark" />
              <p className="brand-sub">iRacing Telemetry &amp; Setup Workbench · v{APP_VERSION}</p>
            </div>
          </div>

          <div className="topbar-controls">
            <button
              type="button"
              className="btn btn-sm"
              title="Scan iRacing telemetry folder for new .ibt runs"
              disabled={syncingLibrary}
              onClick={() => void syncTelemetryInBackground(true)}
            >
              <RefreshCw size={14} className={syncingLibrary ? "spin" : undefined} />{" "}
              {syncingLibrary ? "Syncing..." : "Sync Runs"}
            </button>

            <label className="btn btn-sm" title="Upload an .ibt file from another folder" style={{ cursor: "pointer" }}>
              <Upload size={14} /> Upload .ibt
              <input
                type="file"
                accept=".ibt"
                style={{ display: "none" }}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void handleUploadFile(f);
                  e.target.value = "";
                }}
              />
            </label>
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
                onClick={() => {
                  userNavigatedTabRef.current = true;
                  setActiveTab(tab.id);
                }}
                {...(isSelected ? ({ focusgroupstart: "" } as Record<string, unknown>) : {})}
              >
                {tab.id === "reader" && <FileSpreadsheet size={15} />}
                {tab.id === "doe" && <Compass size={15} />}
                {tab.id === "settings" && <Settings size={15} />}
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

        {syncBanner && (
          <div
            className="alert-box alert-green"
            style={{
              marginBottom: "1rem",
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: "0.75rem",
            }}
          >
            <span>{syncBanner}</span>
            <button type="button" className="btn btn-sm" onClick={() => setSyncBanner(null)}>
              Dismiss
            </button>
          </div>
        )}

        {/* Tab 1: Telemetry Workbench (Runs, Multi-Lap Traces, Shocks, Car Setup, Stint) */}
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
              fontScale={settings.font_scale}
              highContrast={settings.high_contrast}
              onSelectLap={(lapNum) => setSelectedLap(lapNum)}
              onSelectSession={(sid, lapNum) => {
                setSelectedSessionId(sid);
                setSelectedLap(lapNum);
              }}
              onSessionMetaUpdated={(updated) => {
                setSessions((prev) =>
                  prev.map((item) => (item.id === updated.id ? { ...item, ...updated } : item))
                );
              }}
              onActiveSessionIdsChange={setTelemetryCheckedSessionIds}
              onOpenInEngineering={(sids, preferredTab) => {
                userNavigatedTabRef.current = true;
                setTelemetryCheckedSessionIds(sids);
                setEngLaunchIntent(preferredTab === "debrief" ? "debrief" : "brief");
                setEngLaunchNonce((n) => n + 1);
                setActiveTab("doe");
              }}
            />
          </div>
        </div>

        {/* Tab 2: Option A Lean Engineer */}
        <div
          role="tabpanel"
          aria-labelledby="tab-doe"
          hidden={activeTab !== "doe"}
          tabIndex={activeTab === "doe" ? 0 : undefined}
        >
          <div className="panel-body">
            <LeanEngineerView
              context={crewContext}
              units={units}
              theme={theme}
              fontScale={settings.font_scale}
              highContrast={settings.high_contrast}
              syncing={syncingLibrary}
              syncedSessionIds={telemetryCheckedSessionIds}
              initialIntent={engLaunchIntent}
              launchNonce={engLaunchNonce}
              onSyncNow={() => syncTelemetryInBackground(true)}
              onUploadFile={handleUploadFile}
              onOpenInTelemetry={(sids) => {
                userNavigatedTabRef.current = true;
                if (sids[0] != null) {
                  setSelectedSessionId(sids[0]);
                  setSelectedLap(undefined);
                }
                setActiveTab("reader");
              }}
            />
          </div>
        </div>

        {/* Tab 3: Settings */}
        <div
          role="tabpanel"
          aria-labelledby="tab-settings"
          hidden={activeTab !== "settings"}
          tabIndex={activeTab === "settings" ? 0 : undefined}
        >
          <div className="panel-body">
            <SettingsView
              settings={settings}
              saving={savingSettings}
              saveNotice={settingsNotice}
              onUpdate={handleUpdateSettings}
              onReset={handleResetSettings}
            />
          </div>
        </div>
      </main>
    </div>
  );
}
export default App;
