import {
  Check,
  ChevronDown,
  ChevronRight,
  PanelLeftClose,
  PanelLeftOpen,
  Pencil,
  Search,
  Star,
  StickyNote,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import { fetchSessionLaps, patchSessionMeta } from "../api/client";
import type {
  ActiveLapSelection,
  IbtLapRow,
  SessionLapsResponse,
  SessionListItem,
} from "../types/api";
import { convertSpeedMps, formatLapTime, formatTempC, type UnitSystem } from "../utils/units";

export const LAP_SLOT_COLORS = ["#4E95FF", "#FFD440", "#34D399", "#F472B6"] as const;
export const LAP_SLOT_COLORS_LIGHT = ["#195FD7", "#D48E0C", "#059669", "#DB2777"] as const;

export type RunSortMode = "newest" | "fastest" | "temp_desc" | "clean_desc";

interface TelemetryRunsRailProps {
  sessions: SessionListItem[];
  activeLaps: ActiveLapSelection[];
  refIndex: number;
  units: UnitSystem;
  isLightTheme: boolean;
  collapsed: boolean;
  onToggleCollapse: () => void;
  onToggleLap: (sessionId: number, lapNumber: number) => void;
  onSoloLap: (sessionId: number, lapNumber: number) => void;
  onSetRefLap: (sessionId: number, lapNumber: number) => void;
  onClearCompareLaps: () => void;
  onSessionMetaUpdated: (updated: SessionListItem) => void;
}

export function cleanSetupTitle(setupName: string | null | undefined, fallback: string): string {
  const raw = (setupName || "").trim();
  if (!raw) return fallback;
  const slashNorm = raw.replace(/\\/g, "/");
  const lastSeg = slashNorm.split("/").pop() || raw;
  return lastSeg.replace(/\.sto$/i, "");
}

export function formatRecordedTimestamp(iso: string | null | undefined): string {
  if (!iso) return "—";
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return iso.slice(0, 16).replace("T", " ");
  return parsed.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function lapStatusPill(lap: IbtLapRow): { label: string; cls: string } {
  if (lap.status_label === "Official") return { label: "Clean", cls: "badge-green" };
  if (lap.status_label === "1x Off-Track") return { label: "1x", cls: "badge-amber" };
  if (lap.status_label === "Out / Pit Lap") return { label: "Pit", cls: "badge-neutral" };
  if (lap.status_label === "Incomplete") return { label: "Inc", cls: "badge-neutral" };
  return { label: "Slow", cls: "badge-red" };
}

export function TelemetryRunsRail({
  sessions,
  activeLaps,
  refIndex,
  units,
  isLightTheme,
  collapsed,
  onToggleCollapse,
  onToggleLap,
  onSoloLap,
  onSetRefLap,
  onClearCompareLaps,
  onSessionMetaUpdated,
}: TelemetryRunsRailProps) {
  const [search, setSearch] = useState<string>("");
  const [carFilter, setCarFilter] = useState<string>("__all__");
  const [trackFilter, setTrackFilter] = useState<string>("__all__");
  const [sortMode, setSortMode] = useState<RunSortMode>("newest");
  const [starredOnly, setStarredOnly] = useState<boolean>(false);
  const [cleanLapsOnly, setCleanLapsOnly] = useState<boolean>(true);

  const [expandedIds, setExpandedIds] = useState<Set<number>>(() => new Set());
  const [lapsCache, setLapsCache] = useState<Record<number, SessionLapsResponse>>({});
  const [loadingLapsIds, setLoadingLapsIds] = useState<Set<number>>(() => new Set());

  const [editingNoteId, setEditingNoteId] = useState<number | null>(null);
  const [noteDraft, setNoteDraft] = useState<string>("");
  const [savingMetaId, setSavingMetaId] = useState<number | null>(null);

  const slotColors = isLightTheme ? LAP_SLOT_COLORS_LIGHT : LAP_SLOT_COLORS;

  const ensureSessionLapsLoaded = useCallback(
    async (sid: number) => {
      if (lapsCache[sid] || loadingLapsIds.has(sid)) return;
      setLoadingLapsIds((prev) => new Set(prev).add(sid));
      try {
        const res = await fetchSessionLaps(sid);
        setLapsCache((prev) => ({ ...prev, [sid]: res }));
      } catch {
        // ignore fetch failure on collapse
      } finally {
        setLoadingLapsIds((prev) => {
          const next = new Set(prev);
          next.delete(sid);
          return next;
        });
      }
    },
    [lapsCache, loadingLapsIds]
  );

  // Auto-expand the active reference run when initial data arrives
  useEffect(() => {
    const refLap = activeLaps[refIndex] ?? activeLaps[0];
    if (!refLap) return;
    setExpandedIds((prev) => {
      if (prev.has(refLap.session_id)) return prev;
      const next = new Set(prev);
      next.add(refLap.session_id);
      return next;
    });
    void ensureSessionLapsLoaded(refLap.session_id);
  }, [activeLaps, refIndex, ensureSessionLapsLoaded]);

  const carOptions = useMemo(() => {
    const map = new Map<string, { car_path: string; car_name: string; count: number }>();
    for (const s of sessions) {
      const ex = map.get(s.car_path);
      if (ex) ex.count += 1;
      else map.set(s.car_path, { car_path: s.car_path, car_name: s.car_name, count: 1 });
    }
    return Array.from(map.values()).sort((a, b) => b.count - a.count);
  }, [sessions]);

  const trackOptions = useMemo(() => {
    const map = new Map<string, { track_name: string; track_display_name: string; count: number }>();
    for (const s of sessions) {
      if (carFilter !== "__all__" && s.car_path !== carFilter) continue;
      const ex = map.get(s.track_name);
      if (ex) ex.count += 1;
      else
        map.set(s.track_name, {
          track_name: s.track_name,
          track_display_name: s.track_display_name,
          count: 1,
        });
    }
    return Array.from(map.values()).sort((a, b) => a.track_display_name.localeCompare(b.track_display_name));
  }, [sessions, carFilter]);

  useEffect(() => {
    if (trackFilter !== "__all__" && !trackOptions.some((t) => t.track_name === trackFilter)) {
      setTrackFilter("__all__");
    }
  }, [trackFilter, trackOptions]);

  const filteredSessions = useMemo(() => {
    const q = search.trim().toLowerCase();
    const list = sessions.filter((s) => {
      if (carFilter !== "__all__" && s.car_path !== carFilter) return false;
      if (trackFilter !== "__all__" && s.track_name !== trackFilter) return false;
      if (starredOnly && !s.is_starred) return false;
      if (q) {
        const hay = `${s.setup_name ?? ""} ${s.car_name} ${s.track_display_name} ${s.driver_note ?? ""} ${s.file_name}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    const sorted = [...list];
    sorted.sort((a, b) => {
      if (sortMode === "fastest") {
        const ta = a.best_clean_lap_time_sec ?? Number.POSITIVE_INFINITY;
        const tb = b.best_clean_lap_time_sec ?? Number.POSITIVE_INFINITY;
        return ta - tb;
      }
      if (sortMode === "temp_desc") {
        return (b.track_temp_c ?? -999) - (a.track_temp_c ?? -999);
      }
      if (sortMode === "clean_desc") {
        return b.clean_lap_count - a.clean_lap_count;
      }
      const da = Date.parse(a.recorded_at || a.imported_at) || 0;
      const db = Date.parse(b.recorded_at || b.imported_at) || 0;
      return db - da || b.id - a.id;
    });
    return sorted;
  }, [sessions, carFilter, trackFilter, starredOnly, search, sortMode]);

  const activeSlotByKey = useMemo(() => {
    const map = new Map<string, number>();
    activeLaps.forEach((l, idx) => {
      map.set(`${l.session_id}:${l.lap_number}`, idx);
    });
    return map;
  }, [activeLaps]);

  const toggleRunExpanded = (sid: number) => {
    setExpandedIds((prev) => {
      const next = new Set(prev);
      if (next.has(sid)) {
        next.delete(sid);
      } else {
        next.add(sid);
        void ensureSessionLapsLoaded(sid);
      }
      return next;
    });
  };

  const handleToggleStar = async (s: SessionListItem, e: React.MouseEvent) => {
    e.stopPropagation();
    setSavingMetaId(s.id);
    try {
      const res = await patchSessionMeta(s.id, { is_starred: !s.is_starred });
      onSessionMetaUpdated(res.session);
    } finally {
      setSavingMetaId(null);
    }
  };

  const handleSaveNote = async (sid: number) => {
    setSavingMetaId(sid);
    try {
      const res = await patchSessionMeta(sid, { driver_note: noteDraft });
      onSessionMetaUpdated(res.session);
      setEditingNoteId(null);
    } finally {
      setSavingMetaId(null);
    }
  };

  const handleChangeContext = async (
    s: SessionListItem,
    nextCtx: "solo_practice" | "qualifying" | "race",
    e: React.MouseEvent
  ) => {
    e.stopPropagation();
    setSavingMetaId(s.id);
    try {
      const res = await patchSessionMeta(s.id, { session_context: nextCtx });
      onSessionMetaUpdated(res.session);
    } finally {
      setSavingMetaId(null);
    }
  };

  if (collapsed) {
    return (
      <aside className="wb-runs-rail is-collapsed" aria-label="Runs and Laps explorer">
        <button
          type="button"
          className="btn btn-sm wb-rail-expand-btn"
          onClick={onToggleCollapse}
          title="Expand Runs & Laps sidebar"
          aria-label="Expand Runs & Laps sidebar"
        >
          <PanelLeftOpen size={16} />
        </button>
        <div className="wb-collapsed-count num" title={`${activeLaps.length} active lap(s)`}>
          {activeLaps.length}L
        </div>
      </aside>
    );
  }

  return (
    <aside className="wb-runs-rail" aria-label="Runs and Laps explorer">
      <div className="wb-rail-head">
        <div style={{ display: "flex", alignItems: "center", gap: "0.45rem" }}>
          <h2 className="wb-rail-title">Runs &amp; Laps</h2>
          <span className="badge badge-neutral num">{filteredSessions.length}</span>
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: "0.3rem" }}>
          {activeLaps.length > 1 && (
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              style={{ fontSize: "0.7rem", padding: "3px 7px", minHeight: "26px" }}
              onClick={onClearCompareLaps}
              title="Keep only the Reference lap"
            >
              Solo Ref
            </button>
          )}
          <button
            type="button"
            className="ibt-icon-btn"
            onClick={onToggleCollapse}
            title="Collapse Runs & Laps sidebar"
            aria-label="Collapse Runs & Laps sidebar"
          >
            <PanelLeftClose size={15} />
          </button>
        </div>
      </div>

      {/* Filters & Sorting */}
      <div className="wb-rail-filters">
        <div className="wb-search-wrap">
          <Search size={13} className="wb-search-icon" />
          <input
            type="search"
            className="wb-search-input"
            placeholder="Filter setup, track, note..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            aria-label="Filter recorded runs"
          />
        </div>

        <div className="wb-filter-selects">
          <select
            className="wb-mini-select"
            aria-label="Filter by car"
            value={carFilter}
            onChange={(e) => setCarFilter(e.target.value)}
          >
            <option value="__all__">All Cars ({sessions.length})</option>
            {carOptions.map((c) => (
              <option key={c.car_path} value={c.car_path}>
                {c.car_name} ({c.count})
              </option>
            ))}
          </select>

          <select
            className="wb-mini-select"
            aria-label="Filter by track"
            value={trackFilter}
            onChange={(e) => setTrackFilter(e.target.value)}
          >
            <option value="__all__">All Tracks ({trackOptions.length})</option>
            {trackOptions.map((t) => (
              <option key={t.track_name} value={t.track_name}>
                {t.track_display_name} ({t.count})
              </option>
            ))}
          </select>
        </div>

        <div className="wb-filter-row">
          <select
            className="wb-mini-select"
            style={{ flex: "1 1 110px" }}
            aria-label="Sort runs"
            value={sortMode}
            onChange={(e) => setSortMode(e.target.value as RunSortMode)}
          >
            <option value="newest">Sort: Newest Driven</option>
            <option value="fastest">Sort: Fastest Lap</option>
            <option value="temp_desc">Sort: Track Temp</option>
            <option value="clean_desc">Sort: Most Clean Laps</option>
          </select>

          <button
            type="button"
            className={`wb-chip-toggle ${starredOnly ? "active" : ""}`}
            onClick={() => setStarredOnly((v) => !v)}
            title="Show starred baseline runs only"
          >
            <Star size={11} fill={starredOnly ? "currentColor" : "none"} /> Starred
          </button>

          <button
            type="button"
            className={`wb-chip-toggle ${cleanLapsOnly ? "active" : ""}`}
            onClick={() => setCleanLapsOnly((v) => !v)}
            title="Hide out-laps, pit-laps, and incomplete laps inside expanded runs"
          >
            Clean Laps
          </button>
        </div>
      </div>

      <div className="wb-rail-hint">
        Click a run to pick laps • Check up to 4 laps (same or different runs)
      </div>

      {/* Scrollable Run Cards */}
      <div className="wb-runs-list scroller">
        {filteredSessions.length === 0 ? (
          <div style={{ padding: "1rem 0.6rem", fontSize: "0.78rem", color: "var(--text-muted)" }}>
            No runs match those filters.
          </div>
        ) : (
          filteredSessions.map((s) => {
            const isExpanded = expandedIds.has(s.id);
            const runActiveSlots = activeLaps
              .map((l, idx) => (l.session_id === s.id ? idx : -1))
              .filter((idx) => idx >= 0);
            const hasActiveLap = runActiveSlots.length > 0;
            const setupTitle = cleanSetupTitle(s.setup_name, s.car_name);
            const cachedLaps = lapsCache[s.id]?.laps;
            const isLoadingLaps = loadingLapsIds.has(s.id);
            const visibleLaps = cachedLaps
              ? cleanLapsOnly
                ? cachedLaps.filter((l) => l.is_clean)
                : cachedLaps
              : [];

            return (
              <div
                key={s.id}
                className={`wb-run-card ${hasActiveLap ? "has-active" : ""} ${isExpanded ? "is-expanded" : ""}`}
              >
                <div
                  className="wb-run-head"
                  role="button"
                  tabIndex={0}
                  aria-expanded={isExpanded}
                  title={`Raw file: ${s.file_name}`}
                  onClick={() => toggleRunExpanded(s.id)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      toggleRunExpanded(s.id);
                    }
                  }}
                >
                  <div className="wb-run-top-row">
                    <span className="wb-run-chevron">
                      {isExpanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                    </span>
                    <span className="wb-run-setup" title={setupTitle}>
                      {setupTitle}
                    </span>
                    <div className="wb-run-dots">
                      {runActiveSlots.map((slotIdx) => (
                        <span
                          key={slotIdx}
                          className="wb-slot-dot"
                          style={{ background: slotColors[slotIdx % slotColors.length] }}
                          title={slotIdx === refIndex ? "Reference Lap" : `Compare Lap ${slotIdx + 1}`}
                        />
                      ))}
                    </div>
                    <button
                      type="button"
                      className={`ibt-icon-btn ${s.is_starred ? "is-starred" : ""}`}
                      aria-label={s.is_starred ? "Unstar run" : "Star run"}
                      title={s.is_starred ? "Remove bookmark star" : "Bookmark run as baseline"}
                      disabled={savingMetaId === s.id}
                      onClick={(e) => void handleToggleStar(s, e)}
                    >
                      <Star size={12} fill={s.is_starred ? "currentColor" : "none"} />
                    </button>
                  </div>

                  <div className="wb-run-meta-row">
                    <span className="wb-run-track">{s.track_display_name}</span>
                    <div style={{ display: "inline-flex", alignItems: "center", gap: "0.3rem" }}>
                      {s.session_context === "qualifying" && (
                        <span className="badge badge-blue" style={{ fontSize: "0.62rem", padding: "0.08rem 0.35rem" }}>
                          Qual
                        </span>
                      )}
                      {s.session_context === "race" && (
                        <span className="badge badge-amber" style={{ fontSize: "0.62rem", padding: "0.08rem 0.35rem" }}>
                          Race
                        </span>
                      )}
                      <span className="wb-run-best num">
                        {formatLapTime(s.best_clean_lap_time_sec)}
                      </span>
                    </div>
                  </div>

                  <div className="wb-run-sub-row">
                    <span>{formatRecordedTimestamp(s.recorded_at || s.imported_at)}</span>
                    <span>
                      {s.track_temp_c != null ? `${formatTempC(s.track_temp_c, units, { decimals: 0 })} • ` : ""}
                      {s.clean_lap_count}/{s.total_lap_count} clean
                    </span>
                  </div>
                </div>

                {/* Inline driver note */}
                {editingNoteId === s.id ? (
                  <div className="wb-note-edit-row" onClick={(e) => e.stopPropagation()}>
                    <input
                      type="text"
                      className="wb-note-input"
                      placeholder="Add setup or feel note..."
                      value={noteDraft}
                      maxLength={240}
                      autoFocus
                      onChange={(e) => setNoteDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter") void handleSaveNote(s.id);
                        if (e.key === "Escape") setEditingNoteId(null);
                      }}
                    />
                    <button
                      type="button"
                      className="ibt-icon-btn"
                      title="Save note"
                      onClick={() => void handleSaveNote(s.id)}
                    >
                      <Check size={12} />
                    </button>
                    <button
                      type="button"
                      className="ibt-icon-btn"
                      title="Cancel"
                      onClick={() => setEditingNoteId(null)}
                    >
                      <X size={12} />
                    </button>
                  </div>
                ) : (
                  (s.driver_note || isExpanded) && (
                    <div className="wb-run-note-row">
                      {s.driver_note ? (
                        <button
                          type="button"
                          className="wb-note-pill"
                          onClick={(e) => {
                            e.stopPropagation();
                            setEditingNoteId(s.id);
                            setNoteDraft(s.driver_note || "");
                          }}
                          title="Edit note"
                        >
                          <StickyNote size={11} />
                          <span>{s.driver_note}</span>
                          <Pencil size={10} />
                        </button>
                      ) : (
                        <button
                          type="button"
                          className="wb-add-note-btn"
                          onClick={(e) => {
                            e.stopPropagation();
                            setEditingNoteId(s.id);
                            setNoteDraft("");
                          }}
                        >
                          <Pencil size={10} /> Add run note
                        </button>
                      )}
                    </div>
                  )
                )}

                {/* Expanded Inline Session Context + Lap Picker */}
                {isExpanded && (
                  <div className="wb-laps-drawer">
                    <div className="wb-run-ctx-row" onClick={(e) => e.stopPropagation()}>
                      <span className="wb-run-ctx-lbl">Run Type:</span>
                      {(
                        [
                          ["solo_practice", "Practice"],
                          ["qualifying", "Qual"],
                          ["race", "Race"],
                        ] as const
                      ).map(([ctxVal, ctxLabel]) => {
                        const active = (s.session_context || "solo_practice") === ctxVal;
                        return (
                          <button
                            key={ctxVal}
                            type="button"
                            className={`wb-ctx-pill ${active ? "active" : ""}`}
                            disabled={savingMetaId === s.id}
                            onClick={(e) => void handleChangeContext(s, ctxVal, e)}
                          >
                            {ctxLabel}
                          </button>
                        );
                      })}
                    </div>
                    {isLoadingLaps && !cachedLaps && (
                      <div className="wb-laps-empty">Loading laps...</div>
                    )}
                    {cachedLaps && visibleLaps.length === 0 && (
                      <div className="wb-laps-empty">
                        No clean laps in this run.{" "}
                        {cleanLapsOnly && cachedLaps.length > 0 && (
                          <button
                            type="button"
                            className="wb-inline-link"
                            onClick={() => setCleanLapsOnly(false)}
                          >
                            Show all {cachedLaps.length} laps
                          </button>
                        )}
                      </div>
                    )}
                    {visibleLaps.map((lap) => {
                      const slotIdx = activeSlotByKey.get(`${s.id}:${lap.lap_number}`);
                      const isChecked = slotIdx !== undefined;
                      const isRef = slotIdx === refIndex;
                      const pill = lapStatusPill(lap);
                      const atLimit = !isChecked && activeLaps.length >= 4;

                      return (
                        <div
                          key={lap.lap_number}
                          className={`wb-lap-row ${isChecked ? "is-checked" : ""} ${isRef ? "is-ref" : ""}`}
                        >
                          <button
                            type="button"
                            className="wb-lap-check-btn"
                            disabled={atLimit}
                            onClick={() => onToggleLap(s.id, lap.lap_number)}
                            onDoubleClick={() => onSoloLap(s.id, lap.lap_number)}
                            title={
                              atLimit
                                ? "Max 4 laps selected — uncheck one first"
                                : isChecked
                                ? "Uncheck lap (or double-click to view solo)"
                                : "Overlay this lap (or double-click to view solo)"
                            }
                          >
                            <span
                              className="wb-lap-box"
                              style={
                                isChecked
                                  ? {
                                      background: slotColors[slotIdx % slotColors.length],
                                      borderColor: slotColors[slotIdx % slotColors.length],
                                      color: "#090D14",
                                    }
                                  : undefined
                              }
                            >
                              {isChecked && <Check size={10} strokeWidth={3} />}
                            </span>
                            <span className="wb-lap-num num">L{lap.lap_number}</span>
                            <span className="wb-lap-time num">{formatLapTime(lap.duration_sec)}</span>
                            <span className="wb-lap-delta num">
                              {lap.delta_to_best_sec == null
                                ? ""
                                : Math.abs(lap.delta_to_best_sec) < 0.0005
                                ? "BEST"
                                : `+${lap.delta_to_best_sec.toFixed(2)}`}
                            </span>
                          </button>

                          <div className="wb-lap-right">
                            <span className={`badge ${pill.cls}`} style={{ fontSize: "0.62rem", padding: "1px 5px" }}>
                              {pill.label}
                            </span>
                            <span className="wb-lap-spd num">
                              {convertSpeedMps(lap.max_speed_mps, units)}
                            </span>
                            {isChecked && (
                              <button
                                type="button"
                                className={`wb-ref-btn ${isRef ? "active" : ""}`}
                                onClick={() => onSetRefLap(s.id, lap.lap_number)}
                                title={isRef ? "Reference lap for Time Delta" : "Set as Reference lap"}
                              >
                                {isRef ? "REF" : "Set Ref"}
                              </button>
                            )}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </aside>
  );
}
