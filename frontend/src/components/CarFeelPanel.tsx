import { Compass, Gauge } from "lucide-react";
import type { PhaseBalanceSummary, SimulateResponse } from "../types/api";
import { formatLengthMm, localizeUnitsText, type UnitSystem } from "../utils/units";

interface CarFeelPanelProps {
  simData: SimulateResponse;
  units: UnitSystem;
}

function getMeterRows(units: UnitSystem): ReadonlyArray<{ key: string; title: string; subtitle: string }> {
  return [
    { key: "entry", title: "Entry", subtitle: "Braking & turn-in" },
    { key: "mid", title: "Mid-Corner", subtitle: "Apex balance" },
    { key: "exit", title: "Exit", subtitle: "On throttle" },
    {
      key: "low_speed",
      title: "Slow Corners",
      subtitle: units === "standard" ? "Mechanical grip (<87 mph)" : "Mechanical grip (<140 km/h)",
    },
    {
      key: "high_speed",
      title: "Fast Corners",
      subtitle: units === "standard" ? "Aero grip (87+ mph)" : "Aero grip (140+ km/h)",
    },
  ];
}

function degToTrackPct(usDeg: number): number {
  const maxRange = 1.5;
  const clamped = Math.max(-maxRange, Math.min(maxRange, usDeg));
  // -1.5° (Oversteer) -> 6%, 0° (Neutral) -> 50%, +1.5° (Understeer) -> 94%
  return 50 + (clamped / maxRange) * 44;
}

function feelBadgeClass(phase: PhaseBalanceSummary): string {
  if (phase.feel_strength === "Unchanged") return "badge-neutral";
  return phase.delta_us_deg < 0 ? "badge-amber" : "badge-blue";
}

function formatFeelLabel(phase: PhaseBalanceSummary): string {
  if (phase.feel_strength === "Unchanged") return "Unchanged";
  const dir = phase.delta_us_deg < 0 ? "Oversteer" : "Understeer";
  return `${phase.feel_strength} • More ${dir}`;
}

