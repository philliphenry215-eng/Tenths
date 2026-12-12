import { BrainCircuit, Compass, RefreshCw, X } from "lucide-react";
import { useEffect, useState } from "react";
import { fetchCalibrationStatus, fetchEngineerReport } from "../api/client";
import type { CalibrationStatusResponse, TrackTransferMemory } from "../types/api";
import {
  formatLapTime,
  formatLengthMm,
  formatSetupParam,
  formatSetupParamByKey,
  formatSpeedKph,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";

interface MemoryDrawerProps {
  open: boolean;
  onClose: () => void;
  sessionId: number | null;
  carPath: string;
  trackName?: string;
  units: UnitSystem;
  syncing: boolean;
  onSyncNow: () => Promise<void>;
}

const MULT_LABELS: Record<string, string> = {
  aero_df_scale: "Aero Downforce Compression",
  pitch_scale: "Braking & Throttle Pitch Compliance",
  bump_stop_scale: "Bump Stop Stiffness",
  roll_lltd_scale: "Roll / Anti-Roll Stiffness",
  aero_balance_scale: "Wing / Rake Aero Balance Shift",
  brake_bias_scale: "Brake Bias Entry Effect",
  diff_preload_scale: "Diff Preload Rotation Effect",
};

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

export function MemoryDrawer({
  open,
  onClose,
  sessionId,
  carPath,
  trackName,
  units,
  syncing,
  onSyncNow,
}: MemoryDrawerProps) {
  const [section, setSection] = useState<"memory" | "calibration">("memory");
  const [memory, setMemory] = useState<TrackTransferMemory | null>(null);
  const [calStatus, setCalStatus] = useState<CalibrationStatusResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  useEffect(() => {
    if (!open) return;
    const controller = new AbortController();
    setLoading(true);
    void Promise.all([
      sessionId != null ? fetchEngineerReport(sessionId, undefined, controller.signal) : Promise.resolve(null),
      fetchCalibrationStatus(carPath, trackName),
    ])
      .then(([engRes, calRes]) => {
        if (controller.signal.aborted) return;
        if (engRes) setMemory(engRes.transfer_memory);
        setCalStatus(calRes);
      })
      .catch(() => {
        // ignore abort/transient errors inside drawer
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [open, sessionId, carPath, trackName]);

  if (!open) return null;

  const activeMults = calStatus?.active.multipliers ?? {};

  return (
    <div className="drawer-backdrop" onClick={onClose} role="presentation">
      <aside
        className="drawer-panel"
        role="dialog"
        aria-modal="true"
        aria-label="Earned Memory & Auto-RSI"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="drawer-head">
          <div>
            <h2 className="card-title" style={{ margin: 0 }}>
              <BrainCircuit size={18} /> Earned Memory &amp; Auto-RSI
            </h2>
            <p style={{ margin: "2px 0 0", fontSize: "0.8rem", color: "var(--text-muted)" }}>
              100% learned from your real runs—zero hardcoded presets. Re-syncs automatically as you drive.
            </p>
          </div>
          <div style={{ display: "flex", gap: "0.5rem" }}>
            <button
              type="button"
              className="btn btn-sm"
              disabled={syncing}
              onClick={() => void onSyncNow()}
            >
              <RefreshCw size={13} /> {syncing ? "Scanning..." : "Scan Now"}
            </button>
            <button type="button" className="btn btn-sm" onClick={onClose} aria-label="Close Memory drawer">
              <X size={16} /> Close
            </button>
          </div>
        </div>

        <div className="drawer-subtabs" role="tablist" aria-label="Memory sections">
          <button
            type="button"
            className={`pill-btn ${section === "memory" ? "active" : ""}`}
            onClick={() => setSection("memory")}
          >
            <Compass size={14} /> Real Track History
          </button>
          <button
            type="button"
            className={`pill-btn ${section === "calibration" ? "active" : ""}`}
            onClick={() => setSection("calibration")}
          >
            <BrainCircuit size={14} /> Learned Physics (Auto-RSI)
          </button>
        </div>

        <div className="drawer-body scroller">
          {section === "calibration" ? (
            !calStatus ? (
              <div className="card">Loading learned physics status...</div>
            ) : (
              <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
                <div className="kpi-strip">
                  <div className="kpi-tile">
                    <div className="kpi-label">Active Tier ({trackName ?? "Global"})</div>
                    <div style={{ marginTop: "0.25rem" }}>
                      <span className={`badge ${calStatus.active.status === "uncalibrated" ? "badge-blue" : "badge-green"}`}>
                        {localizeUnitsText(calStatus.active.badge, units)}
                      </span>
                    </div>
                  </div>
                  <div className="kpi-tile">
                    <div className="kpi-label">Car-Global Tier</div>
                    <div style={{ marginTop: "0.25rem" }}>
                      <span className={`badge ${calStatus.car_global.status === "uncalibrated" ? "badge-blue" : "badge-green"}`}>
                        {localizeUnitsText(calStatus.car_global.badge, units)}
                      </span>
                    </div>
                  </div>
                  <div className="kpi-tile">
                    <div className="kpi-label">Auto-Audits Logged</div>
                    <div className="kpi-value num">{calStatus.audits.length}</div>
                    <div className="kpi-sub">Noisy fits automatically rejected</div>
                  </div>
                </div>

                <section className="card">
                  <div className="card-header">
                    <h3 className="card-title">Learned Car Response Multipliers (0.4× – 2.5×)</h3>
                  </div>
                  {Object.entries(MULT_LABELS).map(([key, label]) => {
                    const val = Number(activeMults[key] ?? 1.0);
                    const pct = ((val - 0.4) / (2.5 - 0.4)) * 100;
                    const anchorPct = ((1.0 - 0.4) / (2.5 - 0.4)) * 100;
                    const left = Math.min(pct, anchorPct);
                    const width = Math.max(2, Math.abs(pct - anchorPct));
                    return (
                      <div key={key} className="mult-row">
                        <span>{label}</span>
                        <div className="mult-track">
                          <div className="mult-fill" style={{ left: `${left}%`, width: `${width}%` }} />
                        </div>
                        <span className="num" style={{ textAlign: "right", fontWeight: 600 }}>
                          {val.toFixed(2)}×
                        </span>
                      </div>
                    );
                  })}
                </section>

                <section className="card">
                  <div className="card-header">
                    <h3 className="card-title">Observed Garage Range (From Your Runs)</h3>
                  </div>
                  {Object.keys(calStatus.observed_bounds).length === 0 ? (
                    <p style={{ margin: 0, fontSize: "0.85rem", color: "var(--text-muted)" }}>
                      No sessions logged for this car yet.
                    </p>
                  ) : (
                    <div className="table-wrapper">
                      <table className="data-table">
                        <thead>
                          <tr>
                            <th scope="col">Setting</th>
                            <th scope="col">Min Tested</th>
                            <th scope="col">Max Tested</th>
                            <th scope="col">Runs</th>
                          </tr>
                        </thead>
                        <tbody>
                          {Object.entries(calStatus.observed_bounds).map(([key, b]) => (
                            <tr key={key}>
                              <th scope="row" className="mono">
                                {key}
                              </th>
                              <td className="num">{formatSetupParamByKey(b.min_observed, key, units)}</td>
                              <td className="num">{formatSetupParamByKey(b.max_observed, key, units)}</td>
                              <td className="num">{b.session_count}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </section>
              </div>
            )
          ) : loading && !memory ? (
            <div className="card">Loading real track memory...</div>
          ) : !memory ? (
            <div className="card">Drive or load at least 1 complete lap so Tenths can start learning.</div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
              <div className="eng-memory-pane">
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: "0.5rem",
                    flexWrap: "wrap",
                    marginBottom: "0.6rem",
                  }}
                >
                  <h3 className="eng-pane-title" style={{ margin: 0 }}>
                    <Compass size={15} /> Active Track: {memory.current_fingerprint.track_display_name}
                  </h3>
                  <span className="badge badge-blue">
                    {localizeUnitsText(memory.car_global_calibration.badge, units)}
                  </span>
                </div>
                <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", marginBottom: "0.65rem" }}>
                  <span className="badge badge-neutral">{memory.current_fingerprint.track_archetype}</span>
                  <span className="badge badge-neutral num">
                    Top {formatSpeedKph(memory.current_fingerprint.metrics.max_speed_kph, units, { decimals: 0 })}
                  </span>
                  <span className="badge badge-neutral num">
                    Full Throttle {memory.current_fingerprint.metrics.full_throttle_pct.toFixed(0)}%
                  </span>
                </div>

                <div className="kpi-label" style={{ marginBottom: "0.35rem" }}>
                  What Auto-RSI Learned For {memory.car_name}
                </div>
                <ul className="eng-proof-list">
                  {memory.learned_global_lessons.map((lesson, idx) => (
                    <li key={idx}>{localizeUnitsText(lesson, units)}</li>
                  ))}
                </ul>
              </div>

              <div className="eng-memory-pane">
                <div className="kpi-label" style={{ marginBottom: "0.5rem" }}>
                  Real Tracks You&apos;ve Driven in {memory.car_name} ({memory.saved_track_matches.length})
                </div>
                {memory.saved_track_matches.length <= 1 && (
                  <p style={{ margin: "0 0 0.6rem", fontSize: "0.82rem", color: "var(--text-muted)" }}>
                    Only 1 track recorded in this car so far. As soon as you drive another track, Tenths compares real telemetry fingerprints between them automatically (no canned guesses).
                  </p>
                )}
                <div style={{ display: "flex", flexDirection: "column", gap: "0.45rem" }}>
                  {memory.saved_track_matches.map((tm) => (
                    <div key={tm.track_name} className="eng-saved-track-row">
                      <div>
                        <strong>{tm.track_display_name}</strong>{" "}
                        <span style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                          ({tm.track_archetype} • {tm.session_count} run{tm.session_count === 1 ? "" : "s"})
                        </span>
                        <div style={{ fontSize: "0.76rem", color: "var(--text-muted)", marginTop: "0.15rem" }}>
                          Best PB <span className="num">{formatLapTime(tm.best_lap_time_sec)}</span> • Springs{" "}
                          <span className="num">
                            {formatSnapshotPair(
                              tm.best_setup_snapshot.front_spring_n_mm,
                              tm.best_setup_snapshot.rear_spring_n_mm,
                              "spring",
                              units
                            )}
                          </span>{" "}
                          • Bump Gap{" "}
                          <span className="num">
                            {formatSnapshotPair(
                              tm.best_setup_snapshot.front_bump_gap_mm,
                              tm.best_setup_snapshot.rear_bump_gap_mm,
                              "bump",
                              units
                            )}
                          </span>
                        </div>
                      </div>
                      <span className="badge badge-green num">{tm.similarity_pct.toFixed(0)}% match</span>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          )}
        </div>
      </aside>
    </div>
  );
}
