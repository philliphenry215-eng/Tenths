import { BrainCircuit, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useId, useState } from "react";
import { fetchCalibrationStatus, runCalibrationApi } from "../api/client";
import type { CalibrateRunResponse, CalibrationStatusResponse } from "../types/api";
import {
  formatLengthMm,
  formatSetupParamByKey,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";

interface RsiCalibrationViewProps {
  carPath: string;
  trackName?: string;
  units: UnitSystem;
  onCalibrated: () => void;
}

const MULT_LABELS: Record<string, string> = {
  aero_df_scale: "Aero Downforce Scale",
  pitch_scale: "Braking / Accel Pitch",
  bump_stop_scale: "Bump Stop Stiffness",
  roll_lltd_scale: "Roll / ARB Balance",
  aero_balance_scale: "Aero Balance Shift",
  brake_bias_scale: "Brake Bias Sensitivity",
  diff_preload_scale: "Diff Preload Sensitivity",
};

export function RsiCalibrationView({ carPath, trackName, units, onCalibrated }: RsiCalibrationViewProps) {
  const [status, setStatus] = useState<CalibrationStatusResponse | null>(null);
  const [running, setRunning] = useState(false);
  const [lastRun, setLastRun] = useState<CalibrateRunResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const boundsCaptionId = useId();
  const auditCaptionId = useId();

  const loadStatus = useCallback(async () => {
    try {
      const res = await fetchCalibrationStatus(carPath, trackName);
      setStatus(res);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Failed to load calibration status.");
    }
  }, [carPath, trackName]);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  const handleCalibrate = async () => {
    setRunning(true);
    setError(null);
    try {
      const res = await runCalibrationApi(carPath, trackName);
      setLastRun(res);
      await loadStatus();
      onCalibrated();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : "Calibration failed.");
    } finally {
      setRunning(false);
    }
  };

  const activeMults = status?.active.multipliers ?? {};

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
      <section className="card">
        <div className="card-header">
          <div>
            <h3 className="card-title">
              <BrainCircuit size={17} /> Two-Tier RSI Calibration (Self-Improving iRacing Memory)
            </h3>
            <p style={{ margin: "0.25rem 0 0", fontSize: "0.82rem", color: "var(--text-muted)" }}>
              Whenever you load 2+ clean `.ibt` sessions with setup changes, Tenths learns how iRacing&apos;s simulated{" "}
              <code>{carPath}</code> actually responds—while locking multipliers between <code>0.4×</code> and{" "}
              <code>2.5×</code> so noisy laps can never flip physics backwards.
            </p>
          </div>
          <button type="button" className="btn btn-primary" disabled={running} onClick={() => void handleCalibrate()}>
            <RefreshCw size={15} /> {running ? "Calibrating..." : "Run RSI Calibration"}
          </button>
        </div>

        {error && <div className="alert-box alert-red">{error}</div>}
        {lastRun && (
          <div className={`alert-box ${lastRun.accepted ? "alert-green" : "alert-amber"}`}>
            {localizeUnitsText(lastRun.summary, units)}
          </div>
        )}

        {status && (
          <div className="kpi-strip" style={{ marginTop: "0.75rem" }}>
            <div className="kpi-tile">
              <div className="kpi-label">Active Tier ({trackName ?? "Global"})</div>
              <div style={{ marginTop: "0.25rem" }}>
                <span className={`badge ${status.active.status === "uncalibrated" ? "badge-blue" : "badge-green"}`}>
                  {localizeUnitsText(status.active.badge, units)}
                </span>
              </div>
            </div>
            <div className="kpi-tile">
              <div className="kpi-label">Car-Global Tier</div>
              <div style={{ marginTop: "0.25rem" }}>
                <span className={`badge ${status.car_global.status === "uncalibrated" ? "badge-blue" : "badge-green"}`}>
                  {localizeUnitsText(status.car_global.badge, units)}
                </span>
              </div>
            </div>
            <div className="kpi-tile">
              <div className="kpi-label">Audit Checks Recorded</div>
              <div className="kpi-value num">{status.audits.length}</div>
              <div className="kpi-sub">Blocks noisy updates from degrading accuracy</div>
            </div>
          </div>
        )}
      </section>

      {status && (
        <section className="card">
          <div className="card-header">
            <h3 className="card-title">Learned Physics Multipliers (0.4× – 2.5× Bounded)</h3>
            <span style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>1.00× = Uncalibrated baseline prior</span>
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
                  <div className="mult-anchor" style={{ left: `${anchorPct}%` }} title="1.00× prior" />
                </div>
                <span className="num" style={{ textAlign: "right", fontWeight: 700 }}>
                  {val.toFixed(2)}×
                </span>
              </div>
            );
          })}
        </section>
      )}

      {status && Object.keys(status.observed_bounds).length > 0 && (
        <section className="card">
          <div className="card-header">
            <h3 className="card-title">User-Data Observed Setup Ranges</h3>
          </div>
          <div tabIndex={0} role="region" aria-labelledby={boundsCaptionId} className="table-wrapper">
            <table className="data-table">
              <caption id={boundsCaptionId}>
                Min/max values seen passing tech across your imported {carPath} sessions
              </caption>
              <thead>
                <tr>
                  <th scope="col">Parameter</th>
                  <th scope="col">Min Observed</th>
                  <th scope="col">Max Observed</th>
                  <th scope="col">Sessions Seen</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(status.observed_bounds).map(([key, b]) => (
                  <tr key={key}>
                    <th scope="row" className="mono">
                      {key}
                    </th>
                    <td data-label="Min Observed" className="num">
                      {formatSetupParamByKey(b.min_observed, key, units)}
                    </td>
                    <td data-label="Max Observed" className="num">
                      {formatSetupParamByKey(b.max_observed, key, units)}
                    </td>
                    <td data-label="Sessions Seen" className="num">
                      {b.session_count}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {status && status.audits.length > 0 && (
        <section className="card">
          <div className="card-header">
            <h3 className="card-title">Prediction Audit History</h3>
          </div>
          <div tabIndex={0} role="region" aria-labelledby={auditCaptionId} className="table-wrapper">
            <table className="data-table">
              <caption id={auditCaptionId}>Recent RSI validation checks</caption>
              <thead>
                <tr>
                  <th scope="col">Track</th>
                  <th scope="col">Sessions</th>
                  <th scope="col">RH RMSE Before → After</th>
                  <th scope="col">Status</th>
                  <th scope="col">Notes</th>
                </tr>
              </thead>
              <tbody>
                {status.audits.map((a) => (
                  <tr key={a.id}>
                    <th scope="row">{a.track_name}</th>
                    <td data-label="Sessions" className="num">
                      #{a.base_session_id} → #{a.target_session_id}
                    </td>
                    <td data-label="RH RMSE Before → After" className="num">
                      {a.pred_rh_rmse_before_mm != null
                        ? formatLengthMm(a.pred_rh_rmse_before_mm, units, { metricDecimals: 3, withUnit: false })
                        : "—"}{" "}
                      →{" "}
                      {a.pred_rh_rmse_after_mm != null
                        ? formatLengthMm(a.pred_rh_rmse_after_mm, units, { metricDecimals: 3 })
                        : "—"}
                    </td>
                    <td data-label="Status">
                      <span className={`badge ${a.accepted ? "badge-green" : "badge-red"}`}>
                        {a.accepted ? "Accepted" : "Rejected"}
                      </span>
                    </td>
                    <td data-label="Notes">
                      {a.rejection_reason
                        ? localizeUnitsText(a.rejection_reason, units)
                        : `Saved calibration v${a.calibration_version}`}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
