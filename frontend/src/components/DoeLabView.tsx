import * as echarts from "echarts";
import {
  CheckCircle2,
  FlaskConical,
  Gauge,
  Play,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Sparkles,
  Thermometer,
  Timer,
  Trash2,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import {
  analyzeDoeApi,
  deleteDoeStudyApi,
  deleteDoeTechRulesApi,
  generateDoeMatrixApi,
  markDoeRowFailedTechApi,
  saveDoeTechRulesApi,
} from "../api/client";
import type {
  CrewContextResponse,
  DoeAnalyzeResponse,
  DoeCandidateSetup,
  DoeConfidenceTier,
  DoeKnobEffect,
  DoeKnobInfo,
  DoeObjective,
  DoeTechLimitRange,
  ThemeId,
} from "../types/api";
import {
  displayUnitLabel,
  formatLapTime,
  formatLengthMm,
  formatSetupParam,
  formatSpeedKph,
  formatTempC,
  type UnitSystem,
} from "../utils/units";

interface DoeLabViewProps {
  context: CrewContextResponse | null;
  units: UnitSystem;
  theme: ThemeId;
  fontScale?: number;
  highContrast?: boolean;
  syncing: boolean;
  onSyncNow: () => Promise<void>;
  onUploadFile: (file: File) => Promise<void>;
  embeddedSection?: "optimizer" | "tech_runs";
  selectedCarPathOverride?: string;
  selectedTrackNameOverride?: string;
  onLoadInDesigner?: (
    targetKnobs: Record<string, number>,
    baselineSessionId?: number,
    draftLabel?: string,
    donorSummary?: string[]
  ) => void;
  seedFactorKeys?: string[] | null;
}

type DoeSubTab = "matrix" | "tech" | "runs";
type HeroMode = "optimum" | "adaptive";

const OUTPUT_RULE_META: ReadonlyArray<{ key: string; label: string; unit: string }> = [
  { key: "lf_rh_mm", label: "LF Static Ride Height", unit: "mm" },
  { key: "rf_rh_mm", label: "RF Static Ride Height", unit: "mm" },
  { key: "lr_rh_mm", label: "LR Static Ride Height", unit: "mm" },
  { key: "rr_rh_mm", label: "RR Static Ride Height", unit: "mm" },
  { key: "cross_weight_pct", label: "Cross Weight", unit: "%" },
];

function siToDisplayStr(siVal: number | null | undefined, metricUnit: string, units: UnitSystem): string {
  if (siVal == null || !Number.isFinite(siVal)) return "";
  if (units === "standard") {
    if (metricUnit === "mm") return (siVal / 25.4).toFixed(3);
    if (metricUnit === "kPa") return (siVal * 0.14503774).toFixed(1);
    if (metricUnit === "N/mm") return String(Math.round(siVal * 5.71014716));
    if (metricUnit === "Nm") return String(Math.round(siVal * 0.73756215));
  }
  return metricUnit === "mm" || metricUnit === "deg" || metricUnit === "%"
    ? String(Number(siVal.toFixed(2)))
    : String(Number(siVal.toFixed(1)));
}

function displayStrToSi(raw: string, metricUnit: string, units: UnitSystem): number | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const num = Number(trimmed);
  if (!Number.isFinite(num)) return null;
  if (units === "standard") {
    if (metricUnit === "mm") return Number((num * 25.4).toFixed(4));
    if (metricUnit === "kPa") return Number((num / 0.14503774).toFixed(3));
    if (metricUnit === "N/mm") return Number((num / 5.71014716).toFixed(3));
    if (metricUnit === "Nm") return Number((num / 0.73756215).toFixed(3));
  }
  return Number(num.toFixed(4));
}

function confidenceBadge(tier: DoeConfidenceTier): { cls: string; label: string } {
  if (tier === "high") return { cls: "badge-green", label: "High Confidence" };
  if (tier === "moderate") return { cls: "badge-blue", label: "Moderate Confidence" };
  if (tier === "underdetermined") return { cls: "badge-amber", label: "Underdetermined · Needs DOE Runs" };
  return { cls: "badge-neutral", label: "Need >= 3 Clean Runs" };
}

function formatMetric(
  val: number | null | undefined,
  objective: DoeObjective,
  units: UnitSystem
): string {
  if (val == null || !Number.isFinite(val)) return "—";
  return objective === "lap_time" ? formatLapTime(val) : formatSpeedKph(val, units, { decimals: 1 });
}

function formatDeltaMetric(
  delta: number | null | undefined,
  objective: DoeObjective,
  units: UnitSystem
): string {
  if (delta == null || !Number.isFinite(delta)) return "—";
  if (objective === "lap_time") {
    return `${delta > 0 ? "+" : ""}${delta.toFixed(3)}s`;
  }
  const conv = units === "standard" ? delta * 0.62137119 : delta;
  const u = units === "standard" ? "mph" : "km/h";
  return `${conv > 0 ? "+" : ""}${conv.toFixed(2)} ${u}`;
}

