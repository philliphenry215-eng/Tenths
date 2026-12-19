import {
  Activity,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Compass,
  FlaskConical,
  Gauge,
  GitCompareArrows,
  Layers,
  Route,
  ShieldCheck,
  Sliders,
  Timer,
  Wind,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  fetchCarTwinSummary,
  fetchLeanEngineerBrief,
  saveEngineerStintPrefs,
  simulateEngineeringSetup,
} from "../api/client";
import type { ThemeId } from "../App";
import type {
  CarTwinSummaryResponse,
  CrewContextResponse,
  EngineeringSimulateResponse,
  LeanEngineerBriefResponse,
  LeanEngineerChangeItem,
  LeanEngineerMove,
} from "../types/api";
import {
  formatLapTime,
  formatLengthMm,
  formatSetupParam,
  formatSpeedKph,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";
import { AbDebriefPanel } from "./AbDebriefPanel";
import { SetupDesignerPanel } from "./SetupDesignerPanel";
import { TechLimitsPanel } from "./TechLimitsPanel";

export type LeanEngineerSubTab = "brief" | "pad" | "plan" | "tech";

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

interface LeanEngineerViewProps {
  context: CrewContextResponse | null;
  units: UnitSystem;
  theme: ThemeId;
  fontScale?: number;
  highContrast?: boolean;
  syncing: boolean;
  libraryRevision?: number;
  syncedSessionIds?: number[];
  initialIntent?: "brief" | "pad" | "debrief" | null;
  launchNonce?: number;
  onSyncNow: () => Promise<void>;
  onUploadFile: (file: File) => Promise<void>;
  onOpenInTelemetry?: (sessionIds: number[]) => void;
}

function formatChangeVal(val: number, unit: string, units: UnitSystem): string {
  if (unit === "mm" || unit === "deg" || unit === "N/mm" || unit === "kPa" || unit === "%") {
    return formatSetupParam(val, unit, 1, units);
  }
  if (!unit) return Number.isInteger(val) ? String(val) : val.toFixed(2);
  return `${Number.isInteger(val) ? val : val.toFixed(2)} ${unit}`;
}

function formatTrackDist(km: number | undefined | null, units: UnitSystem): string {
  if (km == null || !Number.isFinite(km) || km <= 0) return "—";
  return units === "standard" ? `${(km * 0.621371).toFixed(2)} mi` : `${km.toFixed(2)} km`;
}

export function LeanEngineerView({
  context,
  units,
  libraryRevision = 0,
  syncedSessionIds = [],
  initialIntent = null,
  launchNonce = 0,
  onOpenInTelemetry,
}: LeanEngineerViewProps) {
  const cars = useMemo(() => context?.cars ?? [], [context]);
  const [selectedCarPath, setSelectedCarPath] = useState<string>("");
  const [selectedTrackName, setSelectedTrackName] = useState<string>("");
  const [baselineSessionId, setBaselineSessionId] = useState<number | null>(null);
  const [subTab, setSubTab] = useState<LeanEngineerSubTab>("brief");
  const [openDebrief, setOpenDebrief] = useState<boolean>(false);
  const [rulesRefreshTick, setRulesRefreshTick] = useState<number>(0);

  // Engineer brief state
  const [brief, setBrief] = useState<LeanEngineerBriefResponse | null>(null);
  const [loadingBrief, setLoadingBrief] = useState<boolean>(false);
  const [briefError, setBriefError] = useState<string | null>(null);

  // Stint prefs local controls
  const [modeDraft, setModeDraft] = useState<"qualifying" | "long_run">("long_run");
  const [qualLapsDraft, setQualLapsDraft] = useState<number>(2);
  const [longRunLapsDraft, setLongRunLapsDraft] = useState<number>(50);
  const [savingPrefs, setSavingPrefs] = useState<boolean>(false);

  // 4-Corner Setup Pad + Car-Wide Twin state
  const [twinSummary, setTwinSummary] = useState<CarTwinSummaryResponse | null>(null);
  const [twinLoading, setTwinLoading] = useState<boolean>(false);
  const [draftKnobs, setDraftKnobs] = useState<Record<string, number>>({});
  const [draftLabel, setDraftLabel] = useState<string | null>(null);
  const [donorSummary, setDonorSummary] = useState<string[]>([]);
  const [simResult, setSimResult] = useState<EngineeringSimulateResponse | null>(null);
  const [simLoading, setSimLoading] = useState<boolean>(false);
  const customDraftBaseRef = useRef<number | null>(null);
  const lastLaunchNonceRef = useRef<number>(0);

  // Initialize car & track from context
  useEffect(() => {
    if (cars.length === 0) return;
    if (!selectedCarPath || !cars.some((c) => c.car_path === selectedCarPath)) {
      setSelectedCarPath(cars[0].car_path);
    }
  }, [cars, selectedCarPath]);

  const activeCar = useMemo(
    () => cars.find((c) => c.car_path === selectedCarPath) ?? cars[0] ?? null,
    [cars, selectedCarPath]
  );

  const activeTrackMeta = useMemo(
    () => activeCar?.tracks.find((t) => t.track_name === selectedTrackName) ?? null,
    [activeCar, selectedTrackName]
  );
  const activeTrackSessionCount = activeTrackMeta?.session_count ?? 0;
  const activeTrackLatestSessionId = activeTrackMeta?.latest_session_id ?? 0;

  useEffect(() => {
    if (!activeCar || activeCar.tracks.length === 0) {
      setSelectedTrackName("");
      return;
    }
    if (!selectedTrackName || !activeCar.tracks.some((t) => t.track_name === selectedTrackName)) {
      setSelectedTrackName(activeCar.tracks[0].track_name);
    }
  }, [activeCar, selectedTrackName]);

  // Honor launch from Telemetry -> Engineer button
  useEffect(() => {
    if (!launchNonce || launchNonce === lastLaunchNonceRef.current) return;
    lastLaunchNonceRef.current = launchNonce;
    if (syncedSessionIds[0] != null) {
      setBaselineSessionId(syncedSessionIds[0]);
    }
    if (initialIntent === "pad") {
      setSubTab("pad");
    } else if (initialIntent === "debrief") {
      setSubTab("brief");
      setOpenDebrief(true);
    } else {
      setSubTab("brief");
    }
  }, [launchNonce, initialIntent, syncedSessionIds]);

  // Load Lean Engineer Brief
  const loadBrief = useCallback(
    async (modeOvr?: "qualifying" | "long_run", signal?: AbortSignal) => {
      if (!selectedCarPath || !selectedTrackName) {
        setBrief(null);
        return;
      }
      setLoadingBrief(true);
      setBriefError(null);
      try {
        void rulesRefreshTick;
        void libraryRevision;
        void activeTrackSessionCount;
        void activeTrackLatestSessionId;
        const res = await fetchLeanEngineerBrief(selectedCarPath, selectedTrackName, {
          baselineSessionId,
          mode: modeOvr,
          signal,
        });
        if (signal?.aborted) return;
        setBrief(res);
        setModeDraft(res.stint_prefs.active_mode);
        setQualLapsDraft(res.stint_prefs.qual_laps);
        setLongRunLapsDraft(res.stint_prefs.long_run_laps);
      } catch (err: unknown) {
        if ((err as { name?: string })?.name === "AbortError") return;
        setBriefError(err instanceof Error ? err.message : "Could not load Engineer briefing.");
      } finally {
        if (!signal?.aborted) setLoadingBrief(false);
      }
    },
    [
      selectedCarPath,
      selectedTrackName,
      baselineSessionId,
      rulesRefreshTick,
      libraryRevision,
      activeTrackSessionCount,
      activeTrackLatestSessionId,
    ]
  );

  useEffect(() => {
    const ctrl = new AbortController();
    void loadBrief(undefined, ctrl.signal);
    return () => ctrl.abort();
  }, [loadBrief]);

  // Load Car Twin Summary for Setup Pad & A/B Compare
  useEffect(() => {
    if (!selectedCarPath || !selectedTrackName) return;
    const ctrl = new AbortController();
    setTwinLoading(true);
    void rulesRefreshTick;
    void libraryRevision;
    void activeTrackSessionCount;
    void activeTrackLatestSessionId;
    fetchCarTwinSummary(selectedCarPath, selectedTrackName, baselineSessionId, ctrl.signal)
      .then((res) => {
        if (ctrl.signal.aborted) return;
        setTwinSummary(res);
        const saved = readSavedDraft(selectedCarPath);
        if (
          saved &&
          saved.trackName === selectedTrackName &&
          (baselineSessionId == null || saved.baselineSessionId === baselineSessionId) &&
          Object.keys(saved.draftKnobs).length > 0
        ) {
          customDraftBaseRef.current = saved.baselineSessionId;
          setDraftKnobs({ ...res.baseline_knobs, ...saved.draftKnobs });
          setDraftLabel(saved.draftLabel);
          setDonorSummary(saved.donorSummary || []);
        } else if (customDraftBaseRef.current !== res.baseline_session_id) {
          customDraftBaseRef.current = res.baseline_session_id;
          setDraftKnobs({ ...res.baseline_knobs });
          setDraftLabel(null);
          setDonorSummary([]);
        }
      })
      .catch(() => {
        /* ignore twin abort */
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setTwinLoading(false);
      });
    return () => ctrl.abort();
  }, [
    selectedCarPath,
    selectedTrackName,
    baselineSessionId,
    rulesRefreshTick,
    libraryRevision,
    activeTrackSessionCount,
    activeTrackLatestSessionId,
  ]);

  // Simulate Setup Pad live whenever draftKnobs change
  useEffect(() => {
    if (!twinSummary || twinSummary.baseline_session_id == null) return;
    if (Object.keys(draftKnobs).length === 0) return;
    const ctrl = new AbortController();
    setSimLoading(true);
    const t = window.setTimeout(() => {
      simulateEngineeringSetup(
        {
          car_path: twinSummary.car_path,
          baseline_session_id: twinSummary.baseline_session_id!,
          target_knobs: draftKnobs,
        },
        ctrl.signal
      )
        .then((res) => {
          if (!ctrl.signal.aborted) setSimResult(res);
        })
        .catch(() => {
          /* ignore sim abort */
        })
        .finally(() => {
          if (!ctrl.signal.aborted) setSimLoading(false);
        });
    }, 120);
    return () => {
      window.clearTimeout(t);
      ctrl.abort();
    };
  }, [twinSummary, draftKnobs]);

  const handleSaveStintPrefs = async (
    nextMode: "qualifying" | "long_run",
    nextQual: number,
    nextLongRun: number
  ) => {
    if (!selectedCarPath || !selectedTrackName) return;
    setSavingPrefs(true);
    setModeDraft(nextMode);
    setQualLapsDraft(nextQual);
    setLongRunLapsDraft(nextLongRun);
    try {
      await saveEngineerStintPrefs({
        car_path: selectedCarPath,
        track_name: selectedTrackName,
        mode: nextMode,
        qual_laps: nextQual,
        long_run_laps: nextLongRun,
      });
      await loadBrief(nextMode);
    } finally {
      setSavingPrefs(false);
    }
  };

  const handleOpenKnobsInPad = (
    targetKnobs: Record<string, number>,
    label: string,
    summaryLines: string[] = [],
    baseId?: number
  ) => {
    const resolvedBase = baseId ?? twinSummary?.baseline_session_id ?? brief?.baseline_session.id ?? 0;
    const merged = { ...(twinSummary?.baseline_knobs ?? {}), ...targetKnobs };
    if (baseId != null && baseId !== baselineSessionId) {
      setBaselineSessionId(baseId);
    }
    customDraftBaseRef.current = resolvedBase;
    setDraftKnobs(merged);
    setDraftLabel(label);
    setDonorSummary(summaryLines);
    if (selectedCarPath) {
      writeSavedDraft(selectedCarPath, {
        baselineSessionId: resolvedBase,
        trackName: selectedTrackName,
        draftKnobs: merged,
        draftLabel: label,
        donorSummary: summaryLines,
      });
    }
    setSubTab("pad");
  };

  const handleResetPad = () => {
    if (!twinSummary) return;
    customDraftBaseRef.current = twinSummary.baseline_session_id;
    setDraftKnobs({ ...twinSummary.baseline_knobs });
    setDraftLabel(null);
    setDonorSummary([]);
    writeSavedDraft(twinSummary.car_path, null);
  };

  const handleApplyChangesList = (
    changes: LeanEngineerChangeItem[],
    title: string
  ) => {
    const base = { ...(twinSummary?.baseline_knobs ?? {}) };
    for (const ch of changes) {
      base[ch.key] = ch.to_val;
    }
    handleOpenKnobsInPad(base, title, [`${changes.length} changes from ${title}`]);
  };

  if (!context || cars.length === 0) {
    return (
      <section className="card">
        <div className="card-header">
          <h2 className="card-title">
            <Compass size={18} /> Engineer
          </h2>
        </div>
        <p style={{ margin: 0, color: "var(--text-muted)", fontSize: "0.9rem" }}>
          Import at least one iRacing `.ibt` lap first from <strong>Telemetry</strong> to unlock setup engineering.
        </p>
      </section>
    );
  }

  const audit = brief?.run_audit;
  const shocks = brief?.telemetry_findings.shock_priority;
  const chain = brief?.telemetry_findings.handling_chain;
  const stint = brief?.telemetry_findings.stint_projection;
  const aero = brief?.telemetry_findings.aero_targets;
  const pracRace = brief?.practice_vs_race;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "0.9rem" }}>
      {/* Clean Single-Row Engineer Control Bar */}
      <section className="card lean-eng-topbar">
        <div className="lean-eng-selectors">
          <label className="lean-field">
            <span>Car</span>
            <select
              value={selectedCarPath}
              onChange={(e) => {
                setSelectedCarPath(e.target.value);
                setBaselineSessionId(null);
              }}
            >
              {cars.map((c) => (
                <option key={c.car_path} value={c.car_path}>
                  {c.car_name} ({c.session_count})
                </option>
              ))}
            </select>
          </label>

          <label className="lean-field">
            <span>Track</span>
            <select
              value={selectedTrackName}
              onChange={(e) => {
                setSelectedTrackName(e.target.value);
                setBaselineSessionId(null);
              }}
            >
              {(activeCar?.tracks ?? []).map((t) => (
                <option key={t.track_name} value={t.track_name}>
                  {t.track_display_name} ({t.session_count})
                </option>
              ))}
            </select>
          </label>

          {twinSummary && twinSummary.sessions.length > 0 && (
            <label className="lean-field">
              <span>Baseline Run</span>
              <select
                value={baselineSessionId ?? brief?.baseline_session.id ?? twinSummary.baseline_session_id ?? ""}
                onChange={(e) => {
                  const val = Number(e.target.value);
                  setBaselineSessionId(Number.isFinite(val) && val > 0 ? val : null);
                }}
              >
                {twinSummary.sessions
                  .filter((s) => s.track_name === selectedTrackName)
                  .map((s) => {
                    const cleanLaps = s.clean_lap_count ?? 0;
                    const isSpin = cleanLaps < 2;
                    return (
                      <option key={s.id} value={s.id}>
                        #{s.id} {s.setup_name || s.file_name} ({formatLapTime(s.best_clean_lap_time_sec)} ·{" "}
                        {cleanLaps} clean{isSpin ? " · Short/Abort" : ""})
                      </option>
                    );
                  })}
              </select>
            </label>
          )}
        </div>

        {/* User-Configured Qualifying vs Long Run Stint Target */}
        <div className="lean-stint-controls">
          <div className="mode-toggle" role="group" aria-label="Target Run Horizon">
            <button
              type="button"
              className={`mode-btn ${modeDraft === "qualifying" ? "active" : ""}`}
              disabled={savingPrefs}
              onClick={() => void handleSaveStintPrefs("qualifying", qualLapsDraft, longRunLapsDraft)}
            >
              Qualifying
            </button>
            <button
              type="button"
              className={`mode-btn ${modeDraft === "long_run" ? "active" : ""}`}
              disabled={savingPrefs}
              onClick={() => void handleSaveStintPrefs("long_run", qualLapsDraft, longRunLapsDraft)}
            >
              Long Run
            </button>
          </div>

          <label className="lean-laps-input num" title="Target laps for current run mode">
            <span>{modeDraft === "qualifying" ? "Q Laps" : "Feature/Stint Laps"}</span>
            <input
              type="number"
              min={modeDraft === "qualifying" ? 1 : 5}
              max={modeDraft === "qualifying" ? 10 : 250}
              value={modeDraft === "qualifying" ? qualLapsDraft : longRunLapsDraft}
              onChange={(e) => {
                const v = Number(e.target.value);
                if (modeDraft === "qualifying") setQualLapsDraft(Math.max(1, Math.min(10, v || 2)));
                else setLongRunLapsDraft(Math.max(5, Math.min(250, v || 30)));
              }}
              onBlur={() => void handleSaveStintPrefs(modeDraft, qualLapsDraft, longRunLapsDraft)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  void handleSaveStintPrefs(modeDraft, qualLapsDraft, longRunLapsDraft);
                }
              }}
            />
          </label>
        </div>

        {/* 4 Clean Engineer Sub-Tabs */}
        <div className="mode-toggle" role="tablist" aria-label="Engineer Workspace Views">
          <button
            type="button"
            role="tab"
            aria-selected={subTab === "brief"}
            className={`mode-btn ${subTab === "brief" ? "active" : ""}`}
            onClick={() => setSubTab("brief")}
          >
            <Compass size={14} /> Next Move
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={subTab === "pad"}
            className={`mode-btn ${subTab === "pad" ? "active" : ""}`}
            onClick={() => setSubTab("pad")}
          >
            <Layers size={14} /> 4-Corner Setup Pad
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={subTab === "plan"}
            className={`mode-btn ${subTab === "plan" ? "active" : ""}`}
            onClick={() => setSubTab("plan")}
          >
            <FlaskConical size={14} /> Test Plan
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={subTab === "tech"}
            className={`mode-btn ${subTab === "tech" ? "active" : ""}`}
            onClick={() => setSubTab("tech")}
          >
            <ShieldCheck size={14} /> Tech Limits
            {brief?.tech_rules_summary && brief.tech_rules_summary.total_active_count > 0
              ? ` (${brief.tech_rules_summary.total_active_count})`
              : ""}
          </button>
        </div>
      </section>

      {briefError && <div className="alert-box alert-red">{briefError}</div>}
      {loadingBrief && !brief && <div className="card">Analyzing telemetry, shocks, and setup history...</div>}

      {/* SUB-TAB 1: NEXT MOVE (LEAN BRIEFING) */}
      {subTab === "brief" && brief && (
        <div style={{ display: "flex", flexDirection: "column", gap: "0.9rem" }}>
          {/* Compact Run & Spin Audit Strip */}
          {audit && (
            <section className="card lean-audit-strip">
              <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "0.5rem" }}>
                <span className="badge badge-blue num">
                  {audit.unique_setup_count} Unique Setup{audit.unique_setup_count === 1 ? "" : "s"} ({audit.total_runs} Runs)
                </span>
                {audit.duplicate_run_count > 0 && (
                  <span className="badge badge-neutral num">
                    {audit.duplicate_run_count} Duplicate{audit.duplicate_run_count === 1 ? "" : "s"} Grouped
                  </span>
                )}
                {audit.spin_abort_count > 0 && (
                  <span className="badge badge-amber num">
                    <AlertTriangle size={12} /> {audit.spin_abort_count} Spin/Aborted Run{audit.spin_abort_count === 1 ? "" : "s"} Excluded from Fit
                  </span>
                )}
                <span className="badge badge-neutral num" style={{ marginLeft: "auto" }}>
                  Baseline: {brief.baseline_session.setup_name} ({formatLapTime(brief.baseline_session.best_lap_sec)})
                </span>
              </div>
              {audit.spin_abort_runs.length > 0 && (
                <div className="lean-spin-notes">
                  {audit.spin_abort_runs.map((sp) => (
                    <div key={sp.session_id} className="lean-spin-item">
                      <strong>Run #{sp.session_id}</strong> ({sp.clean_laps}/{sp.total_laps} clean): {sp.reason}
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}

          {/* 4 Scannable "What Telemetry Found" Cards */}
          <section className="lean-findings-grid" aria-label="What Telemetry Found">
            {/* 1. Shock Priority */}
            <article className="card lean-finding-card">
              <div className="lean-finding-head">
                <span><Gauge size={15} /> Shocks ({shocks?.surface_label || "Histogram"})</span>
                {shocks && shocks.skewed_count > 0 ? (
                  <span className="badge badge-amber">{shocks.skewed_count} Skewed</span>
                ) : (
                  <span className="badge badge-green">Balanced</span>
                )}
              </div>
              {shocks && shocks.skewed_corners.length > 0 ? (
                <div className="lean-finding-list">
                  {shocks.skewed_corners.slice(0, 4).map((sc) => (
                    <div key={sc.corner} className="lean-finding-row">
                      <strong>{sc.corner.toUpperCase()}</strong>{" "}
                      <span className="num">
                        LS Reb {sc.histogram.lo_reb_pct.toFixed(1)}% vs Bump {sc.histogram.lo_bump_pct.toFixed(1)}%
                      </span>
                      <div className="lean-finding-sub">{sc.finding}</div>
                    </div>
                  ))}
                </div>
              ) : (
                <p className="lean-finding-copy">
                  All 4 corner shock velocity curves sit cleanly inside the iRacing LS/HS triangle.
                </p>
              )}
            </article>

            {/* 2. Multi-Phase Handling Chain */}
            {chain && (
              <article className="card lean-finding-card">
                <div className="lean-finding-head">
                  <span><Sliders size={15} /> Handling Chain</span>
                  <span
                    className={`badge ${
                      chain.pattern === "balanced" ? "badge-green" : "badge-amber"
                    }`}
                  >
                    {chain.headline}
                  </span>
                </div>
                <p className="lean-finding-copy">{chain.detail}</p>
                <div className="lean-chip-row num">
                  <span className="badge badge-neutral">Entry {chain.entry_us_deg >= 0 ? "+" : ""}{chain.entry_us_deg.toFixed(2)}°</span>
                  <span className="badge badge-neutral">Mid {chain.mid_us_deg >= 0 ? "+" : ""}{chain.mid_us_deg.toFixed(2)}°</span>
                  <span className="badge badge-neutral">Exit {chain.exit_us_deg >= 0 ? "+" : ""}{chain.exit_us_deg.toFixed(2)}°</span>
                  <span className="badge badge-neutral">Exit CS {chain.exit_countersteer_pct.toFixed(0)}%</span>
                </div>
              </article>
            )}

            {/* 3. Stint Outlook (Qual vs Long-Run N Laps) */}
            {stint && (
              <article className="card lean-finding-card">
                <div className="lean-finding-head">
                  <span>
                    <Timer size={15} /> {stint.mode === "qualifying" ? `Qualifying (${stint.target_laps} Laps)` : `Long Run (${stint.target_laps} Laps)`}
                  </span>
                  <span className="badge badge-blue">{stint.balance_shift_label}</span>
                </div>
                <p className="lean-finding-copy">{stint.summary}</p>
                <div className="lean-chip-row num">
                  <span className="badge badge-neutral">Observed {stint.observed_clean_laps} clean laps</span>
                  {stint.projected_end_lap_sec != null && (
                    <span className="badge badge-neutral">
                      Lap {stint.target_laps} Est {formatLapTime(stint.projected_end_lap_sec)}
                    </span>
                  )}
                </div>
              </article>
            )}

            {/* 4. Aero & Dynamic Platform */}
            {aero && (
              <article className="card lean-finding-card">
                <div className="lean-finding-head">
                  <span><Wind size={15} /> Aero &amp; Platform</span>
                  <span
                    className={`badge ${aero.bottoming_pct >= 2.5 ? "badge-red" : "badge-green"} num`}
                  >
                    Bottoming {aero.bottoming_pct.toFixed(1)}%
                  </span>
                </div>
                <p className="lean-finding-copy">{localizeUnitsText(aero.verdict, units)}</p>
                <div className="lean-chip-row num">
                  {aero.hs_front_rh_mm != null && (
                    <span className="badge badge-neutral">HS F {formatLengthMm(aero.hs_front_rh_mm, units)}</span>
                  )}
                  {aero.hs_rear_rh_mm != null && (
                    <span className="badge badge-neutral">HS R {formatLengthMm(aero.hs_rear_rh_mm, units)}</span>
                  )}
                  {aero.hs_rake_mm != null && (
                    <span className="badge badge-neutral">Rake {formatLengthMm(aero.hs_rake_mm, units, { signed: true })}</span>
                  )}
                  {aero.max_speed_mph != null && (
                    <span className="badge badge-neutral">
                      {formatSpeedKph(aero.min_speed_mph ? aero.min_speed_mph * 1.60934 : 0, units, { decimals: 0 })}–
                      {formatSpeedKph(aero.max_speed_mph * 1.60934, units, { decimals: 0 })}
                    </span>
                  )}
                </div>
              </article>
            )}
          </section>

          {/* 1-3 Twin-Verified Recommended Next Moves */}
          <section className="card" aria-label="Recommended Next Moves">
            <div className="card-header" style={{ marginBottom: "0.65rem" }}>
              <h3 className="card-title" style={{ margin: 0, fontSize: "1.02rem" }}>
                <CheckCircle2 size={17} style={{ color: "var(--accent)" }} /> Recommended Next Moves (Car-Wide Twin Checked)
              </h3>
              <span style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                Click any card to load exact clicks into the 4-Corner Setup Pad
              </span>
            </div>

            {brief.recommended_moves.length === 0 ? (
              <p style={{ margin: 0, color: "var(--text-muted)", fontSize: "0.88rem" }}>
                No high-priority setup fixes flagged right now. Use the <strong>4-Corner Setup Pad</strong> or{" "}
                <strong>Test Plan</strong> to explore targeted gains.
              </p>
            ) : (
              <div className="lean-moves-grid">
                {brief.recommended_moves.map((mv: LeanEngineerMove) => (
                  <article key={mv.id} className="lean-move-card">
                    <div className="lean-move-head">
                      <div style={{ display: "flex", alignItems: "center", gap: "0.4rem", flexWrap: "wrap" }}>
                        <span className="badge badge-amber">{mv.priority}</span>
                        <span className="badge badge-blue">{mv.category}</span>
                      </div>
                      <span
                        className={`badge ${mv.twin_verdict.tech_pass !== false ? "badge-green" : "badge-red"}`}
                      >
                        {mv.twin_verdict.tech_pass !== false ? "Tech Legal" : "Tech Check"}
                      </span>
                    </div>

                    <h4 className="lean-move-title">{mv.title}</h4>
                    <p className="lean-move-why">{mv.why}</p>
                    <div className="lean-move-feel">Expected Feel: {mv.expected_feel}</div>

                    <div className="lean-move-changes num">
                      {mv.changes.map((ch) => (
                        <div key={ch.key} className="lean-change-pill">
                          <span>{ch.label}</span>
                          <strong>
                            {formatChangeVal(ch.from_val, ch.unit, units)} →{" "}
                            {formatChangeVal(ch.to_val, ch.unit, units)}
                          </strong>
                        </div>
                      ))}
                    </div>

                    <div className="lean-move-footer">
                      <div className="lean-twin-chips num">
                        {mv.twin_verdict.balance_shift && (
                          <span className="badge badge-neutral">{mv.twin_verdict.balance_shift}</span>
                        )}
                        {mv.twin_verdict.est_top_speed_delta_mph != null &&
                          Math.abs(mv.twin_verdict.est_top_speed_delta_mph) >= 0.02 && (
                            <span className="badge badge-neutral">
                              Top Speed {mv.twin_verdict.est_top_speed_delta_mph > 0 ? "+" : ""}
                              {mv.twin_verdict.est_top_speed_delta_mph.toFixed(2)} mph
                            </span>
                          )}
                      </div>
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        onClick={() =>
                          handleOpenKnobsInPad(mv.target_knobs, mv.title, [
                            `${mv.priority}: ${mv.category}`,
                            mv.expected_feel,
                          ])
                        }
                      >
                        Open in Setup Pad <ArrowRight size={13} />
                      </button>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </section>

          {/* Cross-Track Playbook + Practice vs Race */}
          <div className="lean-bottom-split">
            <section className="card">
              <div className="card-header" style={{ marginBottom: "0.5rem" }}>
                <h3 className="card-title" style={{ margin: 0, fontSize: "0.98rem" }}>
                  <Route size={16} /> Cross-Track Playbook ({brief.track_display_name})
                </h3>
                <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem" }}>
                  {brief.cross_track_playbook.current_track_signature.track_class_label && (
                    <span className="badge badge-blue" style={{ fontSize: "0.7rem" }}>
                      {brief.cross_track_playbook.current_track_signature.track_class_label}
                    </span>
                  )}
                  <span className="badge badge-neutral num" style={{ fontSize: "0.7rem" }}>
                    {formatTrackDist(brief.cross_track_playbook.current_track_signature.track_length_km, units)} ·{" "}
                    {brief.cross_track_playbook.current_track_signature.turn_count ?? "—"} turns ·{" "}
                    {brief.cross_track_playbook.current_track_signature.corner_symmetry_pct != null
                      ? `${brief.cross_track_playbook.current_track_signature.corner_symmetry_pct.toFixed(0)}% sym`
                      : ""}
                  </span>
                </div>
              </div>

              {brief.cross_track_playbook.sparse_notice && (
                <div className="alert-box alert-amber" style={{ margin: "0 0 0.65rem", fontSize: "0.8rem" }}>
                  {brief.cross_track_playbook.sparse_notice}
                </div>
              )}

              {brief.cross_track_playbook.matches.length > 0 && (
                <div className="lean-playbook-list">
                  {brief.cross_track_playbook.matches.map((m) => (
                    <div key={m.track_name} className="lean-playbook-row">
                      <div className="lean-playbook-top">
                        <div style={{ display: "flex", alignItems: "center", gap: "0.4rem", flexWrap: "wrap" }}>
                          <strong>{m.track_display_name}</strong>
                          {m.track_class_label && (
                            <span className="badge badge-neutral" style={{ fontSize: "0.66rem" }}>
                              {m.track_class_label}
                            </span>
                          )}
                        </div>
                        <span className="badge badge-green num">{m.similarity_pct.toFixed(0)}% match</span>
                      </div>
                      <div className="lean-playbook-meta num">
                        {formatTrackDist(m.track_length_km, units)} · {m.turn_count} turns ·{" "}
                        {formatSpeedKph(m.min_speed_mph * 1.60934, units, { decimals: 0 })}–
                        {formatSpeedKph(m.max_speed_mph * 1.60934, units, { decimals: 0 })} ·{" "}
                        {m.full_throttle_pct.toFixed(0)}% WOT ·{" "}
                        {m.surface_roughness_pct != null ? `${m.surface_roughness_pct.toFixed(0)}% HS bumps` : ""}
                      </div>
                      {m.match_reasons.length > 0 && (
                        <div style={{ display: "flex", flexWrap: "wrap", gap: "0.3rem", marginTop: "0.28rem" }}>
                          {m.match_reasons.map((r) => (
                            <span key={r} className="badge badge-neutral" style={{ fontSize: "0.66rem" }}>
                              {r}
                            </span>
                          ))}
                        </div>
                      )}
                      <div className="lean-playbook-note">{m.proven_takeaways[0]}</div>

                      {m.philosophy_compare && (
                        <div className="playbook-phil-grid num">
                          <div className="playbook-phil-head">
                            <span>Metric</span>
                            <span>This Track</span>
                            <span>{m.track_display_name} Best</span>
                          </div>
                          <div className="playbook-phil-row">
                            <span>Cross Weight</span>
                            <span>{m.philosophy_compare.current.cross_weight_pct?.toFixed(1) ?? "—"}%</span>
                            <span>{m.philosophy_compare.sister.cross_weight_pct?.toFixed(1) ?? "—"}%</span>
                          </div>
                          <div className="playbook-phil-row">
                            <span>F / R Springs</span>
                            <span>
                              {m.philosophy_compare.current.front_spring_avg_n_mm != null
                                ? formatSetupParam(m.philosophy_compare.current.front_spring_avg_n_mm, "N/mm", 1, units)
                                : "—"}{" "}
                              /{" "}
                              {m.philosophy_compare.current.rear_spring_avg_n_mm != null
                                ? formatSetupParam(m.philosophy_compare.current.rear_spring_avg_n_mm, "N/mm", 1, units)
                                : "—"}
                            </span>
                            <span>
                              {m.philosophy_compare.sister.front_spring_avg_n_mm != null
                                ? formatSetupParam(m.philosophy_compare.sister.front_spring_avg_n_mm, "N/mm", 1, units)
                                : "—"}{" "}
                              /{" "}
                              {m.philosophy_compare.sister.rear_spring_avg_n_mm != null
                                ? formatSetupParam(m.philosophy_compare.sister.rear_spring_avg_n_mm, "N/mm", 1, units)
                                : "—"}
                            </span>
                          </div>
                          <div className="playbook-phil-row">
                            <span>F / R ARB Arm</span>
                            <span>
                              P{m.philosophy_compare.current.front_arb_arm ?? "—"} / P
                              {m.philosophy_compare.current.rear_arb_arm ?? "—"}
                            </span>
                            <span>
                              P{m.philosophy_compare.sister.front_arb_arm ?? "—"} / P
                              {m.philosophy_compare.sister.rear_arb_arm ?? "—"}
                            </span>
                          </div>
                          <div className="playbook-phil-row">
                            <span>HS Front / Rake</span>
                            <span>
                              {m.philosophy_compare.current.hs_front_rh_mm != null
                                ? formatLengthMm(m.philosophy_compare.current.hs_front_rh_mm, units)
                                : "—"}{" "}
                              /{" "}
                              {m.philosophy_compare.current.hs_rake_mm != null
                                ? formatLengthMm(m.philosophy_compare.current.hs_rake_mm, units, { signed: true })
                                : "—"}
                            </span>
                            <span>
                              {m.philosophy_compare.sister.hs_front_rh_mm != null
                                ? formatLengthMm(m.philosophy_compare.sister.hs_front_rh_mm, units)
                                : "—"}{" "}
                              /{" "}
                              {m.philosophy_compare.sister.hs_rake_mm != null
                                ? formatLengthMm(m.philosophy_compare.sister.hs_rake_mm, units, { signed: true })
                                : "—"}
                            </span>
                          </div>
                        </div>
                      )}

                      {m.seed_changes && m.seed_changes.length > 0 && m.seed_target_knobs && (
                        <div className="playbook-seed-bar">
                          <div className="num" style={{ fontSize: "0.73rem", color: "var(--text-secondary)" }}>
                            Suggested 1-step direction:{" "}
                            {m.seed_changes
                              .map((ch) => `${ch.label} ${formatChangeVal(ch.from_val, ch.unit, units)} → ${formatChangeVal(ch.to_val, ch.unit, units)}`)
                              .join(" · ")}
                          </div>
                          <button
                            type="button"
                            className="btn btn-sm btn-primary"
                            onClick={() =>
                              handleOpenKnobsInPad(
                                m.seed_target_knobs!,
                                `${m.track_display_name} Sister Direction`,
                                [`${m.similarity_pct.toFixed(0)}% ${m.track_class_label || ""} match`, m.proven_takeaways[0] || ""]
                              )
                            }
                          >
                            Seed Direction in Setup Pad <ArrowRight size={12} />
                          </button>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              )}

              {brief.cross_track_playbook.other_tracks && brief.cross_track_playbook.other_tracks.length > 0 && (
                <details style={{ marginTop: "0.65rem" }}>
                  <summary style={{ cursor: "pointer", fontSize: "0.78rem", color: "var(--text-muted)" }}>
                    Show all other tracks ({brief.cross_track_playbook.other_tracks.length} below 65% or different class)
                  </summary>
                  <div className="playbook-others-list">
                    {brief.cross_track_playbook.other_tracks.map((o) => (
                      <div key={o.track_name} className="playbook-other-row num">
                        <div>
                          <strong>{o.track_display_name}</strong>{" "}
                          <span style={{ color: "var(--text-muted)" }}>
                            ({o.track_class_label} · {formatTrackDist(o.track_length_km, units)})
                          </span>
                        </div>
                        <span className={`badge ${o.same_class ? "badge-amber" : "badge-neutral"}`}>
                          {o.similarity_pct.toFixed(0)}% {o.same_class ? "same class" : "diff class"}
                        </span>
                      </div>
                    ))}
                  </div>
                </details>
              )}
            </section>

            <section className="card">
              <div className="card-header" style={{ marginBottom: "0.5rem" }}>
                <h3 className="card-title" style={{ margin: 0, fontSize: "0.98rem" }}>
                  <Activity size={16} /> Practice vs. Race Ecosystem
                </h3>
              </div>

              {pracRace?.has_comparison && pracRace.solo_practice && pracRace.race ? (
                <div style={{ display: "flex", flexDirection: "column", gap: "0.55rem" }}>
                  <div className="alert-box alert-blue" style={{ margin: 0 }}>
                    {pracRace.verdict}
                  </div>
                  <div className="lean-prac-race-grid num">
                    <div className="lean-pr-box">
                      <span className="kpi-label">Solo Practice Best</span>
                      <strong>{formatLapTime(pracRace.solo_practice.best_lap_sec)}</strong>
                      <small>{pracRace.solo_practice.setup_name}</small>
                      <small>
                        Top {pracRace.solo_practice.max_speed_mph ?? "—"} mph · F RH{" "}
                        {pracRace.solo_practice.hs_front_rh_mm != null
                          ? formatLengthMm(pracRace.solo_practice.hs_front_rh_mm, units)
                          : "—"}
                      </small>
                    </div>
                    <div className="lean-pr-box">
                      <span className="kpi-label">Race / Pack Best</span>
                      <strong>{formatLapTime(pracRace.race.best_lap_sec)}</strong>
                      <small>{pracRace.race.setup_name}</small>
                      <small>
                        Top {pracRace.race.max_speed_mph ?? "—"} mph · F RH{" "}
                        {pracRace.race.hs_front_rh_mm != null
                          ? formatLengthMm(pracRace.race.hs_front_rh_mm, units)
                          : "—"}
                      </small>
                    </div>
                  </div>
                </div>
              ) : (
                <p style={{ margin: 0, color: "var(--text-muted)", fontSize: "0.84rem" }}>
                  Tag runs as <strong>Practice</strong>, <strong>Qual</strong>, or <strong>Race</strong> in the{" "}
                  <strong>Telemetry</strong> sidebar to compare solo speed &amp; aero ride heights against pack/dirty-air race runs.
                </p>
              )}
            </section>
          </div>

          {/* Collapsible A/B Setup Compare (never clutters main view unless opened) */}
          {twinSummary && (
            <details
              className="card eng-details"
              open={openDebrief}
              onToggle={(e) => setOpenDebrief((e.currentTarget as HTMLDetailsElement).open)}
            >
              <summary className="eng-summary" style={{ cursor: "pointer", fontWeight: 600 }}>
                <GitCompareArrows size={15} style={{ verticalAlign: "middle", marginRight: "0.35rem" }} />
                A/B Setup Compare (Compare any two recorded runs side-by-side)
              </summary>
              <div style={{ paddingTop: "0.8rem" }}>
                <AbDebriefPanel
                  sessions={twinSummary.sessions}
                  knobSpecs={twinSummary.knob_specs}
                  syncedSessionIds={syncedSessionIds}
                  units={units}
                  onDesignFromSetup={(baseId, targetKnobs, label, summaryLines) =>
                    handleOpenKnobsInPad(targetKnobs, label || "A/B Hybrid", summaryLines || [], baseId)
                  }
                  onOpenInTelemetry={onOpenInTelemetry}
                />
              </div>
            </details>
          )}
        </div>
      )}

      {/* SUB-TAB 2: 4-CORNER SETUP PAD */}
      {subTab === "pad" && (
        <>
          {twinLoading && !twinSummary ? (
            <div className="card">Loading 4-Corner Setup Pad...</div>
          ) : twinSummary ? (
            <SetupDesignerPanel
              twinSummary={twinSummary}
              simResult={simResult}
              simLoading={simLoading}
              draftKnobs={draftKnobs}
              draftLabel={draftLabel}
              donorSummary={donorSummary}
              units={units}
              leanMode
              shockCorners={shocks?.corners ?? []}
              onKnobChange={(k, v) => {
                const resolvedBase = twinSummary.baseline_session_id;
                const next = { ...draftKnobs, [k]: v };
                if (resolvedBase != null) {
                  customDraftBaseRef.current = resolvedBase;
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
              onResetKnobs={handleResetPad}
              onSendChangedToDoe={() => setSubTab("plan")}
            />
          ) : null}
        </>
      )}

      {/* SUB-TAB 3: SMART DIAGNOSTIC DOE / TEST PLAN */}
      {subTab === "plan" && brief && (
        <div style={{ display: "flex", flexDirection: "column", gap: "0.9rem" }}>
          <section className="card">
            <div className="card-header" style={{ marginBottom: "0.5rem" }}>
              <h3 className="card-title" style={{ margin: 0, fontSize: "1.02rem" }}>
                <FlaskConical size={17} /> Problem-Driven Test Plan &amp; Unique Setup Inventory
              </h3>
              <span
                className={`badge ${
                  brief.test_plan.mode === "surrogate_active" ? "badge-green" : "badge-amber"
                }`}
              >
                {brief.test_plan.mode === "surrogate_active"
                  ? "Surrogate Curve-Fit Active"
                  : "Diagnostic Guided Mode (<4 Unique Setups)"}
              </span>
            </div>
            <p style={{ margin: "0 0 0.75rem", fontSize: "0.86rem", color: "var(--text-muted)" }}>
              {brief.test_plan.headline}
            </p>

            {/* Telemetry-Seeded Focus Knobs */}
            {brief.test_plan.seeded_factors.length > 0 && (
              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem", marginBottom: "0.85rem" }}>
                <span style={{ fontSize: "0.78rem", color: "var(--text-muted)", alignSelf: "center" }}>
                  Telemetry-Seeded Focus Knobs:
                </span>
                {brief.test_plan.seeded_factors.map((f) => (
                  <span key={f.key} className="badge badge-blue num">
                    {f.label} {f.baseline_val != null ? `(Base ${formatChangeVal(f.baseline_val, f.unit, units)})` : ""}
                  </span>
                ))}
              </div>
            )}

            {/* 4-Run Guided Matrix */}
            <div className="lean-moves-grid">
              {brief.test_plan.guided_runs.map((run) => (
                <article key={run.run_number} className="lean-move-card">
                  <div className="lean-move-head">
                    <span className="badge badge-blue">{run.focus}</span>
                    <span className={`badge ${run.tech_pass ? "badge-green" : "badge-red"}`}>
                      {run.tech_pass ? "Tech Legal" : "Tech Risk"}
                    </span>
                  </div>
                  <h4 className="lean-move-title">{run.label}</h4>
                  <div className="lean-move-changes num">
                    {run.changes.map((ch) => (
                      <div key={ch.key} className="lean-change-pill">
                        <span>{ch.label}</span>
                        <strong>
                          {formatChangeVal(ch.from_val, ch.unit, units)} →{" "}
                          {formatChangeVal(ch.to_val, ch.unit, units)}
                        </strong>
                      </div>
                    ))}
                  </div>
                  <div className="lean-move-footer">
                    <span style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
                      Load &amp; run 5–10 clean laps, then re-sync in Telemetry
                    </span>
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      onClick={() => handleApplyChangesList(run.changes, run.label)}
                    >
                      Load in Setup Pad
                    </button>
                  </div>
                </article>
              ))}
            </div>
          </section>

          {/* Unique Setups Table */}
          <section className="card">
            <div className="card-header" style={{ marginBottom: "0.5rem" }}>
              <h3 className="card-title" style={{ margin: 0, fontSize: "0.98rem" }}>
                Unique Setups at {brief.track_display_name} ({brief.unique_setups.length})
              </h3>
            </div>
            <div className="table-wrapper">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>#</th>
                    <th>Setup File</th>
                    <th>Best Lap</th>
                    <th>Runs</th>
                    <th>Clean Laps</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {brief.unique_setups.map((u) => (
                    <tr key={u.best_session_id}>
                      <td className="num">{u.index}</td>
                      <td>{u.setup_name}</td>
                      <td className="num">{formatLapTime(u.best_lap_sec)}</td>
                      <td className="num">{u.run_count}</td>
                      <td className="num">{u.clean_laps_total}</td>
                      <td>
                        {u.has_spin_aborts ? (
                          <span className="badge badge-amber">Includes spin/abort run</span>
                        ) : (
                          <span className="badge badge-green">Clean</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {/* Collapsible Surrogate Details (>= 4 unique setups) */}
          {brief.test_plan.surrogate_analysis && (
            <section className="card">
              <div className="card-header" style={{ marginBottom: "0.4rem" }}>
                <h3 className="card-title" style={{ margin: 0, fontSize: "0.96rem" }}>
                  AI Surrogate Curve Fit (Unlocked)
                </h3>
                <span className="badge badge-blue num">
                  LOO R² {(brief.test_plan.surrogate_analysis.loo_r2 ?? 0).toFixed(2)}
                </span>
              </div>
              <p style={{ margin: 0, fontSize: "0.84rem", color: "var(--text-muted)" }}>
                Top sensitivity drivers:{" "}
                {(brief.test_plan.surrogate_analysis.knob_effects ?? [])
                  .slice(0, 4)
                  .map((s) => s.label)
                  .join(" · ") || "Computed across tested unique setups."}
              </p>
            </section>
          )}
        </div>
      )}

      {/* SUB-TAB 4: DEDICATED TECH LIMITS & HARD GARAGE BOUNDS */}
      {subTab === "tech" && (
        <TechLimitsPanel
          carPath={selectedCarPath}
          carName={brief?.car_name || activeCar?.car_name || selectedCarPath}
          trackName={selectedTrackName}
          trackDisplayName={brief?.track_display_name || selectedTrackName}
          knobSpecs={twinSummary?.knob_specs ?? {}}
          baselineKnobs={twinSummary?.baseline_knobs ?? {}}
          units={units}
          onRulesSaved={() => setRulesRefreshTick((t) => t + 1)}
        />
      )}
    </div>
  );
}
