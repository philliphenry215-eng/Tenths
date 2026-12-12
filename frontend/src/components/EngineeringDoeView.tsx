import { useEffect, useMemo, useRef, useState } from "react";
import { Compass, FlaskConical, GitCompareArrows, ShieldAlert } from "lucide-react";
import { fetchCarTwinSummary, simulateEngineeringSetup } from "../api/client";
import type {
  CarTwinSummaryResponse,
  CrewContextResponse,
  EngineeringSimulateResponse,
  ThemeId,
} from "../types/api";
import { formatLapTime, type UnitSystem } from "../utils/units";
import { AbDebriefPanel } from "./AbDebriefPanel";
import { DoeLabView } from "./DoeLabView";
import { HybridSynthesizerPanel } from "./HybridSynthesizerPanel";
import { SetupDesignerPanel } from "./SetupDesignerPanel";

export type EngineeringSubTab = "designer" | "debrief" | "optimizer" | "tech";

interface SavedEngDraft {
  baselineSessionId: number;
  trackName: string;
  draftKnobs: Record<string, number>;
  draftLabel: string | null;
  donorSummary: string[];
}

function draftStorageKey(carPath: string): string {
  return `tenths-eng-draft:${carPath}`;
}

function readSavedDraft(carPath: string): SavedEngDraft | null {
  if (!carPath) return null;
  try {
    const raw = localStorage.getItem(draftStorageKey(carPath));
    if (!raw) return null;
    const parsed = JSON.parse(raw) as SavedEngDraft;
    if (parsed && typeof parsed.baselineSessionId === "number" && parsed.draftKnobs) {
      return parsed;
    }
  } catch {
    // ignore storage errors
  }
  return null;
}

function writeSavedDraft(carPath: string, draft: SavedEngDraft | null): void {
  if (!carPath) return;
  try {
    if (draft == null) {
      localStorage.removeItem(draftStorageKey(carPath));
    } else {
      localStorage.setItem(draftStorageKey(carPath), JSON.stringify(draft));
    }
  } catch {
    // ignore storage errors
  }
}

interface EngineeringDoeViewProps {
  context: CrewContextResponse | null;
  units: UnitSystem;
  theme: ThemeId;
  fontScale?: number;
  highContrast?: boolean;
  syncing: boolean;
  syncedSessionIds?: number[];
  initialSubTab?: EngineeringSubTab | null;
  launchNonce?: number;
  onSyncNow: () => Promise<void>;
  onUploadFile: (file: File) => Promise<void>;
  onOpenInTelemetry?: (sessionIds: number[]) => void;
}