export function DoeLabView({
  context,
  units,
  theme,
  fontScale = 1,
  highContrast = false,
  syncing,
  onSyncNow,
  onUploadFile,
  embeddedSection,
  selectedCarPathOverride,
  selectedTrackNameOverride,
  onLoadInDesigner,
  seedFactorKeys,
}: DoeLabViewProps) {
  const cars = useMemo(() => context?.cars ?? [], [context]);
  const [selectedCarPath, setSelectedCarPath] = useState<string>(selectedCarPathOverride ?? "");
  const [selectedTrackName, setSelectedTrackName] = useState<string>(selectedTrackNameOverride ?? "");
  const [objective, setObjective] = useState<DoeObjective>("lap_time");
  const [tempWindowOnly, setTempWindowOnly] = useState<boolean>(true);
  const [allowExtraSteps, setAllowExtraSteps] = useState<number>(1);
  const [excludedSessionIds, setExcludedSessionIds] = useState<number[]>([]);

  const [data, setData] = useState<DoeAnalyzeResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [refreshTick, setRefreshTick] = useState<number>(0);

  const [heroMode, setHeroMode] = useState<HeroMode>("optimum");
  const [selectedCandIdx, setSelectedCandIdx] = useState<number>(0);
  const [activeSubTab, setActiveSubTab] = useState<DoeSubTab>(
    embeddedSection === "tech_runs" ? "tech" : "matrix"
  );

  // Orthogonal matrix builder state
  const [chosenFactorKeys, setChosenFactorKeys] = useState<string[]>([]);
  const [factorLevels, setFactorLevels] = useState<Record<string, { low: number; high: number }>>({});
  const [studyNameDraft, setStudyNameDraft] = useState<string>("");
  const [matrixBusy, setMatrixBusy] = useState<boolean>(false);
  const [matrixError, setMatrixError] = useState<string | null>(null);

  // Editable Tech Limits state (car default vs track override, inputs kept in display strings)
  const [techScope, setTechScope] = useState<"car" | "track">("car");
  const [outputDrafts, setOutputDrafts] = useState<Record<string, { min: string; max: string }>>({});
  const [knobDrafts, setKnobDrafts] = useState<Record<string, { min: string; max: string }>>({});
  const [techSaving, setTechSaving] = useState<boolean>(false);
  const [techNotice, setTechNotice] = useState<string | null>(null);

  useEffect(() => {
    if (selectedCarPathOverride && selectedCarPathOverride !== selectedCarPath) {
      setSelectedCarPath(selectedCarPathOverride);
      setExcludedSessionIds([]);
      setChosenFactorKeys([]);
      setFactorLevels({});
    }
  }, [selectedCarPathOverride, selectedCarPath]);

  useEffect(() => {
    if (selectedTrackNameOverride && selectedTrackNameOverride !== selectedTrackName) {
      setSelectedTrackName(selectedTrackNameOverride);
      setExcludedSessionIds([]);
      setChosenFactorKeys([]);
      setFactorLevels({});
    }
  }, [selectedTrackNameOverride, selectedTrackName]);

  useEffect(() => {
    if (embeddedSection === "optimizer") {
      setActiveSubTab("matrix");
    } else if (embeddedSection === "tech_runs") {
      setActiveSubTab((prev) => (prev === "runs" ? "runs" : "tech"));
    }
  }, [embeddedSection]);

  useEffect(() => {
    if (!seedFactorKeys || seedFactorKeys.length === 0 || !data) return;
    const valid = seedFactorKeys.filter((k) => data.knob_catalog.some((c) => c.key === k)).slice(0, 7);
    if (valid.length === 0) return;
    setChosenFactorKeys(valid);
    const nextLvls: Record<string, { low: number; high: number }> = {};
    for (const k of valid) {
      const info = data.knob_catalog.find((item) => item.key === k);
      if (info) nextLvls[k] = defaultPair(info);
    }
    setFactorLevels(nextLvls);
    setActiveSubTab("matrix");
  }, [seedFactorKeys, data?.car_path, data?.track_name]);

  const activeCar = useMemo(() => {
    if (cars.length === 0) return null;
    return cars.find((c) => c.car_path === selectedCarPath) ?? cars[0];
  }, [cars, selectedCarPath]);

  useEffect(() => {
    if (!activeCar) return;
    if (!selectedCarPath || !cars.some((c) => c.car_path === selectedCarPath)) {
      setSelectedCarPath(activeCar.car_path);
    }
    if (activeCar.tracks.length > 0 && !activeCar.tracks.some((t) => t.track_name === selectedTrackName)) {
      setSelectedTrackName(activeCar.tracks[0].track_name);
      setExcludedSessionIds([]);
      setChosenFactorKeys([]);
      setFactorLevels({});
    }
  }, [cars, activeCar, selectedCarPath, selectedTrackName]);

  const activeTrack = useMemo(() => {
    if (!activeCar) return null;
    return activeCar.tracks.find((t) => t.track_name === selectedTrackName) ?? activeCar.tracks[0] ?? null;
  }, [activeCar, selectedTrackName]);

  useEffect(() => {
    if (!activeCar || !activeTrack) {
      setData(null);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    void analyzeDoeApi(
      {
        car_path: activeCar.car_path,
        track_name: activeTrack.track_name,
        objective,
        temp_tolerance_c: tempWindowOnly ? 5.5 : null,
        exclude_session_ids: excludedSessionIds,
        allow_extrapolation_steps: allowExtraSteps,
        ignore_incidental_drift: true,
      },
      controller.signal
    )
      .then((res) => {
        if (!controller.signal.aborted) {
          setData(res);
          setSelectedCandIdx(0);
          setError(null);
        }
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || (err as { name?: string })?.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to run DOE surrogate optimization.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [
    activeCar,
    activeTrack,
    objective,
    tempWindowOnly,
    excludedSessionIds,
    allowExtraSteps,
    refreshTick,
    context?.total_sessions,
  ]);

  // Seed auto-picked untested knobs on fresh track load when none picked yet
  useEffect(() => {
    if (!data) return;
    if (chosenFactorKeys.length === 0 && data.auto_pick_untested_keys.length >= 2) {
      const picks = data.auto_pick_untested_keys.slice(0, 5);
      setChosenFactorKeys(picks);
      const nextLvls: Record<string, { low: number; high: number }> = {};
      for (const k of picks) {
        const info = data.knob_catalog.find((item) => item.key === k);
        if (info) nextLvls[k] = defaultPair(info);
      }
      setFactorLevels(nextLvls);
    }
  }, [data?.car_path, data?.track_name]);

  // Sync editable Tech Limits drafts whenever rules, scope, or unit preference changes
  useEffect(() => {
    if (!data?.tech_rules) return;
    const src = techScope === "car" ? data.tech_rules.car_default : data.tech_rules.track_override;
    const oDrafts: Record<string, { min: string; max: string }> = {};
    for (const meta of OUTPUT_RULE_META) {
      const rng = src?.output_limits?.[meta.key];
      oDrafts[meta.key] = {
        min: siToDisplayStr(rng?.min, meta.unit, units),
        max: siToDisplayStr(rng?.max, meta.unit, units),
      };
    }
    const kDrafts: Record<string, { min: string; max: string }> = {};
    for (const kInfo of data.knob_catalog) {
      const rng = src?.knob_limits?.[kInfo.key];
      kDrafts[kInfo.key] = {
        min: siToDisplayStr(rng?.min, kInfo.unit, units),
        max: siToDisplayStr(rng?.max, kInfo.unit, units),
      };
    }
    setOutputDrafts(oDrafts);
    setKnobDrafts(kDrafts);
  }, [data?.tech_rules, data?.knob_catalog, techScope, units]);

  const knobMap = useMemo(() => {
    const m = new Map<string, DoeKnobInfo>();
    for (const k of data?.knob_catalog ?? []) m.set(k.key, k);
    return m;
  }, [data]);

  const groupedCatalog = useMemo(() => {
    const groups = new Map<string, DoeKnobInfo[]>();
    for (const item of data?.knob_catalog ?? []) {
      const list = groups.get(item.group) ?? [];
      list.push(item);
      groups.set(item.group, list);
    }
    return Array.from(groups.entries());
  }, [data]);

  if (!context || cars.length === 0) {
    return (
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">
            <FlaskConical size={18} style={{ color: "var(--accent)" }} /> DOE Lab Ready
          </h2>
          <button
            type="button"
            className="btn btn-primary"
            disabled={syncing}
            onClick={() => void onSyncNow()}
          >
            {syncing ? "Scanning Telemetry..." : "Scan iRacing Folder"}
          </button>
        </div>
        <p style={{ margin: "0 0 0.75rem", color: "var(--text-muted)", fontSize: "0.9rem" }}>
          Drop <code>.ibt</code> telemetry files into your iRacing telemetry folder or upload runs below to map
          iRacing&apos;s response surface and generate orthogonal DOE matrices.
        </p>
        <label className="btn btn-sm" style={{ cursor: "pointer" }}>
          Upload .ibt File
          <input
            type="file"
            accept=".ibt"
            style={{ display: "none" }}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void onUploadFile(f);
            }}
          />
        </label>
      </div>
    );
  }

  const candidateList: DoeCandidateSetup[] =
    heroMode === "optimum" ? data?.formulated_setups ?? [] : data?.next_adaptive_runs ?? [];
  const activeCandidate = candidateList[selectedCandIdx] ?? candidateList[0] ?? null;

  const toggleFactor = (info: DoeKnobInfo) => {
    setChosenFactorKeys((prev) => {
      if (prev.includes(info.key)) {
        return prev.filter((k) => k !== info.key);
      }
      if (prev.length >= 11) return prev;
      setFactorLevels((lvls) => ({
        ...lvls,
        [info.key]: lvls[info.key] ?? defaultPair(info),
      }));
      return [...prev, info.key];
    });
  };

  const nudgeLevel = (key: string, side: "low" | "high", dir: -1 | 1) => {
    const info = knobMap.get(key);
    if (!info) return;
    setFactorLevels((prev) => {
      const cur = prev[key] ?? defaultPair(info);
      const nextVal = Math.max(
        info.min_bound,
        Math.min(info.max_bound, Number((cur[side] + dir * info.step).toFixed(3)))
      );
      const low = side === "low" ? Math.min(nextVal, cur.high) : cur.low;
      const high = side === "high" ? Math.max(nextVal, cur.low) : cur.high;
      return { ...prev, [key]: { low, high } };
    });
  };

  const handleAutoPickUntested = () => {
    if (!data) return;
    const picks = data.auto_pick_untested_keys.slice(0, 5);
    setChosenFactorKeys(picks);
    const nextLvls: Record<string, { low: number; high: number }> = {};
    for (const k of picks) {
      const info = knobMap.get(k);
      if (info) nextLvls[k] = defaultPair(info);
    }
    setFactorLevels(nextLvls);
    setMatrixError(null);
  };

  const handleGenerateMatrix = async () => {
    if (!activeCar || !activeTrack || chosenFactorKeys.length < 2) {
      setMatrixError("Pick 2 to 11 setup knobs to build an orthogonal test matrix.");
      return;
    }
    setMatrixBusy(true);
    setMatrixError(null);
    try {
      await generateDoeMatrixApi({
        car_path: activeCar.car_path,
        track_name: activeTrack.track_name,
        name: studyNameDraft.trim() || null,
        objective,
        factors: chosenFactorKeys.map((k) => ({
          key: k,
          low_value: factorLevels[k]?.low ?? null,
          high_value: factorLevels[k]?.high ?? null,
        })),
        save_study: true,
      });
      setStudyNameDraft("");
      setRefreshTick((t) => t + 1);
    } catch (err: unknown) {
      setMatrixError(err instanceof Error ? err.message : "Failed to generate DOE matrix.");
    } finally {
      setMatrixBusy(false);
    }
  };

  const handleDeleteStudy = async (id: number) => {
    try {
      await deleteDoeStudyApi(id);
      setRefreshTick((t) => t + 1);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to delete DOE study.");
    }
  };

  const handleFailTechRow = async (studyId: number, runNumber: number) => {
    try {
      await markDoeRowFailedTechApi(studyId, runNumber, "Flagged failed tech by driver");
      setRefreshTick((t) => t + 1);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to replace Failed Tech row.");
    }
  };

  const handleAutoFillObservedLimits = () => {
    if (!data) return;
    const nextOut: Record<string, { min: string; max: string }> = {};
    for (const meta of OUTPUT_RULE_META) {
      const env = data.observed_output_envelope?.[meta.key];
      nextOut[meta.key] = {
        min: env ? siToDisplayStr(env.min, meta.unit, units) : "",
        max: env ? siToDisplayStr(env.max, meta.unit, units) : "",
      };
    }
    const nextKnobs: Record<string, { min: string; max: string }> = {};
    for (const item of data.knob_catalog) {
      nextKnobs[item.key] = {
        min: siToDisplayStr(item.min_observed, item.unit, units),
        max: siToDisplayStr(item.max_observed, item.unit, units),
      };
    }
    setOutputDrafts(nextOut);
    setKnobDrafts(nextKnobs);
    setTechNotice("Pre-filled from your observed legal .ibt runs — adjust any box and click Save Tech Limits.");
  };

  const handleSaveTechLimits = async () => {
    if (!activeCar || !activeTrack) return;
    setTechSaving(true);
    setTechNotice(null);
    try {
      const outputLimits: Record<string, DoeTechLimitRange> = {};
      for (const meta of OUTPUT_RULE_META) {
        const d = outputDrafts[meta.key];
        if (!d) continue;
        const mn = displayStrToSi(d.min, meta.unit, units);
        const mx = displayStrToSi(d.max, meta.unit, units);
        if (mn != null || mx != null) {
          outputLimits[meta.key] = { min: mn, max: mx };
        }
      }
      const knobLimits: Record<string, DoeTechLimitRange> = {};
      for (const item of data?.knob_catalog ?? []) {
        const d = knobDrafts[item.key];
        if (!d) continue;
        const mn = displayStrToSi(d.min, item.unit, units);
        const mx = displayStrToSi(d.max, item.unit, units);
        if (mn != null || mx != null) {
          knobLimits[item.key] = { min: mn, max: mx };
        }
      }
      await saveDoeTechRulesApi({
        car_path: activeCar.car_path,
        track_name: techScope === "car" ? "" : activeTrack.track_name,
        knob_limits: knobLimits,
        output_limits: outputLimits,
      });
      setTechNotice("Tech limits saved — formulated setups & new DOE matrices now enforce them.");
      setRefreshTick((t) => t + 1);
    } catch (err: unknown) {
      setTechNotice(err instanceof Error ? err.message : "Failed to save Tech Limits.");
    } finally {
      setTechSaving(false);
    }
  };

  const handleClearTechLimits = async () => {
    if (!activeCar || !activeTrack) return;
    setTechSaving(true);
    setTechNotice(null);
    try {
      await deleteDoeTechRulesApi(
        activeCar.car_path,
        techScope === "car" ? "" : activeTrack.track_name
      );
      setTechNotice("Cleared saved Tech Limits for this scope.");
      setRefreshTick((t) => t + 1);
    } catch (err: unknown) {
      setTechNotice(err instanceof Error ? err.message : "Failed to clear Tech Limits.");
    } finally {
      setTechSaving(false);
    }
  };

  const badge = data ? confidenceBadge(data.confidence_tier) : null;
  const activeRuleCount =
    Object.keys(data?.tech_rules?.effective?.output_limits ?? {}).length +
    Object.keys(data?.tech_rules?.effective?.knob_limits ?? {}).length;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "0.85rem" }}>
      {/* Row 1: DOE Command Strip */}
      <section className="cmd-strip" aria-label="DOE Study Controls">
        <div className="cmd-strip-left">
          {!selectedCarPathOverride && (
            <label className="cmd-pill-select">
              <span className="cmd-pill-select-label">Car</span>
              <select
                aria-label="Select Car"
                value={activeCar?.car_path ?? ""}
                onChange={(e) => {
                  setSelectedCarPath(e.target.value);
                  setSelectedTrackName("");
                  setExcludedSessionIds([]);
                  setChosenFactorKeys([]);
                  setFactorLevels({});
                }}
              >
                {cars.map((c) => (
                  <option key={c.car_path} value={c.car_path}>
                    {c.car_name} ({c.session_count})
                  </option>
                ))}
              </select>
            </label>
          )}

          {!selectedTrackNameOverride && (
            <label className="cmd-pill-select">
              <span className="cmd-pill-select-label">Track</span>
              <select
                aria-label="Select Track"
                value={activeTrack?.track_name ?? ""}
                onChange={(e) => {
                  setSelectedTrackName(e.target.value);
                  setExcludedSessionIds([]);
                  setChosenFactorKeys([]);
                  setFactorLevels({});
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
          )}

          <button
            type="button"
            className="btn btn-sm"
            aria-pressed={tempWindowOnly}
            onClick={() => setTempWindowOnly((prev) => !prev)}
            title="Filter runs to matching track temperature so hot/cold weather doesn't distort setup slope"
          >
            <Thermometer size={13} /> {tempWindowOnly ? "Matched Temp (±10°F)" : "All Track Temps"}
          </button>

          <label className="cmd-pill-select" title="How far beyond tested knob bounds the optimizer can explore">
            <span className="cmd-pill-select-label">Search</span>
            <select
              aria-label="Extrapolation limit"
              value={allowExtraSteps}
              onChange={(e) => setAllowExtraSteps(Number(e.target.value))}
            >
              <option value={0}>Tested Box Only</option>
              <option value={1}>±1 Step Beyond Tested</option>
              <option value={2}>±2 Steps Beyond Tested</option>
            </select>
          </label>

          {badge && (
            <span className={`badge ${badge.cls}`} style={{ fontSize: "0.73rem" }}>
              <FlaskConical size={12} /> {badge.label}
              {data?.loo_rmse != null &&
                ` · CV ±${
                  objective === "lap_time"
                    ? `${data.loo_rmse.toFixed(3)}s`
                    : `${formatSpeedKph(data.loo_rmse, units, { decimals: 2 })}`
                }`}
            </span>
          )}
        </div>

        <div className="mode-toggle" role="group" aria-label="Optimization objective">
          <button
            type="button"
            className="mode-toggle-btn"
            aria-pressed={objective === "lap_time"}
            onClick={() => setObjective("lap_time")}
          >
            <Timer size={14} /> Fastest Lap Time
          </button>
          <button
            type="button"
            className="mode-toggle-btn"
            aria-pressed={objective === "top_speed"}
            onClick={() => setObjective("top_speed")}
          >
            <Gauge size={14} /> Peak Top Speed
          </button>
        </div>
      </section>

      {error && <div className="alert-box alert-red">{error}</div>}

      {data && (
        <div
          className={`alert-box ${
            data.confidence_tier === "high"
              ? "alert-green"
              : data.confidence_tier === "moderate"
                ? "alert-blue"
                : "alert-amber"
          }`}
          style={{ margin: 0, fontSize: "0.82rem" }}
        >
          <strong>Surrogate Read ({data.included_run_count} runs · {data.active_knob_count} varied knobs):</strong>{" "}
          {data.confidence_summary}
        </div>
      )}

      {/* Row 2: Formulated Best-Case Setup + Learned Knob Sensitivity */}
      {embeddedSection !== "tech_runs" &&
        (loading && !data ? (
          <div className="card">Fitting Gaussian Process surrogate across 8,000+ discrete setup combinations...</div>
        ) : data ? (
          <div className="doe-hero-grid">
          {/* Left Hero: Formulated Best-Case Combination */}
          <section className="card" style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "0.5rem" }}>
              <h2 className="card-title" style={{ margin: 0 }}>
                <Sparkles size={17} style={{ color: "var(--accent)" }} />
                {heroMode === "optimum" ? "Formulated Best-Case Setup" : "Next High-Value EI Tests"}
              </h2>
              <div className="doe-rank-tabs">
                <button
                  type="button"
                  className={`pill-btn ${heroMode === "optimum" ? "active" : ""}`}
                  style={{ padding: "3px 9px", fontSize: "0.73rem" }}
                  onClick={() => {
                    setHeroMode("optimum");
                    setSelectedCandIdx(0);
                  }}
                >
                  Predicted Best ({data.formulated_setups.length})
                </button>
                <button
                  type="button"
                  className={`pill-btn ${heroMode === "adaptive" ? "active" : ""}`}
                  style={{ padding: "3px 9px", fontSize: "0.73rem" }}
                  onClick={() => {
                    setHeroMode("adaptive");
                    setSelectedCandIdx(0);
                  }}
                >
                  Uncertainty / EI ({data.next_adaptive_runs.length})
                </button>
              </div>
            </div>

            {candidateList.length === 0 ? (
              <p style={{ margin: 0, fontSize: "0.85rem", color: "var(--text-muted)" }}>
                Not enough distinct clean setups yet to optimize across multiple knobs. Generate an Orthogonal
                Screening Matrix below and run those combinations in iRacing first.
              </p>
            ) : (
              <>
                <div className="doe-rank-tabs">
                  {candidateList.map((cand, idx) => (
                    <button
                      key={`${heroMode}-${cand.rank}`}
                      type="button"
                      className={`pill-btn num ${idx === selectedCandIdx ? "active" : ""}`}
                      style={{ padding: "4px 10px", fontSize: "0.75rem" }}
                      onClick={() => setSelectedCandIdx(idx)}
                    >
                      #{cand.rank} · {formatMetric(cand.predicted_metric, objective, units)} (
                      {formatDeltaMetric(cand.predicted_delta, objective, units)})
                    </button>
                  ))}
                </div>

                {activeCandidate && (
                  <>
                    <div className="doe-kpi-strip num">
                      <div>
                        <div className="kpi-label">Current Best</div>
                        <div style={{ fontWeight: 700, fontSize: "0.95rem" }}>
                          {formatMetric(data.base_metric, objective, units)}
                        </div>
                      </div>
                      <div style={{ color: "var(--text-soft)" }}>→</div>
                      <div>
                        <div className="kpi-label">Surrogate Prediction</div>
                        <div style={{ fontWeight: 700, fontSize: "1.02rem", color: "var(--accent)" }}>
                          {formatMetric(activeCandidate.predicted_metric, objective, units)}
                        </div>
                      </div>
                      <div>
                        <div className="kpi-label">Est. Delta ± Uncertainty</div>
                        <div style={{ fontWeight: 700, fontSize: "0.86rem" }}>
                          {formatDeltaMetric(activeCandidate.predicted_delta, objective, units)} ±{" "}
                          {objective === "lap_time"
                            ? `${activeCandidate.uncertainty_std.toFixed(3)}s`
                            : formatSpeedKph(activeCandidate.uncertainty_std, units, { decimals: 2 })}
                        </div>
                      </div>
                      <div style={{ display: "flex", gap: "0.35rem", marginLeft: "auto", flexWrap: "wrap", alignItems: "center" }}>
                        {activeCandidate.knobs_different_from_nearest != null && (
                          <span
                            className="badge badge-blue num"
                            style={{ fontSize: "0.68rem" }}
                            title={
                              activeCandidate.nearest_run_name
                                ? `Nearest recorded run: ${activeCandidate.nearest_run_name}`
                                : undefined
                            }
                          >
                            Novel Combo · {activeCandidate.knobs_different_from_nearest} knob(s) distinct
                          </span>
                        )}
                        {onLoadInDesigner && (
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            onClick={() =>
                              onLoadInDesigner(
                                activeCandidate.target_values,
                                data.base_session_id,
                                `DOE Formulated #${activeCandidate.rank}`,
                                [
                                  `Focused search (${activeCandidate.changes.length} changes from best run)`,
                                  ...(activeCandidate.knobs_different_from_nearest != null
                                    ? [`${activeCandidate.knobs_different_from_nearest} knob(s) distinct from nearest prior run`]
                                    : []),
                                ]
                              )
                            }
                          >
                            Load in 4-Corner Designer
                          </button>
                        )}
                        {data.tech_rules?.has_rules && (
                          <span className="badge badge-green">
                            <ShieldCheck size={12} /> Tech Legal
                          </span>
                        )}
                        <span
                          className={`badge ${activeCandidate.is_extrapolated ? "badge-amber" : "badge-green"}`}
                        >
                          {activeCandidate.is_extrapolated ? "Slightly Extrapolated" : "Inside Tested Box"}
                        </span>
                      </div>
                    </div>

                    {activeCandidate.predicted_outputs &&
                      Object.keys(activeCandidate.predicted_outputs).length > 0 && (
                        <div
                          className="num"
                          style={{
                            fontSize: "0.75rem",
                            color: "var(--text-muted)",
                            display: "flex",
                            flexWrap: "wrap",
                            gap: "0.65rem",
                          }}
                        >
                          <strong>Est. Static Tech:</strong>
                          {activeCandidate.predicted_outputs.lf_rh_mm != null && (
                            <span>LF {formatLengthMm(activeCandidate.predicted_outputs.lf_rh_mm, units)}</span>
                          )}
                          {activeCandidate.predicted_outputs.rf_rh_mm != null && (
                            <span>RF {formatLengthMm(activeCandidate.predicted_outputs.rf_rh_mm, units)}</span>
                          )}
                          {activeCandidate.predicted_outputs.lr_rh_mm != null && (
                            <span>LR {formatLengthMm(activeCandidate.predicted_outputs.lr_rh_mm, units)}</span>
                          )}
                          {activeCandidate.predicted_outputs.rr_rh_mm != null && (
                            <span>RR {formatLengthMm(activeCandidate.predicted_outputs.rr_rh_mm, units)}</span>
                          )}
                          {activeCandidate.predicted_outputs.cross_weight_pct != null && (
                            <span>CW {activeCandidate.predicted_outputs.cross_weight_pct.toFixed(1)}%</span>
                          )}
                        </div>
                      )}

                    <div className="table-wrapper">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th scope="col">Garage Knob</th>
                            <th scope="col">Current Best</th>
                            <th scope="col">Formulated Target</th>
                            <th scope="col">Click Change</th>
                          </tr>
                        </thead>
                        <tbody>
                          {activeCandidate.changes.map((ch) => (
                            <tr key={ch.key}>
                              <th scope="row">{ch.label}</th>
                              <td className="num">{formatSetupParam(ch.from_value, ch.unit, ch.step, units)}</td>
                              <td className="num" style={{ fontWeight: 700, color: "var(--accent)" }}>
                                {formatSetupParam(ch.to_value, ch.unit, ch.step, units)}
                              </td>
                              <td className="num">
                                {formatSetupParam(ch.delta_value, ch.unit, ch.step, units, { signed: true })}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </>
                )}
              </>
            )}
          </section>

          {/* Right Hero: Learned Knob Impact Ranking */}
          <section className="card" style={{ display: "flex", flexDirection: "column", gap: "0.65rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
              <h2 className="card-title" style={{ margin: 0 }}>
                <SlidersHorizontal size={17} style={{ color: "var(--accent)" }} /> What Moves the Stopwatch
              </h2>
              <span className="badge badge-neutral" style={{ fontSize: "0.72rem" }}>
                Ridge Main Effects
              </span>
            </div>

            {data.knob_effects.length === 0 ? (
              <p style={{ margin: 0, fontSize: "0.85rem", color: "var(--text-muted)" }}>
                No varied knobs in the selected runs yet.
              </p>
            ) : (
              <>
                <KnobEffectsChart
                  effects={data.knob_effects}
                  objective={objective}
                  units={units}
                  theme={theme}
                  fontScale={fontScale}
                  highContrast={highContrast}
                />
                <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem" }}>
                  {data.knob_effects.slice(0, 6).map((eff) => (
                    <span key={eff.key} className="badge badge-neutral num" style={{ fontSize: "0.71rem" }}>
                      {eff.label}: {eff.direction_label} ({eff.impact_pct.toFixed(0)}%)
                    </span>
                  ))}
                </div>
              </>
            )}
          </section>
        </div>
        ) : null)}

      {/* Row 3: DOE Screening Matrix Builder + Model Data Table */}
      {data && (
        <section className="cmd-workspace" aria-label="DOE Screening & Data Workspace">
          {embeddedSection !== "optimizer" && (
            <div className="cmd-subtabs">
              <div className="cmd-subtab-list" role="tablist" aria-label="DOE Workspace Views">
                {!embeddedSection && (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={activeSubTab === "matrix"}
                    className="cmd-subtab-btn"
                    onClick={() => setActiveSubTab("matrix")}
                  >
                    DOE Screening Matrix ({data.saved_studies.length} saved)
                  </button>
                )}
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeSubTab === "tech"}
                  className="cmd-subtab-btn"
                  onClick={() => setActiveSubTab("tech")}
                >
                  Tech Limits ({activeRuleCount} active)
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={activeSubTab === "runs"}
                  className="cmd-subtab-btn"
                  onClick={() => setActiveSubTab("runs")}
                >
                  Runs &amp; Residuals ({data.included_run_count}/{data.run_table.length})
                </button>
              </div>
            </div>
          )}

          {activeSubTab === "matrix" && (
            <div className="cmd-subpanel" style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
              {/* Matrix Generator Controls */}
              <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: "0.6rem" }}>
                <div>
                  <div style={{ fontWeight: 700, fontSize: "0.92rem" }}>
                    Build an Orthogonal Screening Plan (Uncouples Every Knob Cleanly)
                  </div>
                  <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                    Pick 2–11 knobs (e.g., untested tire pressures, toe, camber, shocks, springs). Tenths builds an
                    orthogonal 4 / 8 / 12-run test sheet and automatically marks rows green when you log matching `.ibt` laps.
                  </div>
                </div>
                <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap" }}>
                  <button type="button" className="btn btn-sm" onClick={handleAutoPickUntested}>
                    <Sparkles size={13} /> Auto-Pick Top Untested Levers
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm"
                    onClick={() => {
                      setChosenFactorKeys([]);
                      setFactorLevels({});
                    }}
                  >
                    Clear Picks ({chosenFactorKeys.length})
                  </button>
                </div>
              </div>

              {/* Grouped Knob Picker */}
              <div className="doe-factor-groups">
                {groupedCatalog.map(([grpName, items]) => (
                  <div key={grpName} className="doe-factor-group-card">
                    <div className="kpi-label" style={{ marginBottom: "0.15rem" }}>
                      {grpName}
                    </div>
                    {items.map((item) => {
                      const checked = chosenFactorKeys.includes(item.key);
                      const lvls = factorLevels[item.key] ?? defaultPair(item);
                      return (
                        <div key={item.key} style={{ display: "flex", flexDirection: "column", gap: "0.2rem" }}>
                          <label className="doe-factor-row">
                            <span style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem" }}>
                              <input
                                type="checkbox"
                                checked={checked}
                                onChange={() => toggleFactor(item)}
                              />
                              <span>{item.label}</span>
                            </span>
                            <span className="num" style={{ fontSize: "0.71rem", color: "var(--text-muted)" }}>
                              {formatSetupParam(item.base_value, item.unit, item.step, units)}
                              {!item.tested && " · untouched"}
                            </span>
                          </label>
                          {checked && (
                            <div
                              className="num"
                              style={{
                                display: "flex",
                                alignItems: "center",
                                gap: "0.3rem",
                                paddingLeft: "1.2rem",
                                fontSize: "0.71rem",
                                color: "var(--text-muted)",
                              }}
                            >
                              <span>L:</span>
                              <button type="button" className="btn btn-sm" style={{ padding: "0 5px" }} onClick={() => nudgeLevel(item.key, "low", -1)}>-</button>
                              <strong>{formatSetupParam(lvls.low, item.unit, item.step, units)}</strong>
                              <button type="button" className="btn btn-sm" style={{ padding: "0 5px" }} onClick={() => nudgeLevel(item.key, "low", 1)}>+</button>
                              <span style={{ marginLeft: "4px" }}>H:</span>
                              <button type="button" className="btn btn-sm" style={{ padding: "0 5px" }} onClick={() => nudgeLevel(item.key, "high", -1)}>-</button>
                              <strong>{formatSetupParam(lvls.high, item.unit, item.step, units)}</strong>
                              <button type="button" className="btn btn-sm" style={{ padding: "0 5px" }} onClick={() => nudgeLevel(item.key, "high", 1)}>+</button>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                ))}
              </div>

              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem", alignItems: "center" }}>
                <input
                  type="text"
                  className="crew-prompt-input"
                  style={{ maxWidth: "340px", padding: "7px 10px" }}
                  placeholder={`Optional plan name (${chosenFactorKeys.length <= 3 ? "4" : chosenFactorKeys.length <= 7 ? "8" : "12"}-run Orthogonal)`}
                  value={studyNameDraft}
                  onChange={(e) => setStudyNameDraft(e.target.value)}
                />
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={matrixBusy || chosenFactorKeys.length < 2}
                  onClick={() => void handleGenerateMatrix()}
                >
                  <Play size={14} />{" "}
                  {matrixBusy
                    ? "Generating..."
                    : `Generate ${chosenFactorKeys.length <= 3 ? 4 : chosenFactorKeys.length <= 7 ? 8 : 12}-Run Orthogonal Matrix (${chosenFactorKeys.length} knobs)`}
                </button>
              </div>
              {matrixError && <div className="alert-box alert-red">{matrixError}</div>}

              {/* Saved Orthogonal DOE Studies Tracker */}
              {data.saved_studies.map((study) => (
                <article key={study.id} className="eng-card" style={{ padding: "0.9rem 1rem" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "0.5rem", marginBottom: "0.6rem" }}>
                    <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", flexWrap: "wrap" }}>
                      <strong style={{ fontSize: "0.94rem" }}>{study.name}</strong>
                      <span className="badge badge-green num">
                        {study.completed_count ?? 0}/{study.total_runs ?? study.matrix.length} Logged
                      </span>
                    </div>
                    <button
                      type="button"
                      className="btn btn-sm"
                      onClick={() => void handleDeleteStudy(study.id)}
                      title="Delete DOE Plan"
                    >
                      <Trash2 size={13} /> Delete Plan
                    </button>
                  </div>

                  <div className="table-wrapper">
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th scope="col">Run</th>
                          {study.factors.map((f) => (
                            <th key={f.key} scope="col">
                              {f.label} ({displayUnitLabel(f.unit, units)})
                            </th>
                          ))}
                          <th scope="col">Est. Static RH</th>
                          <th scope="col">iRacing Status</th>
                        </tr>
                      </thead>
                      <tbody>
                        {study.matrix.map((row) => (
                          <tr key={row.run_number} style={row.status === "failed_tech" ? { opacity: 0.58 } : undefined}>
                            <th scope="row" className="num">
                              #{row.run_number}
                              {row.is_replacement_for != null && (
                                <span style={{ display: "block", fontSize: "0.66rem", color: "var(--badge-blue-text)" }}>
                                  replaces #{row.is_replacement_for}
                                </span>
                              )}
                            </th>
                            {study.factors.map((f) => {
                              const tv = row.target_values[f.key];
                              const lvl = row.levels[f.key];
                              return (
                                <td key={f.key} className="num">
                                  {formatSetupParam(tv, f.unit, f.step, units, { withUnit: false })}{" "}
                                  <span style={{ fontSize: "0.68rem", color: lvl === "HIGH" ? "var(--accent)" : "var(--text-muted)" }}>
                                    ({lvl === "HIGH" ? "H" : "L"})
                                  </span>
                                </td>
                              );
                            })}
                            <td className="num" style={{ fontSize: "0.72rem" }}>
                              {row.predicted_outputs &&
                              (row.predicted_outputs.lf_rh_mm != null || row.predicted_outputs.rf_rh_mm != null) ? (
                                <span>
                                  {row.predicted_outputs.lf_rh_mm != null &&
                                    `LF ${formatLengthMm(row.predicted_outputs.lf_rh_mm, units, { withUnit: false })}`}
                                  {row.predicted_outputs.rf_rh_mm != null &&
                                    ` · RF ${formatLengthMm(row.predicted_outputs.rf_rh_mm, units, { withUnit: false })}`}
                                  {row.predicted_outputs.rr_rh_mm != null &&
                                    ` · RR ${formatLengthMm(row.predicted_outputs.rr_rh_mm, units, { withUnit: false })}`}
                                </span>
                              ) : (
                                "—"
                              )}
                              {row.tech_status === "repaired" && (
                                <span className="badge badge-blue" style={{ display: "inline-block", marginTop: "2px", fontSize: "0.66rem" }} title={(row.tech_notes ?? []).join(" ")}>
                                  Auto-Repaired
                                </span>
                              )}
                              {row.tech_status === "risk" && (
                                <span className="badge badge-amber" style={{ display: "inline-block", marginTop: "2px", fontSize: "0.66rem" }} title={(row.tech_notes ?? []).join(" ")}>
                                  <ShieldAlert size={10} /> Tech Risk
                                </span>
                              )}
                            </td>
                            <td className="num">
                              {row.status === "completed" ? (
                                <span className="doe-status-done">
                                  <CheckCircle2 size={13} style={{ verticalAlign: "middle", marginRight: "4px" }} />
                                  {formatMetric(row.matched_metric, study.objective, units)}
                                  {row.matched_delta != null &&
                                    ` (${formatDeltaMetric(row.matched_delta, study.objective, units)})`}
                                </span>
                              ) : row.status === "failed_tech" ? (
                                <span className="badge badge-red" style={{ fontSize: "0.7rem" }}>
                                  Failed Tech
                                </span>
                              ) : (
                              <div style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem", flexWrap: "wrap" }}>
                                <span className="doe-status-pending">Pending</span>
                                {onLoadInDesigner && (
                                  <button
                                    type="button"
                                    className="btn btn-sm"
                                    style={{ padding: "2px 6px", fontSize: "0.68rem" }}
                                    title="Inspect this DOE matrix row on the 4-Corner Setup Designer"
                                    onClick={() =>
                                      onLoadInDesigner(row.target_values, study.base_session_id ?? undefined)
                                    }
                                  >
                                    Inspect
                                  </button>
                                )}
                                <button
                                  type="button"
                                  className="btn btn-sm"
                                  style={{ padding: "2px 6px", fontSize: "0.68rem" }}
                                  title="Mark Failed Tech in iRacing & generate a moderated legal replacement"
                                  onClick={() => void handleFailTechRow(study.id, row.run_number)}
                                >
                                  Failed Tech
                                </button>
                              </div>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </article>
              ))}
            </div>
          )}

          {activeSubTab === "tech" && (
            <div className="cmd-subpanel" style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
              <div style={{ display: "flex", flexWrap: "wrap", justifyContent: "space-between", alignItems: "center", gap: "0.6rem" }}>
                <div>
                  <div style={{ fontWeight: 700, fontSize: "0.92rem" }}>
                    Editable Tech Inspection Limits ({data.car_name})
                  </div>
                  <div style={{ fontSize: "0.78rem", color: "var(--text-muted)" }}>
                    Nothing is hardcoded — enter iRacing&apos;s red-box min/max rules here (per car, or override for this
                    track package). Tenths checks both individual knobs and coupled static ride heights before suggesting runs.
                  </div>
                </div>
                <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap" }}>
                  <div className="mode-toggle" role="group" aria-label="Tech Rule Scope">
                    <button
                      type="button"
                      className="mode-toggle-btn"
                      aria-pressed={techScope === "car"}
                      onClick={() => setTechScope("car")}
                    >
                      Car Default
                    </button>
                    <button
                      type="button"
                      className="mode-toggle-btn"
                      aria-pressed={techScope === "track"}
                      onClick={() => setTechScope("track")}
                    >
                      {data.track_display_name} Override
                    </button>
                  </div>
                  <button type="button" className="btn btn-sm" onClick={handleAutoFillObservedLimits}>
                    <Sparkles size={13} /> Auto-Fill From Observed Legal Runs
                  </button>
                </div>
              </div>

              {/* Coupled Static Outputs Table */}
              <div>
                <div className="kpi-label" style={{ marginBottom: "0.4rem" }}>
                  Static Chassis Tech Rules (Checked Against Predicted Coupled Heights)
                </div>
                <div className="table-wrapper">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th scope="col">Static Tech Output</th>
                        <th scope="col">Min Limit</th>
                        <th scope="col">Max Limit</th>
                        <th scope="col">Unit</th>
                        <th scope="col">Observed Across Logged Runs</th>
                      </tr>
                    </thead>
                    <tbody>
                      {OUTPUT_RULE_META.filter(
                        (m) =>
                          m.key !== "lr_rh_mm" ||
                          data.observed_output_envelope?.lr_rh_mm != null
                      ).map((meta) => {
                        const env = data.observed_output_envelope?.[meta.key];
                        const d = outputDrafts[meta.key] ?? { min: "", max: "" };
                        return (
                          <tr key={meta.key}>
                            <th scope="row">{meta.label}</th>
                            <td>
                              <input
                                type="number"
                                step="any"
                                className="crew-prompt-input num"
                                style={{ width: "95px", padding: "4px 7px" }}
                                placeholder="Any"
                                value={d.min}
                                onChange={(e) =>
                                  setOutputDrafts((prev) => ({
                                    ...prev,
                                    [meta.key]: { ...d, min: e.target.value },
                                  }))
                                }
                              />
                            </td>
                            <td>
                              <input
                                type="number"
                                step="any"
                                className="crew-prompt-input num"
                                style={{ width: "95px", padding: "4px 7px" }}
                                placeholder="Any"
                                value={d.max}
                                onChange={(e) =>
                                  setOutputDrafts((prev) => ({
                                    ...prev,
                                    [meta.key]: { ...d, max: e.target.value },
                                  }))
                                }
                              />
                            </td>
                            <td className="num">{displayUnitLabel(meta.unit, units)}</td>
                            <td className="num" style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>
                              {env
                                ? `${siToDisplayStr(env.min, meta.unit, units)} – ${siToDisplayStr(env.max, meta.unit, units)} ${displayUnitLabel(meta.unit, units)} (${env.count} runs)`
                                : "Not reported in CarSetup YAML"}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Per-Knob Optional Bounds */}
              <div>
                <div className="kpi-label" style={{ marginBottom: "0.4rem" }}>
                  Per-Knob Garage Limits (Optional — Leave Blank to Use Observed Envelope)
                </div>
                <div className="doe-factor-groups">
                  {groupedCatalog.map(([grpName, items]) => (
                    <div key={`tech-${grpName}`} className="doe-factor-group-card">
                      <div className="kpi-label" style={{ marginBottom: "0.15rem" }}>
                        {grpName}
                      </div>
                      {items.map((item) => {
                        const d = knobDrafts[item.key] ?? { min: "", max: "" };
                        const uLbl = displayUnitLabel(item.unit, units);
                        return (
                          <div key={`tk-${item.key}`} style={{ display: "flex", flexDirection: "column", gap: "0.18rem", fontSize: "0.75rem" }}>
                            <div style={{ display: "flex", justifyContent: "space-between", gap: "0.3rem" }}>
                              <strong>{item.label}</strong>
                              <span style={{ color: "var(--text-muted)" }}>{uLbl}</span>
                            </div>
                            <div style={{ display: "flex", gap: "0.3rem", alignItems: "center" }}>
                              <input
                                type="number"
                                step="any"
                                className="crew-prompt-input num"
                                style={{ width: "78px", padding: "3px 6px", fontSize: "0.74rem" }}
                                placeholder={`Min (${siToDisplayStr(item.min_bound, item.unit, units)})`}
                                value={d.min}
                                onChange={(e) =>
                                  setKnobDrafts((prev) => ({
                                    ...prev,
                                    [item.key]: { ...d, min: e.target.value },
                                  }))
                                }
                              />
                              <span style={{ color: "var(--text-soft)" }}>–</span>
                              <input
                                type="number"
                                step="any"
                                className="crew-prompt-input num"
                                style={{ width: "78px", padding: "3px 6px", fontSize: "0.74rem" }}
                                placeholder={`Max (${siToDisplayStr(item.max_bound, item.unit, units)})`}
                                value={d.max}
                                onChange={(e) =>
                                  setKnobDrafts((prev) => ({
                                    ...prev,
                                    [item.key]: { ...d, max: e.target.value },
                                  }))
                                }
                              />
                            </div>
                          </div>
                        );
                      })}
                    </div>
                  ))}
                </div>
              </div>

              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem", alignItems: "center" }}>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={techSaving}
                  onClick={() => void handleSaveTechLimits()}
                >
                  <ShieldCheck size={14} /> {techSaving ? "Saving..." : "Save Tech Limits"}
                </button>
                <button
                  type="button"
                  className="btn btn-sm"
                  disabled={techSaving}
                  onClick={() => void handleClearTechLimits()}
                >
                  Clear {techScope === "car" ? "Car Default" : "Track Override"}
                </button>
              </div>
              {techNotice && <div className="alert-box alert-blue">{techNotice}</div>}
            </div>
          )}

          {activeSubTab === "runs" && (
            <div className="cmd-subpanel" style={{ display: "flex", flexDirection: "column", gap: "0.65rem" }}>
              <div style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>
                Uncheck any draft-skewed, crash, or traffic outlier lap to refit the surrogate cleanly. Residual =
                Actual minus Leave-One-Out predicted.
              </div>
              <div className="table-wrapper">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th scope="col">Use</th>
                      <th scope="col">File / Setup</th>
                      <th scope="col">Track Temp</th>
                      <th scope="col">Lap Time</th>
                      <th scope="col">Top Speed</th>
                      <th scope="col">Surrogate Pred</th>
                      <th scope="col">LOO Error</th>
                      <th scope="col">Filter Note</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.run_table.map((r) => {
                      const isExcludedManually = excludedSessionIds.includes(r.session_id);
                      return (
                        <tr key={r.session_id} style={!r.included ? { opacity: 0.58 } : undefined}>
                          <td>
                            <input
                              type="checkbox"
                              aria-label={`Include session ${r.session_id}`}
                              checked={!isExcludedManually && r.included}
                              onChange={() =>
                                setExcludedSessionIds((prev) =>
                                  prev.includes(r.session_id)
                                    ? prev.filter((id) => id !== r.session_id)
                                    : [...prev, r.session_id]
                                )
                              }
                            />
                          </td>
                          <td>
                            <div style={{ fontWeight: 600, fontSize: "0.79rem" }}>{r.setup_name || r.file_name}</div>
                            <div style={{ fontSize: "0.7rem", color: "var(--text-muted)" }}>
                              {r.file_name}
                              {r.recorded_at ? ` · ${r.recorded_at}` : ""}
                            </div>
                          </td>
                          <td className="num">
                            {r.track_temp_c != null ? formatTempC(r.track_temp_c, units, { decimals: 1 }) : "—"}
                          </td>
                          <td className="num">{formatLapTime(r.lap_time_sec)}</td>
                          <td className="num">
                            {r.max_speed_kph != null ? formatSpeedKph(r.max_speed_kph, units, { decimals: 1 }) : "—"}
                          </td>
                          <td className="num">{formatMetric(r.predicted_metric, objective, units)}</td>
                          <td className="num">
                            {r.residual != null ? formatDeltaMetric(r.residual, objective, units) : "—"}
                          </td>
                          <td style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                            {r.exclusion_reason ?? "Included"}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </section>
      )}
    </div>
  );
}

function defaultPair(info: DoeKnobInfo): { low: number; high: number } {
  const step = info.step || 1;
  const delta = step < 5 || info.unit === "clicks" || info.unit === "mm" || info.unit === "deg" ? 2 * step : step;
  const snap = (v: number) =>
    Number(Math.max(info.min_bound, Math.min(info.max_bound, info.base_value + Math.round((v - info.base_value) / step) * step)).toFixed(3));
  let low = snap(info.base_value - delta);
  let high = snap(info.base_value + delta);
  if (Math.abs(high - low) < 1e-5) {
    low = info.base_value;
    high = snap(info.base_value + (info.base_value + delta <= info.max_bound ? delta : -delta));
    if (low > high) [low, high] = [high, low];
  }
  return { low, high };
}

function KnobEffectsChart({
  effects,
  objective,
  units,
  theme,
  fontScale = 1,
  highContrast = false,
}: {
  effects: DoeKnobEffect[];
  objective: DoeObjective;
  units: UnitSystem;
  theme: ThemeId;
  fontScale?: number;
  highContrast?: boolean;
}) {
  const hostRef = useRef<HTMLDivElement | null>(null);
  const top = useMemo(() => effects.slice(0, 9).reverse(), [effects]);

  useEffect(() => {
    if (!hostRef.current || top.length === 0) return;
    const chart = echarts.init(hostRef.current);
    const isLight = theme === "S4SGoldBlueLight";
    const textCol = isLight ? (highContrast ? "#1E293B" : "#475569") : highContrast ? "#CBD5E1" : "#94A3B8";
    const gridCol = isLight ? (highContrast ? "#94A3B8" : "#D4DCE8") : highContrast ? "#3B465E" : "#222938";
    const greenCol = isLight ? "#15803D" : "#4ADE80";
    const amberCol = isLight ? "#B45309" : "#FBBF24";
    const fs = (base: number) => Math.round(base * fontScale * 10) / 10;

    const labels = top.map((e) => e.label);
    const seriesVals = top.map((e) => {
      const dispVal =
        objective === "lap_time"
          ? e.favorable_effect
          : units === "standard"
            ? e.favorable_effect * 0.62137119
            : e.favorable_effect;
      return {
        value: Number(dispVal.toFixed(4)),
        itemStyle: { color: e.span_effect <= 0 ? (objective === "lap_time" ? greenCol : amberCol) : (objective === "lap_time" ? amberCol : greenCol) },
      };
    });

    const uLbl = objective === "lap_time" ? "s" : units === "standard" ? "mph" : "km/h";

    chart.setOption({
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "shadow" },
        textStyle: { fontSize: fs(11) },
        formatter: (params: unknown) => {
          const list = Array.isArray(params) ? params : [];
          if (!list.length) return "";
          const first = list[0] as { dataIndex: number };
          const item = top[first.dataIndex];
          if (!item) return "";
          return (
            `<strong>${item.label}</strong><br/>` +
            `Tested: ${formatSetupParam(item.min_observed, item.unit, item.step, units)} → ${formatSetupParam(item.max_observed, item.unit, item.step, units)}<br/>` +
            `Direction: <strong>${item.direction_label}</strong> (${item.impact_pct.toFixed(1)}% weight)<br/>` +
            `Gain across span: <strong>${formatDeltaMetric(objective === "lap_time" ? -Math.abs(item.span_effect) : Math.abs(item.span_effect), objective, units)}</strong>`
          );
        },
      },
      grid: { left: 135, right: 20, top: 8, bottom: 26 },
      xAxis: {
        type: "value",
        name: `Favorable Gain (${uLbl})`,
        nameLocation: "middle",
        nameGap: 18,
        nameTextStyle: { color: textCol, fontSize: fs(10) },
        axisLabel: { color: textCol, fontSize: fs(10) },
        splitLine: { lineStyle: { color: gridCol, type: "dashed" } },
      },
      yAxis: {
        type: "category",
        data: labels,
        axisLabel: { color: textCol, fontSize: fs(10.5) },
        axisLine: { lineStyle: { color: gridCol } },
      },
      series: [
        {
          type: "bar",
          data: seriesVals.map((s, i) => ({
            value: Math.abs(s.value),
            itemStyle: {
              color: top[i]?.direction_label === "Higher is faster" ? greenCol : amberCol,
              borderRadius: [0, 4, 4, 0],
            },
          })),
          barMaxWidth: 18,
        },
      ],
    });

    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
    };
  }, [top, objective, units, theme, fontScale, highContrast]);

  return <div ref={hostRef} style={{ width: "100%", height: `${Math.max(190, top.length * 26)}px` }} />;
}
