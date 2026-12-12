import { GitCompare, Search } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { fetchSetupBlueprint } from "../api/client";
import type {
  SetupBlueprintCornerTemps,
  SetupBlueprintItem,
  SetupBlueprintResponse,
  SetupBlueprintZone,
} from "../types/api";
import { localizeUnitsText, type UnitSystem } from "../utils/units";
import { LAP_SLOT_COLORS, LAP_SLOT_COLORS_LIGHT, cleanSetupTitle } from "./TelemetryRunsRail";

interface CarSetupBlueprintProps {
  refSessionId: number;
  compareSessionIds: number[];
  units: UnitSystem;
  isLightTheme: boolean;
}

function tempCellColor(tempC: number): string {
  if (tempC < 55) return "rgba(56, 189, 248, 0.24)";
  if (tempC < 80) return "rgba(34, 197, 94, 0.24)";
  if (tempC < 100) return "rgba(250, 204, 21, 0.28)";
  return "rgba(239, 68, 68, 0.30)";
}

function TireOmiBar({ temps, units }: { temps: SetupBlueprintCornerTemps; units: UnitSystem }) {
  return (
    <div className="tire-omi-bar" aria-label="Tire surface temperatures O-M-I">
      {temps.temps_c.map((tc, idx) => {
        const displayNum = units === "standard" ? Math.round((tc * 9) / 5 + 32) : Math.round(tc);
        const unitStr = units === "standard" ? "°F" : "°C";
        return (
          <div
            key={idx}
            className="tire-omi-cell num"
            style={{ background: tempCellColor(tc) }}
            title={`${temps.labels[idx]} tire temp: ${displayNum}${unitStr}`}
          >
            <span className="tire-omi-lbl">{temps.labels[idx]}</span>
            <span className="tire-omi-val">
              {displayNum}
              {unitStr}
            </span>
          </div>
        );
      })}
    </div>
  );
}

