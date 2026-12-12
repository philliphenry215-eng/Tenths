import { useMemo, useState } from "react";
import {
  AlertTriangle,
  Compass,
  FlaskConical,
  Gauge,
  RotateCcw,
  ShieldCheck,
  SlidersHorizontal,
  Thermometer,
  Wind,
} from "lucide-react";
import type {
  CarTwinSummaryResponse,
  CornerKey,
  EngineeringCornerPrediction,
  EngineeringSimulateResponse,
  EngineeringTireOmiPrediction,
  SetupBlueprintZoneKey,
  ShockAnalysisCorner,
  TwinKnobSpec,
} from "../types/api";
import {
  formatLengthMm,
  formatSetupParam,
  formatSpeedKph,
  formatTempC,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";

interface SetupDesignerPanelProps {
  twinSummary: CarTwinSummaryResponse;
  simResult: EngineeringSimulateResponse | null;
  simLoading: boolean;
  draftKnobs: Record<string, number>;
  draftLabel?: string | null;
  donorSummary?: string[];
  units: UnitSystem;
  leanMode?: boolean;
  shockCorners?: ShockAnalysisCorner[];
  onKnobChange: (key: string, nextVal: number) => void;
  onResetKnobs: () => void;
  onSendChangedToDoe: (changedKeys: string[]) => void;
}

type KnobFilterMode = "core" | "all" | "changed";

const CORE_LEAVES = new Set([
  "ShockCollarOffset",
  "SpringRate",
  "SpringPerchOffset",
  "RideHeight",
  "Camber",
  "Caster",
  "ToeIn",
  "ColdPressure",
  "ArbArm",
  "ArbPreload",
  "Preload",
  "Attach",
  "FrontBrakeBias",
  "BrakePressureBias",
  "DiffPreload",
  "RearWingAngle",
  "WingAngle",
  "BumpRubberGap",
  "LsCompDamping",
  "HsCompDamping",
  "HsCompDmpSlope",
  "LsRbdDamping",
  "HsRbdDamping",
  "HsRbdDmpSlope",
  "LsRebound",
  "LsCompression",
  "HsRebound",
  "HsCompression",
  "HsCompSlope",
  "HsRebSlope",
]);

function snapToStep(val: number, base: number, step: number, lo: number, hi: number): number {
  const safeStep = step > 1e-6 ? step : 1;
  const snapped = base + Math.round((val - base) / safeStep) * safeStep;
  const clamped = Math.max(lo, Math.min(hi, snapped));
  return Number(clamped.toFixed(4));
}

function formatMarginBadge(
  cornerPred: EngineeringCornerPrediction,
  units: UnitSystem
): { text: string; badgeCls: string; title: string } {
  const isBumpStop =
    cornerPred.shock_margin_mode === "bump_stop" ||
    cornerPred.shock_margin_label.includes("bump stop");

  if (isBumpStop) {
    if (cornerPred.shock_margin_mm < 0) {
      return {
        text: `On Bump Stop (${formatLengthMm(Math.abs(cornerPred.shock_margin_mm), units)} deep)`,
        badgeCls: "badge-amber",
        title: "Suspension compresses into the bump rubber at peak corner load.",
      };
    }
    return {
      text: `${formatLengthMm(cornerPred.shock_margin_mm, units)} to bump stop`,
      badgeCls: cornerPred.shock_margin_mm < 4.0 ? "badge-amber" : "badge-green",
      title: "Remaining shock travel before engaging the bump rubber at peak load.",
    };
  }

  if (cornerPred.min_rh_sim_mm <= 0.15) {
    return {
      text: `Touching Track (${formatLengthMm(0, units)} min)`,
      badgeCls: "badge-red",
      title:
        "This corner compresses to zero clearance at peak speed/banking (normal in superspeedway qualifying trim, or bottoming on bumpy tracks).",
    };
  }
  if (cornerPred.shock_margin_mm < 0) {
    return {
      text: `Tight Floor (${formatLengthMm(cornerPred.min_rh_sim_mm, units)} min)`,
      badgeCls: "badge-amber",
      title: "Minimum dynamic ride height dips inside Tenths' default floor safety cushion.",
    };
  }
  return {
    text: `${formatLengthMm(cornerPred.min_rh_sim_mm, units)} min clearance`,
    badgeCls: cornerPred.shock_margin_mm < 4.0 ? "badge-amber" : "badge-green",
    title: "Minimum dynamic ground clearance at peak speed/cornering load.",
  };
}

function CornerHudCard({
  cornerKey,
  title,
  cornerPred,
  tireOmi,
  shockCorner,
  knobs,
  baseKnobs,
  draftKnobs,
  units,
  onKnobChange,
}: {
  cornerKey: CornerKey;
  title: string;
  cornerPred?: EngineeringCornerPrediction;
  tireOmi?: EngineeringTireOmiPrediction;
  shockCorner?: ShockAnalysisCorner;
  knobs: TwinKnobSpec[];
  baseKnobs: Record<string, number>;
  draftKnobs: Record<string, number>;
  units: UnitSystem;
  onKnobChange: (key: string, nextVal: number) => void;
}) {
  const marginBadge = cornerPred ? formatMarginBadge(cornerPred, units) : null;
  const marginRisk = marginBadge?.badgeCls === "badge-red";
  const cornerLabelCls = cornerKey.startsWith("l") ? "badge-blue" : "badge-amber";

  return (
    <article className={`card eng-corner-card${marginRisk ? " is-risk" : ""}`} aria-label={title}>
      <div className="eng-corner-head">
        <div style={{ display: "flex", alignItems: "center", gap: "0.45rem" }}>
          <span className={`badge ${cornerLabelCls} num`} style={{ fontSize: "0.7rem" }}>
            {cornerKey.toUpperCase()}
          </span>
          <h3 style={{ margin: 0, fontSize: "0.94rem", fontWeight: 700 }}>{title}</h3>
        </div>
        {marginBadge && (
          <span
            className={`badge num ${marginBadge.badgeCls}`}
            style={{ fontSize: "0.68rem" }}
            title={marginBadge.title}
          >
            {marginBadge.text}
          </span>
        )}
      </div>

      {cornerPred && (
        <div className="eng-corner-hud num">
          <div className="eng-hud-cell">
            <span className="eng-hud-lbl">Static RH</span>
            <span className="eng-hud-val">
              {formatLengthMm(cornerPred.static_rh_sim_mm, units)}
              {Math.abs(cornerPred.static_rh_delta_mm) >= 0.05 && (
                <small className={cornerPred.static_rh_delta_mm > 0 ? "txt-blue" : "txt-amber"}>
                  {" "}
                  ({formatLengthMm(cornerPred.static_rh_delta_mm, units, { signed: true })})
                </small>
              )}
            </span>
          </div>
          <div className="eng-hud-cell">
            <span className="eng-hud-lbl">High-Speed RH</span>
            <span className="eng-hud-val">
              {formatLengthMm(cornerPred.hs_avg_rh_sim_mm, units)}
              {Math.abs(cornerPred.hs_avg_rh_delta_mm) >= 0.05 && (
                <small className={cornerPred.hs_avg_rh_delta_mm > 0 ? "txt-blue" : "txt-amber"}>
                  {" "}
                  ({formatLengthMm(cornerPred.hs_avg_rh_delta_mm, units, { signed: true })})
                </small>
              )}
            </span>
          </div>
          <div className="eng-hud-cell">
            <span className="eng-hud-lbl">Min Floor RH</span>
            <span className="eng-hud-val">{formatLengthMm(cornerPred.min_rh_sim_mm, units)}</span>
          </div>
          <div className="eng-hud-cell">
            <span className="eng-hud-lbl">Dyn Camber</span>
            <span className="eng-hud-val">
              {cornerPred.dynamic_camber_sim_deg.toFixed(2)}°
              {Math.abs(cornerPred.dynamic_camber_delta_deg) >= 0.02 && (
                <small>
                  {" "}
                  ({cornerPred.dynamic_camber_delta_deg > 0 ? "+" : ""}
                  {cornerPred.dynamic_camber_delta_deg.toFixed(2)}°)
                </small>
              )}
            </span>
          </div>
        </div>
      )}

      {tireOmi && (
        <div className="eng-omi-bar num" title={`Tire O-M-I Balance: ${tireOmi.status}`}>
          <span className="eng-omi-tag">O-M-I</span>
          <span className="eng-omi-cell">{formatTempC(tireOmi.outer_c, units, { decimals: 0 })}</span>
          <span className="eng-omi-cell">{formatTempC(tireOmi.middle_c, units, { decimals: 0 })}</span>
          <span className="eng-omi-cell">{formatTempC(tireOmi.inner_c, units, { decimals: 0 })}</span>
          <span
            className={`badge ${
              tireOmi.status === "Balanced O-M-I" ? "badge-green" : "badge-amber"
            }`}
            style={{ fontSize: "0.64rem", marginLeft: "auto" }}
          >
            {tireOmi.status}
          </span>
        </div>
      )}

      {shockCorner && (
        <div
          className="eng-omi-bar num"
          title={shockCorner.finding}
          style={{ marginTop: tireOmi ? "0.25rem" : undefined }}
        >
          <span className="eng-omi-tag">SHOCK LS</span>
          <span className="shock-ls-reb">Reb {shockCorner.histogram.lo_reb_pct.toFixed(1)}%</span>
          <span className="shock-ls-bump">Bump {shockCorner.histogram.lo_bump_pct.toFixed(1)}%</span>
          <span
            className={`badge ${
              shockCorner.status === "balanced"
                ? "badge-green"
                : shockCorner.status.startsWith("slope") || shockCorner.status === "hs_asymmetry"
                ? "badge-amber"
                : "badge-red"
            }`}
            style={{ fontSize: "0.62rem", marginLeft: "auto" }}
          >
            {shockCorner.status === "balanced"
              ? "Balanced"
              : shockCorner.status.replace("excessive_", "").replace(/_/g, " ")}
          </span>
        </div>
      )}

      <div className="eng-stepper-list">
        {knobs.length === 0 ? (
          <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
            No matching knobs in this filter.
          </div>
        ) : (
          knobs.map((spec) => (
            <KnobStepperRow
              key={spec.key}
              spec={spec}
              baseVal={baseKnobs[spec.key]}
              curVal={draftKnobs[spec.key] ?? baseKnobs[spec.key]}
              units={units}
              onKnobChange={onKnobChange}
            />
          ))
        )}
      </div>
    </article>
  );
}

function ZoneStepperCard({
  title,
  knobs,
  baseKnobs,
  draftKnobs,
  units,
  extraSummary,
  onKnobChange,
}: {
  title: string;
  knobs: TwinKnobSpec[];
  baseKnobs: Record<string, number>;
  draftKnobs: Record<string, number>;
  units: UnitSystem;
  extraSummary?: React.ReactNode;
  onKnobChange: (key: string, nextVal: number) => void;
}) {
  return (
    <article className="card eng-zone-card" aria-label={title}>
      <div className="eng-corner-head" style={{ marginBottom: "0.45rem" }}>
        <h3 style={{ margin: 0, fontSize: "0.9rem", fontWeight: 700 }}>{title}</h3>
      </div>
      {extraSummary}

      <div className="eng-stepper-list">
        {knobs.length === 0 ? (
          <div style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
            No adjustable knobs in this zone under current filter.
          </div>
        ) : (
          knobs.map((spec) => (
            <KnobStepperRow
              key={spec.key}
              spec={spec}
              baseVal={baseKnobs[spec.key]}
              curVal={draftKnobs[spec.key] ?? baseKnobs[spec.key]}
              units={units}
              onKnobChange={onKnobChange}
            />
          ))
        )}
      </div>
    </article>
  );
}

function KnobStepperRow({
  spec,
  baseVal,
  curVal,
  units,
  onKnobChange,
}: {
  spec: TwinKnobSpec;
  baseVal: number | undefined;
  curVal: number | undefined;
  units: UnitSystem;
  onKnobChange: (key: string, nextVal: number) => void;
}) {
  if (curVal == null || baseVal == null) return null;
  const delta = curVal - baseVal;
  const changed = Math.abs(delta) > 1e-5;
  const step = spec.step > 1e-6 ? spec.step : 1;
  const isFlag = spec.unit === "flag";
  const shortLabel = spec.label
    .replace(/^(LF|RF|LR|RR|Front ARB|Rear ARB|Front|Rear)\s+/i, "")
    .trim();

  return (
    <div className={`eng-stepper-row${changed ? " is-changed" : ""}`}>
      <div className="eng-stepper-meta">
        <span className="eng-stepper-name" title={`${spec.label} (${spec.key})`}>
          {shortLabel}
        </span>
        {changed && (
          <span className="eng-stepper-delta num">
            {isFlag
              ? curVal >= 0.5
                ? "ON"
                : "OFF"
              : formatSetupParam(delta, spec.unit, spec.step, units, { signed: true })}
          </span>
        )}
      </div>
      <div className="eng-stepper-controls">
        {isFlag ? (
          <button
            type="button"
            className={`btn btn-sm ${curVal >= 0.5 ? "btn-primary" : ""}`}
            style={{ minWidth: "56px", fontSize: "0.72rem", padding: "3px 8px" }}
            onClick={() => onKnobChange(spec.key, curVal >= 0.5 ? 0 : 1)}
          >
            {curVal >= 0.5 ? "Attached" : "Detached"}
          </button>
        ) : (
          <>
            <button
              type="button"
              className="eng-step-btn"
              aria-label={`Decrease ${spec.label}`}
              disabled={curVal <= spec.min_bound + 1e-5}
              onClick={() =>
                onKnobChange(spec.key, snapToStep(curVal - step, baseVal, step, spec.min_bound, spec.max_bound))
              }
            >
              −
            </button>
            <span className="eng-step-val num">
              {formatSetupParam(curVal, spec.unit, spec.step, units)}
            </span>
            <button
              type="button"
              className="eng-step-btn"
              aria-label={`Increase ${spec.label}`}
              disabled={curVal >= spec.max_bound - 1e-5}
              onClick={() =>
                onKnobChange(spec.key, snapToStep(curVal + step, baseVal, step, spec.min_bound, spec.max_bound))
              }
            >
              +
            </button>
          </>
        )}
      </div>
    </div>
  );
}

export function SetupDesignerPanel({
  twinSummary,
  simResult,
  simLoading,
  draftKnobs,
  draftLabel = null,
  donorSummary = [],
  units,
  leanMode = false,
  shockCorners = [],
  onKnobChange,
  onResetKnobs,
  onSendChangedToDoe,
}: SetupDesignerPanelProps) {
  const [filterMode, setFilterMode] = useState<KnobFilterMode>("core");
  const [searchText, setSearchText] = useState<string>("");

  const baseKnobs = twinSummary.baseline_knobs;
  const knobSpecs = twinSummary.knob_specs;
  const shockByCorner = useMemo(() => {
    const map: Record<string, ShockAnalysisCorner> = {};
    for (const sc of shockCorners) {
      map[sc.corner] = sc;
    }
    return map;
  }, [shockCorners]);

  const knobsByZone = useMemo(() => {
    const map: Record<SetupBlueprintZoneKey, TwinKnobSpec[]> = {
      front: [],
      left_front: [],
      right_front: [],
      center: [],
      left_rear: [],
      right_rear: [],
      rear: [],
      other: [],
    };
    const q = searchText.trim().toLowerCase();
    for (const sp of Object.values(knobSpecs)) {
      if (!(sp.key in baseKnobs)) continue;
      const cur = draftKnobs[sp.key] ?? baseKnobs[sp.key];
      const isChanged = Math.abs(cur - baseKnobs[sp.key]) >= 1e-5;
      if (filterMode === "core" && !CORE_LEAVES.has(sp.leaf) && !isChanged) continue;
      if (filterMode === "changed" && !isChanged) continue;
      if (q && !sp.label.toLowerCase().includes(q) && !sp.key.toLowerCase().includes(q)) continue;
      const z = sp.zone in map ? sp.zone : "other";
      map[z].push(sp);
    }
    for (const z of Object.keys(map) as SetupBlueprintZoneKey[]) {
      map[z].sort((a, b) => b.priority_score - a.priority_score || a.label.localeCompare(b.label));
    }
    return map;
  }, [knobSpecs, baseKnobs, draftKnobs, filterMode, searchText]);

  const worstMarginCorner = useMemo(() => {
    if (!simResult) return null;
    const list = Object.values(simResult.corners);
    return list.sort((a, b) => a.shock_margin_mm - b.shock_margin_mm)[0] ?? null;
  }, [simResult]);

  const acc = twinSummary.model_accuracy;
  const accuracyChips = useMemo(() => {
    const items: Array<{ label: string; r2: number; rmse: string }> = [];
    const pairs: Array<[string, string, "mm" | "%"]> = [
      ["lf_rh_mm", "LF Static", "mm"],
      ["rf_rh_mm", "RF Static", "mm"],
      ["rr_rh_mm", "RR Static", "mm"],
      ["cross_weight_pct", "Cross Wt", "%"],
      ["hs_avg_lf_mm", "LF HS Dyn", "mm"],
      ["hs_avg_rf_mm", "RF HS Dyn", "mm"],
    ];
    for (const [k, label, unit] of pairs) {
      const m = acc[k];
      if (!m) continue;
      items.push({
        label,
        r2: m.loo_r2,
        rmse: unit === "%" ? `±${m.loo_rmse.toFixed(2)}%` : `±${formatLengthMm(m.loo_rmse, units)}`,
      });
    }
    return items;
  }, [acc, units]);

  const changedCount = simResult?.changed_count ?? 0;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "0.9rem" }}>
      {/* Car-Wide Twin Knowledge Banner (crisp 1-line bar in leanMode) */}
      {leanMode ? (
        <section className="card lean-pad-status" aria-label="Setup Pad Status">
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: "0.5rem" }}>
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "0.45rem" }}>
              <span className="badge badge-blue">
                <Compass size={13} /> 4-Corner Setup Pad · {twinSummary.total_runs} runs
              </span>
              {draftLabel && (
                <span className="badge badge-amber">Draft: {draftLabel}</span>
              )}
              {simLoading && (
                <span className="badge badge-amber">Updating Twin simulation...</span>
              )}
            </div>
            {(draftLabel || changedCount > 0) && (
              <button type="button" className="btn btn-sm" onClick={onResetKnobs}>
                <RotateCcw size={12} /> Reset to Baseline ({changedCount})
              </button>
            )}
          </div>
        </section>
      ) : (
        <section className="card eng-twin-banner" aria-label="Car Digital Twin Calibration Status">
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: "0.6rem" }}>
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
            <span className="badge badge-blue" style={{ fontSize: "0.74rem" }}>
              <Compass size={13} /> Car-Wide 4-Corner Twin · {twinSummary.total_runs} runs across{" "}
              {twinSummary.track_count} track{twinSummary.track_count === 1 ? "" : "s"}
            </span>
            {twinSummary.dynamic_runs > 0 && (
              <span className="badge badge-green num" style={{ fontSize: "0.72rem" }}>
                {twinSummary.dynamic_runs} dynamic telemetry runs fitted
              </span>
            )}
            {simLoading && (
              <span className="badge badge-amber" style={{ fontSize: "0.71rem" }}>
                Updating simulation...
              </span>
            )}
          </div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem" }}>
            {accuracyChips.map((c) => (
              <span key={c.label} className="badge badge-neutral num" style={{ fontSize: "0.7rem" }} title={`Cross-validated LOO R² = ${c.r2.toFixed(3)}`}>
                {c.label} {c.rmse} (R² {c.r2.toFixed(2)})
              </span>
            ))}
          </div>
        </div>
        {twinSummary.similar_tracks.length > 0 && (
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "0.4rem", marginTop: "0.45rem", fontSize: "0.75rem", color: "var(--text-muted)" }}>
            <span>Cross-track transfer active (closest tracks in car history):</span>
            {twinSummary.similar_tracks.slice(0, 4).map((t) => (
              <span key={t.track_name} className="badge badge-neutral num" style={{ fontSize: "0.69rem" }}>
                {t.track_display_name} · {t.similarity_pct?.toFixed(0)}% match ({t.run_count})
              </span>
            ))}
          </div>
        )}
        <div style={{ marginTop: "0.45rem", fontSize: "0.76rem", color: "var(--text-muted)" }}>
          {changedCount === 0
            ? "Showing your selected Baseline Run as-driven (0 changes). Use − / + steppers on any corner to test clicks virtually, or load a setup from A/B Setup Debrief or DOE Optimizer."
            : `Simulating virtual setup (${changedCount} change${changedCount === 1 ? "" : "s"} from baseline) — saved automatically until you click Reset.`}
        </div>
        {(draftLabel || changedCount > 0) && (
          <div className="eng-draft-banner">
            <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "0.45rem" }}>
              <span className="badge badge-amber" style={{ fontSize: "0.7rem" }}>
                Active Concept: {draftLabel || "Custom Engineered Tune"}
              </span>
              {donorSummary.map((line, idx) => (
                <span key={idx} className="badge badge-neutral" style={{ fontSize: "0.68rem" }}>
                  {line}
                </span>
              ))}
            </div>
            <button type="button" className="btn btn-sm" onClick={onResetKnobs}>
              <RotateCcw size={12} /> Reset to Baseline
            </button>
          </div>
        )}
      </section>
      )}

      {/* 4 Live Dynamic KPI Cards */}
      {simResult && (
        <section className="eng-kpi-grid" aria-label="Predicted Setup Performance & Tech">
          <div className="card eng-kpi-card">
            <div className="eng-kpi-head">
              <span>Tech &amp; Scales</span>
              {simResult.tech_compliance.is_legal ? (
                <span className="badge badge-green" style={{ fontSize: "0.68rem" }}>
                  <ShieldCheck size={12} /> Tech Legal
                </span>
              ) : (
                <span className="badge badge-red" style={{ fontSize: "0.68rem" }}>
                  <AlertTriangle size={12} /> Tech Violation
                </span>
              )}
            </div>
            <div className="eng-kpi-main num">
              CW {simResult.platform.cross_weight_sim_pct.toFixed(2)}%
              {Math.abs(simResult.platform.cross_weight_delta_pct) >= 0.02 && (
                <small>
                  {" "}
                  ({simResult.platform.cross_weight_delta_pct > 0 ? "+" : ""}
                  {simResult.platform.cross_weight_delta_pct.toFixed(2)}%)
                </small>
              )}
            </div>
            <div className="eng-kpi-sub num">
              Dynamic Rake: {formatLengthMm(simResult.platform.dynamic_rake_sim_mm, units)} (
              {formatLengthMm(simResult.platform.dynamic_rake_delta_mm, units, { signed: true })})
            </div>
          </div>

          <div className="card eng-kpi-card">
            <div className="eng-kpi-head">
              <span>Mid-Corner Balance &amp; Steering</span>
              <SlidersHorizontal size={14} style={{ color: "var(--accent)" }} />
            </div>
            <div className="eng-kpi-main" style={{ fontSize: "0.96rem" }}>
              {simResult.balance.overall_feel}
            </div>
            <div className="eng-kpi-sub num">
              Entry {simResult.balance.entry_delta_us_deg >= 0 ? "+" : ""}
              {simResult.balance.entry_delta_us_deg.toFixed(2)}° · Mid{" "}
              {simResult.balance.mid_delta_us_deg >= 0 ? "+" : ""}
              {simResult.balance.mid_delta_us_deg.toFixed(2)}° · Exit{" "}
              {simResult.balance.exit_delta_us_deg >= 0 ? "+" : ""}
              {simResult.balance.exit_delta_us_deg.toFixed(2)}° · Steer Load{" "}
              {simResult.balance.steering_load_delta_pct >= 0 ? "+" : ""}
              {simResult.balance.steering_load_delta_pct.toFixed(1)}%
            </div>
          </div>

          <div className="card eng-kpi-card">
            <div className="eng-kpi-head">
              <span>Straight Speed &amp; Aero</span>
              <Wind size={14} style={{ color: "var(--accent-secondary)" }} />
            </div>
            <div className="eng-kpi-main num">
              {formatSpeedKph(simResult.aero.top_speed_sim_kph, units, { decimals: 1 })}
              {Math.abs(simResult.aero.top_speed_delta_kph) >= 0.05 && (
                <small className={simResult.aero.top_speed_delta_kph > 0 ? "txt-green" : "txt-amber"}>
                  {" "}
                  ({simResult.aero.top_speed_delta_kph > 0 ? "+" : ""}
                  {formatSpeedKph(simResult.aero.top_speed_delta_kph, units, { decimals: 1 })})
                </small>
              )}
            </div>
            <div className="eng-kpi-sub num">
              DF {simResult.aero.downforce_delta_pct >= 0 ? "+" : ""}
              {simResult.aero.downforce_delta_pct.toFixed(1)}% · Drag{" "}
              {simResult.aero.drag_delta_pct >= 0 ? "+" : ""}
              {simResult.aero.drag_delta_pct.toFixed(1)}% · Aero Bal {simResult.aero.aero_balance_sim_pct.toFixed(1)}%
            </div>
          </div>

          <div className="card eng-kpi-card">
            <div className="eng-kpi-head">
              <span>Shock Travel &amp; Floor Margin</span>
              <Gauge size={14} style={{ color: "var(--accent)" }} />
            </div>
            <div className="eng-kpi-main num">
              {worstMarginCorner ? formatMarginBadge(worstMarginCorner, units).text : "—"}
            </div>
            <div className="eng-kpi-sub num">
              {worstMarginCorner
                ? `Tightest corner: ${worstMarginCorner.label} (Min ${formatLengthMm(worstMarginCorner.min_rh_sim_mm, units)})`
                : "No dynamic travel profile"}
            </div>
          </div>
        </section>
      )}

      {simResult && !simResult.tech_compliance.is_legal && (
        <div className="alert-box alert-red" role="alert">
          <strong>Tech Rule Alert:</strong>{" "}
          {simResult.tech_compliance.violations.map((v) => localizeUnitsText(v, units)).join(" · ")}
        </div>
      )}

      {/* Knob Filter Bar */}
      <div className="eng-filter-bar">
        <div className="mode-toggle" role="group" aria-label="Knob visibility filter">
          {(
            [
              ["core", "Core Chassis & Aero"],
              ["all", "All Garage Knobs"],
              ["changed", `Changed Only (${changedCount})`],
            ] as const
          ).map(([id, lbl]) => (
            <button
              key={id}
              type="button"
              className="mode-toggle-btn"
              aria-pressed={filterMode === id}
              onClick={() => setFilterMode(id)}
            >
              {lbl}
            </button>
          ))}
        </div>

        <input
          type="search"
          aria-label="Filter setup knobs"
          className="eng-search-input"
          placeholder="Search spring, collar, camber, ARB, shock, pressure..."
          value={searchText}
          onChange={(e) => setSearchText(e.target.value)}
        />

        <div style={{ display: "flex", gap: "0.45rem", marginLeft: "auto", flexWrap: "wrap" }}>
          <button
            type="button"
            className="btn btn-sm"
            disabled={changedCount === 0}
            onClick={onResetKnobs}
          >
            <RotateCcw size={13} /> Reset to Baseline
          </button>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={changedCount === 0}
            onClick={() => onSendChangedToDoe((simResult?.changes ?? []).map((c) => c.key))}
          >
            <FlaskConical size={13} /> Send Changed Knobs to DOE Matrix
          </button>
        </div>
      </div>

      {/* Top-Down 4-Corner Car Blueprint */}
      <section className="eng-car-grid" aria-label="4-Corner Top-Down Setup Designer">
        <CornerHudCard
          cornerKey="lf"
          title="Left Front (LF)"
          cornerPred={simResult?.corners.lf}
          tireOmi={simResult?.tire_omi.lf}
          shockCorner={shockByCorner.lf}
          knobs={knobsByZone.left_front}
          baseKnobs={baseKnobs}
          draftKnobs={draftKnobs}
          units={units}
          onKnobChange={onKnobChange}
        />

        <div className="eng-center-col">
          <ZoneStepperCard
            title="Front Axle / ARB / Brakes"
            knobs={knobsByZone.front}
            baseKnobs={baseKnobs}
            draftKnobs={draftKnobs}
            units={units}
            extraSummary={
              simResult && (
                <div className="eng-mini-stat-row num">
                  <span>Front HS Avg: {formatLengthMm(simResult.platform.front_hs_sim_mm, units)}</span>
                  <span>LLTD: {simResult.balance.lltd_front_sim_pct.toFixed(1)}%</span>
                </div>
              )
            }
            onKnobChange={onKnobChange}
          />
          <ZoneStepperCard
            title="Cockpit / Gears / In-Car"
            knobs={knobsByZone.center}
            baseKnobs={baseKnobs}
            draftKnobs={draftKnobs}
            units={units}
            onKnobChange={onKnobChange}
          />
        </div>

        <CornerHudCard
          cornerKey="rf"
          title="Right Front (RF)"
          cornerPred={simResult?.corners.rf}
          tireOmi={simResult?.tire_omi.rf}
          shockCorner={shockByCorner.rf}
          knobs={knobsByZone.right_front}
          baseKnobs={baseKnobs}
          draftKnobs={draftKnobs}
          units={units}
          onKnobChange={onKnobChange}
        />

        <CornerHudCard
          cornerKey="lr"
          title="Left Rear (LR)"
          cornerPred={simResult?.corners.lr}
          tireOmi={simResult?.tire_omi.lr}
          shockCorner={shockByCorner.lr}
          knobs={knobsByZone.left_rear}
          baseKnobs={baseKnobs}
          draftKnobs={draftKnobs}
          units={units}
          onKnobChange={onKnobChange}
        />

        <div className="eng-center-col">
          <ZoneStepperCard
            title="Rear Axle / Wing / Diff"
            knobs={knobsByZone.rear}
            baseKnobs={baseKnobs}
            draftKnobs={draftKnobs}
            units={units}
            extraSummary={
              simResult && (
                <div className="eng-mini-stat-row num">
                  <span>Rear HS Avg: {formatLengthMm(simResult.platform.rear_hs_sim_mm, units)}</span>
                  <span>L/D: {simResult.aero.ld_ratio_sim.toFixed(2)}</span>
                </div>
              )
            }
            onKnobChange={onKnobChange}
          />
          {knobsByZone.other.length > 0 && (
            <ZoneStepperCard
              title="Other Settings"
              knobs={knobsByZone.other}
              baseKnobs={baseKnobs}
              draftKnobs={draftKnobs}
              units={units}
              onKnobChange={onKnobChange}
            />
          )}
        </div>

        <CornerHudCard
          cornerKey="rr"
          title="Right Rear (RR)"
          cornerPred={simResult?.corners.rr}
          tireOmi={simResult?.tire_omi.rr}
          shockCorner={shockByCorner.rr}
          knobs={knobsByZone.right_rear}
          baseKnobs={baseKnobs}
          draftKnobs={draftKnobs}
          units={units}
          onKnobChange={onKnobChange}
        />
      </section>

      {/* Garage Change Sheet */}
      {simResult && simResult.changes.length > 0 && (
        <section className="card" aria-label="Garage Change Sheet">
          <div className="card-header" style={{ marginBottom: "0.5rem" }}>
            <h3 className="card-title" style={{ margin: 0, fontSize: "0.96rem" }}>
              <Thermometer size={16} style={{ color: "var(--accent)" }} /> Virtual Garage Change Sheet (
              {simResult.changes.length} knob{simResult.changes.length === 1 ? "" : "s"} changed)
            </h3>
            <span className="badge badge-amber num">
              Apply these exact clicks in iRacing Garage
            </span>
          </div>
          <div className="table-wrapper">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">Zone</th>
                  <th scope="col">Setup Knob</th>
                  <th scope="col">Baseline</th>
                  <th scope="col">Target</th>
                  <th scope="col">Delta / Clicks</th>
                </tr>
              </thead>
              <tbody>
                {simResult.changes.map((ch) => {
                  const sp = knobSpecs[ch.key];
                  const step = sp?.step ?? 1;
                  return (
                    <tr key={ch.key}>
                      <td style={{ textTransform: "uppercase", fontSize: "0.72rem", color: "var(--text-muted)" }}>
                        {ch.zone.replace("_", " ")}
                      </td>
                      <th scope="row">{ch.label}</th>
                      <td className="num">{formatSetupParam(ch.baseline_value, ch.unit, step, units)}</td>
                      <td className="num" style={{ fontWeight: 700, color: "var(--accent)" }}>
                        {formatSetupParam(ch.target_value, ch.unit, step, units)}
                      </td>
                      <td className="num">
                        {formatSetupParam(ch.delta_value, ch.unit, step, units, { signed: true })}
                        {ch.delta_clicks != null && ch.unit !== "clicks" && (
                          <span style={{ color: "var(--text-muted)", marginLeft: "0.4rem", fontSize: "0.74rem" }}>
                            ({ch.delta_clicks > 0 ? "+" : ""}
                            {ch.delta_clicks} step{Math.abs(ch.delta_clicks) === 1 ? "" : "s"})
                          </span>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
