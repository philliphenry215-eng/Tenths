import { RotateCcw, Thermometer, Wind } from "lucide-react";
import type { AeroForcesSummary, WeatherOverride } from "../types/api";
import {
  convertSpeedMps,
  formatForceN,
  formatSpeedKph,
  formatTempC,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";

interface AeroSpeedCardProps {
  aeroForces: AeroForcesSummary;
  units: UnitSystem;
  weatherOverride: WeatherOverride | null;
  onChangeWeather: (next: WeatherOverride | null) => void;
}

function fmtSignedSec(v: number): string {
  const s = v > 0 ? "+" : "";
  return `${s}${v.toFixed(2)}s`;
}

export function AeroSpeedCard({
  aeroForces,
  units,
  weatherOverride,
  onChangeWeather,
}: AeroSpeedCardProps) {
  const simW = aeroForces.sim_weather;
  const baseW = aeroForces.base_weather;
  const speedUnit = units === "standard" ? "mph" : "km/h";

  const activeAirTempC = weatherOverride?.air_temp_c ?? baseW.air_temp_c ?? 20;
  const activeWindMps = weatherOverride?.wind_vel_mps ?? baseW.wind_vel_mps ?? 0;
  const activeWindDirDeg = weatherOverride?.wind_dir_deg ?? baseW.wind_dir_deg ?? 0;

  const displayAirTempInput =
    units === "standard" ? Math.round((activeAirTempC * 9) / 5 + 32) : Math.round(activeAirTempC);
  const displayWindInput =
    units === "standard" ? Number((activeWindMps * 2.236936).toFixed(1)) : Number((activeWindMps * 3.6).toFixed(1));

  const updateWeatherField = (patch: Partial<WeatherOverride>) => {
    onChangeWeather({
      air_temp_c: weatherOverride?.air_temp_c ?? baseW.air_temp_c ?? 20,
      wind_vel_mps: weatherOverride?.wind_vel_mps ?? baseW.wind_vel_mps ?? 0,
      wind_dir_deg: weatherOverride?.wind_dir_deg ?? baseW.wind_dir_deg ?? 0,
      ...patch,
    });
  };

  return (
    <section className="card" aria-label="Aero Drag, Downforce and Speed Trade-Off">
      <div className="card-header">
        <div>
          <h3 className="card-title">
            <Wind size={17} /> Aero Drag, Downforce &amp; Speed Trade-Off
          </h3>
          <p style={{ margin: "0.2rem 0 0", fontSize: "0.8rem", color: "var(--text-muted)" }}>
            Estimated forces at {formatSpeedKph(aeroForces.ref_speed_kph, units, { decimals: 0 })} using{" "}
            {aeroForces.weather_overridden ? "custom qualifying weather" : "actual session air density & wind"}.
          </p>
        </div>
        <span className={`badge ${aeroForces.weather_overridden ? "badge-amber" : "badge-blue"}`}>
          {aeroForces.weather_overridden ? "Custom Weather Active" : "Physics Estimate"}
        </span>
      </div>

      <div className="kpi-strip" style={{ marginBottom: "0.75rem" }}>
        <div className="kpi-tile">
          <div className="kpi-label">Total Downforce</div>
          <div className="kpi-value num">{formatForceN(aeroForces.df_total_sim_n, units)}</div>
          <div className="kpi-sub num">
            {formatForceN(aeroForces.delta_df_total_n, units, { signed: true })} • F{" "}
            {formatForceN(aeroForces.df_front_sim_n, units, { withUnit: false })} / R{" "}
            {formatForceN(aeroForces.df_rear_sim_n, units)}
          </div>
        </div>

        <div className="kpi-tile">
          <div className="kpi-label">Total Drag &amp; L/D</div>
          <div className="kpi-value num">
            {formatForceN(aeroForces.drag_sim_n, units)} • L/D {aeroForces.l_over_d_sim.toFixed(2)}
          </div>
          <div className="kpi-sub num">
            Drag {aeroForces.delta_drag_pct > 0 ? "+" : ""}
            {aeroForces.delta_drag_pct.toFixed(1)}% (C<sub>D</sub>A {aeroForces.cd_a_sim_m2.toFixed(3)} m²)
          </div>
        </div>

        <div className="kpi-tile">
          <div className="kpi-label">Straight Top Speed Δ</div>
          <div
            className="kpi-value num"
            style={{
              color:
                aeroForces.delta_top_speed_kph >= 0.25
                  ? "var(--status-green)"
                  : aeroForces.delta_top_speed_kph <= -0.25
                  ? "var(--status-red)"
                  : undefined,
            }}
          >
            {formatSpeedKph(aeroForces.delta_top_speed_kph, units, { signed: true, decimals: 1 })}
          </div>
          <div className="kpi-sub">
            Air density {simW.air_density_kg_m3.toFixed(3)} kg/m³ ({simW.density_delta_vs_isa_pct > 0 ? "+" : ""}
            {simW.density_delta_vs_isa_pct.toFixed(1)}%)
          </div>
        </div>

        <div className="kpi-tile">
          <div className="kpi-label">Straight vs. Corner Δ</div>
          <div
            className="kpi-value num"
            style={{
              color:
                aeroForces.est_net_aero_dt_sec <= -0.02
                  ? "var(--status-green)"
                  : aeroForces.est_net_aero_dt_sec >= 0.02
                  ? "var(--status-red)"
                  : undefined,
            }}
          >
            {fmtSignedSec(aeroForces.est_net_aero_dt_sec)} net
          </div>
          <div className="kpi-sub num">
            Straights {fmtSignedSec(aeroForces.est_straight_dt_sec)} • Fast Turns{" "}
            {fmtSignedSec(aeroForces.est_corner_dt_sec)}
          </div>
        </div>
      </div>

      <div className="alert-box alert-blue" style={{ marginBottom: "0.65rem", fontSize: "0.82rem" }}>
        <strong>Trade-Off:</strong> {localizeUnitsText(aeroForces.tradeoff_headline, units)}
        <div style={{ marginTop: "0.25rem", color: "var(--text-muted)" }}>
          {localizeUnitsText(simW.wind_impact_summary, units)}
        </div>
      </div>

      <details className="eng-details">
        <summary className="eng-summary">
          <Thermometer size={14} /> Weather &amp; Wind What-If (Test Superspeedway Tailwind / Air Density)
        </summary>
        <div className="eng-details-body" style={{ paddingTop: "0.65rem" }}>
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fit, minmax(175px, 1fr))",
              gap: "0.75rem",
              alignItems: "end",
            }}
          >
            <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "0.78rem" }}>
              <span className="kpi-label">
                Air Temp ({units === "standard" ? "°F" : "°C"}):{" "}
                <strong className="num">{formatTempC(activeAirTempC, units, { decimals: 0 })}</strong>
              </span>
              <input
                type="range"
                min={units === "standard" ? 35 : 2}
                max={units === "standard" ? 110 : 43}
                step={1}
                value={displayAirTempInput}
                onChange={(e) => {
                  const v = Number(e.target.value);
                  const c = units === "standard" ? ((v - 32) * 5) / 9 : v;
                  updateWeatherField({ air_temp_c: Number(c.toFixed(1)) });
                }}
              />
            </label>

            <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "0.78rem" }}>
              <span className="kpi-label">
                Wind Speed ({speedUnit}):{" "}
                <strong className="num">
                  {convertSpeedMps(activeWindMps, units)} {speedUnit}
                </strong>
              </span>
              <input
                type="range"
                min={0}
                max={units === "standard" ? 25 : 40}
                step={0.5}
                value={displayWindInput}
                onChange={(e) => {
                  const v = Number(e.target.value);
                  const mps = units === "standard" ? v / 2.236936 : v / 3.6;
                  updateWeatherField({ wind_vel_mps: Number(mps.toFixed(2)) });
                }}
              />
            </label>

            <label style={{ display: "flex", flexDirection: "column", gap: "0.25rem", fontSize: "0.78rem" }}>
              <span className="kpi-label">
                Wind From ({Math.round(activeWindDirDeg)}° {simW.wind_compass})
              </span>
              <input
                type="range"
                min={0}
                max={355}
                step={5}
                value={Math.round(activeWindDirDeg)}
                onChange={(e) => updateWeatherField({ wind_dir_deg: Number(e.target.value) })}
              />
            </label>

            {aeroForces.weather_overridden && (
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => onChangeWeather(null)}
                style={{ justifySelf: "start" }}
              >
                <RotateCcw size={13} /> Reset to Session Weather
              </button>
            )}
          </div>
        </div>
      </details>
    </section>
  );
}
