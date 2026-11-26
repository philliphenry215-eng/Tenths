import { BrainCircuit, Compass, X } from "lucide-react";
import { useEffect, useState } from "react";
import { fetchEngineerReport } from "../api/client";
import type { TrackTransferMemory } from "../types/api";
import {
  formatLapTime,
  formatLengthMm,
  formatSetupParam,
  formatSpeedKph,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";
import { RsiCalibrationView } from "./RsiCalibrationView";

interface MemoryDrawerProps {
  open: boolean;
  onClose: () => void;
  sessionId: number | null;
  carPath: string;
  trackName?: string;
  units: UnitSystem;
  onCalibrated: () => void;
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

export function MemoryDrawer({
  open,
  onClose,
  sessionId,
  carPath,
  trackName,
  units,
  onCalibrated,
}: MemoryDrawerProps) {
  const [section, setSection] = useState<"memory" | "calibration">("memory");
  const [targetArchetype, setTargetArchetype] = useState<string>("high_speed_oval");
  const [memory, setMemory] = useState<TrackTransferMemory | null>(null);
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
    if (!open || sessionId == null) return;
    const controller = new AbortController();
    setLoading(true);
    void fetchEngineerReport(sessionId, { targetArchetype }, controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) setMemory(res.transfer_memory);
      })
      .catch(() => {
        // ignore abort/transient errors inside drawer
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [open, sessionId, targetArchetype]);

  if (!open) return null;

  const activeArchetype = memory?.target_archetype_options.find(
    (opt) => opt.id === (memory.selected_target_archetype || targetArchetype)
  );

  return (
    <div className="drawer-backdrop" onClick={onClose} role="presentation">
      <aside
        className="drawer-panel"
        role="dialog"
        aria-modal="true"
        aria-label="Track Memory & Calibration"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="drawer-head">
          <div>
            <h2 className="card-title" style={{ margin: 0 }}>
              <BrainCircuit size={18} /> Memory &amp; Learning
            </h2>
            <p style={{ margin: "2px 0 0", fontSize: "0.8rem", color: "var(--text-muted)" }}>
              Tenths learns quietly from your runs—check what transfers to next week&apos;s track or inspect calibration.
            </p>
          </div>
          <button type="button" className="btn btn-sm" onClick={onClose} aria-label="Close Memory drawer">
            <X size={16} /> Close
          </button>
        </div>

        <div className="drawer-subtabs" role="tablist" aria-label="Memory sections">
          <button
            type="button"
            className={`pill-btn ${section === "memory" ? "active" : ""}`}
            onClick={() => setSection("memory")}
          >
            <Compass size={14} /> Cross-Track Memory
          </button>
          <button
            type="button"
            className={`pill-btn ${section === "calibration" ? "active" : ""}`}
            onClick={() => setSection("calibration")}
          >
            <BrainCircuit size={14} /> Physics Calibration (RSI)
          </button>
        </div>

        <div className="drawer-body scroller">
          {section === "calibration" ? (
            <RsiCalibrationView
              carPath={carPath}
              trackName={trackName}
              units={units}
              onCalibrated={onCalibrated}
            />
          ) : loading && !memory ? (
            <div className="card">Loading track memory...</div>
          ) : !memory ? (
            <div className="card">Load an `.ibt` session first to build Track Transfer Memory.</div>
          ) : (
            <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
              <div className="eng-memory-pane">
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", flexWrap: "wrap", marginBottom: "0.6rem" }}>
                  <h3 className="eng-pane-title" style={{ margin: 0 }}>
                    <Compass size={15} /> Current Track: {memory.current_fingerprint.track_display_name}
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
                  What Transfers Anywhere in {memory.car_name}
                </div>
                <ul className="eng-proof-list">
                  {memory.learned_global_lessons.map((lesson, idx) => (
                    <li key={idx}>{localizeUnitsText(lesson, units)}</li>
                  ))}
                </ul>
              </div>

              <div className="eng-memory-pane">
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", flexWrap: "wrap", marginBottom: "0.6rem" }}>
                  <h3 className="eng-pane-title" style={{ margin: 0 }}>
                    Next Week&apos;s Track Transfer Planner
                  </h3>
                  <select
                    aria-label="Target upcoming track type"
                    className="select-pill"
                    value={targetArchetype}
                    onChange={(e) => setTargetArchetype(e.target.value)}
                  >
                    {memory.target_archetype_options.map((opt) => (
                      <option key={opt.id} value={opt.id}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                </div>

                {activeArchetype && (
                  <>
                    <div style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem", alignItems: "center", marginBottom: "0.55rem" }}>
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
                        <div className="kpi-label">Re-Tune on Arrival</div>
                        <ul>
                          {activeArchetype.re_tune_on_arrival.map((t, idx) => (
                            <li key={idx}>{localizeUnitsText(t, units)}</li>
                          ))}
                        </ul>
                      </div>
                    </div>
                  </>
                )}
              </div>

              {memory.saved_track_matches.length > 0 && (
                <div className="eng-memory-pane">
                  <div className="kpi-label" style={{ marginBottom: "0.5rem" }}>
                    Saved Track Baselines ({memory.saved_track_matches.length})
                  </div>
                  <div style={{ display: "flex", flexDirection: "column", gap: "0.45rem" }}>
                    {memory.saved_track_matches.map((tm) => (
                      <div key={tm.track_name} className="eng-saved-track-row">
                        <div>
                          <strong>{tm.track_display_name}</strong>{" "}
                          <span style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
                            ({tm.track_archetype} • {tm.session_count} stint{tm.session_count === 1 ? "" : "s"})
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
                        <span className="badge badge-green num">{tm.similarity_pct.toFixed(0)}% similar</span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </aside>
    </div>
  );
}
