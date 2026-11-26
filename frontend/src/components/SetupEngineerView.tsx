import {
  AlertTriangle,
  ArrowRight,
  BrainCircuit,
  CheckCircle2,
  Compass,
  Eye,
  FilePlus2,
  GitCompare,
  Sparkles,
  Wrench,
} from "lucide-react";
import { useEffect, useId, useState } from "react";
import { fetchEngineerReport } from "../api/client";
import type {
  EngineerReportResponse,
  HealthCheckItem,
  HealthCheckStatus,
  LocalIbtFile,
} from "../types/api";
import {
  formatFuelL,
  formatLengthMm,
  formatSetupParam,
  formatSpeedKph,
  formatTempC,
  formatTempDeltaC,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";

interface SetupEngineerViewProps {
  sessionId: number | null;
  lapNumber?: number;
  localFiles: LocalIbtFile[];
  busyImport: boolean;
  units: UnitSystem;
  onImportPath: (filePath: string) => Promise<void>;
  onApplyToGarage: (sessionId: number, lapNumber: number, targetValues: Record<string, number>) => void;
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

function formatSnapshotPair(
  frontRaw: unknown,
  rearRaw: unknown,
  kind: "spring" | "bump",
  units: UnitSystem
): string {
  const f = typeof frontRaw === "number" ? frontRaw : null;
  const r = typeof rearRaw === "number" ? rearRaw : null;
  if (f == null && r == null) return "—/—";
  if (kind === "spring") {
    const fStr = f != null ? formatSetupParam(f, "N/mm", 5, units, { withUnit: false }) : "—";
    const rStr = r != null ? formatSetupParam(r, "N/mm", 5, units) : "—";
    return `${fStr}/${rStr}`;
  }
  const fStr = f != null ? formatLengthMm(f, units, { metricDecimals: 0, withUnit: false }) : "—";
  const rStr = r != null ? formatLengthMm(r, units, { metricDecimals: 0 }) : "—";
  return `${fStr}/${rStr}`;
}

function statusMeta(status: HealthCheckStatus): {
  label: string;
  badgeClass: string;
  Icon: typeof AlertTriangle;
} {
  if (status === "action") {
    return { label: "Look Here Next", badgeClass: "badge-red", Icon: AlertTriangle };
  }
  if (status === "watch") {
    return { label: "Watch / Monitor", badgeClass: "badge-amber", Icon: Eye };
  }
  return { label: "Optimized — Leave Alone", badgeClass: "badge-green", Icon: CheckCircle2 };
}

function formatSigned(val: number | null | undefined, suffix = "", digits = 2): string {
  if (val == null || Number.isNaN(val)) return "—";
  const sign = val > 0 ? "+" : "";
  return `${sign}${val.toFixed(digits)}${suffix}`;
}

function formatLapTime(sec: number | null | undefined): string {
  if (sec == null || !Number.isFinite(sec)) return "—";
  const mins = Math.floor(sec / 60);
  const rem = sec - mins * 60;
  return `${mins}:${rem.toFixed(3).padStart(6, "0")}`;
}

export function SetupEngineerView({
  sessionId,
  lapNumber,
  localFiles,
  busyImport,
  units,
  onImportPath,
  onApplyToGarage,
}: SetupEngineerViewProps) {
  const [report, setReport] = useState<EngineerReportResponse | null>(null);
  const [compareId, setCompareId] = useState<number | undefined>(undefined);
  const [targetArchetype, setTargetArchetype] = useState<string>("high_speed_oval");
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const debriefTableCaptionId = useId();

  // Reset comparison override whenever active session changes so default chronological predecessor applies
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
        targetArchetype,
      },
      controller.signal
    )
      .then((res) => {
        if (controller.signal.aborted) return;
        setError(null);
        setReport(res);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || (err as { name?: string })?.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to run Setup Engineer audit.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [sessionId, lapNumber, compareId, targetArchetype]);

  const unimportedFiles = localFiles.filter((f) => !f.already_imported);
  const newestUnimported =
    unimportedFiles.find((f) => f.is_ready !== false) ?? unimportedFiles[0] ?? null;

  if (sessionId == null) {
    return (
      <div className="card">
        <div className="card-header">
          <h2 className="card-title">
            <Wrench size={18} /> Setup Engineer
          </h2>
          {newestUnimported && (
            <button
              type="button"
              className="btn btn-primary"
              disabled={busyImport}
              onClick={() => void onImportPath(newestUnimported.file_path)}
            >
              <FilePlus2 size={15} /> Load &amp; Analyze {newestUnimported.file_name}
            </button>
          )}
        </div>
        <p style={{ margin: 0, color: "var(--text-muted)", fontSize: "0.9rem" }}>
          Load an <code>.ibt</code> recording to run an automatic lap health audit, Setup-vs-Driver debrief,
          prioritized click recommendations, and Track Memory transfer analysis.
        </p>
      </div>
    );
  }

  const attentionChecks = (report?.health_checks ?? []).filter((c) => c.status !== "optimized");
  const optimizedChecks = (report?.health_checks ?? []).filter((c) => c.status === "optimized");
  const activeArchetype = report?.transfer_memory.target_archetype_options.find(
    (opt) => opt.id === (report.transfer_memory.selected_target_archetype || targetArchetype)
  );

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
            <strong>
              New telemetry found in {newestUnimported.source_folder ?? "watched telemetry"}:
            </strong>{" "}
            {unimportedFiles.length} unloaded recording(s) — newest is{" "}
            <code>{newestUnimported.file_name}</code>.
          </span>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            disabled={busyImport}
            onClick={() => void onImportPath(newestUnimported.file_path)}
          >
            <FilePlus2 size={14} /> {busyImport ? "Loading..." : "Load & Analyze Newest Session"}
          </button>
        </div>
      )}

      {error && <div className="alert-box alert-red">{error}</div>}
      {loading && !report && <div className="card">Running automatic Setup Engineer audit...</div>}

      {report && (
        <>
          {/* Headline Pit-Box Verdict */}
          <section className="card" aria-label="Pit-Box Summary">
            <div className="card-header">
              <div>
                <h2 className="card-title">
                  <Wrench size={18} /> Pit-Box Engineer Debrief — {report.session.car_name} @{" "}
                  {report.session.track_display_name}
                </h2>
                <p style={{ margin: "0.25rem 0 0", fontSize: "0.84rem", color: "var(--text-muted)" }}>
                  Auditing{" "}
                  <strong>
                    Lap {report.selected_lap.lap_number} ({formatLapTime(report.selected_lap.duration_sec)})
                  </strong>
                  {report.selected_lap.fuel_avg_l != null &&
                    ` • Fuel ${formatFuelL(report.selected_lap.fuel_avg_l, units)}`}
                  {report.session.track_temp_c != null &&
                    ` • Track ${formatTempC(report.session.track_temp_c, units)}`}
                  {report.session.setup_name && ` • Setup: ${report.session.setup_name}`}
                </p>
              </div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.5rem", alignItems: "center" }}>
                {report.spin_incident_laps.length > 0 && (
                  <span className="badge badge-red">
                    <AlertTriangle size={13} /> Spin / Incident Lap(s):{" "}
                    {report.spin_incident_laps.join(", ")}
                  </span>
                )}
                <span className={`badge ${attentionChecks.some((c) => c.status === "action") ? "badge-amber" : "badge-green"}`}>
                  {optimizedChecks.length}/{report.health_checks.length} Optimized
                </span>
              </div>
            </div>

            <div className="verdict-banner" style={{ marginBottom: 0 }}>
              <Sparkles size={17} style={{ color: "var(--accent)", flexShrink: 0 }} />
              <span>{localizeUnitsText(report.headline_verdict, units)}</span>
            </div>
          </section>

          {/* Section 1: Suggested Next Clicks */}
          <section className="card" aria-label="Suggested Next Clicks">
            <div className="card-header">
              <div>
                <h3 className="card-title">
                  <Sparkles size={17} /> 1. Suggested Next Clicks (Ranked by Telemetry Evidence)
                </h3>
                <p style={{ margin: "0.2rem 0 0", fontSize: "0.82rem", color: "var(--text-muted)" }}>
                  Targeted adjustments from your telemetry audit—click Preview to inspect predicted traces before hitting the track.
                </p>
              </div>
              {report.recommendations.length >= 2 && (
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
                  <ArrowRight size={15} /> Preview Full Recommended Package
                </button>
              )}
            </div>

            {report.recommendations.length === 0 ? (
              <div className="alert-box alert-green">
                No urgent click changes needed—all monitored chassis &amp; aero checks look healthy. Use{" "}
                <strong>Virtual Garage &amp; Simulator</strong> to test fine feel preferences.
              </div>
            ) : (
              <div className="eng-rec-grid">
                {report.recommendations.map((rec) => (
                  <article key={rec.id} className="eng-card eng-rec-card">
                    <header className="eng-card-head">
                      <span className="badge badge-amber num">Priority #{rec.priority}</span>
                      <h4 className="eng-card-title">{rec.title}</h4>
                    </header>

                    <div className="eng-card-body">
                      <div className="eng-clicks-pill num">{localizeUnitsText(rec.clicks_summary, units)}</div>
                      <p style={{ margin: "0.45rem 0 0", fontSize: "0.84rem", lineHeight: 1.45 }}>
                        {localizeUnitsText(rec.why_plain_english, units)}
                      </p>
                      <ul className="eng-proof-list">
                        {rec.telemetry_proof.map((pt, i) => (
                          <li key={i}>{localizeUnitsText(pt, units)}</li>
                        ))}
                      </ul>
                      <p style={{ margin: "0.35rem 0 0", fontSize: "0.78rem", color: "var(--text-muted)" }}>
                        <strong>Trade-off:</strong> {localizeUnitsText(rec.expected_tradeoff, units)}
                      </p>
                    </div>

                    <footer className="eng-card-foot">
                      <button
                        type="button"
                        className="btn btn-primary btn-sm"
                        onClick={() =>
                          onApplyToGarage(
                            report.session.id,
                            report.selected_lap.lap_number,
                            rec.target_values
                          )
                        }
                      >
                        Preview in Virtual Garage <ArrowRight size={14} />
                      </button>
                    </footer>
                  </article>
                ))}
              </div>
            )}
          </section>

          {/* Section 2: Automatic Lap Health Scorecard */}
          <section className="card" aria-label="Lap Health Scorecard">
            <div className="card-header">
              <div>
                <h3 className="card-title">2. Lap Health Scorecard (What Looks Optimized vs. What Needs Work)</h3>
                <p style={{ margin: "0.2rem 0 0", fontSize: "0.82rem", color: "var(--text-muted)" }}>
                  Stop guessing which sliders are already dialed in—leave green items alone and focus only on flagged zones.
                </p>
              </div>
            </div>

            {attentionChecks.length > 0 && (
              <>
                <div className="eng-subhead">
                  <AlertTriangle size={14} style={{ color: "var(--status-amber)" }} /> Look Here Next (
                  {attentionChecks.length})
                </div>
                <div className="eng-scorecard-grid" style={{ marginBottom: "1rem" }}>
                  {attentionChecks.map((item) => (
                    <HealthCard key={item.key} item={item} units={units} />
                  ))}
                </div>
              </>
            )}

            {optimizedChecks.length > 0 && (
              <>
                <div className="eng-subhead">
                  <CheckCircle2 size={14} style={{ color: "var(--status-green)" }} /> Looks Optimized — Leave
                  Alone ({optimizedChecks.length})
                </div>
                <div className="eng-scorecard-grid">
                  {optimizedChecks.map((item) => (
                    <HealthCard key={item.key} item={item} units={units} />
                  ))}
                </div>
              </>
            )}
          </section>

          {/* Section 3: Automatic Setup-vs-Driver Debrief */}
          <section className="card" aria-label="Setup vs Driver Debrief">
            <div className="card-header">
              <div>
                <h3 className="card-title">
                  <GitCompare size={17} /> 3. What Changed Since Last Run? (Setup vs. Driver Debrief)
                </h3>
                <p style={{ margin: "0.2rem 0 0", fontSize: "0.82rem", color: "var(--text-muted)" }}>
                  Compares this stint against a prior session on {report.session.track_display_name} using closest-fuel clean laps.
                </p>
              </div>

              {report.available_compare_sessions.length > 0 && (
                <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
                  <label htmlFor="debrief-compare-select" className="kpi-label">
                    Compare against:
                  </label>
                  <select
                    id="debrief-compare-select"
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
                Load at least 2 sessions on <strong>{report.session.track_display_name}</strong> to unlock automatic Setup-vs-Driver A/B debriefs.
              </div>
            ) : (
              <>
                <div className="kpi-strip" style={{ marginBottom: "0.85rem" }}>
                  <div className="kpi-tile">
                    <div className="kpi-label">Raw Lap Time Delta</div>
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
                    <div className="kpi-sub">
                      {formatLapTime(report.debrief.compare_lap_time_sec)} →{" "}
                      {formatLapTime(report.debrief.active_lap_time_sec)}
                    </div>
                  </div>

                  <div className="kpi-tile">
                    <div className="kpi-label">Fuel-Adjusted Pace Delta</div>
                    <div className="kpi-value num">
                      {formatSigned(report.debrief.fuel_adjusted_delta_sec, "s", 3)}
                    </div>
                    <div className="kpi-sub">
                      Fuel diff:{" "}
                      {report.debrief.fuel_delta_l != null
                        ? formatFuelL(report.debrief.fuel_delta_l, units, { signed: true, decimals: 1 })
                        : "—"}{" "}
                      ({localizeUnitsText("~0.025s/L normalized", units)})
                    </div>
                  </div>

                  <div className="kpi-tile">
                    <div className="kpi-label">Track Temp Delta</div>
                    <div className="kpi-value num">
                      {report.debrief.track_temp_delta_c != null
                        ? formatTempDeltaC(report.debrief.track_temp_delta_c, units, { decimals: 1 })
                        : "—"}
                    </div>
                    <div className="kpi-sub">
                      vs {report.debrief.compare_file_name} (Lap {report.debrief.compare_lap_number})
                    </div>
                  </div>
                </div>

                <div className="alert-box alert-blue" style={{ marginBottom: "0.85rem" }}>
                  <strong>Debrief Verdict:</strong>{" "}
                  {localizeUnitsText(report.debrief.setup_vs_driver_verdict, units)}
                </div>

                {(report.debrief.v1_setup_changes.length > 0 ||
                  report.debrief.v2_context_changes.length > 0) && (
                  <div style={{ marginBottom: "0.85rem" }}>
                    <div className="kpi-label" style={{ marginBottom: "0.35rem" }}>
                      Garage &amp; In-Car Changes Made Between Sessions
                    </div>
                    <div style={{ display: "flex", flexWrap: "wrap", gap: "0.45rem" }}>
                      {report.debrief.v1_setup_changes.map((d) => {
                        const step = stepForSetupChange(d.unit, d.from_value, d.to_value);
                        return (
                          <span key={d.key} className="badge badge-neutral num">
                            {d.label}:{" "}
                            {formatSetupParam(d.from_value, d.unit, step, units, { withUnit: false })} →{" "}
                            {formatSetupParam(d.to_value, d.unit, step, units)} (
                            {formatSetupParam(d.delta_value, d.unit, step, units, {
                              signed: true,
                              withUnit: false,
                            })}
                            )
                          </span>
                        );
                      })}
                      {report.debrief.v2_context_changes.map((d) => (
                        <span key={d.key} className="badge badge-blue num">
                          {d.label}:{" "}
                          {formatDebriefContextValue(d.from_value, d.unit, d.from_value, d.to_value, units)}{" "}
                          →{" "}
                          {formatDebriefContextValue(d.to_value, d.unit, d.from_value, d.to_value, units)}
                        </span>
                      ))}
                    </div>
                  </div>
                )}

                <div className="eng-debrief-cols" style={{ marginBottom: "1rem" }}>
                  <div className="eng-list-box eng-list-good">
                    <div className="kpi-label">What Improved</div>
                    <ul>
                      {report.debrief.what_improved.map((txt, idx) => (
                        <li key={idx}>{localizeUnitsText(txt, units)}</li>
                      ))}
                    </ul>
                  </div>
                  <div className="eng-list-box eng-list-warn">
                    <div className="kpi-label">Side Effects / Driver Factors</div>
                    <ul>
                      {report.debrief.side_effects.map((txt, idx) => (
                        <li key={idx}>{localizeUnitsText(txt, units)}</li>
                      ))}
                    </ul>
                  </div>
                </div>

                <div className="table-wrapper">
                  <table className="data-table" aria-labelledby={debriefTableCaptionId}>
                    <caption id={debriefTableCaptionId} className="sr-only">
                      Corner-by-corner telemetry delta between active session and comparison session
                    </caption>
                    <thead>
                      <tr>
                        <th scope="col">Corner</th>
                        <th scope="col">Time Δ</th>
                        <th scope="col">Min / Exit Δ</th>
                        <th scope="col">Balance Δ</th>
                        <th scope="col">Rear BS Δ</th>
                        <th scope="col">Countersteer Δ</th>
                        <th scope="col">Brake Point / ABS Δ</th>
                      </tr>
                    </thead>
                    <tbody>
                      {report.debrief.corner_comparisons.map((c) => (
                        <tr key={c.corner_number}>
                          <th scope="row">
                            <strong>{c.short_label}</strong> {c.label.replace(/^Turn \d+\s*/, "")}{" "}
                            <span style={{ color: "var(--text-soft)", fontSize: "0.75rem" }}>
                              ({c.speed_class})
                            </span>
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
                              ? formatSpeedKph(c.exit_speed_delta_kph, units, {
                                  signed: true,
                                  decimals: 1,
                                })
                              : "—"}
                          </td>
                          <td data-label="Balance Δ" className="num">
                            {c.base_us_deg.toFixed(2)}° ({formatSigned(c.us_delta_deg, "°", 2)})
                          </td>
                          <td data-label="Rear BS Δ" className="num">
                            {c.rear_bump_stop_pct.toFixed(0)}% ({formatSigned(c.rear_bs_delta_pct, "%", 0)})
                          </td>
                          <td data-label="Countersteer Δ" className="num">
                            {c.countersteer_bins} ({c.countersteer_delta != null && c.countersteer_delta > 0 ? `+${c.countersteer_delta}` : c.countersteer_delta ?? "—"})
                          </td>
                          <td data-label="Brake Point / ABS Δ" className="num">
                            {c.braking_start_delta_pct != null
                              ? `${formatSigned(c.braking_start_delta_pct, "%", 2)} / ABS ${formatSigned(c.abs_delta_pct, "%", 0)}`
                              : "No braking"}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </>
            )}
          </section>

          {/* Section 4: Car-Global Memory & Cross-Track Transfer (Kentucky -> Kansas) */}
          <section className="card" aria-label="Cross-Track Knowledge Memory">
            <div className="card-header">
              <div>
                <h3 className="card-title">
                  <BrainCircuit size={17} /> 4. Car &amp; Track Memory — What Transfers to Next Week&apos;s Track?
                </h3>
                <p style={{ margin: "0.2rem 0 0", fontSize: "0.82rem", color: "var(--text-muted)" }}>
                  Every session teaches Tenths two things: how <strong>{report.transfer_memory.car_name}</strong> reacts anywhere
                  (Car-Global RSI), plus each track&apos;s telemetry fingerprint for cross-track transfer (e.g. Kentucky → Kansas).
                </p>
              </div>
              <span className="badge badge-blue">
                {localizeUnitsText(report.transfer_memory.car_global_calibration.badge, units)}
              </span>
            </div>

            <div className="eng-memory-grid">
              {/* Left: Car-Global Knowledge + Current Track Fingerprint */}
              <div className="eng-memory-pane">
                <h4 className="eng-pane-title">
                  <Compass size={15} /> Current Track Fingerprint:{" "}
                  {report.transfer_memory.current_fingerprint.track_display_name}
                </h4>
                <div style={{ marginBottom: "0.65rem" }}>
                  <span className="badge badge-neutral">
                    Archetype: {report.transfer_memory.current_fingerprint.track_archetype}
                  </span>
                </div>

                <div className="eng-fp-metrics">
                  <FingerprintBar
                    label="Top Speed"
                    valueText={formatSpeedKph(
                      report.transfer_memory.current_fingerprint.metrics.max_speed_kph,
                      units,
                      { decimals: 0 }
                    )}
                    pct={Math.min(100, (report.transfer_memory.current_fingerprint.metrics.max_speed_kph / 310) * 100)}
                  />
                  <FingerprintBar
                    label="Full Throttle Share"
                    valueText={`${report.transfer_memory.current_fingerprint.metrics.full_throttle_pct.toFixed(0)}%`}
                    pct={report.transfer_memory.current_fingerprint.metrics.full_throttle_pct}
                  />
                  <FingerprintBar
                    label="Heavy Braking Share"
                    valueText={`${report.transfer_memory.current_fingerprint.metrics.heavy_braking_pct.toFixed(1)}%`}
                    pct={Math.min(100, report.transfer_memory.current_fingerprint.metrics.heavy_braking_pct * 3.5)}
                  />
                  <FingerprintBar
                    label="High-Speed Banking / Corners"
                    valueText={`${report.transfer_memory.current_fingerprint.metrics.high_speed_corner_pct.toFixed(0)}%`}
                    pct={Math.min(100, report.transfer_memory.current_fingerprint.metrics.high_speed_corner_pct * 1.5)}
                  />
                  <FingerprintBar
                    label="Curb / Bump Severity"
                    valueText={
                      units === "standard"
                        ? `${(report.transfer_memory.current_fingerprint.metrics.curb_bump_severity / 25.4).toFixed(2)} in/step`
                        : `${report.transfer_memory.current_fingerprint.metrics.curb_bump_severity.toFixed(0)} mm/step`
                    }
                    pct={Math.min(100, report.transfer_memory.current_fingerprint.metrics.curb_bump_severity * 2.5)}
                  />
                </div>

                <div className="kpi-label" style={{ marginTop: "0.85rem", marginBottom: "0.35rem" }}>
                  Car-Global Lessons Learned (Transfers Anywhere in This Car)
                </div>
                <ul className="eng-proof-list">
                  {report.transfer_memory.learned_global_lessons.map((lesson, idx) => (
                    <li key={idx}>{localizeUnitsText(lesson, units)}</li>
                  ))}
                </ul>
              </div>

              {/* Right: Target Upcoming Track Transfer Planner */}
              <div className="eng-memory-pane">
                <div
                  style={{
                    display: "flex",
                    flexWrap: "wrap",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: "0.5rem",
                    marginBottom: "0.65rem",
                  }}
                >
                  <h4 className="eng-pane-title" style={{ margin: 0 }}>
                    Upcoming Track Transfer Planner
                  </h4>
                  <select
                    aria-label="Target upcoming track type"
                    className="select-pill"
                    value={targetArchetype}
                    onChange={(e) => setTargetArchetype(e.target.value)}
                  >
                    {report.transfer_memory.target_archetype_options.map((opt) => (
                      <option key={opt.id} value={opt.id}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>

                {activeArchetype && (
                  <>
                    <div
                      style={{
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "space-between",
                        gap: "0.5rem",
                        marginBottom: "0.5rem",
                      }}
                    >
                      <span style={{ fontSize: "0.82rem", color: "var(--text-muted)" }}>
                        {localizeUnitsText(activeArchetype.description, units)}
                      </span>
                      <span className="badge badge-amber num">
                        {activeArchetype.similarity_to_current_pct.toFixed(0)}% match
                      </span>
                    </div>

                    <div className="eng-debrief-cols">
                      <div className="eng-list-box eng-list-good">
                        <div className="kpi-label">Transfers Directly</div>
                        <ul>
                          {activeArchetype.transfers_directly.map((t, idx) => (
                            <li key={idx}>{localizeUnitsText(t, units)}</li>
                          ))}
                        </ul>
                      </div>
                      <div className="eng-list-box eng-list-warn">
                        <div className="kpi-label">Re-Tune When You Unload</div>
                        <ul>
                          {activeArchetype.re_tune_on_arrival.map((t, idx) => (
                            <li key={idx}>{localizeUnitsText(t, units)}</li>
                          ))}
                        </ul>
                      </div>
                    </div>
                  </>
                )}

                {report.transfer_memory.saved_track_matches.length > 0 && (
                  <div style={{ marginTop: "0.85rem" }}>
                    <div className="kpi-label" style={{ marginBottom: "0.4rem" }}>
                      Saved Track Baselines in Your Database ({report.transfer_memory.saved_track_matches.length})
                    </div>
                    <div style={{ display: "flex", flexDirection: "column", gap: "0.45rem" }}>
                      {report.transfer_memory.saved_track_matches.map((tm) => (
                        <div key={tm.track_name} className="eng-saved-track-row">
                          <div>
                            <strong>{tm.track_display_name}</strong>{" "}
                            <span style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                              ({tm.track_archetype} • {tm.session_count} stint
                              {tm.session_count === 1 ? "" : "s"})
                            </span>
                            <div style={{ fontSize: "0.76rem", color: "var(--text-muted)", marginTop: "0.15rem" }}>
                              Best PB:{" "}
                              <span className="num">{formatLapTime(tm.best_lap_time_sec)}</span> •{" "}
                              Springs F/R{" "}
                              <span className="num">
                                {formatSnapshotPair(
                                  tm.best_setup_snapshot.front_spring_n_mm,
                                  tm.best_setup_snapshot.rear_spring_n_mm,
                                  "spring",
                                  units
                                )}
                              </span>
                              {" • "}Bump Gap F/R{" "}
                              <span className="num">
                                {formatSnapshotPair(
                                  tm.best_setup_snapshot.front_bump_gap_mm,
                                  tm.best_setup_snapshot.rear_bump_gap_mm,
                                  "bump",
                                  units
                                )}
                              </span>
                              {" • "}ARBs{" "}
                              <span className="num">
                                {String(tm.best_setup_snapshot.front_arb_blades ?? "—")}/
                                {String(tm.best_setup_snapshot.rear_arb_blades ?? "—")}
                              </span>
                            </div>
                          </div>
                          <span className="badge badge-green num">
                            {tm.similarity_pct.toFixed(0)}% similar
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            </div>
          </section>
        </>
      )}
    </div>
  );
}

function HealthCard({ item, units }: { item: HealthCheckItem; units: UnitSystem }) {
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
        <p style={{ margin: "0.25rem 0 0", fontSize: "0.8rem", color: "var(--text-muted)", lineHeight: 1.4 }}>
          {localizeUnitsText(item.explanation, units)}
        </p>
        {item.affected_corners.length > 0 && (
          <div style={{ display: "flex", flexWrap: "wrap", gap: "0.3rem", marginTop: "0.4rem" }}>
            <span style={{ fontSize: "0.72rem", color: "var(--text-soft)" }}>Corners:</span>
            {item.affected_corners.map((c) => (
              <span key={c} className="badge badge-neutral num" style={{ padding: "1px 6px", fontSize: "0.7rem" }}>
                {c}
              </span>
            ))}
          </div>
        )}
      </div>

      <details className="eng-details">
        <summary className="eng-summary">
          Telemetry evidence &amp; target ({localizeUnitsText(item.target_range, units)})
        </summary>
        <div className="eng-details-body">
          <ul>
            {item.evidence.map((ev, i) => (
              <li key={i}>{localizeUnitsText(ev, units)}</li>
            ))}
          </ul>
        </div>
      </details>
    </article>
  );
}

function FingerprintBar({ label, valueText, pct }: { label: string; valueText: string; pct: number }) {
  return (
    <div style={{ marginBottom: "0.45rem" }}>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          fontSize: "0.78rem",
          marginBottom: "0.18rem",
        }}
      >
        <span style={{ color: "var(--text-muted)" }}>{label}</span>
        <span className="num" style={{ fontWeight: 600 }}>
          {valueText}
        </span>
      </div>
      <div className="fp-track">
        <div className="fp-fill" style={{ width: `${Math.max(4, Math.min(100, pct))}%` }} />
      </div>
    </div>
  );
}
