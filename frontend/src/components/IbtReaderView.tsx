import * as echarts from "echarts";
import { Activity, FileSpreadsheet, GitCompare, Layers, ListOrdered, Search } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { fetchIbtChannels, fetchIbtOverlay, fetchIbtOverview } from "../api/client";
import type { ThemeId } from "../App";
import type {
  IbtChannelSeries,
  IbtLapChannelsResponse,
  IbtOverlayResponse,
  IbtOverviewResponse,
  SessionListItem,
} from "../types/api";
import {
  convertIbtChannelForDisplay,
  convertSpeedMps,
  formatFuelL,
  formatLapTime,
  formatTempC,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";

interface IbtReaderViewProps {
  sessionId: number | null;
  selectedLap?: number;
  sessions: SessionListItem[];
  units: UnitSystem;
  theme: ThemeId;
  onSelectLap: (lapNumber: number) => void;
}

type ReaderSubTab = "laps" | "channels" | "overlay" | "setup";

const OVERLAY_CHANNEL_OPTIONS = [
  "Speed",
  "Throttle",
  "Brake",
  "SteeringWheelAngle",
  "RPM",
  "LFrideHeight",
  "RRrideHeight",
  "LatAccel",
];

function statusBadgeClass(label: string): string {
  if (label === "Official") return "badge-green";
  if (label === "1x Off-Track" || label === "Incident / Slow") return "badge-red";
  return "badge-neutral";
}

export function IbtReaderView({
  sessionId,
  selectedLap,
  sessions,
  units,
  theme,
  onSelectLap,
}: IbtReaderViewProps) {
  const [subTab, setSubTab] = useState<ReaderSubTab>("laps");
  const [overview, setOverview] = useState<IbtOverviewResponse | null>(null);
  const [loadingOverview, setLoadingOverview] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  // Channel Inspector state
  const [chosenChannels, setChosenChannels] = useState<string[]>([
    "Speed",
    "Throttle",
    "Brake",
    "SteeringWheelAngle",
  ]);
  const [channelSearch, setChannelSearch] = useState<string>("");
  const [channelData, setChannelData] = useState<IbtLapChannelsResponse | null>(null);
  const [loadingChannels, setLoadingChannels] = useState<boolean>(false);

  // 2-Lap Overlay state
  const [compSessionId, setCompSessionId] = useState<number | null>(null);
  const [compOverview, setCompOverview] = useState<IbtOverviewResponse | null>(null);
  const [compLap, setCompLap] = useState<number | null>(null);
  const [overlayChannels, setOverlayChannels] = useState<string[]>(["Speed", "Throttle", "Brake"]);
  const [overlayData, setOverlayData] = useState<IbtOverlayResponse | null>(null);
  const [loadingOverlay, setLoadingOverlay] = useState<boolean>(false);

  // Setup Sheet search state
  const [setupSearch, setSetupSearch] = useState<string>("");

  // Load main IBT overview when session changes
  useEffect(() => {
    if (sessionId == null) {
      setOverview(null);
      return;
    }
    const controller = new AbortController();
    setLoadingOverview(true);
    setError(null);
    void fetchIbtOverview(sessionId, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return;
        setOverview(res);
        // Pick a smart default comparison lap (2nd clean lap in same stint, or another session's best lap)
        const cleanLaps = res.laps.filter((l) => l.is_clean);
        const primaryLap = selectedLap ?? res.session.best_clean_lap_number ?? res.laps[0]?.lap_number;
        const otherClean = cleanLaps.find((l) => l.lap_number !== primaryLap);
        if (otherClean) {
          setCompSessionId(sessionId);
          setCompLap(otherClean.lap_number);
        } else {
          const otherSess = sessions.find((s) => s.id !== sessionId);
          if (otherSess) {
            setCompSessionId(otherSess.id);
            setCompLap(otherSess.best_clean_lap_number ?? null);
          } else {
            setCompSessionId(sessionId);
            setCompLap(primaryLap ?? null);
          }
        }
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || (err as { name?: string })?.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to load IBT file overview.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingOverview(false);
      });
    return () => controller.abort();
  }, [sessionId]); // eslint-disable-line react-hooks/exhaustive-deps

  // Load comparison session's lap list when compSessionId differs from primary sessionId
  useEffect(() => {
    if (compSessionId == null) return;
    if (compSessionId === sessionId && overview) {
      setCompOverview(overview);
      return;
    }
    const controller = new AbortController();
    void fetchIbtOverview(compSessionId, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return;
        setCompOverview(res);
        setCompLap((prev) => {
          if (prev != null && res.laps.some((l) => l.lap_number === prev)) return prev;
          return res.session.best_clean_lap_number ?? res.laps[0]?.lap_number ?? null;
        });
      })
      .catch(() => {
        // ignore abort
      });
    return () => controller.abort();
  }, [compSessionId, sessionId, overview]);

  const activeLapNumber = useMemo(() => {
    if (!overview) return null;
    if (selectedLap != null && overview.laps.some((l) => l.lap_number === selectedLap)) {
      return selectedLap;
    }
    return overview.session.best_clean_lap_number ?? overview.laps[0]?.lap_number ?? null;
  }, [overview, selectedLap]);

  // Fetch arbitrary channels when Channel Inspector tab is open
  useEffect(() => {
    if (subTab !== "channels" || sessionId == null || activeLapNumber == null || chosenChannels.length === 0) {
      return;
    }
    const controller = new AbortController();
    setLoadingChannels(true);
    void fetchIbtChannels(sessionId, activeLapNumber, chosenChannels, controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) setChannelData(res);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || (err as { name?: string })?.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to read .ibt channels.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingChannels(false);
      });
    return () => controller.abort();
  }, [subTab, sessionId, activeLapNumber, chosenChannels]);

  // Fetch 2-lap overlay when Overlay tab is open
  useEffect(() => {
    if (
      subTab !== "overlay" ||
      sessionId == null ||
      activeLapNumber == null ||
      compSessionId == null ||
      compLap == null
    ) {
      return;
    }
    const controller = new AbortController();
    setLoadingOverlay(true);
    void fetchIbtOverlay(
      sessionId,
      activeLapNumber,
      compSessionId,
      compLap,
      overlayChannels,
      controller.signal
    )
      .then((res) => {
        if (!controller.signal.aborted) setOverlayData(res);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || (err as { name?: string })?.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to build 2-lap overlay.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingOverlay(false);
      });
    return () => controller.abort();
  }, [subTab, sessionId, activeLapNumber, compSessionId, compLap, overlayChannels]);

  const groupedCatalog = useMemo(() => {
    if (!overview) return [];
    const q = channelSearch.trim().toLowerCase();
    const map = new Map<string, typeof overview.channels_catalog>();
    for (const ch of overview.channels_catalog) {
      if (q && !ch.name.toLowerCase().includes(q) && !ch.desc.toLowerCase().includes(q)) {
        continue;
      }
      const list = map.get(ch.category) ?? [];
      list.push(ch);
      map.set(ch.category, list);
    }
    return Array.from(map.entries());
  }, [overview, channelSearch]);

  const filteredSetupSections = useMemo(() => {
    if (!overview) return [];
    const q = setupSearch.trim().toLowerCase();
    if (!q) return overview.setup_sections;
    return overview.setup_sections
      .map((sec) => ({
        ...sec,
        items: sec.items.filter(
          (it) =>
            it.label.toLowerCase().includes(q) ||
            it.value.toLowerCase().includes(q) ||
            sec.title.toLowerCase().includes(q) ||
            sec.group.toLowerCase().includes(q)
        ),
      }))
      .filter((sec) => sec.items.length > 0);
  }, [overview, setupSearch]);

  if (sessionId == null) {
    return (
      <div className="card">
        <h2 className="card-title">
          <FileSpreadsheet size={18} /> Complete IBT Reader
        </h2>
        <p style={{ margin: "0.4rem 0 0", color: "var(--text-muted)", fontSize: "0.9rem" }}>
          Load any iRacing <code>.ibt</code> file (GT3, NASCAR Trucks, Ovals, Open Wheel, etc.) to inspect exact
          iRacing/MoTeC lap times, graph any telemetry channel, overlay two laps with a time-delta trace, and read the
          complete garage setup sheet.
        </p>
      </div>
    );
  }

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
      {error && <div className="alert-box alert-red">{error}</div>}
      {loadingOverview && !overview && <div className="card">Reading .ibt telemetry file...</div>}

      {overview && (
        <>
          {/* File Header + 4 Clean Sub-Tabs */}
          <section className="card">
            <div className="card-header" style={{ alignItems: "center", marginBottom: "0.75rem" }}>
              <div>
                <h2 className="card-title">
                  <FileSpreadsheet size={18} style={{ color: "var(--accent)" }} />{" "}
                  {overview.session.car_name} @ {overview.session.track_display_name}
                </h2>
                <p style={{ margin: "0.2rem 0 0", fontSize: "0.82rem", color: "var(--text-muted)" }}>
                  <code>{overview.file_meta.file_name}</code> • {overview.file_meta.tick_rate} Hz •{" "}
                  {overview.file_meta.variable_count} channels
                  {overview.session.track_temp_c != null &&
                    ` • Track ${formatTempC(overview.session.track_temp_c, units)}`}
                  {overview.session.best_clean_lap_time_sec != null &&
                    ` • Best ${formatLapTime(overview.session.best_clean_lap_time_sec)}`}
                </p>
              </div>

              <div className="ibt-subnav" role="tablist" aria-label="IBT Reader views">
                <button
                  type="button"
                  className={`pill-btn ${subTab === "laps" ? "active" : ""}`}
                  onClick={() => setSubTab("laps")}
                >
                  <ListOrdered size={14} /> Laps &amp; Stint
                </button>
                <button
                  type="button"
                  className={`pill-btn ${subTab === "channels" ? "active" : ""}`}
                  onClick={() => setSubTab("channels")}
                >
                  <Activity size={14} /> Channel Inspector
                </button>
                <button
                  type="button"
                  className={`pill-btn ${subTab === "overlay" ? "active" : ""}`}
                  onClick={() => setSubTab("overlay")}
                >
                  <GitCompare size={14} /> 2-Lap Overlay
                </button>
                <button
                  type="button"
                  className={`pill-btn ${subTab === "setup" ? "active" : ""}`}
                  onClick={() => setSubTab("setup")}
                >
                  <Layers size={14} /> Full Setup Sheet
                </button>
              </div>
            </div>

            {/* Sub-Tab 1: Exact iRacing / MoTeC Lap Table & Stint Drop-Off */}
            {subTab === "laps" && (
              <div style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
                <div className="table-wrapper">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th scope="col">Lap</th>
                        <th scope="col">Time</th>
                        <th scope="col">Gap to Best</th>
                        <th scope="col">Status</th>
                        <th scope="col">Top Speed</th>
                        <th scope="col">Fuel Used / Avg</th>
                        <th scope="col">Timing Source</th>
                      </tr>
                    </thead>
                    <tbody>
                      {overview.laps.map((l) => {
                        const isSelected = l.lap_number === activeLapNumber;
                        return (
                          <tr
                            key={l.lap_number}
                            className={isSelected ? "ibt-lap-row-selected" : undefined}
                            style={{ cursor: "pointer" }}
                            onClick={() => onSelectLap(l.lap_number)}
                          >
                            <th scope="row" className="num">
                              Lap {l.lap_number}
                            </th>
                            <td data-label="Time" className="num" style={{ fontWeight: 700 }}>
                              {formatLapTime(l.duration_sec)}
                            </td>
                            <td data-label="Gap to Best" className="num">
                              {l.delta_to_best_sec == null
                                ? "—"
                                : Math.abs(l.delta_to_best_sec) < 0.0005
                                ? "BEST"
                                : `+${l.delta_to_best_sec.toFixed(3)}s`}
                            </td>
                            <td data-label="Status">
                              <span className={`badge ${statusBadgeClass(l.status_label)}`}>
                                {l.status_label}
                              </span>
                            </td>
                            <td data-label="Top Speed" className="num">
                              {convertSpeedMps(l.max_speed_mps, units)}{" "}
                              {units === "standard" ? "mph" : "km/h"}
                            </td>
                            <td data-label="Fuel" className="num">
                              {l.fuel_used_l != null
                                ? `${formatFuelL(l.fuel_used_l, units, { decimals: 2 })} / `
                                : ""}
                              {l.fuel_avg_l != null ? formatFuelL(l.fuel_avg_l, units) : "—"}
                            </td>
                            <td data-label="Timing" style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>
                              {l.timing_source === "iracing_official"
                                ? "iRacing Official"
                                : l.timing_source === "sf_interpolated"
                                ? "S/F Line Interp"
                                : "Tick Span"}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>

                {overview.stint_dropoff.length >= 2 && (
                  <div>
                    <div className="kpi-label" style={{ marginBottom: "0.4rem" }}>
                      Stint Lap-by-Lap Pace Drop-Off (Actual vs. Fuel-Adjusted)
                    </div>
                    <ReaderStintChart points={overview.stint_dropoff} theme={theme} />
                  </div>
                )}
              </div>
            )}

            {/* Sub-Tab 2: Arbitrary Channel Inspector */}
            {subTab === "channels" && (
              <div className="ibt-channel-layout">
                <div className="ibt-channel-sidebar scroller">
                  <div className="kpi-label" style={{ marginBottom: "0.4rem" }}>
                    Quick Presets
                  </div>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem", marginBottom: "0.75rem" }}>
                    {overview.presets.map((pr) => (
                      <button
                        key={pr.id}
                        type="button"
                        className="btn btn-sm"
                        style={{ fontSize: "0.73rem", padding: "4px 8px" }}
                        onClick={() => setChosenChannels(pr.channels.slice(0, 6))}
                      >
                        {pr.label}
                      </button>
                    ))}
                  </div>

                  <div style={{ position: "relative" }}>
                    <input
                      type="search"
                      className="ibt-search-input"
                      placeholder={`Search ${overview.channels_catalog.length} channels...`}
                      value={channelSearch}
                      onChange={(e) => setChannelSearch(e.target.value)}
                    />
                  </div>

                  <div style={{ fontSize: "0.74rem", color: "var(--text-muted)", marginBottom: "0.5rem" }}>
                    Selected ({chosenChannels.length}/6) • Lap {activeLapNumber}
                  </div>

                  {groupedCatalog.map(([cat, list]) => (
                    <div key={cat} style={{ marginBottom: "0.65rem" }}>
                      <div className="kpi-label" style={{ marginBottom: "0.25rem", fontSize: "0.7rem" }}>
                        {cat}
                      </div>
                      {list.map((ch) => {
                        const isSel = chosenChannels.includes(ch.name);
                        return (
                          <button
                            key={ch.name}
                            type="button"
                            className={`ibt-channel-chip ${isSel ? "selected" : ""}`}
                            title={ch.desc}
                            onClick={() => {
                              setChosenChannels((prev) => {
                                if (prev.includes(ch.name)) {
                                  return prev.length > 1 ? prev.filter((x) => x !== ch.name) : prev;
                                }
                                if (prev.length >= 6) return [...prev.slice(1), ch.name];
                                return [...prev, ch.name];
                              });
                            }}
                          >
                            <span className="mono">{ch.name}</span>
                            <span style={{ fontSize: "0.7rem", color: "var(--text-soft)" }}>{ch.unit}</span>
                          </button>
                        );
                      })}
                    </div>
                  ))}
                </div>

                <div style={{ minWidth: 0, display: "flex", flexDirection: "column", gap: "0.75rem" }}>
                  {loadingChannels && (
                    <div style={{ fontSize: "0.8rem", color: "var(--accent)" }}>
                      Reading selected channels from .ibt...
                    </div>
                  )}
                  {channelData && (
                    <ChannelStackChart
                      data={channelData}
                      channelOrder={chosenChannels}
                      units={units}
                      theme={theme}
                    />
                  )}
                </div>
              </div>
            )}

            {/* Sub-Tab 3: 2-Lap Overlay with Time Delta */}
            {subTab === "overlay" && (
              <div style={{ display: "flex", flexDirection: "column", gap: "0.9rem" }}>
                <div style={{ display: "flex", flexWrap: "wrap", gap: "0.75rem", alignItems: "flex-end" }}>
                  <div>
                    <div className="kpi-label" style={{ marginBottom: "0.2rem" }}>
                      Lap A (Reference — Blue)
                    </div>
                    <div className="badge badge-blue num" style={{ padding: "6px 10px" }}>
                      {overview.session.file_name} • Lap {activeLapNumber} (
                      {formatLapTime(
                        overview.laps.find((l) => l.lap_number === activeLapNumber)?.duration_sec
                      )}
                      )
                    </div>
                  </div>

                  <div>
                    <div className="kpi-label" style={{ marginBottom: "0.2rem" }}>
                      Lap B Session (Compare — Gold)
                    </div>
                    <select
                      className="select-pill"
                      aria-label="Compare session for overlay"
                      value={compSessionId ?? ""}
                      onChange={(e) => setCompSessionId(Number(e.target.value))}
                    >
                      {sessions.map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.file_name} ({formatLapTime(s.best_clean_lap_time_sec)})
                        </option>
                      ))}
                    </select>
                  </div>

                  {compOverview && (
                    <div>
                      <div className="kpi-label" style={{ marginBottom: "0.2rem" }}>
                        Lap B Number
                      </div>
                      <select
                        className="select-pill num"
                        aria-label="Compare lap for overlay"
                        value={compLap ?? ""}
                        onChange={(e) => setCompLap(Number(e.target.value))}
                      >
                        {compOverview.laps.map((l) => (
                          <option key={l.lap_number} value={l.lap_number}>
                            Lap {l.lap_number} • {formatLapTime(l.duration_sec)} ({l.status_label})
                          </option>
                        ))}
                      </select>
                    </div>
                  )}
                </div>

                <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem", alignItems: "center" }}>
                  <span className="kpi-label" style={{ marginRight: "0.25rem" }}>
                    Channels:
                  </span>
                  {OVERLAY_CHANNEL_OPTIONS.map((ch) => {
                    const active = overlayChannels.includes(ch);
                    return (
                      <button
                        key={ch}
                        type="button"
                        className={`pill-btn ${active ? "active" : ""}`}
                        style={{ padding: "4px 10px", fontSize: "0.76rem" }}
                        onClick={() => {
                          setOverlayChannels((prev) => {
                            if (prev.includes(ch)) {
                              return prev.length > 1 ? prev.filter((x) => x !== ch) : prev;
                            }
                            if (prev.length >= 4) return [...prev.slice(1), ch];
                            return [...prev, ch];
                          });
                        }}
                      >
                        {ch}
                      </button>
                    );
                  })}
                </div>

                {loadingOverlay && (
                  <div style={{ fontSize: "0.8rem", color: "var(--accent)" }}>
                    Aligning laps and computing Time Delta trace...
                  </div>
                )}

                {overlayData && (
                  <>
                    <div className="kpi-strip">
                      <div className="kpi-tile">
                        <div className="kpi-label">Lap A (Blue)</div>
                        <div className="kpi-value num">{formatLapTime(overlayData.base.duration_sec)}</div>
                        <div className="kpi-sub">
                          Lap {overlayData.base.lap_number} • {overlayData.base.file_name}
                        </div>
                      </div>
                      <div className="kpi-tile">
                        <div className="kpi-label">Lap B (Gold)</div>
                        <div className="kpi-value num">{formatLapTime(overlayData.comp.duration_sec)}</div>
                        <div className="kpi-sub">
                          Lap {overlayData.comp.lap_number} • {overlayData.comp.file_name}
                        </div>
                      </div>
                      <div className="kpi-tile">
                        <div className="kpi-label">Total Time Delta (B vs A)</div>
                        <div
                          className="kpi-value num"
                          style={{
                            color:
                              overlayData.total_delta_sec < -0.005
                                ? "var(--status-green)"
                                : overlayData.total_delta_sec > 0.005
                                ? "var(--status-red)"
                                : undefined,
                          }}
                        >
                          {overlayData.total_delta_sec > 0 ? "+" : ""}
                          {overlayData.total_delta_sec.toFixed(3)}s
                        </div>
                        <div className="kpi-sub">Negative = Lap B faster</div>
                      </div>
                    </div>

                    <TwoLapOverlayChart
                      overlay={overlayData}
                      channelOrder={overlayChannels}
                      units={units}
                      theme={theme}
                    />

                    {overlayData.setup_diffs.length > 0 && (
                      <details className="eng-details" open>
                        <summary className="eng-summary">
                          Setup Changes Between Session A and Session B ({overlayData.setup_diffs.length})
                        </summary>
                        <div className="eng-details-body" style={{ paddingTop: "0.55rem" }}>
                          <div className="table-wrapper">
                            <table className="data-table">
                              <thead>
                                <tr>
                                  <th scope="col">Setting</th>
                                  <th scope="col">Session A</th>
                                  <th scope="col">Session B</th>
                                </tr>
                              </thead>
                              <tbody>
                                {overlayData.setup_diffs.map((d) => (
                                  <tr key={d.key}>
                                    <th scope="row">{d.label}</th>
                                    <td className="num">{localizeUnitsText(d.base_value, units)}</td>
                                    <td className="num">{localizeUnitsText(d.comp_value, units)}</td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        </div>
                      </details>
                    )}
                  </>
                )}
              </div>
            )}

            {/* Sub-Tab 4: Full Garage Setup Sheet */}
            {subTab === "setup" && (
              <div style={{ display: "flex", flexDirection: "column", gap: "0.75rem" }}>
                <div style={{ display: "flex", alignItems: "center", gap: "0.6rem", maxWidth: "420px" }}>
                  <Search size={15} style={{ color: "var(--text-muted)" }} />
                  <input
                    type="search"
                    className="ibt-search-input"
                    style={{ marginBottom: 0 }}
                    placeholder="Filter any garage setting (camber, damper, spring, pressure...)"
                    value={setupSearch}
                    onChange={(e) => setSetupSearch(e.target.value)}
                  />
                </div>

                {filteredSetupSections.length === 0 ? (
                  <div className="alert-box alert-blue">No setup fields matched that filter.</div>
                ) : (
                  <div className="ibt-setup-grid">
                    {filteredSetupSections.map((sec) => (
                      <div key={sec.id} className="ibt-setup-card">
                        <div className="kpi-label" style={{ marginBottom: "0.45rem" }}>
                          {sec.group !== sec.title ? `${sec.group} — ${sec.title}` : sec.title}
                        </div>
                        {sec.items.map((it) => (
                          <div key={it.key} className="ibt-setup-row">
                            <span style={{ color: "var(--text-muted)" }}>{it.label}</span>
                            <span className="num" style={{ fontWeight: 600, textAlign: "right" }}>
                              {localizeUnitsText(it.value, units)}
                            </span>
                          </div>
                        ))}
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}

function ReaderStintChart({
  points,
  theme,
}: {
  points: IbtOverviewResponse["stint_dropoff"];
  theme: ThemeId;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!ref.current) return;
    const chart = echarts.init(ref.current);
    const isLight = theme === "S4SGoldBlueLight";
    const textCol = isLight ? "#475569" : "#94A3B8";
    const gridCol = isLight ? "#D4DCE8" : "#222938";
    const goldCol = isLight ? "#D48E0C" : "#FFD440";
    const blueCol = isLight ? "#195FD7" : "#4E95FF";

    const all = [...points.map((p) => p.duration_sec), ...points.map((p) => p.fuel_adjusted_sec)];
    const minY = Math.floor((Math.min(...all) - 0.25) * 10) / 10;
    const maxY = Math.ceil((Math.max(...all) + 0.25) * 10) / 10;

    chart.setOption({
      backgroundColor: "transparent",
      tooltip: {
        trigger: "axis",
        formatter: (params: unknown) => {
          const list = Array.isArray(params) ? params : [];
          if (!list.length) return "";
          const head = (list[0] as { axisValueLabel?: string }).axisValueLabel ?? "";
          return `${head}<br/>${list
            .map((p) => {
              const it = p as { marker: string; seriesName: string; value: number };
              return `${it.marker} ${it.seriesName}: <strong>${formatLapTime(it.value)}</strong>`;
            })
            .join("<br/>")}`;
        },
      },
      legend: { top: 0, right: 8, textStyle: { color: textCol, fontSize: 11 } },
      grid: { left: 64, right: 16, top: 28, bottom: 26 },
      xAxis: {
        type: "category",
        data: points.map((p) => `Lap ${p.lap_number}`),
        axisLabel: { color: textCol, fontSize: 11 },
        axisLine: { lineStyle: { color: gridCol } },
      },
      yAxis: {
        type: "value",
        min: minY,
        max: maxY,
        axisLabel: { color: textCol, fontSize: 11, formatter: (v: number) => formatLapTime(v) },
        splitLine: { lineStyle: { color: gridCol, type: "dashed" } },
      },
      series: [
        {
          name: "Actual Time",
          type: "line",
          smooth: 0.15,
          data: points.map((p) => p.duration_sec),
          lineStyle: { color: goldCol, width: 2.5 },
          itemStyle: { color: goldCol },
        },
        {
          name: "Fuel-Adjusted Pace",
          type: "line",
          smooth: 0.15,
          data: points.map((p) => p.fuel_adjusted_sec),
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
  }, [points, theme]);

  return <div ref={ref} style={{ width: "100%", height: "190px" }} />;
}

function ChannelStackChart({
  data,
  channelOrder,
  units,
  theme,
}: {
  data: IbtLapChannelsResponse;
  channelOrder: string[];
  units: UnitSystem;
  theme: ThemeId;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const activeSeries: IbtChannelSeries[] = channelOrder
    .map((name) => data.channels[name])
    .filter((s): s is IbtChannelSeries => Boolean(s));

  useEffect(() => {
    if (!ref.current || activeSeries.length === 0) return;
    const chart = echarts.init(ref.current);
    const isLight = theme === "S4SGoldBlueLight";
    const textCol = isLight ? "#475569" : "#94A3B8";
    const gridCol = isLight ? "#D4DCE8" : "#222938";
    const palette = isLight
      ? ["#195FD7", "#D48E0C", "#12963C", "#D72D2D", "#8232CD", "#0E7490"]
      : ["#4E95FF", "#FFD440", "#4BE16E", "#FF6B6B", "#B978FF", "#22D3EE"];

    const n = activeSeries.length;
    const gapPct = 4;
    const totalUsable = 86;
    const eachHeight = (totalUsable - gapPct * (n - 1)) / n;

    const grids = activeSeries.map((_, i) => ({
      left: 64,
      right: 18,
      top: `${4 + i * (eachHeight + gapPct)}%`,
      height: `${eachHeight}%`,
    }));

    const xAxes = activeSeries.map((_, i) => ({
      type: "category",
      gridIndex: i,
      data: data.lap_dist_pct,
      axisLabel: {
        show: i === n - 1,
        color: textCol,
        fontSize: 10.5,
        formatter: (v: string) => `${Number(v).toFixed(0)}%`,
      },
      axisLine: { lineStyle: { color: gridCol } },
      axisTick: { show: i === n - 1 },
    }));

    const converted = activeSeries.map((s) =>
      convertIbtChannelForDisplay(s.name, s.unit, s.values, units)
    );

    const yAxes = activeSeries.map((s, i) => ({
      type: "value",
      gridIndex: i,
      scale: true,
      name: `${s.name}${converted[i].unit ? ` (${converted[i].unit})` : ""}`,
      nameTextStyle: { color: textCol, fontSize: 10.5, align: "left" },
      nameGap: 6,
      axisLabel: { color: textCol, fontSize: 10 },
      splitNumber: 3,
      splitLine: { lineStyle: { color: gridCol, type: "dashed" } },
    }));

    const series = activeSeries.map((s, i) => ({
      name: `${s.name}${converted[i].unit ? ` (${converted[i].unit})` : ""}`,
      type: "line",
      xAxisIndex: i,
      yAxisIndex: i,
      showSymbol: false,
      data: converted[i].values,
      lineStyle: { width: 1.8, color: palette[i % palette.length] },
      itemStyle: { color: palette[i % palette.length] },
    }));

    chart.setOption({
      backgroundColor: "transparent",
      animation: false,
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "line", link: [{ xAxisIndex: "all" }] },
      },
      axisPointer: { link: [{ xAxisIndex: "all" }] },
      dataZoom: [
        { type: "inside", xAxisIndex: activeSeries.map((_, i) => i) },
        {
          type: "slider",
          xAxisIndex: activeSeries.map((_, i) => i),
          height: 18,
          bottom: 4,
          textStyle: { color: textCol, fontSize: 10 },
        },
      ],
      grid: grids,
      xAxis: xAxes,
      yAxis: yAxes,
      series,
    });

    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
    };
  }, [data, activeSeries, units, theme]);

  const heightPx = Math.max(320, activeSeries.length * 140 + 40);
  return <div ref={ref} style={{ width: "100%", height: `${heightPx}px` }} />;
}

function TwoLapOverlayChart({
  overlay,
  channelOrder,
  units,
  theme,
}: {
  overlay: IbtOverlayResponse;
  channelOrder: string[];
  units: UnitSystem;
  theme: ThemeId;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const validChannels = channelOrder.filter(
    (ch) => overlay.base.channels[ch] && overlay.comp.channels[ch]
  );

  useEffect(() => {
    if (!ref.current) return;
    const chart = echarts.init(ref.current);
    const isLight = theme === "S4SGoldBlueLight";
    const textCol = isLight ? "#475569" : "#94A3B8";
    const gridCol = isLight ? "#D4DCE8" : "#222938";
    const blueCol = isLight ? "#195FD7" : "#4E95FF";
    const goldCol = isLight ? "#D48E0C" : "#FFD440";
    const greenCol = isLight ? "#12963C" : "#4BE16E";

    const panelCount = 1 + validChannels.length; // Panel 0 = Time Delta + 1 per channel
    const gapPct = 4;
    const totalUsable = 85;
    const eachHeight = (totalUsable - gapPct * (panelCount - 1)) / panelCount;

    const grids = Array.from({ length: panelCount }, (_, i) => ({
      left: 64,
      right: 18,
      top: `${4 + i * (eachHeight + gapPct)}%`,
      height: `${eachHeight}%`,
    }));

    const xAxes = Array.from({ length: panelCount }, (_, i) => ({
      type: "category",
      gridIndex: i,
      data: overlay.lap_dist_pct,
      axisLabel: {
        show: i === panelCount - 1,
        color: textCol,
        fontSize: 10.5,
        formatter: (v: string) => `${Number(v).toFixed(0)}%`,
      },
      axisLine: { lineStyle: { color: gridCol } },
      axisTick: { show: i === panelCount - 1 },
    }));

    const yAxes: Record<string, unknown>[] = [
      {
        type: "value",
        gridIndex: 0,
        name: "Time Delta B vs A (s)  [− = B faster]",
        nameTextStyle: { color: textCol, fontSize: 10.5, align: "left" },
        nameGap: 6,
        axisLabel: {
          color: textCol,
          fontSize: 10,
          formatter: (v: number) => `${v > 0 ? "+" : ""}${v.toFixed(2)}s`,
        },
        splitNumber: 3,
        splitLine: { lineStyle: { color: gridCol, type: "dashed" } },
      },
    ];

    const series: Record<string, unknown>[] = [
      {
        name: "Time Delta (B vs A)",
        type: "line",
        xAxisIndex: 0,
        yAxisIndex: 0,
        showSymbol: false,
        data: overlay.time_delta_sec,
        lineStyle: { width: 2.2, color: greenCol },
        itemStyle: { color: greenCol },
        markLine: {
          silent: true,
          symbol: "none",
          data: [{ yAxis: 0 }],
          lineStyle: { color: textCol, type: "dashed", width: 1 },
        },
      },
    ];

    validChannels.forEach((ch, idx) => {
      const panelIdx = idx + 1;
      const baseCh = overlay.base.channels[ch];
      const compCh = overlay.comp.channels[ch];
      const baseDisp = convertIbtChannelForDisplay(ch, baseCh.unit, baseCh.values, units);
      const compDisp = convertIbtChannelForDisplay(ch, compCh.unit, compCh.values, units);

      yAxes.push({
        type: "value",
        gridIndex: panelIdx,
        scale: true,
        name: `${ch}${baseDisp.unit ? ` (${baseDisp.unit})` : ""}`,
        nameTextStyle: { color: textCol, fontSize: 10.5, align: "left" },
        nameGap: 6,
        axisLabel: { color: textCol, fontSize: 10 },
        splitNumber: 3,
        splitLine: { lineStyle: { color: gridCol, type: "dashed" } },
      });

      series.push(
        {
          name: `Lap A • ${ch}`,
          type: "line",
          xAxisIndex: panelIdx,
          yAxisIndex: panelIdx,
          showSymbol: false,
          data: baseDisp.values,
          lineStyle: { width: 1.8, color: blueCol },
          itemStyle: { color: blueCol },
        },
        {
          name: `Lap B • ${ch}`,
          type: "line",
          xAxisIndex: panelIdx,
          yAxisIndex: panelIdx,
          showSymbol: false,
          data: compDisp.values,
          lineStyle: { width: 1.8, color: goldCol },
          itemStyle: { color: goldCol },
        }
      );
    });

    chart.setOption({
      backgroundColor: "transparent",
      animation: false,
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "line", link: [{ xAxisIndex: "all" }] },
      },
      axisPointer: { link: [{ xAxisIndex: "all" }] },
      dataZoom: [
        { type: "inside", xAxisIndex: Array.from({ length: panelCount }, (_, i) => i) },
        {
          type: "slider",
          xAxisIndex: Array.from({ length: panelCount }, (_, i) => i),
          height: 18,
          bottom: 4,
          textStyle: { color: textCol, fontSize: 10 },
        },
      ],
      grid: grids,
      xAxis: xAxes,
      yAxis: yAxes,
      series,
    });

    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      chart.dispose();
    };
  }, [overlay, validChannels, units, theme]);

  const heightPx = Math.max(420, (1 + validChannels.length) * 145 + 40);
  return <div ref={ref} style={{ width: "100%", height: `${heightPx}px` }} />;
}
