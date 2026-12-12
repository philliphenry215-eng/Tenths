import { ChevronDown, ChevronRight, RotateCcw, SlidersHorizontal } from "lucide-react";
import { useState } from "react";
import type {
  CanonicalGT3Setup,
  ObservedBound,
  SetupParameterSpec,
} from "../types/api";
import { formatLengthMm, formatSetupParam, type UnitSystem } from "../utils/units";
import { SetupCoachTip } from "./SetupCoachTip";

interface VirtualGaragePanelProps {
  baseSetup: CanonicalGT3Setup;
  targetValues: Record<string, number>;
  specs: SetupParameterSpec[];
  observedBounds: Record<string, ObservedBound>;
  useCalibration: boolean;
  units: UnitSystem;
  minLegalStaticRhMm?: number;
  onToggleCalibration: (val: boolean) => void;
  onChangeValue: (key: string, nextVal: number) => void;
  onResetAll: () => void;
}

const CATEGORY_ORDER = [
  "Aero Platform",
  "Springs & Bump Stops",
  "Anti-Roll Bars",
  "Brakes & Diff",
  "Shocks & Dampers",
];

export function VirtualGaragePanel({
  baseSetup,
  targetValues,
  specs,
  observedBounds,
  useCalibration,
  units,
  minLegalStaticRhMm = 50.0,
  onToggleCalibration,
  onChangeValue,
  onResetAll,
}: VirtualGaragePanelProps) {
  const [shocksExpanded, setShocksExpanded] = useState<boolean>(false);
  const hasCollarSpecs = specs.some((s) => s.key === "lf_collar_mm");

  const changedCount = specs.filter((spec) => {
    const baseVal = Number(baseSetup[spec.key] ?? 0);
    const curVal = targetValues[spec.key] ?? baseVal;
    return Math.abs(curVal - baseVal) > 1e-6;
  }).length;

  return (
    <aside className="card garage-sidebar scroller" aria-label="Virtual Setup Garage">
      <div className="card-header">
        <h2 className="card-title">
          <SlidersHorizontal size={16} /> Virtual Garage
        </h2>
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          disabled={changedCount === 0}
          onClick={onResetAll}
        >
          <RotateCcw size={13} /> Reset {changedCount > 0 ? `(${changedCount})` : ""}
        </button>
      </div>

      <label
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "0.5rem",
          background: "var(--bg-inset)",
          border: "1px solid var(--border-subtle)",
          borderRadius: "8px",
          padding: "0.45rem 0.65rem",
          fontSize: "0.78rem",
          marginBottom: "0.65rem",
          cursor: "pointer",
        }}
      >
        <span>Use RSI Empirical Calibration</span>
        <input
          type="checkbox"
          checked={useCalibration}
          onChange={(e) => onToggleCalibration(e.target.checked)}
        />
      </label>

      {hasCollarSpecs && (
        <div
          style={{
            background: "var(--bg-inset)",
            border: "1px solid var(--border-subtle)",
            borderRadius: "8px",
            padding: "0.55rem 0.65rem",
            marginBottom: "0.7rem",
            fontSize: "0.75rem",
          }}
        >
          <div style={{ fontWeight: 700, marginBottom: "0.3rem", color: "var(--text-primary)" }}>
            Static Garage Outputs (Read-Only)
          </div>
          <div className="num" style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.2rem 0.6rem" }}>
            <span>LF RH: {formatLengthMm(baseSetup.lf_rh_mm, units)}</span>
            <span>RF RH: {formatLengthMm(baseSetup.rf_rh_mm, units)}</span>
            <span>RR RH: {formatLengthMm(baseSetup.rr_rh_mm, units)}</span>
            <span>
              Wedge: {baseSetup.cross_weight_pct != null ? `${baseSetup.cross_weight_pct.toFixed(1)}%` : "—"}
            </span>
          </div>
          <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap", marginTop: "0.35rem" }}>
            <span className={`badge ${baseSetup.front_arb_attached === false ? "badge-amber" : "badge-neutral"}`} style={{ fontSize: "0.68rem" }}>
              F ARB: {baseSetup.front_arb_attached === false ? "Detached" : `P${baseSetup.front_arb_blades}`}
            </span>
            <span className={`badge ${baseSetup.rear_arb_attached === false ? "badge-amber" : "badge-neutral"}`} style={{ fontSize: "0.68rem" }}>
              R ARB: {baseSetup.rear_arb_attached === false ? "Detached" : `P${baseSetup.rear_arb_blades}`}
            </span>
          </div>
        </div>
      )}

      {CATEGORY_ORDER.map((category) => {
        const items = specs.filter((s) => s.category === category);
        if (items.length === 0) return null;
        const isShocks = category === "Shocks & Dampers";
        const catChanged = items.filter((spec) => {
          const baseVal = Number(baseSetup[spec.key] ?? 0);
          const curVal = targetValues[spec.key] ?? baseVal;
          return Math.abs(curVal - baseVal) > 1e-6;
        }).length;
        return (
          <div key={category}>
            {isShocks ? (
              <button
                type="button"
                className="garage-cat-title"
                onClick={() => setShocksExpanded((prev) => !prev)}
                style={{
                  width: "100%",
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "space-between",
                  background: "transparent",
                  border: "none",
                  cursor: "pointer",
                  paddingRight: 0,
                }}
              >
                <span style={{ display: "inline-flex", alignItems: "center", gap: "4px" }}>
                  {shocksExpanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                  {category} ({items.length})
                </span>
                {catChanged > 0 && <span className="badge badge-amber">{catChanged} changed</span>}
              </button>
            ) : (
              <div className="garage-cat-title">{category}</div>
            )}
            {(!isShocks || shocksExpanded) &&
              items.map((spec) => {
                const baseVal = Number(baseSetup[spec.key] ?? 0);
                const curVal = targetValues[spec.key] ?? baseVal;
                const delta = Number((curVal - baseVal).toFixed(4));
                const clicks = Math.round(delta / spec.step);
                const isChanged = Math.abs(delta) > 1e-6;
                const obs = observedBounds[spec.key];
                const isWithinObserved =
                  obs != null && curVal >= obs.min_observed - 1e-6 && curVal <= obs.max_observed + 1e-6;
                const likelyFailsTech =
                  (spec.key === "front_rh_mm" || spec.key === "rear_rh_mm") && curVal < minLegalStaticRhMm;

                return (
                  <div key={spec.key} className={`knob-row ${isChanged ? "changed" : ""}`}>
                    <div className="knob-top">
                      <div className="knob-label-wrap">
                        <span className="knob-label">{spec.label}</span>
                        <SetupCoachTip spec={spec} units={units} />
                      </div>
                      <div className="knob-controls">
                        <button
                          type="button"
                          className="step-btn"
                          aria-label={`Decrease ${spec.label}`}
                          onClick={() => onChangeValue(spec.key, Number((curVal - spec.step).toFixed(3)))}
                        >
                          −
                        </button>
                        <span className="knob-val num">
                          {formatSetupParam(curVal, spec.unit, spec.step, units)}
                        </span>
                        <button
                          type="button"
                          className="step-btn"
                          aria-label={`Increase ${spec.label}`}
                          onClick={() => onChangeValue(spec.key, Number((curVal + spec.step).toFixed(3)))}
                        >
                          +
                        </button>
                      </div>
                    </div>

                    <div className="knob-meta">
                      <span>
                        Base: <span className="num">{formatSetupParam(baseVal, spec.unit, spec.step, units, { withUnit: false })}</span>
                        {spec.key === "effective_brake_bias_pct" &&
                          baseSetup.brake_bias_source === "live_telemetry" &&
                          " (wheel live)"}
                        {obs && (
                          <>
                            {" • "}Your range:{" "}
                            <span className="num">
                              {formatSetupParam(obs.min_observed, spec.unit, spec.step, units, { withUnit: false })}–
                              {formatSetupParam(obs.max_observed, spec.unit, spec.step, units, { withUnit: false })}
                            </span>
                          </>
                        )}
                      </span>
                      {isChanged && (
                        <span
                          className={`badge ${
                            likelyFailsTech ? "badge-red" : isWithinObserved ? "badge-green" : "badge-amber"
                          }`}
                          style={{ padding: "0.1rem 0.45rem", fontSize: "0.7rem" }}
                        >
                          {clicks > 0 ? `+${clicks}` : clicks} {Math.abs(clicks) === 1 ? "click" : "clicks"}
                        </span>
                      )}
                    </div>
                  </div>
                );
              })}
          </div>
        );
      })}
    </aside>
  );
}
