import { Check, ClipboardCopy, Printer, Wrench } from "lucide-react";
import { useId, useState } from "react";
import type { SimulateResponse } from "../types/api";
import {
  formatLengthMm,
  formatSetupParamByKey,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";

interface GarageChangeSheetCardProps {
  simData: SimulateResponse;
  carName: string;
  trackName: string;
  units: UnitSystem;
}

function techBadge(status: string, units: UnitSystem): { text: string; cls: string } {
  if (status === "verified_from_your_data") {
    return { text: "Verified in your .ibt data", cls: "badge-green" };
  }
  if (status === "likely_fails_tech") {
    return {
      text: `Likely fails tech (<${formatLengthMm(50.0, units, { metricDecimals: 0 })})`,
      cls: "badge-red",
    };
  }
  return { text: "Check slider in garage", cls: "badge-amber" };
}

export function GarageChangeSheetCard({
  simData,
  carName,
  trackName,
  units,
}: GarageChangeSheetCardProps) {
  const [copied, setCopied] = useState(false);
  const captionId = useId();
  const { garage_change_sheet: sheet, race_engineer_summary: summary } = simData;

  const handleCopy = async () => {
    const lines = [
      `Tenths Garage Change Sheet — ${carName} @ ${trackName}`,
      `Mode: ${localizeUnitsText(simData.calibration.badge, units)}`,
      "",
      ...(sheet.changes.length === 0
        ? ["No setup changes applied."]
        : sheet.changes.map((c) => {
            const fromTxt = formatSetupParamByKey(c.from_value, c.key, units);
            const toTxt = formatSetupParamByKey(c.to_value, c.key, units);
            const clicks =
              c.delta_clicks != null
                ? `${c.delta_clicks > 0 ? "+" : ""}${c.delta_clicks} clicks`
                : `${c.delta_value > 0 ? "+" : ""}${c.delta_value}`;
            return `• ${c.label}: ${fromTxt} -> ${toTxt} (${clicks}) — ${localizeUnitsText(
              c.plain_english_effect,
              units
            )}`;
          })),
      ...(sheet.tech_reminders.length > 0
        ? ["", "Tech Reminders:", ...sheet.tech_reminders.map((r) => `- ${localizeUnitsText(r, units)}`)]
        : []),
    ];
    try {
      await navigator.clipboard.writeText(lines.join("\n"));
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard may be blocked in restricted contexts
    }
  };

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
      {/* Garage Change Sheet */}
      <section className="card" aria-label="Garage Change Sheet">
        <div className="card-header">
          <h3 className="card-title">
            <Wrench size={16} /> Garage Change Sheet ({sheet.changes.length})
          </h3>
          <div style={{ display: "flex", gap: "0.5rem" }} className="no-print">
            <button
              type="button"
              className="btn btn-sm"
              disabled={sheet.changes.length === 0}
              onClick={() => void handleCopy()}
            >
              {copied ? <Check size={14} /> : <ClipboardCopy size={14} />}
              {copied ? "Copied!" : "Copy Sheet"}
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={sheet.changes.length === 0}
              onClick={() => window.print()}
            >
              <Printer size={14} /> Print
            </button>
          </div>
        </div>

        {sheet.changes.length === 0 ? (
          <p style={{ fontSize: "0.85rem", color: "var(--text-muted)", margin: 0 }}>
            Click <strong>+</strong> or <strong>−</strong> on any knob in the Virtual Garage on the left to preview
            simulated telemetry and generate your exact iRacing click list.
          </p>
        ) : (
          <div tabIndex={0} role="region" aria-labelledby={captionId} className="table-wrapper">
            <table className="data-table">
              <caption id={captionId}>
                Exact click changes to apply in iRacing for {carName} ({trackName})
              </caption>
              <thead>
                <tr>
                  <th scope="col">Setting</th>
                  <th scope="col">Baseline</th>
                  <th scope="col">Target</th>
                  <th scope="col">Clicks</th>
                  <th scope="col">Tech Check</th>
                  <th scope="col">Plain-English Effect</th>
                </tr>
              </thead>
              <tbody>
                {sheet.changes.map((item) => {
                  const tb = techBadge(item.tech_status, units);
                  const clickText =
                    item.delta_clicks != null
                      ? `${item.delta_clicks > 0 ? "+" : ""}${item.delta_clicks}`
                      : `${item.delta_value > 0 ? "+" : ""}${item.delta_value}`;
                  return (
                    <tr key={item.key}>
                      <th scope="row">{item.label}</th>
                      <td data-label="Baseline" className="num">
                        {formatSetupParamByKey(item.from_value, item.key, units)}
                      </td>
                      <td data-label="Target" className="num">
                        <strong>
                          {formatSetupParamByKey(item.to_value, item.key, units)}
                        </strong>
                      </td>
                      <td data-label="Clicks" className="num">
                        {clickText}
                      </td>
                      <td data-label="Tech Check">
                        <span className={`badge ${tb.cls}`}>{tb.text}</span>
                      </td>
                      <td data-label="Plain-English Effect">
                        {localizeUnitsText(item.plain_english_effect, units)}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        {sheet.tech_reminders.length > 0 && (
          <div style={{ display: "flex", flexDirection: "column", gap: "0.4rem", marginTop: "0.75rem" }}>
            {sheet.tech_reminders.map((msg, idx) => (
              <div key={idx} className="alert-box alert-amber">
                {localizeUnitsText(msg, units)}
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Detailed Engineer Notes */}
      <section className="card no-print" aria-label="Detailed Race Engineer Notes">
        <div className="card-header">
          <h3 className="card-title">Detailed Engineer Notes</h3>
        </div>
        <ul className="summary-list">
          {summary.map((line, i) => (
            <li key={i}>{localizeUnitsText(line, units)}</li>
          ))}
        </ul>
      </section>
    </div>
  );
}