function SetupZoneCard({
  title,
  badge,
  zone,
  units,
  search,
  changesOnly,
  compareColors,
  className = "",
}: {
  title: string;
  badge?: string;
  zone: SetupBlueprintZone;
  units: UnitSystem;
  search: string;
  changesOnly: boolean;
  compareColors: string[];
  className?: string;
}) {
  const q = search.trim().toLowerCase();

  const filteredGroups = useMemo(() => {
    return zone.groups
      .map((grp) => ({
        ...grp,
        items: grp.items.filter((it) => {
          if (changesOnly && !it.any_changed) return false;
          if (!q) return true;
          return (
            it.label.toLowerCase().includes(q) ||
            it.value.toLowerCase().includes(q) ||
            grp.title.toLowerCase().includes(q) ||
            title.toLowerCase().includes(q)
          );
        }),
      }))
      .filter((grp) => grp.items.length > 0);
  }, [zone.groups, changesOnly, q, title]);

  const hasVisibleContent = filteredGroups.length > 0 || (!changesOnly && !q && zone.tire_temps);
  if (!hasVisibleContent && (changesOnly || q)) {
    return (
      <div className={`car-zone-card is-dimmed ${className}`}>
        <div className="car-zone-head">
          <span className="car-zone-title">{title}</span>
          {badge && <span className="car-zone-badge">{badge}</span>}
        </div>
        <div className="car-zone-empty">No matching settings</div>
      </div>
    );
  }

  return (
    <div className={`car-zone-card ${className}`}>
      <div className="car-zone-head">
        <span className="car-zone-title">{title}</span>
        {badge && <span className="car-zone-badge">{badge}</span>}
      </div>

      {zone.tire_temps && !changesOnly && <TireOmiBar temps={zone.tire_temps} units={units} />}

      <div className="car-zone-groups">
        {filteredGroups.map((grp) => (
          <div key={grp.title} className="car-zone-group">
            {filteredGroups.length > 1 && <div className="car-zone-subhead">{grp.title}</div>}
            {grp.items.map((it: SetupBlueprintItem) => (
              <div
                key={it.key}
                className={`car-setup-row ${it.any_changed ? "is-changed" : ""}`}
              >
                <span className="car-setup-lbl">{it.label}</span>
                <div className="car-setup-vals num">
                  <span className="car-setup-base">{localizeUnitsText(it.value, units)}</span>
                  {it.any_changed &&
                    it.compare_values.map((cv, idx) =>
                      cv.changed ? (
                        <span
                          key={cv.session_id}
                          className="car-setup-diff"
                          style={{ color: compareColors[idx % compareColors.length] }}
                          title={cleanSetupTitle(cv.setup_name, cv.file_name)}
                        >
                          → {localizeUnitsText(cv.value, units)}
                        </span>
                      ) : null
                    )}
                </div>
              </div>
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}

export function CarSetupBlueprint({
  refSessionId,
  compareSessionIds,
  units,
  isLightTheme,
}: CarSetupBlueprintProps) {
  const [blueprint, setBlueprint] = useState<SetupBlueprintResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState<string>("");
  const [changesOnly, setChangesOnly] = useState<boolean>(false);

  const slotColors = isLightTheme ? LAP_SLOT_COLORS_LIGHT : LAP_SLOT_COLORS;

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(null);
    void fetchSetupBlueprint(refSessionId, compareSessionIds, controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) setBlueprint(res);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || (err as { name?: string })?.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to load setup blueprint.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [refSessionId, compareSessionIds]);

  useEffect(() => {
    if (!compareSessionIds.length && changesOnly) {
      setChangesOnly(false);
    }
  }, [compareSessionIds.length, changesOnly]);

  if (loading && !blueprint) {
    return <div className="card">Building car-spatial setup sheet...</div>;
  }

  if (error) {
    return <div className="alert-box alert-red">{error}</div>;
  }

  if (!blueprint) return null;

  const { zones } = blueprint;
  const hasCompare = blueprint.compare_sessions.length > 0;
  const compareColors = slotColors.slice(1);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
      {/* Blueprint Header & Filter Toolbar */}
      <div className="car-blueprint-bar">
        <div className="car-blueprint-meta">
          <div>
            <div style={{ fontWeight: 700, fontSize: "0.92rem" }}>
              {cleanSetupTitle(blueprint.session.setup_name, blueprint.session.car_name)}
            </div>
            <div style={{ fontSize: "0.74rem", color: "var(--text-muted)" }}>
              {blueprint.session.car_name} • {blueprint.session.track_display_name}
            </div>
          </div>

          {hasCompare && (
            <div className="car-compare-banner">
              <GitCompare size={13} style={{ color: "var(--accent-primary)" }} />
              <span>
                Comparing vs{" "}
                {blueprint.compare_sessions
                  .map((cs) => cleanSetupTitle(cs.setup_name, cs.file_name))
                  .join(", ")}
              </span>
              <span className="badge badge-amber num">{blueprint.changed_count} changed</span>
            </div>
          )}
        </div>

        <div className="car-blueprint-controls">
          <div className="wb-search-wrap" style={{ minWidth: "220px" }}>
            <Search size={13} className="wb-search-icon" />
            <input
              type="search"
              className="wb-search-input"
              placeholder="Filter camber, spring, ARB, pressure..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>

          {hasCompare && (
            <div className="wb-seg-group" role="group" aria-label="Setup diff filter">
              <button
                type="button"
                className={`wb-seg-btn ${!changesOnly ? "active" : ""}`}
                onClick={() => setChangesOnly(false)}
              >
                All Settings
              </button>
              <button
                type="button"
                className={`wb-seg-btn ${changesOnly ? "active" : ""}`}
                onClick={() => setChangesOnly(true)}
              >
                Changes Only ({blueprint.changed_count})
              </button>
            </div>
          )}
        </div>
      </div>

      {/* Top-Down Car Layout Grid: Front -> LF / Cockpit / RF -> LR / Centerline / RR -> Rear */}
      <div className="car-blueprint-grid">
        {/* Front / Nose */}
        {zones.front.groups.length > 0 && (
          <SetupZoneCard
            title="Front / Nose"
            badge="FRONT"
            zone={zones.front}
            units={units}
            search={search}
            changesOnly={changesOnly}
            compareColors={compareColors}
            className="car-zone-front"
          />
        )}

        {/* Left Front */}
        <SetupZoneCard
          title="Left Front"
          badge="LF"
          zone={zones.left_front}
          units={units}
          search={search}
          changesOnly={changesOnly}
          compareColors={compareColors}
          className="car-zone-lf"
        />

        {/* Center Cockpit & Chassis Silhouette */}
        <div className="car-zone-center-col">
          <div className="car-silhouette-card" aria-hidden="true">
            <svg viewBox="0 0 120 150" className="car-silhouette-svg">
              <path
                d="M36,14 Q60,4 84,14 L94,42 L94,116 Q92,138 82,142 L38,142 Q28,138 26,116 L26,42 Z"
                fill="var(--bg-panel)"
                stroke="var(--border-strong)"
                strokeWidth="2"
              />
              <rect x="16" y="28" width="10" height="24" rx="3" fill="var(--accent-secondary)" opacity="0.7" />
              <rect x="94" y="28" width="10" height="24" rx="3" fill="var(--accent-secondary)" opacity="0.7" />
              <rect x="16" y="98" width="10" height="26" rx="3" fill="var(--accent-primary)" opacity="0.7" />
              <rect x="94" y="98" width="10" height="26" rx="3" fill="var(--accent-primary)" opacity="0.7" />
              <path
                d="M36,46 Q60,38 84,46 L80,68 Q60,64 40,68 Z"
                fill="var(--bg-extreme)"
                stroke="var(--border-divider)"
                strokeWidth="1.5"
              />
              <text x="60" y="18" textAnchor="middle" fontSize="8" fontWeight="700" fill="var(--text-muted)">
                FRONT
              </text>
              <text x="60" y="135" textAnchor="middle" fontSize="8" fontWeight="700" fill="var(--text-muted)">
                REAR
              </text>
            </svg>

            {blueprint.center_highlights.length > 0 && (
              <div className="car-center-weights">
                {blueprint.center_highlights.map((h) => (
                  <div key={h.label} className="car-weight-chip">
                    <span>{h.label}</span>
                    <strong className="num">{localizeUnitsText(h.value, units)}</strong>
                  </div>
                ))}
              </div>
            )}
          </div>

          {zones.center.groups.length > 0 && (
            <SetupZoneCard
              title="Cockpit & Drivetrain"
              badge="CENTER"
              zone={zones.center}
              units={units}
              search={search}
              changesOnly={changesOnly}
              compareColors={compareColors}
              className="car-zone-center"
            />
          )}
        </div>

        {/* Right Front */}
        <SetupZoneCard
          title="Right Front"
          badge="RF"
          zone={zones.right_front}
          units={units}
          search={search}
          changesOnly={changesOnly}
          compareColors={compareColors}
          className="car-zone-rf"
        />

        {/* Left Rear */}
        <SetupZoneCard
          title="Left Rear"
          badge="LR"
          zone={zones.left_rear}
          units={units}
          search={search}
          changesOnly={changesOnly}
          compareColors={compareColors}
          className="car-zone-lr"
        />

        {/* Right Rear */}
        <SetupZoneCard
          title="Right Rear"
          badge="RR"
          zone={zones.right_rear}
          units={units}
          search={search}
          changesOnly={changesOnly}
          compareColors={compareColors}
          className="car-zone-rr"
        />

        {/* Rear / Tail */}
        {zones.rear.groups.length > 0 && (
          <SetupZoneCard
            title="Rear / Tail"
            badge="REAR"
            zone={zones.rear}
            units={units}
            search={search}
            changesOnly={changesOnly}
            compareColors={compareColors}
            className="car-zone-rear"
          />
        )}
      </div>

      {/* Any extra car-specific sections */}
      {zones.other.groups.length > 0 && (
        <SetupZoneCard
          title="Additional Garage Settings"
          zone={zones.other}
          units={units}
          search={search}
          changesOnly={changesOnly}
          compareColors={compareColors}
        />
      )}
    </div>
  );
}
