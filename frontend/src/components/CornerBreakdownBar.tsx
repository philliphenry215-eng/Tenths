import { MapPin, ZoomOut } from "lucide-react";
import type { CornerImpactItem } from "../types/api";
import {
  formatLengthMm,
  formatSpeedKph,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";

interface CornerBreakdownBarProps {
  corners: CornerImpactItem[];
  selectedCornerNumber: number | null;
  onSelectCorner: (corner: CornerImpactItem | null) => void;
  units: UnitSystem;
}

function cornerFeelBadgeClass(corner: CornerImpactItem): string {
  if (corner.feel_strength === "Unchanged") return "badge-neutral";
  return corner.delta_us_deg < 0 ? "badge-amber" : "badge-blue";
}

function cornerFeelShort(corner: CornerImpactItem): string {
  if (corner.feel_strength === "Unchanged") return "Unchanged";
  const dir = corner.delta_us_deg < 0 ? "Oversteer" : "Understeer";
  return `${corner.feel_strength} ${dir}`;
}

export function CornerBreakdownBar({
  corners,
  selectedCornerNumber,
  onSelectCorner,
  units,
}: CornerBreakdownBarProps) {
  if (corners.length === 0) return null;

  return (
    <section className="card" aria-label="Corner-by-Corner Breakdown">
      <div className="card-header">
        <div>
          <h3 className="card-title">
            <MapPin size={16} /> Corner-by-Corner Breakdown ({corners.length} Detected)
          </h3>
          <p style={{ margin: "0.2rem 0 0", fontSize: "0.78rem", color: "var(--text-muted)" }}>
            Click any corner card to zoom all 3 telemetry graphs straight into that corner.
          </p>
        </div>
        {selectedCornerNumber != null && (
          <button type="button" className="btn btn-sm" onClick={() => onSelectCorner(null)}>
            <ZoomOut size={14} /> Show Full Lap
          </button>
        )}
      </div>

      <div className="corner-grid">
        {corners.map((c) => {
          const isSelected = selectedCornerNumber === c.corner_number;
          const cured = c.min_rr_base_mm <= 0.0 && c.min_rr_sim_mm > 0.0;
          return (
            <button
              key={c.corner_number}
              type="button"
              aria-pressed={isSelected}
              className={`corner-card ${isSelected ? "selected" : ""}`}
              onClick={() => onSelectCorner(isSelected ? null : c)}
            >
              <div className="corner-card-top">
                <span className="corner-title">
                  <span className="corner-num">{c.short_label}</span>
                  <span>{c.direction}</span>
                </span>
                <span className="corner-speed num">
                  {formatSpeedKph(c.min_speed_kph, units)} • {c.peak_lat_g.toFixed(1)}G
                </span>
              </div>

              <div className="corner-badges">
                <span className={`badge ${cornerFeelBadgeClass(c)}`} style={{ fontSize: "0.71rem" }}>
                  {cornerFeelShort(c)}
                </span>
                {cured ? (
                  <span className="badge badge-green" style={{ fontSize: "0.71rem" }}>
                    Cures bottoming
                  </span>
                ) : Math.abs(c.d_rear_rh_mm) >= 0.3 ? (
                  <span className="badge badge-neutral num" style={{ fontSize: "0.71rem" }}>
                    Rear {formatLengthMm(c.d_rear_rh_mm, units, { signed: true })}
                  </span>
                ) : null}
              </div>

              <p className="corner-takeaway">{localizeUnitsText(c.driver_takeaway, units)}</p>
            </button>
          );
        })}
      </div>
    </section>
  );
}
