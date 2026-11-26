import { ArrowRight, GitCompare, Sparkles } from "lucide-react";
import { useEffect, useId, useState } from "react";
import { compareSessionsApi } from "../api/client";
import type { CompareResponse, SessionListItem } from "../types/api";
import {
  formatFuelL,
  formatLengthMm,
  formatSetupParam,
  formatTempC,
  formatTempDeltaC,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";

function formatV2ContextValue(raw: unknown, unit: string, units: UnitSystem): string {
  const num = typeof raw === "number" ? raw : Number(raw);
  if (raw == null || raw === "" || !Number.isFinite(num)) {
    return `${String(raw ?? "")}${unit ? ` ${unit}` : ""}`;
  }
  if (unit === "°C") return formatTempC(num, units);
  if (unit === "L") return formatFuelL(num, units);
  return formatSetupParam(num, unit, unit === "mm" ? 0.1 : 1, units);
}

interface CompareSessionsViewProps {
  sessions: SessionListItem[];
  units: UnitSystem;
  onLoadDiffInGarage: (baseSessionId: number, baseLap: number, targetValues: Record<string, number>) => void;
}

export function CompareSessionsView({ sessions, units, onLoadDiffInGarage }: CompareSessionsViewProps) {
  const [baseId, setBaseId] = useState<number | "">("");
  const [modId, setModId] = useState<number | "">("");
  const [matchFuel, setMatchFuel] = useState(true);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [data, setData] = useState<CompareResponse | null>(null);
  const diffCaptionId = useId();

  useEffect(() => {
    if (sessions.length >= 2 && baseId === "" && modId === "") {
      const sorted = [...sessions].sort((a, b) => a.id - b.id);
      setBaseId(sorted[0].id);
      setModId(sorted[sorted.length - 1].id);
    }
  }, [sessions, baseId, modId]);

  useEffect(() => {
    if (baseId === "" || modId === "" || baseId === modId) {
      setData(null);
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError(null);
    void compareSessionsApi(Number(baseId), Number(modId), matchFuel)
      .then((res) => {
        if (!cancelled) setData(res);
      })
      .catch((err: unknown) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "Failed to compare sessions.");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [baseId, modId, matchFuel]);

  if (sessions.length < 2) {
    return (
      <div className="card">
        <h3 className="card-title">
          <GitCompare size={17} /> Compare Two Real `.ibt` Sessions
        </h3>
        <p style={{ color: "var(--text-muted)", fontSize: "0.88rem" }}>
          Import at least <strong>2 `.ibt` files</strong> (e.g. your baseline run and modified setup run) using the{" "}
          <strong>Load .ibt File</strong> button above to compare exact clicks and real track deltas.
        </p>
      </div>
    );
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
      <div className="card">
        <div className="card-header">
          <h3 className="card-title">
            <GitCompare size={17} /> A/B Session Comparison (What Actually Changed on Track)
          </h3>
          <label style={{ display: "inline-flex", alignItems: "center", gap: "0.4rem", fontSize: "0.82rem" }}>
            <input type="checkbox" checked={matchFuel} onChange={(e) => setMatchFuel(e.target.checked)} />
            Match closest fuel laps automatically
          </label>
        </div>

        <div style={{ display: "flex", flexWrap: "wrap", gap: "0.75rem", alignItems: "center" }}>
          <div>
            <div className="kpi-label" style={{ marginBottom: "0.25rem" }}>
              Baseline Session (A)
            </div>
            <select
              className="select-pill"
              value={baseId}
              onChange={(e) => setBaseId(Number(e.target.value))}
              aria-label="Baseline Session"
            >
              {sessions.map((s) => (
                <option key={s.id} value={s.id}>
                  #{s.id} • {s.file_name} ({s.best_clean_lap_time_sec?.toFixed(3) ?? "—"}s)
                </option>
              ))}
            </select>
          </div>

          <ArrowRight size={18} style={{ color: "var(--text-muted)", marginTop: "1rem" }} />

          <div>
            <div className="kpi-label" style={{ marginBottom: "0.25rem" }}>
              Modified Session (B)
            </div>
            <select
              className="select-pill"
              value={modId}
              onChange={(e) => setModId(Number(e.target.value))}
              aria-label="Modified Session"
            >
              {sessions.map((s) => (
                <option key={s.id} value={s.id}>
                  #{s.id} • {s.file_name} ({s.best_clean_lap_time_sec?.toFixed(3) ?? "—"}s)
                </option>
              ))}
            </select>
          </div>

          {data && data.v1_setup_diffs.length > 0 && (
            <button
              type="button"
              className="btn btn-primary"
              style={{ marginTop: "1.1rem", marginLeft: "auto" }}
              onClick={() => {
                const targetVals: Record<string, number> = {};
                for (const d of data.v1_setup_diffs) {
                  targetVals[d.key] = d.modified_value;
                }
                onLoadDiffInGarage(data.baseline.session_id, data.baseline.lap.lap_number, targetVals);
              }}
            >
              <Sparkles size={15} /> Test These Clicks in Simulator
            </button>
          )}
        </div>

        {baseId === modId && (
          <div className="alert-box alert-amber" style={{ marginTop: "0.75rem" }}>
            Select two different sessions to compare.
          </div>
        )}
        {error && (
          <div className="alert-box alert-red" style={{ marginTop: "0.75rem" }}>
            {error}
          </div>
        )}
      </div>

      {loading && <div className="card">Comparing telemetry &amp; setup clicks...</div>}

      {data && !loading && (
        <>
          {data.live_override_notes.map((note, idx) => (
            <div key={idx} className="alert-box alert-blue">
              {note}
            </div>
          ))}

          <div className="kpi-strip">
            <div className="kpi-tile">
              <div className="kpi-label">Lap Time Delta (Matched)</div>
              <div className="kpi-value num">
                {data.baseline.lap.duration_sec.toFixed(3)}s → {data.modified.lap.duration_sec.toFixed(3)}s
              </div>
              <div className="kpi-sub">
                Lap {data.baseline.lap.lap_number} vs Lap {data.modified.lap.lap_number} (
                {Number(data.telemetry_deltas.lap_time_sec ?? 0).toFixed(3)}s)
              </div>
            </div>

            <div className="kpi-tile">
              <div className="kpi-label">Fuel &amp; Track Temp</div>
              <div className="kpi-value num">
                {data.baseline.lap.fuel_avg_l != null
                  ? formatFuelL(data.baseline.lap.fuel_avg_l, units)
                  : "—"}{" "}
                vs{" "}
                {data.modified.lap.fuel_avg_l != null
                  ? formatFuelL(data.modified.lap.fuel_avg_l, units)
                  : "—"}
              </div>
              <div className="kpi-sub">
                Temp delta:{" "}
                {formatTempDeltaC(data.rsi_pair_eligibility.track_temp_delta_c ?? 0, units)}
              </div>
            </div>

            <div className="kpi-tile">
              <div className="kpi-label">High-Speed Rear RH Delta</div>
              <div className="kpi-value num">
                LR {formatLengthMm(Number(data.telemetry_deltas.hs_avg_lr_mm ?? 0), units, { signed: true, metricDecimals: 2 })} / RR{" "}
                {formatLengthMm(Number(data.telemetry_deltas.hs_avg_rr_mm ?? 0), units, { signed: true, metricDecimals: 2 })}
              </div>
              <div className="kpi-sub">
                Min RR Δ: {formatLengthMm(Number(data.telemetry_deltas.min_rr_mm ?? 0), units, { signed: true, metricDecimals: 2 })}
              </div>
            </div>

            <div className="kpi-tile">
              <div className="kpi-label">RSI Calibration Pair Status</div>
              <div style={{ marginTop: "0.25rem" }}>
                <span
                  className={`badge ${
                    data.rsi_pair_eligibility.eligible_for_rsi_calibration ? "badge-green" : "badge-amber"
                  }`}
                >
                  {data.rsi_pair_eligibility.eligible_for_rsi_calibration ? "Eligible for RSI" : "Not Eligible"}
                </span>
              </div>
              <div className="kpi-sub">
                {data.rsi_pair_eligibility.reasons[0]
                  ? localizeUnitsText(data.rsi_pair_eligibility.reasons[0], units)
                  : ""}
              </div>
            </div>
          </div>

          <section className="card">
            <div className="card-header">
              <h3 className="card-title">Detected V1 Setup Changes ({data.v1_setup_diffs.length})</h3>
            </div>
            <div tabIndex={0} role="region" aria-labelledby={diffCaptionId} className="table-wrapper">
              <table className="data-table">
                <caption id={diffCaptionId}>
                  V1 setup differences between {data.baseline.file_name} and {data.modified.file_name}
                </caption>
                <thead>
                  <tr>
                    <th scope="col">Setting</th>
                    <th scope="col">Session A</th>
                    <th scope="col">Session B</th>
                    <th scope="col">Change</th>
                    <th scope="col">Plain-English Effect</th>
                  </tr>
                </thead>
                <tbody>
                  {data.v1_setup_diffs.map((d) => (
                    <tr key={d.key}>
                      <th scope="row">{d.label}</th>
                      <td data-label="Session A" className="num">
                        {formatSetupParam(d.baseline_value, d.unit, d.unit === "mm" ? 0.1 : 1, units)}
                      </td>
                      <td data-label="Session B" className="num">
                        {formatSetupParam(d.modified_value, d.unit, d.unit === "mm" ? 0.1 : 1, units)}
                      </td>
                      <td data-label="Change" className="num">
                        {formatSetupParam(d.delta_value, d.unit, d.unit === "mm" ? 0.1 : 1, units, { signed: true })}
                        {d.delta_clicks != null ? ` (${d.delta_clicks > 0 ? `+${d.delta_clicks}` : d.delta_clicks} clicks)` : ""}
                      </td>
                      <td data-label="Plain-English Effect">{localizeUnitsText(d.plain_english_effect, units)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {data.v2_context_diffs.length > 0 && (
              <div className="alert-box alert-blue" style={{ marginTop: "0.75rem" }}>
                <strong>Other V2/Context Changes Also Present:</strong>{" "}
                {data.v2_context_diffs
                  .map(
                    (c) =>
                      `${c.label}: ${formatV2ContextValue(c.baseline, c.unit, units)} → ${formatV2ContextValue(c.modified, c.unit, units)}`
                  )
                  .join(" • ")}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
