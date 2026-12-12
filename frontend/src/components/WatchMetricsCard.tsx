import { Activity, AlertTriangle, Calculator, Eye } from "lucide-react";
import type { WatchMetricEval } from "../types/api";
import { convertMathScalarForDisplay, formatChannelValue, type UnitSystem } from "../utils/units";

interface WatchMetricsCardProps {
  metrics: WatchMetricEval[];
  units: UnitSystem;
  lapNumber: number | null;
  onPlotChannel?: (channelKey: string) => void;
  onOpenMathModal?: () => void;
}

export function WatchMetricsCard({
  metrics,
  units,
  lapNumber,
  onPlotChannel,
  onOpenMathModal,
}: WatchMetricsCardProps) {
  if (metrics.length === 0) return null;

  const triggered = metrics.filter((m) => m.alert_triggered);

  return (
    <div className="eng-memory-pane">
      <div
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          justifyContent: "space-between",
          gap: "0.5rem",
          marginBottom: "0.55rem",
        }}
      >
        <span className="kpi-label" style={{ display: "inline-flex", alignItems: "center", gap: "5px" }}>
          <Eye size={13} /> Watched Math Metrics {lapNumber != null ? `• Lap ${lapNumber}` : ""}
        </span>
        <div style={{ display: "flex", alignItems: "center", gap: "0.4rem", flexWrap: "wrap" }}>
          {triggered.length > 0 && (
            <span className="badge badge-red">
              <AlertTriangle size={11} /> {triggered.length} Alert{triggered.length === 1 ? "" : "s"} Triggered
            </span>
          )}
          {onOpenMathModal && (
            <button type="button" className="btn btn-sm" onClick={onOpenMathModal}>
              <Calculator size={12} /> Configure Math &amp; Watch
            </button>
          )}
        </div>
      </div>

      <div className="watch-metrics-grid">
        {metrics.map((m) => {
          const dMean = convertMathScalarForDisplay(m.mean, m.unit, units);
          const dMin = convertMathScalarForDisplay(m.min, m.unit, units);
          const dMax = convertMathScalarForDisplay(m.max, m.unit, units);

          return (
            <div
              key={m.channel_key}
              className={`watch-metric-tile ${m.alert_triggered ? "has-alert" : ""}`}
            >
              <div className="watch-metric-head">
                <span className="kpi-label" style={{ fontSize: "0.7rem" }}>
                  {m.name}
                </span>
                {onPlotChannel && (
                  <button
                    type="button"
                    className="ibt-icon-btn"
                    title={`Plot ${m.name}`}
                    aria-label={`Plot ${m.name}`}
                    onClick={() => onPlotChannel(m.channel_key)}
                  >
                    <Activity size={12} />
                  </button>
                )}
              </div>

              <div className="kpi-value num">
                {formatChannelValue(dMean.value, dMean.unit)}{" "}
                <span style={{ fontSize: "0.7rem", fontWeight: 500, color: "var(--text-muted)" }}>
                  avg
                </span>
              </div>

              <div className="kpi-sub num">
                Min {formatChannelValue(dMin.value, dMin.unit)} • Max{" "}
                {formatChannelValue(dMax.value, dMax.unit)}
              </div>

              {m.alert_triggered && m.alert_summary && (
                <div className="watch-alert-chip">
                  <AlertTriangle size={12} style={{ flexShrink: 0 }} />
                  <span>{m.alert_summary}</span>
                </div>
              )}
            </div>
          );
        })}
      </div>

      {metrics.some((m) => m.corners.length > 0) && (
        <details className="eng-details" style={{ marginTop: "0.55rem" }}>
          <summary className="eng-summary" style={{ fontSize: "0.77rem" }}>
            Corner-by-Corner Breakdown ({metrics[0].corners.length} corners)
          </summary>
          <div className="eng-details-body" style={{ paddingTop: "0.45rem" }}>
            <div className="table-wrapper">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Corner</th>
                    {metrics.map((m) => (
                      <th key={m.channel_key} scope="col">
                        {m.name} (Avg / Peak)
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {metrics[0].corners.map((c, cIdx) => (
                    <tr key={c.corner_number}>
                      <th scope="row">{c.label}</th>
                      {metrics.map((m) => {
                        const stat = m.corners[cIdx];
                        if (!stat) return <td key={m.channel_key}>—</td>;
                        const dAvg = convertMathScalarForDisplay(stat.mean, m.unit, units);
                        const peakRaw = m.alert_op === "lt" ? stat.min : stat.max;
                        const dPeak = convertMathScalarForDisplay(peakRaw, m.unit, units);
                        return (
                          <td key={m.channel_key} className="num">
                            {formatChannelValue(dAvg.value, dAvg.unit)} /{" "}
                            <span style={{ color: "var(--text-muted)" }}>
                              {formatChannelValue(dPeak.value, dPeak.unit)}
                            </span>
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </details>
      )}
    </div>
  );
}