export function CarFeelPanel({ simData, units }: CarFeelPanelProps) {
  const { aero_summary: aero, balance_summary: bal, garage_change_sheet: sheet } = simData;
  const hasChanges = sheet.changes.length > 0;
  const meterRows = getMeterRows(units);

  const hsRearBase = 0.5 * (aero.hs_avg_lr_base_mm + aero.hs_avg_rr_base_mm);
  const hsRearSim = 0.5 * (aero.hs_avg_lr_sim_mm + aero.hs_avg_rr_sim_mm);
  const dHsRear = hsRearSim - hsRearBase;

  const hsFrontBase = 0.5 * (aero.hs_avg_lf_base_mm + aero.hs_avg_rf_base_mm);
  const hsFrontSim = 0.5 * (aero.hs_avg_lf_sim_mm + aero.hs_avg_rf_sim_mm);
  const dHsFront = hsFrontSim - hsFrontBase;

  const curedBottoming = aero.bottoming_pct_base > 0 && aero.bottoming_pct_sim === 0;

  return (
    <section className="card" aria-label="Car Feel & Setup Verdict">
      <div className={`verdict-banner ${hasChanges ? "active" : ""}`} style={{ display: "block" }}>
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: "0.5rem" }}>
          <span className="kpi-label" style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem" }}>
            <Compass size={14} /> How These Clicks Change The Car
          </span>
          <span
            className={`badge ${
              simData.calibration.status === "uncalibrated" ? "badge-blue" : "badge-green"
            }`}
          >
            {localizeUnitsText(simData.calibration.badge, units)}
          </span>
        </div>
        <p className="verdict-text">{localizeUnitsText(simData.overall_verdict, units)}</p>
      </div>

      {/* Platform & Clearance Quick Strip */}
      <div className="kpi-strip" style={{ marginTop: "0.75rem" }}>
        <div className="kpi-tile">
          <div className="kpi-label">High-Speed Rear Height</div>
          <div className="kpi-value num">
            {formatLengthMm(dHsRear, units, { signed: true, metricDecimals: 2 })}
          </div>
          <div className="kpi-sub">
            {formatLengthMm(hsRearBase, units, { withUnit: false })} →{" "}
            {formatLengthMm(hsRearSim, units)} avg above {units === "standard" ? "145 mph" : "234 km/h"}
          </div>
        </div>

        <div className="kpi-tile">
          <div className="kpi-label">High-Speed Front &amp; Splitter</div>
          <div className="kpi-value num">
            {formatLengthMm(dHsFront, units, { signed: true, metricDecimals: 2 })}
          </div>
          <div className="kpi-sub">
            Min splitter:{" "}
            <span className="num">
              {formatLengthMm(aero.min_cfsr_base_mm, units, { withUnit: false })} →{" "}
              {formatLengthMm(aero.min_cfsr_sim_mm, units)}
            </span>
          </div>
        </div>

        <div className="kpi-tile">
          <div className="kpi-label">Floor Bottoming Risk</div>
          <div className="kpi-value num" style={{ display: "flex", alignItems: "center", gap: "0.45rem" }}>
            <span>
              {aero.bottoming_pct_base.toFixed(1)}% → {aero.bottoming_pct_sim.toFixed(1)}%
            </span>
            {curedBottoming && <span className="badge badge-green">Cured</span>}
          </div>
          <div className="kpi-sub">
            Min RR clearance:{" "}
            <span className="num">
              {formatLengthMm(aero.min_rr_base_mm, units, { withUnit: false })} →{" "}
              {formatLengthMm(aero.min_rr_sim_mm, units)}
            </span>
          </div>
        </div>

        <div className="kpi-tile">
          <div className="kpi-label">High-Speed Aero Balance</div>
          <div className="kpi-value num">
            {aero.hs_d_aero_bal_pct >= 0 ? `+${aero.hs_d_aero_bal_pct.toFixed(2)}` : aero.hs_d_aero_bal_pct.toFixed(2)}% Front
          </div>
          <div className="kpi-sub">
            {aero.hs_d_aero_bal_pct > 0.05
              ? "Aero shifts forward (sharper turn-in)"
              : aero.hs_d_aero_bal_pct < -0.05
              ? "Aero shifts rearward (more planted)"
              : "Neutral aero shift"}
          </div>
        </div>
      </div>

      {/* Visual Car Feel Balance Meters */}
      <div style={{ marginTop: "0.9rem" }}>
        <div className="card-header" style={{ marginBottom: "0.45rem" }}>
          <h3 className="card-title" style={{ fontSize: "0.92rem" }}>
            <Gauge size={15} /> Car Balance Feel Meters
          </h3>
          <div className="feel-legend">
            <span>
              <span className="dot-swatch base" /> Baseline
            </span>
            <span>
              <span className="dot-swatch sim" /> Simulated
            </span>
          </div>
        </div>

        <div className="feel-axis-labels">
          <span>◄ Oversteer / Loose (More Rotation)</span>
          <span>Neutral</span>
          <span>Understeer / Tight (More Push) ►</span>
        </div>

        <div className="feel-meters-list">
          {meterRows.map((row) => {
            const p = bal.phases[row.key];
            if (!p) return null;
            const basePct = degToTrackPct(p.baseline_us_deg);
            const simPct = degToTrackPct(p.simulated_us_deg);
            const leftPct = Math.min(basePct, simPct);
            const widthPct = Math.abs(simPct - basePct);
            const feelText = formatFeelLabel(p);

            return (
              <div key={row.key} className="feel-row">
                <div className="feel-row-label">
                  <strong>{row.title}</strong>
                  <span>{row.subtitle}</span>
                </div>

                <div
                  className="feel-track"
                  role="meter"
                  aria-label={`${row.title} balance: ${feelText}`}
                  aria-valuemin={-1.5}
                  aria-valuemax={1.5}
                  aria-valuenow={p.simulated_us_deg}
                >
                  <div className="feel-center-line" />
                  {widthPct > 0.4 && (
                    <div
                      className={`feel-shift-bar ${p.delta_us_deg < 0 ? "os" : "us"}`}
                      style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
                    />
                  )}
                  <div
                    className="feel-dot-base"
                    style={{ left: `${basePct}%` }}
                    title={`Baseline: ${p.baseline_us_deg.toFixed(2)}°`}
                  />
                  <div
                    className="feel-dot-sim"
                    style={{ left: `${simPct}%` }}
                    title={`Simulated: ${p.simulated_us_deg.toFixed(2)}°`}
                  />
                </div>

                <div className="feel-row-result">
                  <span className={`badge ${feelBadgeClass(p)}`}>{feelText}</span>
                  <span className="num feel-delta-small">
                    {p.delta_us_deg >= 0 ? `+${p.delta_us_deg.toFixed(2)}` : p.delta_us_deg.toFixed(2)}°
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}