export function EngineeringDoeView({
  context,
  units,
  theme,
  fontScale = 1,
  highContrast = false,
  syncing,
  syncedSessionIds = [],
  initialSubTab = null,
  launchNonce = 0,
  onSyncNow,
  onUploadFile,
  onOpenInTelemetry,
}: EngineeringDoeViewProps) {
  const cars = useMemo(() => context?.cars ?? [], [context]);
  const [selectedCarPath, setSelectedCarPath] = useState<string>("");
  const [selectedTrackName, setSelectedTrackName] = useState<string>("");
  const [baselineSessionId, setBaselineSessionId] = useState<number | null>(null);
  const [activeSubTab, setActiveSubTab] = useState<EngineeringSubTab>(initialSubTab ?? "designer");

  const [twinSummary, setTwinSummary] = useState<CarTwinSummaryResponse | null>(null);
  const [twinLoading, setTwinLoading] = useState<boolean>(false);
  const [twinError, setTwinError] = useState<string | null>(null);

  const [draftKnobs, setDraftKnobs] = useState<Record<string, number>>({});
  const [draftLabel, setDraftLabel] = useState<string | null>(null);
  const [donorSummary, setDonorSummary] = useState<string[]>([]);
  const [simResult, setSimResult] = useState<EngineeringSimulateResponse | null>(null);
  const [simLoading, setSimLoading] = useState<boolean>(false);
  const [seedDoeFactorKeys, setSeedDoeFactorKeys] = useState<string[] | null>(null);

  const pendingKnobsOverrideRef = useRef<{
    baseId: number;
    knobs: Record<string, number>;
    label: string | null;
    summary: string[];
  } | null>(null);
  const customDraftBaseIdRef = useRef<number | null>(null);
  const draftKnobsRef = useRef<Record<string, number>>({});
  draftKnobsRef.current = draftKnobs;
  const lastLaunchNonceRef = useRef<number>(0);

  // Sync launch subtab & Telemetry selection ONLY on explicit Telemetry "Engineering ->" launch or cold boot
  useEffect(() => {
    if (!context || cars.length === 0) return;

    const isExplicitLaunch = launchNonce > lastLaunchNonceRef.current;
    if (isExplicitLaunch) {
      lastLaunchNonceRef.current = launchNonce;
      if (initialSubTab) {
        setActiveSubTab(initialSubTab);
      }
      if (syncedSessionIds.length > 0) {
        const targetId = syncedSessionIds[0];
        for (const car of cars) {
          for (const tr of car.tracks) {
            if (tr.past_setups.some((p) => p.session_id === targetId)) {
              setSelectedCarPath(car.car_path);
              setSelectedTrackName(tr.track_name);
              const saved = readSavedDraft(car.car_path);
              if (saved && saved.baselineSessionId === targetId) {
                customDraftBaseIdRef.current = saved.baselineSessionId;
                setDraftKnobs(saved.draftKnobs);
                setDraftLabel(saved.draftLabel);
                setDonorSummary(saved.donorSummary ?? []);
              } else {
                customDraftBaseIdRef.current = null;
                setDraftLabel(null);
                setDonorSummary([]);
              }
              setBaselineSessionId(targetId);
              return;
            }
          }
        }
      }
    }

    // Initial boot selection (never overrides an active car/track/custom draft!)
    if (!selectedCarPath) {
      const targetId = syncedSessionIds[0];
      if (targetId != null) {
        for (const car of cars) {
          for (const tr of car.tracks) {
            if (tr.past_setups.some((p) => p.session_id === targetId)) {
              setSelectedCarPath(car.car_path);
              setSelectedTrackName(tr.track_name);
              const saved = readSavedDraft(car.car_path);
              if (saved) {
                customDraftBaseIdRef.current = saved.baselineSessionId;
                setBaselineSessionId(saved.baselineSessionId);
                setSelectedTrackName(saved.trackName || tr.track_name);
                setDraftKnobs(saved.draftKnobs);
                setDraftLabel(saved.draftLabel);
                setDonorSummary(saved.donorSummary ?? []);
              } else {
                setBaselineSessionId(targetId);
              }
              return;
            }
          }
        }
      }
      const firstCar = cars[0];
      setSelectedCarPath(firstCar.car_path);
      const saved = readSavedDraft(firstCar.car_path);
      if (saved) {
        customDraftBaseIdRef.current = saved.baselineSessionId;
        setBaselineSessionId(saved.baselineSessionId);
        setSelectedTrackName(saved.trackName || firstCar.tracks[0]?.track_name || "");
        setDraftKnobs(saved.draftKnobs);
        setDraftLabel(saved.draftLabel);
        setDonorSummary(saved.donorSummary ?? []);
      } else if (firstCar.tracks.length > 0) {
        setSelectedTrackName(firstCar.tracks[0].track_name);
      }
    }
  }, [cars, syncedSessionIds, launchNonce, initialSubTab, selectedCarPath]);

  const activeCar = useMemo(
    () => cars.find((c) => c.car_path === selectedCarPath) ?? cars[0] ?? null,
    [cars, selectedCarPath]
  );

  // Fetch Car-Wide Digital Twin summary when Car, Track, or Baseline Run changes
  useEffect(() => {
    if (!activeCar) {
      setTwinSummary(null);
      return;
    }
    const controller = new AbortController();
    setTwinLoading(true);
    setTwinError(null);
    void fetchCarTwinSummary(activeCar.car_path, selectedTrackName || null, baselineSessionId, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return;
        setTwinSummary(res);
        const resolvedBaseId = res.baseline_session_id ?? baselineSessionId;
        if (res.baseline_session_id != null && res.baseline_session_id !== baselineSessionId) {
          setBaselineSessionId(res.baseline_session_id);
        }

        const pending = pendingKnobsOverrideRef.current;
        if (pending && (resolvedBaseId == null || pending.baseId === resolvedBaseId)) {
          const merged = { ...res.baseline_knobs, ...pending.knobs };
          pendingKnobsOverrideRef.current = null;
          customDraftBaseIdRef.current = resolvedBaseId;
          setDraftKnobs(merged);
          setDraftLabel(pending.label);
          setDonorSummary(pending.summary);
          if (resolvedBaseId != null) {
            writeSavedDraft(activeCar.car_path, {
              baselineSessionId: resolvedBaseId,
              trackName: selectedTrackName,
              draftKnobs: merged,
              draftLabel: pending.label,
              donorSummary: pending.summary,
            });
          }
        } else if (resolvedBaseId != null && customDraftBaseIdRef.current === resolvedBaseId) {
          // Preserve existing engineered draft across background refreshes
          setDraftKnobs((prev) => ({ ...res.baseline_knobs, ...(Object.keys(prev).length > 0 ? prev : draftKnobsRef.current) }));
        } else {
          setDraftKnobs({ ...res.baseline_knobs });
          setDraftLabel(null);
          setDonorSummary([]);
        }
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || (err as { name?: string })?.name === "AbortError") return;
        setTwinError(err instanceof Error ? err.message : "Failed to fit Car Digital Twin.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setTwinLoading(false);
      });
    return () => controller.abort();
  }, [activeCar?.car_path, selectedTrackName, baselineSessionId, context?.total_sessions]);

  // Debounced live simulation whenever draftKnobs change
  useEffect(() => {
    if (!twinSummary || twinSummary.baseline_session_id == null) {
      setSimResult(null);
      return;
    }
    const baseId = twinSummary.baseline_session_id;
    const carPath = twinSummary.car_path;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      setSimLoading(true);
      void simulateEngineeringSetup(
        {
          car_path: carPath,
          baseline_session_id: baseId,
          target_knobs: draftKnobs,
        },
        controller.signal
      )
        .then((res) => {
          if (!controller.signal.aborted) setSimResult(res);
        })
        .catch(() => {
          // Ignore transient aborts during rapid click stepping
        })
        .finally(() => {
          if (!controller.signal.aborted) setSimLoading(false);
        });
    }, 90);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [twinSummary, draftKnobs]);

  const handleLoadInDesigner = (
    targetKnobs: Record<string, number>,
    baseId?: number,
    label?: string,
    summaryLines?: string[]
  ) => {
    const resolvedBase = baseId ?? baselineSessionId ?? twinSummary?.baseline_session_id ?? null;
    const nextLabel = label ?? "Engineered Concept";
    const nextSummary = summaryLines ?? [];

    if (resolvedBase != null && resolvedBase !== baselineSessionId) {
      pendingKnobsOverrideRef.current = {
        baseId: resolvedBase,
        knobs: targetKnobs,
        label: nextLabel,
        summary: nextSummary,
      };
      customDraftBaseIdRef.current = resolvedBase;
      setBaselineSessionId(resolvedBase);
    } else if (twinSummary && resolvedBase != null) {
      const merged = { ...twinSummary.baseline_knobs, ...targetKnobs };
      customDraftBaseIdRef.current = resolvedBase;
      setDraftKnobs(merged);
      setDraftLabel(nextLabel);
      setDonorSummary(nextSummary);
      writeSavedDraft(twinSummary.car_path, {
        baselineSessionId: resolvedBase,
        trackName: selectedTrackName,
        draftKnobs: merged,
        draftLabel: nextLabel,
        donorSummary: nextSummary,
      });
    }
    setActiveSubTab("designer");
  };

  const handleClearDraftAndReset = () => {
    if (!twinSummary) return;
    customDraftBaseIdRef.current = null;
    pendingKnobsOverrideRef.current = null;
    setDraftLabel(null);
    setDonorSummary([]);
    setDraftKnobs({ ...twinSummary.baseline_knobs });
    writeSavedDraft(twinSummary.car_path, null);
  };

  if (!context || cars.length === 0) {
    return (
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">
            <Compass size={18} style={{ color: "var(--accent)" }} /> Engineering &amp; DOE Ready
          </h2>
          <button type="button" className="btn btn-primary" disabled={syncing} onClick={() => void onSyncNow()}>
            {syncing ? "Scanning Telemetry..." : "Scan iRacing Folder"}
          </button>
        </div>
        <p style={{ margin: "0 0 0.75rem", color: "var(--text-muted)", fontSize: "0.9rem" }}>
          Import one or more <code>.ibt</code> telemetry runs to train the Car-Wide 4-Corner Digital Twin, run A/B
          setup debriefs, and build orthogonal DOE test plans.
        </p>
        <label className="btn btn-sm" style={{ cursor: "pointer" }}>
          Upload .ibt File
          <input
            type="file"
            accept=".ibt"
            style={{ display: "none" }}
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) void onUploadFile(file);
              e.currentTarget.value = "";
            }}
          />
        </label>
      </div>
    );
  }

  return (
    <div className="eng-shell" style={{ display: "flex", flexDirection: "column", gap: "0.85rem" }}>
      {/* Unified Engineering Header Strip */}
      <section className="cmd-strip" aria-label="Engineering Car, Track and Sub-Tabs">
        <div className="cmd-strip-left" style={{ flexWrap: "wrap", gap: "0.5rem" }}>
          <label className="cmd-pill-select">
            <span className="cmd-pill-select-label">Car</span>
            <select
              aria-label="Engineering Car"
              value={activeCar?.car_path ?? ""}
              onChange={(e) => {
                const nextCar = e.target.value;
                setSelectedCarPath(nextCar);
                const saved = readSavedDraft(nextCar);
                if (saved) {
                  customDraftBaseIdRef.current = saved.baselineSessionId;
                  setSelectedTrackName(saved.trackName || "");
                  setBaselineSessionId(saved.baselineSessionId);
                  setDraftKnobs(saved.draftKnobs);
                  setDraftLabel(saved.draftLabel);
                  setDonorSummary(saved.donorSummary ?? []);
                } else {
                  customDraftBaseIdRef.current = null;
                  setSelectedTrackName("");
                  setBaselineSessionId(null);
                  setDraftLabel(null);
                  setDonorSummary([]);
                }
                setSeedDoeFactorKeys(null);
              }}
            >
              {cars.map((c) => (
                <option key={c.car_path} value={c.car_path}>
                  {c.car_name} ({c.session_count})
                </option>
              ))}
            </select>
          </label>

          <label className="cmd-pill-select">
            <span className="cmd-pill-select-label">Track</span>
            <select
              aria-label="Engineering Track"
              value={selectedTrackName}
              onChange={(e) => {
                setSelectedTrackName(e.target.value);
                customDraftBaseIdRef.current = null;
                setBaselineSessionId(null);
                setDraftLabel(null);
                setDonorSummary([]);
                if (activeCar) writeSavedDraft(activeCar.car_path, null);
              }}
            >
              {(activeCar?.tracks ?? []).map((t) => (
                <option key={t.track_name} value={t.track_name}>
                  {t.track_display_name}
                  {t.best_lap_time_sec ? ` (${formatLapTime(t.best_lap_time_sec)})` : ` (${t.session_count})`}
                </option>
              ))}
            </select>
          </label>

          {twinSummary && twinSummary.sessions.length > 0 && activeSubTab === "designer" && (
            <label className="cmd-pill-select">
              <span className="cmd-pill-select-label">Baseline Run</span>
              <select
                aria-label="Baseline Run"
                value={baselineSessionId ?? twinSummary.baseline_session_id ?? ""}
                onChange={(e) => {
                  const nextId = Number(e.target.value);
                  customDraftBaseIdRef.current = null;
                  setDraftLabel(null);
                  setDonorSummary([]);
                  if (activeCar) writeSavedDraft(activeCar.car_path, null);
                  setBaselineSessionId(nextId);
                }}
              >
                {twinSummary.sessions.map((s) => (
                  <option key={s.id} value={s.id}>
                    {(s.setup_name || s.file_name || `Run ${s.id}`) +
                      (s.best_clean_lap_time_sec ? ` · ${formatLapTime(s.best_clean_lap_time_sec)}` : "") +
                      (s.track_display_name ? ` (${s.track_display_name})` : "")}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>

        <div className="eng-subtabs" role="tablist" aria-label="Engineering and DOE Sections">
          {(
            [
              ["designer", "4-Corner Setup Designer", Compass],
              ["debrief", "A/B Setup Debrief", GitCompareArrows],
              ["optimizer", "DOE Optimizer & Matrix", FlaskConical],
              ["tech", "Tech Limits & Runs", ShieldAlert],
            ] as const
          ).map(([id, label, Icon]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={activeSubTab === id}
              className="eng-subtab-btn"
              onClick={() => setActiveSubTab(id)}
            >
              <Icon size={14} /> {label}
            </button>
          ))}
        </div>
      </section>

      {twinError && <div className="alert-box alert-red">{twinError}</div>}

      {activeSubTab === "designer" && (
        <>
          {twinLoading && !twinSummary ? (
            <div className="card">Training Car-Wide 4-Corner Digital Twin across car history...</div>
          ) : twinSummary ? (
            <SetupDesignerPanel
              twinSummary={twinSummary}
              simResult={simResult}
              simLoading={simLoading}
              draftKnobs={draftKnobs}
              draftLabel={draftLabel}
              donorSummary={donorSummary}
              units={units}
              onKnobChange={(k, v) => {
                const resolvedBase = twinSummary.baseline_session_id;
                const next = { ...draftKnobs, [k]: v };
                if (resolvedBase != null) {
                  customDraftBaseIdRef.current = resolvedBase;
                  writeSavedDraft(twinSummary.car_path, {
                    baselineSessionId: resolvedBase,
                    trackName: selectedTrackName,
                    draftKnobs: next,
                    draftLabel: draftLabel ?? "Custom Manual Tune",
                    donorSummary,
                  });
                }
                setDraftKnobs(next);
              }}
              onResetKnobs={handleClearDraftAndReset}
              onSendChangedToDoe={(keys) => {
                setSeedDoeFactorKeys(keys);
                setActiveSubTab("optimizer");
              }}
            />
          ) : null}
        </>
      )}

      {activeSubTab === "debrief" && twinSummary && (
        <AbDebriefPanel
          sessions={twinSummary.sessions}
          knobSpecs={twinSummary.knob_specs}
          syncedSessionIds={syncedSessionIds}
          units={units}
          onDesignFromSetup={(baseId, targetKnobs, label, summaryLines) =>
            handleLoadInDesigner(targetKnobs, baseId, label, summaryLines)
          }
          onOpenInTelemetry={onOpenInTelemetry}
        />
      )}

      {activeSubTab === "optimizer" && (
        <div style={{ display: "flex", flexDirection: "column", gap: "0.9rem" }}>
          {activeCar && selectedTrackName && twinSummary && (
            <HybridSynthesizerPanel
              carPath={activeCar.car_path}
              trackName={selectedTrackName}
              knobSpecs={twinSummary.knob_specs}
              units={units}
              refreshKey={context?.total_sessions ?? 0}
              onLoadHybridInDesigner={(targetKnobs, baseId, label, summaryLines) =>
                handleLoadInDesigner(targetKnobs, baseId, label, summaryLines)
              }
            />
          )}
          <DoeLabView
            context={context}
            units={units}
            theme={theme}
            fontScale={fontScale}
            highContrast={highContrast}
            syncing={syncing}
            onSyncNow={onSyncNow}
            onUploadFile={onUploadFile}
            embeddedSection="optimizer"
            selectedCarPathOverride={activeCar?.car_path}
            selectedTrackNameOverride={selectedTrackName}
            onLoadInDesigner={(targetKnobs, baseId, label, summaryLines) =>
              handleLoadInDesigner(targetKnobs, baseId, label, summaryLines)
            }
            seedFactorKeys={seedDoeFactorKeys}
          />
        </div>
      )}

      {activeSubTab === "tech" && (
        <DoeLabView
          context={context}
          units={units}
          theme={theme}
          fontScale={fontScale}
          highContrast={highContrast}
          syncing={syncing}
          onSyncNow={onSyncNow}
          onUploadFile={onUploadFile}
          embeddedSection="tech_runs"
          selectedCarPathOverride={activeCar?.car_path}
          selectedTrackNameOverride={selectedTrackName}
          onLoadInDesigner={handleLoadInDesigner}
        />
      )}
    </div>
  );
}
