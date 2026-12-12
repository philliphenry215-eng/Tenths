import * as echarts from "echarts";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Eye,
  FilePlus2,
  Flame,
  Gauge,
  GitCompare,
  ShieldAlert,
  Sparkles,
  Timer,
  TrendingUp,
  Wind,
} from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { fetchEngineerReport } from "../api/client";
import type { ThemeId } from "../App";
import type {
  EngineerReportResponse,
  HealthCheckItem,
  HealthCheckStatus,
  LocalIbtFile,
  RunMode,
  StintLapPoint,
} from "../types/api";
import {
  convertSpeedMps,
  formatFuelL,
  formatLapTime,
  formatSetupParam,
  formatSpeedKph,
  formatTempC,
  formatTempDeltaC,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";

interface FindSpeedViewProps {
  sessionId: number | null;
  lapNumber?: number;
  localFiles: LocalIbtFile[];
  busyImport: boolean;
  units: UnitSystem;
  theme: ThemeId;
  onImportPath: (filePath: string) => Promise<void>;
  onApplyToGarage: (sessionId: number, lapNumber: number, targetValues: Record<string, number>) => void;
  onOpenIbtReader: () => void;
}

const RUN_MODE_KEY = "tenths-run-mode";

function readStoredRunMode(): RunMode {
  try {
    const val = localStorage.getItem(RUN_MODE_KEY);
    if (val === "qualifying" || val === "race") return val;
  } catch {
    // ignore storage errors
  }
  return "race";
}

function formatSigned(val: number | null | undefined, suffix = "", digits = 2): string {
  if (val == null || Number.isNaN(val)) return "—";
  const sign = val > 0 ? "+" : "";
  return `${sign}${val.toFixed(digits)}${suffix}`;
}

function stepForSetupChange(unit: string, fromVal: number, toVal: number): number {
  if (unit === "%" || (unit === "mm" && (!Number.isInteger(fromVal) || !Number.isInteger(toVal)))) {
    return 0.1;
  }
  return 1;
}

function formatDebriefContextValue(
  value: number,
  unit: string,
  fromVal: number,
  toVal: number,
  units: UnitSystem
): string {
  if (unit === "°C") return formatTempC(value, units);
  if (unit === "L") return formatFuelL(value, units);
  if (unit) return formatSetupParam(value, unit, stepForSetupChange(unit, fromVal, toVal), units);
  return String(value);
}

function statusMeta(status: HealthCheckStatus): {
  label: string;
  badgeClass: string;
  Icon: typeof AlertTriangle;
} {
  if (status === "action") {
    return { label: "Needs Fix", badgeClass: "badge-red", Icon: AlertTriangle };
  }
  if (status === "watch") {
    return { label: "Watch", badgeClass: "badge-amber", Icon: Eye };
  }
  return { label: "Healthy", badgeClass: "badge-green", Icon: CheckCircle2 };
}

export function FindSpeedView({
  sessionId,
  lapNumber,
  localFiles,
  busyImport,
  units,
  theme,
  onImportPath,
  onApplyToGarage,
  onOpenIbtReader,
}: FindSpeedViewProps) {
  const [runMode, setRunMode] = useState<RunMode>(readStoredRunMode);
  const [report, setReport] = useState<EngineerReportResponse | null>(null);
  const [compareId, setCompareId] = useState<number | undefined>(undefined);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const debriefTableCaptionId = useId();

  useEffect(() => {
    try {
      localStorage.setItem(RUN_MODE_KEY, runMode);
    } catch {
      // ignore storage errors
    }
  }, [runMode]);

  useEffect(() => {
    setCompareId(undefined);
  }, [sessionId]);

  useEffect(() => {
    if (sessionId == null) {
      setReport(null);
      return;
    }
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    void fetchEngineerReport(
      sessionId,
      {
        lapNumber,
        compareSessionId: compareId,
        runMode,
      },
      controller.signal
    )
      .then((res) => {
        if (!controller.signal.aborted) {
          setReport(res);
          setError(null);
        }
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || (err as { name?: string })?.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to load Find Speed analysis.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [sessionId, lapNumber, compareId, runMode]);

  const unimportedFiles = localFiles.filter((f) => !f.already_imported && f.is_ready !== false);
  const newestUnimported = unimportedFiles[0] ?? null;

  if (sessionId == null) {
    return (
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">
            <Flame size={18} /> Find Speed
          </h2>
          {newestUnimported && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busyImport}
              onClick={() => void onImportPath(newestUnimported.file_path)}
            >
              <FilePlus2 size={15} /> Load {newestUnimported.file_name}
            </button>
          )}
        </div>
        <p style={{ margin: 0, color: "var(--text-muted)", fontSize: "0.9rem" }}>
          Load an <code>.ibt</code> recording to get targeted next-click experiments for{" "}
          <strong>Qualifying (2-Lap Peak)</strong> or <strong>Race (Long-Run Pace)</strong>.
        </p>
      </div>
    );
  }

  const healthyCount = (report?.health_checks ?? []).filter((c) => c.status === "optimized").length;
  const totalChecks = report?.health_checks.length ?? 0;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
      {newestUnimported && (
        <div
          className="alert-box alert-amber"
          style={{
            display: "flex",
            flexWrap: "wrap",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.75rem",
          }}
        >
          <span>
            <strong>New telemetry detected:</strong> <code>{newestUnimported.file_name}</code> is ready to load.
          </span>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={busyImport}
            onClick={() => void onImportPath(newestUnimported.file_path)}
          >
            <FilePlus2 size={14} /> {busyImport ? "Loading..." : "Load & Analyze Newest Run"}
          </button>
        </div>
      )}

      {error && <div className="alert-box alert-red">{error}</div>}
      {loading && !report && <div className="card">Analyzing telemetry for speed opportunities...</div>}

      {report && (
        <>
          {/* Hero Pit-Box Header + Q vs Race Toggle */}
          <section className="card" aria-label="Speed Coach Summary">
            <div className="card-header" style={{ alignItems: "center" }}>
              <div>
                <h2 className="card-title" style={{ fontSize: "1.12rem" }}>
                  <Flame size={18} style={{ color: "var(--accent)" }} /> {report.session.car_name} @{" "}
                  {report.session.track_display_name}
                </h2>
                <p style={{ margin: "0.25rem 0 0", fontSize: "0.84rem", color: "var(--text-muted)" }}>
                  <strong className="num">
                    Lap {report.selected_lap.lap_number} ({formatLapTime(report.selected_lap.duration_sec)})
                  </strong>
                  {report.selected_lap.fuel_avg_l != null &&
                    ` • Fuel ${formatFuelL(report.selected_lap.fuel_avg_l, units)}`}
                  {report.session.track_temp_c != null &&
                    ` • Track ${formatTempC(report.session.track_temp_c, units)}`}
                  {report.session.setup_name && ` • ${report.session.setup_name}`}
                </p>
              </div>

              <div className="mode-toggle" role="group" aria-label="Session goal mode">
                <button
                  type="button"
                  className="mode-toggle-btn"
                  aria-pressed={runMode === "qualifying"}
                  onClick={() => setRunMode("qualifying")}
                >
                  <Timer size={14} /> Qualifying (2-Lap Peak)
                </button>
                <button
                  type="button"
                  className="mode-toggle-btn"
                  aria-pressed={runMode === "race"}
                  onClick={() => setRunMode("race")}
                >
                  <Gauge size={14} /> Race (Long-Run Pace)
                </button>
              </div>
            </div>

            <div className="verdict-banner" style={{ marginBottom: report.aero_telemetry ? "0.65rem" : 0 }}>
              <Sparkles size={17} style={{ color: "var(--accent)", flexShrink: 0 }} />
              <span>{localizeUnitsText(report.headline_verdict, units)}</span>
            </div>

            {report.aero_telemetry && (
              <div
                style={{
                  display: "flex",
                  flexWrap: "wrap",
                  alignItems: "center",
                  gap: "0.45rem",
                  fontSize: "0.78rem",
                  color: "var(--text-muted)",
                }}
              >
                <span className="badge badge-neutral num">
                  <Wind size={12} /> Wind{" "}
                  {convertSpeedMps(report.aero_telemetry.weather.wind_vel_mps, units)}{" "}
                  {units === "standard" ? "mph" : "km/h"} {report.aero_telemetry.weather.wind_compass}
                </span>
                <span className="badge badge-neutral num">
                  Air Density {report.aero_telemetry.weather.air_density_kg_m3.toFixed(3)} kg/m³ (
                  {report.aero_telemetry.weather.density_delta_vs_isa_pct > 0 ? "+" : ""}
                  {report.aero_telemetry.weather.density_delta_vs_isa_pct.toFixed(1)}% vs std)
                </span>
                {report.aero_telemetry.measured_l_over_d != null && (
                  <span className="badge badge-blue num">
                    Measured Aero L/D {report.aero_telemetry.measured_l_over_d.toFixed(2)}
                  </span>
                )}
                {report.aero_telemetry.draft_suspected && (
                  <span className="badge badge-amber">Draft / Tow Suspected</span>
                )}
                <span>{localizeUnitsText(report.aero_telemetry.weather.wind_impact_summary, units)}</span>
              </div>
            )}
          </section>

          {/* Your Custom Watch Metric Alerts (Read-Only from IBT Reader Watch Rules) */}
          {report.watch_metric_alerts && report.watch_metric_alerts.length > 0 && (
            <section className="card" aria-label="Custom Watch Metric Alerts">
              <div className="card-header">
                <h3 className="card-title">
                  <AlertTriangle size={17} style={{ color: "var(--status-amber)" }} /> Your Watch Metric Alerts (
                  {report.watch_metric_alerts.length})
                </h3>
                <button type="button" className="btn btn-sm" onClick={onOpenIbtReader}>
                  Inspect in IBT Reader <ArrowRight size={13} />
                </button>
              </div>
              <div style={{ display: "flex", flexDirection: "column", gap: "0.45rem" }}>
                {report.watch_metric_alerts.map((wm) => (
                  <div key={wm.channel_key} className="alert-box alert-amber">
                    <strong>{wm.name}:</strong> {localizeUnitsText(wm.alert_summary || "", units)}
                  </div>
                ))}
              </div>
            </section>
          )}

          {/* Non-GT3 Car Notice */}
          {!report.has_physics_profile && (
            <section className="card">
              <div className="card-header">
                <h3 className="card-title">Full Telemetry Ready in IBT Reader</h3>
                <button type="button" className="btn btn-primary" onClick={onOpenIbtReader}>
                  Open Complete IBT Reader <ArrowRight size={15} />
                </button>
              </div>
              <p style={{ margin: 0, fontSize: "0.88rem", color: "var(--text-muted)", lineHeight: 1.5 }}>
                Tenths loaded exact iRacing lap times, stint drop-off, all channels, and the complete garage setup
                sheet for <strong>{report.session.car_name}</strong>. Virtual click simulation &amp; boundary-pushing
                click experiments are currently calibrated for GT3 (Ford Mustang GT3)—we can add a dedicated{" "}
                <strong>{report.session.car_name}</strong> setup profile next.
              </p>
            </section>
          )}

          {/* Section 1: Next Experiments to Go Faster */}
          {report.has_physics_profile && (
            <section className="card" aria-label="Next Speed Experiments">
              <div className="card-header">
                <div>
                  <h3 className="card-title">
                    <TrendingUp size={17} /> What to Try Next to Go Faster
                  </h3>
                  <p style={{ margin: "0.2rem 0 0", fontSize: "0.82rem", color: "var(--text-muted)" }}>
                    {runMode === "qualifying"
                      ? "Pushing peak 2-lap grip, aero trim, and rotation right up to the edge—ignoring 20-lap wear."
                      : "Chasing faster pace that holds up over a full race stint without killing your short-run speed."}
                  </p>
                </div>
                {report.experiments.length >= 2 && (
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() =>
                      onApplyToGarage(
                        report.session.id,
                        report.selected_lap.lap_number,
                        report.combined_target_values
                      )
                    }
                  >
                    Preview Combined Package <ArrowRight size={15} />
                  </button>
                )}
              </div>

              <div className="eng-rec-grid">
                {report.experiments.map((exp) => (
                  <article key={exp.id} className="eng-card eng-rec-card">
                    <header className="eng-card-head" style={{ justifyContent: "space-between" }}>
                      <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap", alignItems: "center" }}>
                        <span
                          className={`badge ${exp.kind === "fix_leak" ? "badge-red" : "badge-blue"}`}
                        >
                          {exp.kind === "fix_leak" ? "Fix Speed Leak" : "Push the Limit"}
                        </span>
                        <span className="badge badge-neutral">{exp.goal_tag}</span>
                      </div>
                      <span style={{ fontSize: "0.74rem", color: "var(--text-soft)" }} className="num">
                        #{exp.priority}
                      </span>
                    </header>

                    <div className="eng-card-body">
                      <h4 className="eng-card-title" style={{ marginBottom: "0.45rem" }}>
                        {exp.title}
                      </h4>
                      <div className="eng-clicks-pill num">
                        {localizeUnitsText(exp.clicks_summary, units)}
                      </div>

                      <p style={{ margin: "0.55rem 0 0", fontSize: "0.84rem", lineHeight: 1.48 }}>
                        <strong>Why it can be faster:</strong>{" "}
                        {localizeUnitsText(exp.why_faster, units)}
                      </p>

                      <div className="exp-boundary-box">
                        <strong style={{ display: "inline-flex", alignItems: "center", gap: "4px" }}>
                          <ShieldAlert size={13} /> How you&apos;ll know if you went too far:
                        </strong>{" "}
                        {localizeUnitsText(exp.boundary_warning, units)}
                      </div>

                      {exp.envelope_note && (
                        <div className="exp-envelope-note">
                          {localizeUnitsText(exp.envelope_note, units)}
                        </div>
                      )}

                      {exp.telemetry_proof.length > 0 && (
                        <details className="eng-details" style={{ marginTop: "0.45rem" }}>
                          <summary className="eng-summary">Telemetry evidence</summary>
                          <div className="eng-details-body">
                            <ul>
                              {exp.telemetry_proof.map((pt, i) => (
                                <li key={i}>{localizeUnitsText(pt, units)}</li>
                              ))}
                            </ul>
                          </div>
                        </details>
                      )}
                    </div>

                    <footer className="eng-card-foot">
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        onClick={() =>
                          onApplyToGarage(
                            report.session.id,
                            report.selected_lap.lap_number,
                            exp.target_values
                          )
                        }
                      >
                        Preview in Test Setup <ArrowRight size={14} />
                      </button>
                    </footer>
                  </article>
                ))}
              </div>
            </section>
          )}

          {/* Section 2: Did Your Last Change Work? */}
          <section className="card" aria-label="Last Change Debrief">
            <div className="card-header">
              <div>
                <h3 className="card-title">
                  <GitCompare size={17} /> Did Your Last Change Work?
                </h3>
                <p style={{ margin: "0.2rem 0 0", fontSize: "0.82rem", color: "var(--text-muted)" }}>
                  Fuel-matched comparison against a previous run at {report.session.track_display_name}.
                </p>
              </div>

              {report.available_compare_sessions.length > 0 && (
                <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
                  <label htmlFor="fs-compare-select" className="kpi-label">
                    Compared to:
                  </label>
                  <select
                    id="fs-compare-select"
                    className="select-pill"
                    value={report.debrief?.compare_session_id ?? ""}
                    onChange={(e) => setCompareId(Number(e.target.value))}
                  >
                    {report.available_compare_sessions.map((s) => (
                      <option key={s.id} value={s.id}>
                        {s.file_name} ({formatLapTime(s.best_clean_lap_time_sec)})
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </div>

            {!report.debrief ? (
              <div className="alert-box alert-blue">
                Run a second stint on <strong>{report.session.track_display_name}</strong> and Tenths will
                automatically tell you whether your changes actually made the car faster or crossed a limit.
              </div>
            ) : (
              <>
                <div className="kpi-strip" style={{ marginBottom: "0.75rem" }}>
                  <div className="kpi-tile">
                    <div className="kpi-label">Lap Time Change</div>
                    <div
                      className="kpi-value num"
                      style={{
                        color:
                          report.debrief.lap_time_delta_sec <= -0.05
                            ? "var(--status-green)"
                            : report.debrief.lap_time_delta_sec >= 0.05
                            ? "var(--status-red)"
                            : undefined,
                      }}
                    >
                      {formatSigned(report.debrief.lap_time_delta_sec, "s", 3)}
                    </div>
                    <div className="kpi-sub num">
                      {formatLapTime(report.debrief.compare_lap_time_sec)} →{" "}
                      {formatLapTime(report.debrief.active_lap_time_sec)}
                    </div>
                  </div>

                  <div className="kpi-tile">
                    <div className="kpi-label">Fuel-Adjusted Pace</div>
                    <div className="kpi-value num">
                      {formatSigned(report.debrief.fuel_adjusted_delta_sec, "s", 3)}
                    </div>
                    <div className="kpi-sub">
                      Fuel diff:{" "}
                      {report.debrief.fuel_delta_l != null
                        ? formatFuelL(report.debrief.fuel_delta_l, units, { signed: true, decimals: 1 })
                        : "—"}
                    </div>
                  </div>

                  <div className="kpi-tile">
                    <div className="kpi-label">Track Temp Shift</div>
                    <div className="kpi-value num">
                      {report.debrief.track_temp_delta_c != null
                        ? formatTempDeltaC(report.debrief.track_temp_delta_c, units, { decimals: 1 })
                        : "—"}
                    </div>
                    <div className="kpi-sub">
                      vs Lap {report.debrief.compare_lap_number} ({report.debrief.compare_file_name})
                    </div>
                  </div>
                </div>

                <div className="alert-box alert-blue" style={{ marginBottom: "0.75rem" }}>
                  <strong>Verdict:</strong>{" "}
                  {localizeUnitsText(report.debrief.setup_vs_driver_verdict, units)}
                </div>

                {(report.debrief.v1_setup_changes.length > 0 ||
                  report.debrief.v2_context_changes.length > 0) && (
                  <div style={{ display: "flex", flexWrap: "wrap", gap: "0.45rem", marginBottom: "0.75rem" }}>
                    {report.debrief.v1_setup_changes.map((d) => {
                      const step = stepForSetupChange(d.unit, d.from_value, d.to_value);
                      return (
                        <span key={d.key} className="badge badge-neutral num">
                          {d.label}: {formatSetupParam(d.from_value, d.unit, step, units, { withUnit: false })} →{" "}
                          {formatSetupParam(d.to_value, d.unit, step, units)} (
                          {formatSetupParam(d.delta_value, d.unit, step, units, { signed: true, withUnit: false })})
                        </span>
                      );
                    })}
                    {report.debrief.v2_context_changes.map((d) => (
                      <span key={d.key} className="badge badge-blue num">
                        {d.label}:{" "}
                        {formatDebriefContextValue(d.from_value, d.unit, d.from_value, d.to_value, units)} →{" "}
                        {formatDebriefContextValue(d.to_value, d.unit, d.from_value, d.to_value, units)}
                      </span>
                    ))}
                  </div>
                )}

                <div className="eng-debrief-cols" style={{ marginBottom: "0.75rem" }}>
                  <div className="eng-list-box eng-list-good">
                    <div className="kpi-label">What Got Faster / Better</div>
                    <ul>
                      {report.debrief.what_improved.map((txt, idx) => (
                        <li key={idx}>{localizeUnitsText(txt, units)}</li>
                      ))}
                    </ul>
                  </div>
                  <div className="eng-list-box eng-list-warn">
                    <div className="kpi-label">Trade-Offs / Watch Points</div>
                    <ul>
                      {report.debrief.side_effects.map((txt, idx) => (
                        <li key={idx}>{localizeUnitsText(txt, units)}</li>
                      ))}
                    </ul>
                  </div>
                </div>

                <details className="eng-details">
                  <summary className="eng-summary">
                    Corner-by-corner breakdown ({report.debrief.corner_comparisons.length} corners)
                  </summary>
                  <div className="eng-details-body" style={{ paddingTop: "0.6rem" }}>
                    <div className="table-wrapper">
                      <table className="data-table" aria-labelledby={debriefTableCaptionId}>
                        <caption id={debriefTableCaptionId} className="sr-only">
                          Corner-by-corner comparison vs prior session
                        </caption>
                        <thead>
                          <tr>
                            <th scope="col">Corner</th>
                            <th scope="col">Time Δ</th>
                            <th scope="col">Min / Exit Δ</th>
                            <th scope="col">Balance Δ</th>
                            <th scope="col">Countersteer Δ</th>
                          </tr>
                        </thead>
                        <tbody>
                          {report.debrief.corner_comparisons.map((c) => (
                            <tr key={c.corner_number}>
                              <th scope="row">
                                <strong>{c.short_label}</strong> {c.label.replace(/^Turn \d+\s*/, "")}
                              </th>
                              <td
                                data-label="Time Δ"
                                className="num"
                                style={{
                                  color:
                                    c.dt_delta_sec != null && c.dt_delta_sec <= -0.04
                                      ? "var(--status-green)"
                                      : c.dt_delta_sec != null && c.dt_delta_sec >= 0.04
                                      ? "var(--status-red)"
                                      : undefined,
                                }}
                              >
                                {formatSigned(c.dt_delta_sec, "s", 2)}
                              </td>
                              <td data-label="Min / Exit Δ" className="num">
                                {c.min_speed_delta_kph != null
                                  ? formatSpeedKph(c.min_speed_delta_kph, units, {
                                      signed: true,
                                      decimals: 1,
                                      withUnit: false,
                                    })
                                  : "—"}{" "}
                                /{" "}
                                {c.exit_speed_delta_kph != null
                                  ? formatSpeedKph(c.exit_speed_delta_kph, units, { signed: true, decimals: 1 })
                                  : "—"}
                              </td>
                              <td data-label="Balance Δ" className="num">
                                {c.base_us_deg.toFixed(2)}° ({formatSigned(c.us_delta_deg, "°", 2)})
                              </td>
                              <td data-label="Countersteer Δ" className="num">
                                {c.countersteer_bins} (
                                {c.countersteer_delta != null && c.countersteer_delta > 0
                                  ? `+${c.countersteer_delta}`
                                  : c.countersteer_delta ?? "—"}
                                )
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </details>
              </>
            )}
          </section>

          {/* Section 3: Stint Pace & Short-Run vs Long-Run Falloff */}
          <section className="card" aria-label="Stint Pace and Falloff">
            <div className="card-header">
              <div>
                <h3 className="card-title">
                  <Timer size={17} /> Short-Run vs. Long-Run Stint Pace
                </h3>
                <p style={{ margin: "0.2rem 0 0", fontSize: "0.82rem", color: "var(--text-muted)" }}>
                  {localizeUnitsText(report.stint_analysis.short_vs_long_summary, units)}
                </p>
              </div>
              <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap" }}>
                <span className="badge badge-blue">
                  {report.stint_analysis.pace_trend_label}
                </span>
                <span className="badge badge-neutral">
                  {report.stint_analysis.balance_drift_label}
                </span>
              </div>
            </div>

            <div style={{ fontSize: "0.8rem", color: "var(--text-muted)", marginBottom: "0.65rem" }}>
              {localizeUnitsText(report.stint_analysis.tire_snapshot_summary, units)}
            </div>

            {report.stint_analysis.laps.length >= 2 && (
              <StintPaceMiniChart laps={report.stint_analysis.laps} theme={theme} />
            )}
          </section>

          {/* Section 4: Collapsed Under-the-Hood Chassis & Tire Margins */}
          {report.has_physics_profile && (
            <section className="card" aria-label="Chassis and Tire Margins">
              <details className="eng-details">
                <summary className="eng-summary" style={{ fontSize: "0.9rem", fontWeight: 600 }}>
                  Chassis &amp; Tire Margins ({healthyCount}/{totalChecks} healthy — expand to inspect all{" "}
                  {totalChecks} checks)
                </summary>
                <div className="eng-details-body" style={{ paddingTop: "0.85rem" }}>
                  <div className="eng-scorecard-grid">
                    {report.health_checks.map((item) => (
                      <CompactMarginCard key={item.key} item={item} units={units} />
                    ))}
                  </div>
                </div>
              </details>
            </section>
          )}
        </>
      )}
    </div>
  );
}

function CompactMarginCard({ item, units }: { item: HealthCheckItem; units: UnitSystem }) {
  const { label, badgeClass, Icon } = statusMeta(item.status);
  return (
    <article className="eng-card eng-health-card" data-status={item.status}>
      <header className="eng-card-head">
        <span className={`badge ${badgeClass}`}>
          <Icon size={12} /> {label}
        </span>
        <span className="eng-metric-chip num">{localizeUnitsText(item.metric_value, units)}</span>
      </header>
      <div className="eng-card-body">
        <h4 className="eng-card-title">{item.title}</h4>
        <p className="eng-health-headline">{localizeUnitsText(item.headline, units)}</p>
        <p style={{ margin: "0.2rem 0 0", fontSize: "0.78rem", color: "var(--text-muted)", lineHeight: 1.4 }}>
          {localizeUnitsText(item.explanation, units)}
        </p>
      </div>
    </article>
  );
}

function StintPaceMiniChart({ laps, theme }: { laps: StintLapPoint[]; theme: ThemeId }) {
  const hostRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!hostRef.current) return;
    const chart = echarts.init(hostRef.current);
    const isLight = theme === "S4SGoldBlueLight";
    const textCol = isLight ? "#475569" : "#94A3B8";
    const gridCol = isLight ? "#D4DCE8" : "#222938";
    const goldCol = isLight ? "#D48E0C" : "#FFD440";
    const blueCol = isLight ? "#195FD7" : "#4E95FF";

    const xLabels = laps.map((l) => `Lap ${l.lap_number}`);
    const rawVals = laps.map((l) => l.duration_sec);
    const adjVals = laps.map((l) => l.fuel_adjusted_sec);
    const allVals = [...rawVals, ...adjVals];
    const minY = Math.floor((Math.min(...allVals) - 0.25) * 10) / 10;
    const maxY = Math.ceil((Math.max(...allVals) + 0.25) * 10) / 10;

    chart.setOption({
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        formatter: (params: unknown) => {
          const list = Array.isArray(params) ? params : [];
          if (list.length === 0) return "";
          const title = (list[0] as { axisValueLabel?: string }).axisValueLabel ?? "";
          const lines = list.map((p) => {
            const item = p as { seriesName: string; value: number; marker: string };
            return `${item.marker} ${item.seriesName}: <strong>${formatLapTime(item.value)}</strong>`;
          });
          return `${title}<br/>${lines.join("<br/>")}`;
        },
      },
      legend: {
        top: 0,
        right: 8,
        textStyle: { color: textCol, fontSize: 11 },
      },
      grid: { left: 62, right: 18, top: 28, bottom: 26 },
      xAxis: {
        type: "category",
        data: xLabels,
        axisLabel: { color: textCol, fontSize: 11 },
        axisLine: { lineStyle: { color: gridCol } },
      },
      yAxis: {
        type: "value",
        min: minY,
        max: maxY,
        axisLabel: {
          color: textCol,
          fontSize: 11,
          formatter: (v: number) => formatLapTime(v),
        },
        splitLine: { lineStyle: { color: gridCol, type: "dashed" } },
      },
      series: [
        {
          name: "Actual Lap Time",
          type: "line",
          smooth: 0.15,
          symbolSize: 7,
          data: rawVals,
          lineStyle: { color: goldCol, width: 2.5 },
          itemStyle: { color: goldCol },
        },
        {
          name: "Fuel-Adjusted Pace",
          type: "line",
          smooth: 0.15,
          symbolSize: 6,
          data: adjVals,
          lineStyle: { color: blueCol, width: 2, type: "dashed" },
          itemStyle: { color: blueCol },
        },
      ],
    });

    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
    };
  }, [laps, theme]);

  return <div ref={hostRef} style={{ width: "100%", height: "195px" }} />;
}
