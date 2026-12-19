import {
  Compass,
  Download,
  FileSpreadsheet,
  RefreshCw,
  Settings,
  Upload,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState, type KeyboardEvent } from "react";
import {
  checkForUpdatesApi,
  fetchCrewContext,
  fetchSessions,
  fetchUpdateStatusApi,
  fetchUserSettings,
  installUpdateApi,
  startUpdateDownloadApi,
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
  UpdateCheckResponse,
  UpdateDownloadStatus,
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
  const [libraryRevision, setLibraryRevision] = useState<number>(0);
  const [engLaunchIntent, setEngLaunchIntent] = useState<"brief" | "pad" | "debrief" | null>(null);
  const [engLaunchNonce, setEngLaunchNonce] = useState<number>(0);
  const [updateInfo, setUpdateInfo] = useState<UpdateCheckResponse | null>(null);
  const [updateStatus, setUpdateStatus] = useState<UpdateDownloadStatus | null>(null);
  const [checkingUpdate, setCheckingUpdate] = useState<boolean>(false);
  const [dismissedUpdateVer, setDismissedUpdateVer] = useState<string | null>(null);
  const [showUpdateNotes, setShowUpdateNotes] = useState<boolean>(false);
  const autoInstallRequestedRef = useRef<boolean>(false);

  const tabRefs = useRef<Record<WorkspaceTab, HTMLButtonElement | null>>({
    reader: null,
    doe: null,
    settings: null,
  });
  const syncInFlightRef = useRef<boolean>(false);
  const lastFocusSyncRef = useRef<number>(0);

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
          setLibraryRevision((r) => r + 1);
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
    const triggerInstantSync = () => {
      if (document.visibilityState !== "visible") return;
      const now = Date.now();
      if (now - lastFocusSyncRef.current < 2000) return;
      lastFocusSyncRef.current = now;
      void syncTelemetryInBackground(false);
    };
    window.addEventListener("focus", triggerInstantSync);
    document.addEventListener("visibilitychange", triggerInstantSync);
    return () => {
      window.clearInterval(interval);
      window.removeEventListener("focus", triggerInstantSync);
      document.removeEventListener("visibilitychange", triggerInstantSync);
    };
  }, [syncTelemetryInBackground]);

  const handleUploadFile = async (file: File) => {
    setSyncingLibrary(true);
    setError(null);
    try {
      const res = await uploadSessionFile(file);
      await refreshContextAndSessions(res.session_id);
      setLibraryRevision((r) => r + 1);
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

  const handleCheckUpdates = useCallback(async (force = false) => {
    setCheckingUpdate(true);
    try {
      const res = await checkForUpdatesApi(force);
      setUpdateInfo(res);
      if (force) setDismissedUpdateVer(null);
    } catch {
      // Quietly ignore offline errors during background check
    } finally {
      setCheckingUpdate(false);
    }
  }, []);

  const handleDownloadAndInstallUpdate = useCallback(async () => {
    autoInstallRequestedRef.current = true;
    try {
      const st = await startUpdateDownloadApi();
      setUpdateStatus(st);
      if (st.state === "ready") {
        autoInstallRequestedRef.current = false;
        const inst = await installUpdateApi();
        setUpdateStatus((prev) => (prev ? { ...prev, state: "installing" } : prev));
        if (!inst.exiting) {
          setSyncBanner(`Launched silent installer (${inst.installer_path}).`);
        }
      }
    } catch (err: unknown) {
      autoInstallRequestedRef.current = false;
      setUpdateStatus({
        state: "error",
        version: updateInfo?.latest_version ?? null,
        downloaded_bytes: 0,
        total_bytes: 0,
        progress_pct: 0,
        sha256: null,
        checksum_verified: false,
        downloaded_path: null,
        error: err instanceof Error ? err.message : "Could not start update download.",
      });
    }
  }, [updateInfo?.latest_version]);

  // Quiet background update check on startup
  useEffect(() => {
    const timer = window.setTimeout(() => {
      void handleCheckUpdates(false);
    }, 1500);
    return () => window.clearTimeout(timer);
  }, [handleCheckUpdates]);

  // Poll update download progress until ready/error, then launch installer
  useEffect(() => {
    if (!updateStatus || (updateStatus.state !== "downloading" && updateStatus.state !== "verifying")) {
      return;
    }
    const ctrl = new AbortController();
    const timer = window.setInterval(() => {
      void fetchUpdateStatusApi(ctrl.signal)
        .then(async (st) => {
          if (ctrl.signal.aborted) return;
          setUpdateStatus(st);
          if (st.state === "ready" && autoInstallRequestedRef.current) {
            autoInstallRequestedRef.current = false;
            try {
              const inst = await installUpdateApi();
              setUpdateStatus((prev) => (prev ? { ...prev, state: "installing" } : prev));
              if (!inst.exiting) {
                setSyncBanner(`Launched silent installer (${inst.installer_path}).`);
              }
            } catch (err: unknown) {
              setUpdateStatus((prev) =>
                prev
                  ? {
                      ...prev,
                      state: "error",
                      error: err instanceof Error ? err.message : "Failed to launch installer.",
                    }
                  : prev
              );
            }
          }
        })
        .catch(() => {
          /* ignore aborted poll */
        });
    }, 500);
    return () => {
      window.clearInterval(timer);
      ctrl.abort();
    };
  }, [updateStatus]);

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
        {updateInfo?.update_available && dismissedUpdateVer !== updateInfo.latest_version && (
          <div className="update-banner" role="region" aria-label="Software update available">
            <div className="update-banner-main">
              <div className="update-banner-copy">
                <span className="badge badge-amber num">Update Ready</span>
                <strong>Tenths v{updateInfo.latest_version} is available</strong>
                <span style={{ color: "var(--text-muted)", fontSize: "0.82rem" }}>
                  (installed: v{updateInfo.current_version} — setups &amp; telemetry stay untouched)
                </span>
              </div>
              <div className="update-banner-actions">
                {updateInfo.release_notes && (
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => setShowUpdateNotes((v) => !v)}
                  >
                    {showUpdateNotes ? "Hide Notes" : "What's New"}
                  </button>
                )}
                {updateStatus?.state === "downloading" || updateStatus?.state === "verifying" ? (
                  <span className="badge badge-blue num">
                    {updateStatus.state === "verifying"
                      ? "Verifying SHA-256..."
                      : `Downloading ${updateStatus.progress_pct.toFixed(0)}%`}
                  </span>
                ) : updateStatus?.state === "installing" ? (
                  <span className="badge badge-green">Installing &amp; Restarting...</span>
                ) : (
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    onClick={() => void handleDownloadAndInstallUpdate()}
                  >
                    <Download size={13} /> Download &amp; Install
                  </button>
                )}
                <button
                  type="button"
                  className="btn btn-sm"
                  onClick={() => setDismissedUpdateVer(updateInfo.latest_version)}
                >
                  Later
                </button>
              </div>
            </div>
            {(updateStatus?.state === "downloading" || updateStatus?.state === "verifying") && (
              <div className="update-progress-track">
                <div
                  className="update-progress-fill"
                  style={{ width: `${Math.max(4, updateStatus.progress_pct)}%` }}
                />
              </div>
            )}
            {updateStatus?.state === "error" && updateStatus.error && (
              <div style={{ fontSize: "0.78rem", color: "var(--status-red)" }}>
                Update failed: {updateStatus.error}
              </div>
            )}
            {showUpdateNotes && updateInfo.release_notes && (
              <pre className="update-notes-box">{updateInfo.release_notes}</pre>
            )}
          </div>
        )}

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
              libraryRevision={libraryRevision}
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
              updateInfo={updateInfo}
              updateStatus={updateStatus}
              checkingUpdate={checkingUpdate}
              onCheckUpdates={() => void handleCheckUpdates(true)}
              onDownloadAndInstall={() => void handleDownloadAndInstallUpdate()}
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
