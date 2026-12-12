import * as echarts from "echarts";
import {
  Activity,
  Calculator,
  Compass,
  FileSpreadsheet,
  Gauge,
  Layers,
  ListOrdered,
  Map as MapIcon,
  SlidersHorizontal,
  Star,
  Wind,
  Wrench,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  clearActiveIbtLayout,
  createIbtLayout,
  deleteIbtLayout,
  fetchIbtOverview,
  fetchIbtWatchMetrics,
  fetchMultiLapOverlay,
  fetchMultiLapShocks,
  saveActiveIbtLayout,
  updateIbtLayout,
} from "../api/client";
import type { ThemeId } from "../App";
import type {
  ActiveLapSelection,
  FontScale,
  IbtLayoutPanel,
  IbtLayoutScopeType,
  IbtMathChannel,
  IbtMathFunctionDoc,
  IbtOverviewResponse,
  IbtPreset,
  IbtSavedLayout,
  MultiOverlayResponse,
  MultiShockResponse,
  SessionListItem,
  WatchMetricEval,
} from "../types/api";
import {
  addChannelToPanels,
  defaultPanelsForMode,
  flattenPanelChannels,
  panelsEqual,
  removeChannelEverywhere,
} from "../utils/ibtLayouts";
import {
  convertSpeedMps,
  formatBaroPa,
  formatFuelL,
  formatLapTime,
  formatTempC,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";
import { CarSetupBlueprint } from "./CarSetupBlueprint";
import { ChannelLayoutEditor } from "./ChannelLayoutEditor";
import { ChannelsDrawer } from "./ChannelsDrawer";
import { MathChannelModal } from "./MathChannelModal";
import { ShockHistogramPanel } from "./ShockHistogramPanel";
import {
  LAP_SLOT_COLORS,
  LAP_SLOT_COLORS_LIGHT,
  TelemetryRunsRail,
  cleanSetupTitle,
} from "./TelemetryRunsRail";
import { TelemetryTraceStack } from "./TelemetryTraceStack";
import { WatchMetricsCard } from "./WatchMetricsCard";

interface IbtReaderViewProps {
  sessionId: number | null;
  selectedLap?: number;
  sessions: SessionListItem[];
  units: UnitSystem;
  theme: ThemeId;
  fontScale?: FontScale;
  highContrast?: boolean;
  onSelectLap: (lapNumber: number) => void;
  onSelectSession?: (sessionId: number, lapNumber?: number) => void;
  onSessionMetaUpdated?: (updated: SessionListItem) => void;
  onActiveSessionIdsChange?: (sessionIds: number[]) => void;
  onOpenInEngineering?: (sessionIds: number[], preferredTab: "designer" | "debrief") => void;
}

type WorksheetTab = "traces" | "setup" | "shocks" | "stint";

const DARK_PALETTE = [
  "#4E95FF",
  "#FFD440",
  "#4BE16E",
  "#FF6B6B",
  "#B978FF",
  "#22D3EE",
  "#FB923C",
  "#2DD4BF",
];

const LIGHT_PALETTE = [
  "#195FD7",
  "#D48E0C",
  "#12963C",
  "#D72D2D",
  "#8232CD",
  "#0E7490",
  "#C2410C",
  "#0F766E",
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
  fontScale = 1,
  highContrast = false,
  onSelectLap,
  onSelectSession,
  onSessionMetaUpdated,
  onActiveSessionIdsChange,
  onOpenInEngineering,
}: IbtReaderViewProps) {
  const isLightTheme = theme === "S4SGoldBlueLight";
  const palette = isLightTheme ? LIGHT_PALETTE : DARK_PALETTE;
  const slotColors = isLightTheme ? LAP_SLOT_COLORS_LIGHT : LAP_SLOT_COLORS;

  // Unified multi-lap selection (1..4 laps across same or different runs)
  const [activeLaps, setActiveLaps] = useState<ActiveLapSelection[]>([]);
  const [refIndex, setRefIndex] = useState<number>(0);

  // Workbench UI toggles
  const [railCollapsed, setRailCollapsed] = useState<boolean>(false);
  const [worksheetTab, setWorksheetTab] = useState<WorksheetTab>("traces");
  const [channelsDrawerOpen, setChannelsDrawerOpen] = useState<boolean>(false);
  const [stripEditorOpen, setStripEditorOpen] = useState<boolean>(false);
  const [showTrackMap, setShowTrackMap] = useState<boolean>(true);
  const [mathModalOpen, setMathModalOpen] = useState<boolean>(false);
  const [mathRefreshTick, setMathRefreshTick] = useState<number>(0);

  // Synced crosshair & ruler pin
  const [cursorIdx, setCursorIdx] = useState<number | null>(null);
  const [pinIdx, setPinIdx] = useState<number | null>(null);

  // Reference session metadata, catalog, presets, saved layouts, math
  const [overview, setOverview] = useState<IbtOverviewResponse | null>(null);
  const [loadingOverview, setLoadingOverview] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const [savedLayouts, setSavedLayouts] = useState<IbtSavedLayout[]>([]);
  const [mathChannels, setMathChannels] = useState<IbtMathChannel[]>([]);
  const [mathFunctions, setMathFunctions] = useState<IbtMathFunctionDoc[]>([]);
  const [watchMetrics, setWatchMetrics] = useState<WatchMetricEval[]>([]);

  // Active worksheet strip layout
  const [panels, setPanels] = useState<IbtLayoutPanel[]>(() =>
    defaultPanelsForMode("channels", [])
  );
  const [stickScope, setStickScope] = useState<IbtLayoutScopeType>("default");
  const [stickySource, setStickySource] = useState<IbtLayoutScopeType | null>(null);
  const [activeLayoutId, setActiveLayoutId] = useState<number | null>(null);
  const [activePresetId, setActivePresetId] = useState<string | null>(null);
  const [targetPanelIdx, setTargetPanelIdx] = useState<number | null>(null);
  const [dirtyTick, setDirtyTick] = useState<number>(0);
  const [saveStatus, setSaveStatus] = useState<"idle" | "saving" | "saved" | "error">("idle");

  // Multi-lap overlay & shock histograms
  const [overlayData, setOverlayData] = useState<MultiOverlayResponse | null>(null);
  const [loadingOverlay, setLoadingOverlay] = useState<boolean>(false);
  const [shockData, setShockData] = useState<MultiShockResponse | null>(null);
  const [loadingShocks, setLoadingShocks] = useState<boolean>(false);

  // Load 4-corner shock histograms when Shocks tab is active
  useEffect(() => {
    if (worksheetTab !== "shocks" || activeLaps.length === 0) return;
    const ctrl = new AbortController();
    setLoadingShocks(true);
    fetchMultiLapShocks(activeLaps, ctrl.signal)
      .then((res) => {
        if (!ctrl.signal.aborted) setShockData(res);
      })
      .catch(() => {
        /* ignore aborted shock fetch */
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoadingShocks(false);
      });
    return () => ctrl.abort();
  }, [worksheetTab, activeLaps]);

  // Initialize activeLaps cleanly from sessions or incoming sessionId/selectedLap
  useEffect(() => {
    if (sessions.length === 0) return;
    setActiveLaps((prev) => {
      if (prev.length > 0) return prev;
      const initialSess =
        (sessionId != null ? sessions.find((s) => s.id === sessionId) : null) ?? sessions[0];
      if (!initialSess) return prev;
      const lapNum = selectedLap ?? initialSess.best_clean_lap_number ?? 1;
      return [{ session_id: initialSess.id, lap_number: lapNum }];
    });
  }, [sessions, sessionId, selectedLap]);

  const refSelection = activeLaps[refIndex] ?? activeLaps[0] ?? null;
  const refSessionId = refSelection?.session_id ?? sessionId;
  const refLapNumber = refSelection?.lap_number ?? selectedLap ?? null;

  const uniqueActiveSessionIds = useMemo(() => {
    const seen = new Set<number>();
    const out: number[] = [];
    for (const sel of activeLaps) {
      if (!seen.has(sel.session_id)) {
        seen.add(sel.session_id);
        out.push(sel.session_id);
      }
    }
    return out;
  }, [activeLaps]);

  useEffect(() => {
    onActiveSessionIdsChange?.(uniqueActiveSessionIds);
  }, [uniqueActiveSessionIds, onActiveSessionIdsChange]);

  // Hydrate overview & sticky layout whenever the Reference session changes
  useEffect(() => {
    if (refSessionId == null) {
      setOverview(null);
      return;
    }
    const controller = new AbortController();
    setLoadingOverview(true);
    setError(null);
    void fetchIbtOverview(refSessionId, controller.signal)
      .then((res) => {
        if (controller.signal.aborted) return;
        setOverview(res);
        setSavedLayouts(res.saved_layouts ?? []);
        setMathChannels(res.math_channels ?? []);
        setMathFunctions(res.math_functions ?? []);
        setWatchMetrics(res.watch_metrics ?? []);

        const activeCh = res.active_layouts?.channels ?? null;
        if (activeCh && activeCh.panels.length > 0) {
          setPanels(activeCh.panels);
          setStickScope(activeCh.scope_type);
          setStickySource(activeCh.scope_type);
          setActiveLayoutId(activeCh.layout_id ?? null);
          const matchedPreset = res.presets.find((pr) =>
            pr.panels ? panelsEqual(pr.panels, activeCh.panels) : false
          );
          setActivePresetId(matchedPreset?.id ?? null);
        } else {
          const defPanels = defaultPanelsForMode("channels", res.presets);
          setPanels(defPanels);
          setStickScope("default");
          setStickySource(null);
          setActiveLayoutId(null);
          setActivePresetId(res.presets[0]?.id ?? null);
        }
        setDirtyTick(0);
        setSaveStatus("idle");
        setTargetPanelIdx(null);

        // If the initial lap number wasn't valid for this session, snap to best clean lap
        if (res.laps.length > 0) {
          setActiveLaps((prev) =>
            prev.map((item, idx) => {
              if (item.session_id !== refSessionId) return item;
              if (res.laps.some((l) => l.lap_number === item.lap_number)) return item;
              const fallbackLap =
                res.session.best_clean_lap_number ?? res.laps[0]?.lap_number ?? item.lap_number;
              if (idx === refIndex) onSelectLap(fallbackLap);
              return { ...item, lap_number: fallbackLap };
            })
          );
        }
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || (err as { name?: string })?.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to load telemetry overview.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingOverview(false);
      });
    return () => controller.abort();
  }, [refSessionId]); // eslint-disable-line react-hooks/exhaustive-deps

  // Refresh watch metrics when active ref lap changes
  useEffect(() => {
    if (refSessionId == null || refLapNumber == null || !overview) return;
    if (!mathChannels.some((m) => m.watch_enabled)) {
      setWatchMetrics([]);
      return;
    }
    const controller = new AbortController();
    void fetchIbtWatchMetrics(refSessionId, refLapNumber, controller.signal)
      .then((res) => {
        if (!controller.signal.aborted) setWatchMetrics(res.metrics);
      })
      .catch(() => {});
    return () => controller.abort();
  }, [refSessionId, refLapNumber, overview, mathChannels, mathRefreshTick]);

  const availableChannelNames = useMemo(() => {
    const set = new Set<string>();
    if (overview) {
      for (const ch of overview.channels_catalog) set.add(ch.name);
    }
    return set;
  }, [overview]);

  const carGroup = overview?.session.car_group ?? "other";
  const carGroupLabel = overview?.session.car_group_label ?? "Other Cars";
  const carPath = overview?.session.car_path ?? "";
  const carName = overview?.session.car_name ?? "This Car";

  const scopeValueFor = useCallback(
    (scopeType: IbtLayoutScopeType): string => {
      if (scopeType === "default") return "";
      if (scopeType === "car_group") return carGroup;
      return carPath;
    },
    [carGroup, carPath]
  );

  // Debounced auto-stick save
  useEffect(() => {
    if (!overview || dirtyTick === 0 || panels.length === 0) return;
    setSaveStatus("saving");
    const timer = window.setTimeout(() => {
      void saveActiveIbtLayout({
        mode: "channels",
        scope_type: stickScope,
        scope_value: scopeValueFor(stickScope),
        layout_id: activeLayoutId,
        panels,
      })
        .then((res) => {
          setStickySource(res.active.scope_type);
          setSaveStatus("saved");
        })
        .catch(() => {
          setSaveStatus("error");
        });
    }, 320);
    return () => window.clearTimeout(timer);
  }, [overview, dirtyTick, panels, stickScope, activeLayoutId, scopeValueFor]);

  const chosenFlatChannels = useMemo(() => flattenPanelChannels(panels), [panels]);
  const channelsToFetch = useMemo(() => {
    if (availableChannelNames.size === 0) return chosenFlatChannels;
    return chosenFlatChannels.filter((c) => availableChannelNames.has(c));
  }, [chosenFlatChannels, availableChannelNames]);

  // Fetch 1..4 lap multi-overlay whenever activeLaps, refIndex, or channels change
  useEffect(() => {
    if (activeLaps.length === 0 || channelsToFetch.length === 0) {
      setOverlayData(null);
      return;
    }
    const controller = new AbortController();
    setLoadingOverlay(true);
    void fetchMultiLapOverlay(
      {
        laps: activeLaps,
        ref_index: Math.max(0, Math.min(activeLaps.length - 1, refIndex)),
        channels: channelsToFetch,
        points: 1200,
        x_axis_mode: "distance",
      },
      controller.signal
    )
      .then((res) => {
        if (!controller.signal.aborted) {
          setOverlayData(res);
          setError(null);
        }
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || (err as { name?: string })?.name === "AbortError") return;
        setError(err instanceof Error ? err.message : "Failed to load multi-lap traces.");
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoadingOverlay(false);
      });
    return () => controller.abort();
  }, [activeLaps, refIndex, channelsToFetch]);

  // Run & Lap Selection Actions
  const handleToggleLap = useCallback(
    (sid: number, lapNum: number) => {
      setActiveLaps((prev) => {
        const idx = prev.findIndex((l) => l.session_id === sid && l.lap_number === lapNum);
        if (idx >= 0) {
          if (prev.length <= 1) return prev; // keep at least 1 lap
          const next = prev.filter((_, i) => i !== idx);
          setRefIndex((oldRef) => {
            if (oldRef === idx) return 0;
            if (oldRef > idx) return oldRef - 1;
            return Math.min(oldRef, next.length - 1);
          });
          return next;
        }
        if (prev.length >= 4) return prev;
        return [...prev, { session_id: sid, lap_number: lapNum }];
      });
      setPinIdx(null);
    },
    []
  );

  const handleSoloLap = useCallback(
    (sid: number, lapNum: number) => {
      setActiveLaps([{ session_id: sid, lap_number: lapNum }]);
      setRefIndex(0);
      setPinIdx(null);
      onSelectSession?.(sid, lapNum);
    },
    [onSelectSession]
  );

  const handleSetRefLap = useCallback(
    (sid: number, lapNum: number) => {
      const idx = activeLaps.findIndex((l) => l.session_id === sid && l.lap_number === lapNum);
      if (idx >= 0) {
        setRefIndex(idx);
        onSelectSession?.(sid, lapNum);
      }
    },
    [activeLaps, onSelectSession]
  );

  const handleClearCompareLaps = useCallback(() => {
    setActiveLaps((prev) => {
      const refItem = prev[refIndex] ?? prev[0];
      return refItem ? [refItem] : prev;
    });
    setRefIndex(0);
    setPinIdx(null);
  }, [refIndex]);

  // Layout & Preset handlers
  const updatePanels = (next: IbtLayoutPanel[], keepPreset = false) => {
    setPanels(next);
    setDirtyTick((t) => t + 1);
    if (!keepPreset) setActivePresetId(null);
    if (targetPanelIdx != null && targetPanelIdx >= next.length) {
      setTargetPanelIdx(null);
    }
  };

  const handleSelectPreset = (pr: IbtPreset) => {
    const nextPanels: IbtLayoutPanel[] =
      pr.panels && pr.panels.length > 0
        ? pr.panels.map((p, i) => ({
            id: `${pr.id}-${i}-${Math.random().toString(36).slice(2, 6)}`,
            title: p.title ?? null,
            channels: [...p.channels],
          }))
        : pr.channels.map((ch, i) => ({
            id: `${pr.id}-${i}-${ch}`,
            title: null,
            channels: [ch],
          }));
    setActiveLayoutId(null);
    setActivePresetId(pr.id);
    setTargetPanelIdx(null);
    setWorksheetTab("traces");
    updatePanels(nextPanels, true);
  };

  const handleToggleChannelFromDrawer = useCallback(
    (chName: string) => {
      setActiveLayoutId(null);
      setActivePresetId(null);
      if (targetPanelIdx != null && panels[targetPanelIdx]) {
        const tp = panels[targetPanelIdx];
        if (tp.channels.includes(chName)) {
          updatePanels(removeChannelEverywhere(panels, chName));
        } else {
          updatePanels(addChannelToPanels(panels, chName, targetPanelIdx));
        }
      } else if (chosenFlatChannels.includes(chName)) {
        updatePanels(removeChannelEverywhere(panels, chName));
      } else {
        updatePanels(addChannelToPanels(panels, chName, null));
      }
      setWorksheetTab("traces");
    },
    [panels, targetPanelIdx, chosenFlatChannels] // eslint-disable-line react-hooks/exhaustive-deps
  );

  const handleSaveNewLayout = async (payload: {
    name: string;
    scopeType: IbtLayoutScopeType;
    scopeValue: string;
    isDefaultForScope: boolean;
  }) => {
    const res = await createIbtLayout({
      name: payload.name,
      scope_type: payload.scopeType,
      scope_value: payload.scopeValue,
      panels,
      is_default_for_scope: payload.isDefaultForScope,
      active_mode: "channels",
    });
    const created = res.layout;
    setSavedLayouts((prev) => [created, ...prev.filter((l) => l.id !== created.id)]);
    setActiveLayoutId(created.id);
    setStickScope(created.scope_type);
    setDirtyTick((t) => t + 1);
  };

  const handleUpdateSavedLayout = async (
    layoutId: number,
    payload: {
      name?: string;
      scopeType?: IbtLayoutScopeType;
      scopeValue?: string;
      panels?: IbtLayoutPanel[];
      isDefaultForScope?: boolean;
    }
  ) => {
    const res = await updateIbtLayout(layoutId, {
      name: payload.name,
      scope_type: payload.scopeType,
      scope_value: payload.scopeValue,
      panels: payload.panels,
      is_default_for_scope: payload.isDefaultForScope,
    });
    const updated = res.layout;
    setSavedLayouts((prev) =>
      prev.map((l) => {
        if (l.id === updated.id) return updated;
        if (
          updated.is_default_for_scope &&
          l.scope_type === updated.scope_type &&
          l.scope_value === updated.scope_value
        ) {
          return { ...l, is_default_for_scope: false };
        }
        return l;
      })
    );
    if (activeLayoutId === updated.id) {
      setSaveStatus("saved");
    }
  };

  const handleDeleteSavedLayout = async (layoutId: number) => {
    await deleteIbtLayout(layoutId);
    setSavedLayouts((prev) => prev.filter((l) => l.id !== layoutId));
    if (activeLayoutId === layoutId) setActiveLayoutId(null);
  };

  const handleClearScopeOverride = async () => {
    if (!overview || !stickySource || stickySource === "default") return;
    await clearActiveIbtLayout("channels", stickySource, scopeValueFor(stickySource));
    const refreshed = await fetchIbtOverview(overview.session.id);
    setSavedLayouts(refreshed.saved_layouts ?? []);
    const active = refreshed.active_layouts?.channels;
    if (active && active.panels.length > 0) {
      setPanels(active.panels);
      setStickScope(active.scope_type);
      setStickySource(active.scope_type);
      setActiveLayoutId(active.layout_id ?? null);
    } else {
      setPanels(defaultPanelsForMode("channels", refreshed.presets));
      setStickScope("default");
      setStickySource(null);
      setActiveLayoutId(null);
    }
    setDirtyTick(0);
    setSaveStatus("idle");
  };

  const handleRefreshMathAndWatch = useCallback(async () => {
    if (refSessionId == null) return;
    const refreshed = await fetchIbtOverview(refSessionId);
    setOverview(refreshed);
    setMathChannels(refreshed.math_channels ?? []);
    setMathFunctions(refreshed.math_functions ?? []);
    setWatchMetrics(refreshed.watch_metrics ?? []);
    setMathRefreshTick((t) => t + 1);
  }, [refSessionId]);

  const handlePlotMathChannel = useCallback(
    (channelKey: string) => {
      setPanels((prev) => addChannelToPanels(prev, channelKey, targetPanelIdx));
      setDirtyTick((t) => t + 1);
      setActivePresetId(null);
      setWorksheetTab("traces");
    },
    [targetPanelIdx]
  );

  // Distinct compare sessions for Car Setup Blueprint
  const compareSessionIdsForSetup = useMemo(() => {
    if (refSessionId == null) return [];
    const out: number[] = [];
    for (const l of activeLaps) {
      if (l.session_id !== refSessionId && !out.includes(l.session_id)) {
        out.push(l.session_id);
      }
    }
    return out;
  }, [activeLaps, refSessionId]);

  const refLapOverlayEntry = overlayData?.laps[overlayData.ref_index] ?? overlayData?.laps[0] ?? null;

  if (sessions.length === 0) {
    return (
      <div className="card">
        <h2 className="card-title">
          <FileSpreadsheet size={18} /> Tenths Telemetry Workbench
        </h2>
        <p style={{ margin: "0.4rem 0 0", color: "var(--text-muted)", fontSize: "0.9rem" }}>
          Drop an iRacing <code>.ibt</code> file into <code>Documents\iRacing\telemetry\</code> or click{" "}
          <strong>Upload .ibt</strong> above to start inspecting laps, traces, and your car setup sheet.
        </p>
      </div>
    );
  }

  return (
    <div className={`wb-shell ${railCollapsed ? "rail-collapsed" : ""}`}>
      {/* Left Explorer Rail: Strictly Runs & Laps */}
      <TelemetryRunsRail
        sessions={sessions}
        activeLaps={activeLaps}
        refIndex={refIndex}
        units={units}
        isLightTheme={isLightTheme}
        collapsed={railCollapsed}
        onToggleCollapse={() => setRailCollapsed((c) => !c)}
        onToggleLap={handleToggleLap}
        onSoloLap={handleSoloLap}
        onSetRefLap={handleSetRefLap}
        onClearCompareLaps={handleClearCompareLaps}
        onSessionMetaUpdated={(updated) => {
          onSessionMetaUpdated?.(updated);
        }}
      />

      {/* Main Telemetry Canvas */}
      <div className="wb-canvas">
        {error && <div className="alert-box alert-red">{error}</div>}

        {/* Active Laps Chip Bar + Worksheet Switcher */}
        <section className="wb-worksheet-bar">
          {/* Active Laps Chips */}
          <div className="wb-active-laps-row">
            <span className="kpi-label" style={{ marginRight: "2px" }}>
              Active Laps:
            </span>
            {activeLaps.map((sel, idx) => {
              const sess = sessions.find((s) => s.id === sel.session_id);
              const lapOverlay = overlayData?.laps.find(
                (l) => l.session_id === sel.session_id && l.lap_number === sel.lap_number && l.slot === idx
              );
              const isRef = idx === refIndex;
              const col = slotColors[idx % slotColors.length];
              const title = sess
                ? cleanSetupTitle(sess.setup_name, sess.car_name)
                : `Run #${sel.session_id}`;

              return (
                <div
                  key={`${sel.session_id}-${sel.lap_number}-${idx}`}
                  className={`wb-active-chip ${isRef ? "is-ref" : ""}`}
                  style={{ borderColor: isRef ? col : undefined }}
                >
                  <span className="wb-slot-dot" style={{ background: col }} />
                  <button
                    type="button"
                    className="wb-active-chip-main"
                    onClick={() => handleSetRefLap(sel.session_id, sel.lap_number)}
                    title={
                      isRef
                        ? `Reference lap (${sess?.file_name ?? ""})`
                        : `Click to set L${sel.lap_number} as Reference`
                    }
                  >
                    <span className="wb-chip-setup">{title}</span>
                    <span className="num wb-chip-lap">L{sel.lap_number}</span>
                    {lapOverlay && (
                      <span className="num wb-chip-time">
                        {formatLapTime(lapOverlay.duration_sec)}
                        {!isRef && (
                          <span
                            style={{
                              marginLeft: "4px",
                              color:
                                lapOverlay.total_delta_sec < -0.002
                                  ? "var(--status-green)"
                                  : lapOverlay.total_delta_sec > 0.002
                                  ? "var(--status-red)"
                                  : "var(--text-muted)",
                            }}
                          >
                            ({lapOverlay.total_delta_sec > 0 ? "+" : ""}
                            {lapOverlay.total_delta_sec.toFixed(3)}s)
                          </span>
                        )}
                      </span>
                    )}
                    {isRef && (
                      <span className="wb-ref-badge" title="Reference lap">
                        <Star size={9} fill="currentColor" /> REF
                      </span>
                    )}
                  </button>
                  {activeLaps.length > 1 && (
                    <button
                      type="button"
                      className="ibt-icon-btn"
                      aria-label={`Remove Lap ${sel.lap_number}`}
                      title="Remove lap from graph"
                      onClick={() => handleToggleLap(sel.session_id, sel.lap_number)}
                    >
                      <X size={11} />
                    </button>
                  )}
                </div>
              );
            })}
          </div>

          {/* Worksheet Tabs: Presets + Saved Views + Car Setup + Stint + Icon Tools */}
          <div className="wb-tabs-toolbar">
            <div className="wb-worksheet-pills">
              {overview?.presets.map((pr) => {
                const active = worksheetTab === "traces" && activePresetId === pr.id && activeLayoutId == null;
                return (
                  <button
                    key={pr.id}
                    type="button"
                    className={`wb-ws-tab ${active ? "active" : ""}`}
                    onClick={() => handleSelectPreset(pr)}
                  >
                    <Activity size={12} /> {pr.label}
                  </button>
                );
              })}

              {savedLayouts.map((layout) => {
                const active = worksheetTab === "traces" && activeLayoutId === layout.id;
                return (
                  <button
                    key={layout.id}
                    type="button"
                    className={`wb-ws-tab is-saved ${active ? "active" : ""}`}
                    onClick={() => {
                      setActiveLayoutId(layout.id);
                      setActivePresetId(null);
                      setStickScope(layout.scope_type);
                      setTargetPanelIdx(null);
                      setWorksheetTab("traces");
                      updatePanels(layout.panels, true);
                    }}
                  >
                    {layout.name}
                  </button>
                );
              })}

              <span className="wb-tab-divider" aria-hidden="true" />

              <button
                type="button"
                className={`wb-ws-tab is-special ${worksheetTab === "setup" ? "active" : ""}`}
                onClick={() => setWorksheetTab("setup")}
              >
                <Layers size={13} /> Car Setup
                {compareSessionIdsForSetup.length > 0 && (
                  <span className="wb-diff-dot" title="Comparing setups" />
                )}
              </button>

              <button
                type="button"
                className={`wb-ws-tab is-special ${worksheetTab === "shocks" ? "active" : ""}`}
                onClick={() => setWorksheetTab("shocks")}
              >
                <Gauge size={13} /> Shocks
              </button>

              <button
                type="button"
                className={`wb-ws-tab is-special ${worksheetTab === "stint" ? "active" : ""}`}
                onClick={() => setWorksheetTab("stint")}
              >
                <ListOrdered size={13} /> Stint &amp; Laps
              </button>
            </div>

            {/* Right-aligned compact icon tools (Channels tucked cleanly behind button!) */}
            <div className="wb-tool-icons">
              <button
                type="button"
                className={`wb-icon-tool-btn ${channelsDrawerOpen ? "active" : ""}`}
                onClick={() => setChannelsDrawerOpen(true)}
                title="Open Channels & Math Picker"
                aria-label="Open Channels Picker"
              >
                <SlidersHorizontal size={15} />
                <span className="wb-icon-tool-label">Channels</span>
              </button>

              <button
                type="button"
                className={`wb-icon-tool-btn ${stripEditorOpen ? "active" : ""}`}
                onClick={() => {
                  setWorksheetTab("traces");
                  setStripEditorOpen((v) => !v);
                }}
                title="Customize chart strips & saved views"
                aria-label="Customize chart strips"
              >
                <Wrench size={15} />
                <span className="wb-icon-tool-label">Strips</span>
              </button>

              <button
                type="button"
                className="wb-icon-tool-btn"
                onClick={() => setMathModalOpen(true)}
                title="Racing Math Pack, Custom Math Builder & Watch Alerts"
                aria-label="Open Math and Watch"
              >
                <Calculator size={15} />
                <span className="wb-icon-tool-label">Math</span>
              </button>

              <button
                type="button"
                className={`wb-icon-tool-btn ${showTrackMap ? "active" : ""}`}
                onClick={() => setShowTrackMap((v) => !v)}
                title="Toggle 2D Synced Track Map"
                aria-label="Toggle 2D Track Map"
              >
                <MapIcon size={15} />
              </button>

              {onOpenInEngineering && (
                <button
                  type="button"
                  className="wb-icon-tool-btn is-cta"
                  onClick={() =>
                    onOpenInEngineering(
                      uniqueActiveSessionIds,
                      uniqueActiveSessionIds.length >= 2 ? "debrief" : "designer"
                    )
                  }
                  title={
                    uniqueActiveSessionIds.length >= 2
                      ? "Open runs in Engineer -> A/B Setup Compare"
                      : "Send this run to Engineer -> Next Move & Setup Pad"
                  }
                  aria-label="Send active runs to Engineer"
                >
                  <Compass size={15} />
                  <span className="wb-icon-tool-label">Engineer →</span>
                </button>
              )}
            </div>
          </div>
        </section>

        {/* Collapsible Strip & Saved View Editor */}
        {stripEditorOpen && overview && worksheetTab === "traces" && (
          <ChannelLayoutEditor
            mode="channels"
            panels={panels}
            onChangePanels={(next) => updatePanels(next)}
            presets={overview.presets}
            savedLayouts={savedLayouts}
            activeLayoutId={activeLayoutId}
            onSelectPreset={handleSelectPreset}
            onSelectSavedLayout={(layout) => {
              setActiveLayoutId(layout.id);
              setActivePresetId(null);
              setStickScope(layout.scope_type);
              setTargetPanelIdx(null);
              updatePanels(layout.panels, true);
            }}
            onSaveNewLayout={handleSaveNewLayout}
            onUpdateSavedLayout={handleUpdateSavedLayout}
            onDeleteSavedLayout={handleDeleteSavedLayout}
            stickScopeType={stickScope}
            onChangeStickScopeType={(nextScope) => {
              setStickScope(nextScope);
              setDirtyTick((t) => t + 1);
            }}
            stickySourceScopeType={stickySource}
            onClearScopeOverride={handleClearScopeOverride}
            saveStatus={saveStatus}
            carPath={carPath}
            carName={carName}
            carGroup={carGroup}
            carGroupLabel={carGroupLabel}
            availableChannelNames={availableChannelNames}
            targetPanelIndex={targetPanelIdx}
            onChangeTargetPanelIndex={setTargetPanelIdx}
            palette={palette}
          />
        )}

        {/* Worksheet Content 1: Synchronized Multi-Lap Traces */}
        {worksheetTab === "traces" && (
          <section className="card" style={{ padding: "0.85rem" }}>
            {(loadingOverlay || loadingOverview) && !overlayData && (
              <div style={{ fontSize: "0.84rem", color: "var(--accent-primary)" }}>
                Loading telemetry traces...
              </div>
            )}

            {watchMetrics.length > 0 && refLapNumber != null && (
              <div style={{ marginBottom: "0.65rem" }}>
                <WatchMetricsCard
                  metrics={watchMetrics}
                  units={units}
                  lapNumber={refLapNumber}
                  onPlotChannel={handlePlotMathChannel}
                  onOpenMathModal={() => setMathModalOpen(true)}
                />
              </div>
            )}

            {channelsToFetch.length === 0 && overview ? (
              <div className="alert-box alert-blue">
                None of the channels in this view are recorded in this <code>.ibt</code> file. Pick a preset tab above
                or click the <strong>Channels</strong> icon button.
              </div>
            ) : (
              overlayData && (
                <TelemetryTraceStack
                  overlay={overlayData}
                  panels={panels}
                  units={units}
                  theme={theme}
                  fontScale={fontScale}
                  highContrast={highContrast}
                  showTrackMap={showTrackMap}
                  cursorIdx={cursorIdx}
                  pinIdx={pinIdx}
                  onChangeCursorIdx={setCursorIdx}
                  onChangePinIdx={setPinIdx}
                />
              )
            )}
          </section>
        )}

        {/* Worksheet Content 2: Car-Spatial Full Setup Sheet */}
        {worksheetTab === "setup" && refSessionId != null && (
          <section className="card" style={{ padding: "0.95rem" }}>
            <CarSetupBlueprint
              refSessionId={refSessionId}
              compareSessionIds={compareSessionIdsForSetup}
              units={units}
              isLightTheme={isLightTheme}
            />
          </section>
        )}

        {/* Worksheet Content 2B: 4-Corner Shock Velocity Histograms */}
        {worksheetTab === "shocks" && (
          <ShockHistogramPanel
            laps={shockData?.laps ?? []}
            loading={loadingShocks}
            units={units}
            theme={theme}
            fontScale={fontScale}
            highContrast={highContrast}
            onOpenInEngineer={
              onOpenInEngineering
                ? () => onOpenInEngineering(uniqueActiveSessionIds, "designer")
                : undefined
            }
          />
        )}

        {/* Worksheet Content 3: Stint Drop-off, Weather & Lap Table */}
        {worksheetTab === "stint" && overview && (
          <section className="card" style={{ display: "flex", flexDirection: "column", gap: "1rem" }}>
            {overview.aero_telemetry && (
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
                    <Wind size={13} /> Weather, Air Density &amp; Straight-Line Aero ({overview.session.car_name})
                  </span>
                  <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                    {overview.aero_telemetry.aero_stall_detected && (
                      <span className="badge badge-red">High-Speed Splitter Stall Detected</span>
                    )}
                    {overview.aero_telemetry.draft_suspected && (
                      <span className="badge badge-amber">Draft / Tow Suspected on Lap</span>
                    )}
                  </div>
                </div>

                <div className="kpi-strip" style={{ marginBottom: "0.5rem" }}>
                  <div className="kpi-tile">
                    <div className="kpi-label">Air Density</div>
                    <div className="kpi-value num">
                      {overview.aero_telemetry.weather.air_density_kg_m3.toFixed(3)} kg/m³
                    </div>
                    <div className="kpi-sub">
                      {overview.aero_telemetry.weather.density_delta_vs_isa_pct > 0 ? "+" : ""}
                      {overview.aero_telemetry.weather.density_delta_vs_isa_pct.toFixed(1)}% vs ISA
                      {overview.aero_telemetry.weather.air_temp_c != null &&
                        ` • Air ${formatTempC(overview.aero_telemetry.weather.air_temp_c, units, { decimals: 0 })}`}
                    </div>
                  </div>

                  <div className="kpi-tile">
                    <div className="kpi-label">Wind &amp; Barometer</div>
                    <div className="kpi-value num">
                      {convertSpeedMps(overview.aero_telemetry.weather.wind_vel_mps, units)}{" "}
                      {units === "standard" ? "mph" : "km/h"} {overview.aero_telemetry.weather.wind_compass}
                    </div>
                    <div className="kpi-sub">
                      {overview.aero_telemetry.weather.air_pressure_pa != null
                        ? formatBaroPa(overview.aero_telemetry.weather.air_pressure_pa, units)
                        : "Baro —"}
                      {overview.aero_telemetry.weather.relative_humidity_pct != null &&
                        ` • RH ${overview.aero_telemetry.weather.relative_humidity_pct.toFixed(0)}%`}
                    </div>
                  </div>

                  <div className="kpi-tile">
                    <div className="kpi-label">Measured Downforce (C<sub>L</sub>A)</div>
                    <div className="kpi-value num">
                      {overview.aero_telemetry.measured_cl_a_total_m2 != null
                        ? `${overview.aero_telemetry.measured_cl_a_total_m2.toFixed(2)} m²`
                        : "—"}
                    </div>
                    <div className="kpi-sub">
                      {overview.aero_telemetry.measured_aero_bal_pct != null
                        ? `Aero Bal ${overview.aero_telemetry.measured_aero_bal_pct.toFixed(1)}% Front`
                        : "Needs clean straightaways"}
                    </div>
                  </div>

                  <div className="kpi-tile">
                    <div className="kpi-label">Measured Drag (C<sub>D</sub>A) &amp; L/D</div>
                    <div className="kpi-value num">
                      {overview.aero_telemetry.measured_cd_a_m2 != null
                        ? `${overview.aero_telemetry.measured_cd_a_m2.toFixed(3)} m²`
                        : "—"}
                    </div>
                    <div className="kpi-sub">
                      {overview.aero_telemetry.measured_l_over_d != null
                        ? `L/D ${overview.aero_telemetry.measured_l_over_d.toFixed(2)}`
                        : "Full-throttle straight estimate"}
                    </div>
                  </div>
                </div>

                <div style={{ fontSize: "0.8rem", color: "var(--text-muted)" }}>
                  {localizeUnitsText(overview.aero_telemetry.weather.wind_impact_summary, units)}
                </div>
              </div>
            )}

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
                    const isActive = activeLaps.some(
                      (al) => al.session_id === overview.session.id && al.lap_number === l.lap_number
                    );
                    return (
                      <tr
                        key={l.lap_number}
                        className={isActive ? "ibt-lap-row-selected" : undefined}
                        style={{ cursor: "pointer" }}
                        onClick={() => handleToggleLap(overview.session.id, l.lap_number)}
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
                  Stint Lap-by-Lap Pace Drop-Off
                </div>
                <ReaderStintChart points={overview.stint_dropoff} theme={theme} />
              </div>
            )}
          </section>
        )}
      </div>

      {/* Channels Slide-Over Drawer (Hidden behind Channels icon button!) */}
      {overview && (
        <ChannelsDrawer
          open={channelsDrawerOpen}
          onClose={() => setChannelsDrawerOpen(false)}
          catalog={overview.channels_catalog}
          panels={panels}
          chosenChannels={chosenFlatChannels}
          targetPanelIdx={targetPanelIdx}
          refLap={refLapOverlayEntry}
          cursorIdx={cursorIdx}
          units={units}
          onToggleChannel={handleToggleChannelFromDrawer}
          onOpenMathModal={() => setMathModalOpen(true)}
        />
      )}

      {/* Math & Watch Modal */}
      {overview && (
        <MathChannelModal
          open={mathModalOpen}
          onClose={() => setMathModalOpen(false)}
          sessionId={overview.session.id}
          activeLapNumber={refLapNumber}
          carPath={carPath}
          carName={carName}
          carGroup={carGroup}
          carGroupLabel={carGroupLabel}
          mathChannels={mathChannels}
          mathFunctions={mathFunctions}
          rawCatalog={overview.channels_catalog}
          units={units}
          onPlotChannel={handlePlotMathChannel}
          onMathChanged={handleRefreshMathAndWatch}
        />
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

    const all = points.map((p) => p.duration_sec);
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
      grid: { left: 70, right: 16, top: 20, bottom: 26 },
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
          name: "Lap Time",
          type: "line",
          smooth: 0.3,
          smoothMonotone: "x",
          data: points.map((p) => p.duration_sec),
          lineStyle: { color: goldCol, width: 2.5, cap: "round", join: "round" },
          itemStyle: { color: goldCol },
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
