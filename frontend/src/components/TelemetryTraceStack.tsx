import * as echarts from "echarts";
import { Crosshair, Maximize2, Pin, PinOff, RotateCcw } from "lucide-react";
import { memo, useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import type { ThemeId } from "../App";
import type {
  IbtChannelSeries,
  IbtLayoutPanel,
  MultiOverlayResponse,
} from "../types/api";
import { autoPanelTitle } from "../utils/ibtLayouts";
import {
  convertIbtChannelForDisplay,
  formatChannelValue,
  formatLapTime,
  type UnitSystem,
} from "../utils/units";
import { LAP_SLOT_COLORS, LAP_SLOT_COLORS_LIGHT, cleanSetupTitle } from "./TelemetryRunsRail";
import { TrackMapMini } from "./TrackMapMini";

interface TelemetryTraceStackProps {
  overlay: MultiOverlayResponse;
  panels: IbtLayoutPanel[];
  units: UnitSystem;
  theme: ThemeId;
  fontScale?: number;
  highContrast?: boolean;
  showTrackMap: boolean;
  cursorIdx: number | null;
  pinIdx: number | null;
  onChangeCursorIdx: (idx: number | null) => void;
  onChangePinIdx: (idx: number | null) => void;
}

const COMPARE_DASHES: Array<"solid" | "dashed" | "dotted" | [6, 3, 2, 3]> = [
  "solid",
  "dashed",
  "dotted",
  [6, 3, 2, 3],
];

function isDiscreteChannel(name: string, unit: string): boolean {
  const low = name.toLowerCase();
  return (
    unit.trim().toLowerCase() === "flag" ||
    low === "gear" ||
    low === "brakeabsactive" ||
    low === "onpitroad" ||
    low === "playertracksurface" ||
    low === "math_pedaloverlap" ||
    low === "math_coastingflag"
  );
}

export function semanticChannelColor(name: string, fallback: string, isLight: boolean): string {
  const low = name.toLowerCase();
  if (low === "throttle" || low === "throttleraw") return isLight ? "#15803D" : "#22C55E";
  if (low === "brake" || low === "brakeraw") return isLight ? "#DC2626" : "#EF4444";
  if (low === "speed") return isLight ? "#0284C7" : "#38BDF8";
  if (low === "steeringwheelangle") return isLight ? "#D97706" : "#F59E0B";
  if (low === "rpm" || low === "engine0_rpm") return isLight ? "#EA580C" : "#FB923C";
  if (low === "gear") return isLight ? "#7E22CE" : "#A855F7";
  if (low === "clutch" || low === "brakeabsactive") return isLight ? "#BE185D" : "#EC4899";
  if (low.startsWith("lf")) return isLight ? "#0284C7" : "#38BDF8";
  if (low.startsWith("rf")) return isLight ? "#DC2626" : "#F87171";
  if (low.startsWith("lr")) return isLight ? "#059669" : "#34D399";
  if (low.startsWith("rr")) return isLight ? "#D97706" : "#FBBF24";
  if (low.startsWith("cfsr")) return isLight ? "#7E22CE" : "#C084FC";
  return fallback;
}

interface TraceStripSeriesItem {
  name: string;
  unit: string;
  axisKey: string;
  color: string;
  lineType: "solid" | "dashed" | "dotted" | [number, number, number, number];
  width: number;
  step?: "end";
  smooth: number | false;
  values: number[];
}

interface StripSpec {
  id: string;
  title: string;
  unitLabel: string;
  isDeltaStrip?: boolean;
  channels: string[];
  seriesItems: TraceStripSeriesItem[];
  readoutRows: Array<{
    key: string;
    channelName?: string;
    slot?: number;
    label: string;
    color: string;
    unit: string;
    values: number[];
    isRef?: boolean;
    refValues?: number[];
  }>;
}

const TraceStripCanvas = memo(function TraceStripCanvas({
  spec,
  xLabels,
  isLast,
  connectGroup,
  zoomRange,
  pinIdx,
  theme,
  fontScale,
  highContrast,
  xAxisMode,
  onZoomChange,
  onHoverIdx,
  onClickIdx,
}: {
  spec: StripSpec;
  xLabels: string[];
  isLast: boolean;
  connectGroup: string;
  zoomRange: [number, number];
  pinIdx: number | null;
  theme: ThemeId;
  fontScale: number;
  highContrast: boolean;
  xAxisMode: "distance" | "time";
  onZoomChange: (next: [number, number]) => void;
  onHoverIdx: (idx: number | null) => void;
  onClickIdx: (idx: number) => void;
}) {
  const chartRef = useRef<HTMLDivElement | null>(null);
  const instanceRef = useRef<echarts.ECharts | null>(null);
  const pushingZoomRef = useRef<boolean>(false);
  const rafRef = useRef<number | null>(null);
  const onHoverIdxRef = useRef(onHoverIdx);
  const onZoomChangeRef = useRef(onZoomChange);
  const onClickIdxRef = useRef(onClickIdx);
  const xLenRef = useRef(xLabels.length);
  const zoomRangeRef = useRef(zoomRange);
  onHoverIdxRef.current = onHoverIdx;
  onZoomChangeRef.current = onZoomChange;
  onClickIdxRef.current = onClickIdx;
  xLenRef.current = xLabels.length;
  zoomRangeRef.current = zoomRange;

  const isLight = theme === "S4SGoldBlueLight";
  const textCol = isLight
    ? highContrast
      ? "#1E293B"
      : "#475569"
    : highContrast
    ? "#E2E8F0"
    : "#94A3B8";
  const gridCol = isLight
    ? highContrast
      ? "#94A3B8"
      : "#D4DCE8"
    : highContrast
    ? "#475569"
    : "#222938";
  const pointerCol = isLight ? "#0F172A" : "#E2E8F0";
  const fs = (base: number) => Math.round(base * fontScale * 10) / 10;

  useEffect(() => {
    const el = chartRef.current;
    if (!el) return;
    const chart = echarts.init(el);
    chart.group = connectGroup;
    instanceRef.current = chart;

    try {
      echarts.connect(connectGroup);
    } catch {
      // ignore if group already connected
    }

    const onAxisPointer = (evt: unknown) => {
      const payload = evt as { axesInfo?: Array<{ value?: number }> };
      const idx = payload?.axesInfo?.[0]?.value;
      if (typeof idx === "number" && Number.isFinite(idx)) {
        if (rafRef.current != null) cancelAnimationFrame(rafRef.current);
        rafRef.current = requestAnimationFrame(() => {
          onHoverIdxRef.current(idx);
        });
      }
    };

    const onDataZoom = (evt: unknown) => {
      if (pushingZoomRef.current) return;
      const ev = evt as { start?: number; end?: number; batch?: Array<{ start?: number; end?: number }> };
      const src = ev.batch?.[0] ?? ev;
      if (typeof src.start === "number" && typeof src.end === "number") {
        onZoomChangeRef.current([
          Math.max(0, Math.min(99, src.start)),
          Math.max(1, Math.min(100, src.end)),
        ]);
      }
    };

    const zr = chart.getZr();
    const onZrClick = (params: { offsetX: number; offsetY: number }) => {
      const ptInPixel = [params.offsetX, params.offsetY];
      if (!chart.containPixel("grid", ptInPixel)) return;
      const coord = chart.convertFromPixel({ seriesIndex: 0 }, ptInPixel);
      if (Array.isArray(coord) && typeof coord[0] === "number" && Number.isFinite(coord[0])) {
        const idx = Math.max(0, Math.min(xLenRef.current - 1, Math.round(coord[0])));
        onClickIdxRef.current(idx);
      }
    };

    chart.on("updateAxisPointer", onAxisPointer);
    chart.on("datazoom", onDataZoom);
    zr.on("click", onZrClick);

    const resizeObs = new ResizeObserver(() => {
      chart.resize();
    });
    resizeObs.observe(el);

    return () => {
      if (rafRef.current != null) cancelAnimationFrame(rafRef.current);
      resizeObs.disconnect();
      chart.off("updateAxisPointer", onAxisPointer);
      chart.off("datazoom", onDataZoom);
      zr.off("click", onZrClick);
      chart.dispose();
      instanceRef.current = null;
    };
  }, [connectGroup]);

  // Build axis + series options whenever data/theme/units change
  useEffect(() => {
    const chart = instanceRef.current;
    if (!chart) return;

    const axisMap = new Map<string, number>();
    const yAxes: Record<string, unknown>[] = [];
    let hasRightAxis = false;

    for (const s of spec.seriesItems) {
      if (axisMap.has(s.axisKey)) continue;
      const slot = yAxes.length;
      axisMap.set(s.axisKey, slot);

      if (slot === 0) {
        yAxes.push({
          type: "value",
          position: "left",
          scale: true,
          axisLabel: {
            color: textCol,
            fontSize: fs(10),
            margin: 8,
            formatter: (v: number) => {
              if (spec.isDeltaStrip) return `${v > 0 ? "+" : ""}${v.toFixed(2)}s`;
              if (Math.abs(v) >= 1000) return `${Math.round(v)}`;
              if (Math.abs(v) >= 10) return `${Number(v.toFixed(1))}`;
              return `${Number(v.toFixed(2))}`;
            },
          },
          splitNumber: 3,
          splitLine: { lineStyle: { color: gridCol, type: "dashed" } },
        });
      } else if (slot === 1) {
        hasRightAxis = true;
        yAxes.push({
          type: "value",
          position: "right",
          scale: true,
          axisLabel: {
            color: textCol,
            fontSize: fs(10),
            margin: 8,
            formatter: (v: number) => `${Number(v.toFixed(1))}`,
          },
          splitNumber: 3,
          splitLine: { show: false },
        });
      } else {
        yAxes.push({
          type: "value",
          show: false,
          scale: true,
        });
      }
    }

    if (yAxes.length === 0) {
      yAxes.push({ type: "value", scale: true });
    }

    const markLineData: Record<string, unknown>[] = [];
    if (spec.isDeltaStrip) {
      markLineData.push({
        yAxis: 0,
        lineStyle: { color: textCol, type: "dashed", width: 1 },
      });
    }
    if (pinIdx != null && pinIdx >= 0 && pinIdx < xLabels.length) {
      markLineData.push({
        xAxis: pinIdx,
        lineStyle: { color: "#EF4444", type: "solid", width: 1.5 },
      });
    }

    const series = spec.seriesItems.map((s, sIdx) => ({
      name: s.name,
      type: "line",
      yAxisIndex: axisMap.get(s.axisKey) ?? 0,
      showSymbol: false,
      smooth: s.smooth,
      smoothMonotone: s.smooth ? "x" : undefined,
      step: s.step,
      data: s.values,
      lineStyle: {
        width: s.width,
        color: s.color,
        type: s.lineType,
        cap: "round",
        join: "round",
      },
      itemStyle: { color: s.color },
      markLine:
        sIdx === 0 && markLineData.length > 0
          ? {
              silent: true,
              symbol: "none",
              label: { show: false },
              data: markLineData,
            }
          : undefined,
    }));

    const leftGutter = Math.round(74 * fontScale);
    const rightGutter = hasRightAxis ? Math.round(62 * fontScale) : 16;

    const [zStart, zEnd] = zoomRangeRef.current;
    const dataZoom: Record<string, unknown>[] = [
      {
        type: "inside",
        xAxisIndex: 0,
        start: zStart,
        end: zEnd,
        zoomOnMouseWheel: true,
        moveOnMouseMove: false,
      },
    ];
    if (isLast) {
      dataZoom.push({
        type: "slider",
        xAxisIndex: 0,
        start: zStart,
        end: zEnd,
        height: 18,
        bottom: 4,
        borderColor: gridCol,
        textStyle: { color: textCol, fontSize: fs(10) },
      });
    }

    pushingZoomRef.current = true;
    chart.setOption(
      {
        backgroundColor: "transparent",
        animation: false,
        tooltip: {
          trigger: "axis",
          showContent: false,
          axisPointer: {
            type: "line",
            animation: false,
            lineStyle: { color: pointerCol, width: 1, type: "dashed" },
          },
        },
        grid: {
          left: leftGutter,
          right: rightGutter,
          top: 8,
          bottom: isLast ? 48 : 8,
        },
        xAxis: {
          type: "category",
          data: xLabels,
          boundaryGap: false,
          axisLabel: {
            show: isLast,
            color: textCol,
            fontSize: fs(10),
            formatter: (v: string) => {
              const num = Number(v);
              if (!Number.isFinite(num)) return v;
              return xAxisMode === "time" ? `${num.toFixed(1)}s` : `${num.toFixed(0)}%`;
            },
          },
          axisLine: { lineStyle: { color: gridCol } },
          axisTick: { show: isLast },
        },
        yAxis: yAxes,
        dataZoom,
        series,
      },
      true
    );
    requestAnimationFrame(() => {
      pushingZoomRef.current = false;
    });
  }, [spec, xLabels, isLast, pinIdx, theme, fontScale, highContrast, xAxisMode, textCol, gridCol, pointerCol]);

  // Lightweight zoom sync without rebuilding ECharts series/axes
  useEffect(() => {
    const chart = instanceRef.current;
    if (!chart) return;
    pushingZoomRef.current = true;
    chart.dispatchAction({
      type: "dataZoom",
      start: zoomRange[0],
      end: zoomRange[1],
    });
    const raf = requestAnimationFrame(() => {
      pushingZoomRef.current = false;
    });
    return () => cancelAnimationFrame(raf);
  }, [zoomRange]);

  const stripHeightPx = isLast ? 184 : spec.isDeltaStrip ? 128 : 148;

  return (
    <div
      ref={chartRef}
      style={{ width: "100%", height: `${stripHeightPx}px`, cursor: "crosshair" }}
    />
  );
});

export function TelemetryTraceStack({
  overlay,
  panels,
  units,
  theme,
  fontScale = 1,
  highContrast = false,
  showTrackMap,
  cursorIdx,
  pinIdx,
  onChangeCursorIdx,
  onChangePinIdx,
}: TelemetryTraceStackProps) {
  const connectGroup = useId();
  const [xAxisMode, setXAxisMode] = useState<"distance" | "time">("distance");
  const [zoomRange, setZoomRange] = useState<[number, number]>([0, 100]);
  const [selectedCornerNum, setSelectedCornerNum] = useState<number | null>(null);

  const isLight = theme === "S4SGoldBlueLight";
  const slotColors = isLight ? LAP_SLOT_COLORS_LIGHT : LAP_SLOT_COLORS;
  const fallbackPalette = slotColors;

  const refLap = overlay.laps[overlay.ref_index] ?? overlay.laps[0];
  const isMultiLap = overlay.laps.length > 1;
  const totalPts = overlay.lap_dist_pct.length;

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        onChangePinIdx(null);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [onChangePinIdx]);

  const xLabels = useMemo(() => {
    if (xAxisMode === "time" && refLap?.elapsed_sec?.length === totalPts) {
      return refLap.elapsed_sec.map((v) => v.toFixed(3));
    }
    return overlay.lap_dist_pct.map((v) => v.toFixed(2));
  }, [xAxisMode, refLap, overlay.lap_dist_pct, totalPts]);

  // Build clean StripSpecs for Time Delta (if 2+ laps) + each panel
  const stripSpecs = useMemo<StripSpec[]>(() => {
    const specs: StripSpec[] = [];

    if (isMultiLap && refLap) {
      const compareLaps = overlay.laps.filter((_, i) => i !== overlay.ref_index);
      specs.push({
        id: "__time_delta__",
        title: "Time Delta vs Reference",
        unitLabel: "s (− = faster)",
        isDeltaStrip: true,
        channels: ["TimeDelta"],
        seriesItems: compareLaps.map((lp) => {
          const col = slotColors[lp.slot % slotColors.length];
          return {
            name: `${cleanSetupTitle(lp.setup_name, lp.file_name)} L${lp.lap_number}`,
            unit: "s",
            axisKey: "s",
            color: col,
            lineType: "solid",
            width: 2.2,
            smooth: 0.25,
            values: lp.time_delta_sec,
          };
        }),
        readoutRows: compareLaps.map((lp) => ({
          key: `dt-${lp.session_id}-${lp.lap_number}`,
          label: `L${lp.lap_number} (${cleanSetupTitle(lp.setup_name, lp.file_name).slice(0, 18)})`,
          color: slotColors[lp.slot % slotColors.length],
          unit: "s",
          values: lp.time_delta_sec,
        })),
      });
    }

    panels.forEach((panel, pIdx) => {
      const availableChannels = panel.channels.filter((ch) =>
        overlay.laps.some((lp) => Boolean(lp.channels[ch]))
      );
      if (availableChannels.length === 0) return;

      const isSingleChMultiLap = isMultiLap && availableChannels.length === 1;
      const seriesItems: TraceStripSeriesItem[] = [];
      const readoutRows: StripSpec["readoutRows"] = [];
      const unitsSeen: string[] = [];

      if (!isMultiLap && refLap) {
        availableChannels.forEach((ch, cIdx) => {
          const rawSeries: IbtChannelSeries | undefined = refLap.channels[ch];
          if (!rawSeries) return;
          const disp = convertIbtChannelForDisplay(ch, rawSeries.unit, rawSeries.values, units);
          if (disp.unit && !unitsSeen.includes(disp.unit)) unitsSeen.push(disp.unit);
          const col = semanticChannelColor(
            ch,
            fallbackPalette[(pIdx + cIdx) % fallbackPalette.length],
            isLight
          );
          const discrete = isDiscreteChannel(ch, disp.unit);
          seriesItems.push({
            name: ch,
            unit: disp.unit,
            axisKey: disp.unit || "__unitless__",
            color: col,
            lineType: "solid",
            width: 2,
            step: discrete ? "end" : undefined,
            smooth: discrete ? false : 0.3,
            values: disp.values,
          });
          readoutRows.push({
            key: ch,
            label: ch,
            color: col,
            unit: disp.unit,
            values: disp.values,
          });
        });
      } else {
        // Multi-lap overlay (2..4 laps)
        availableChannels.forEach((ch, cIdx) => {
          const refRaw = refLap?.channels[ch];
          const refDisp = refRaw
            ? convertIbtChannelForDisplay(ch, refRaw.unit, refRaw.values, units)
            : null;
          if (refDisp?.unit && !unitsSeen.includes(refDisp.unit)) unitsSeen.push(refDisp.unit);

          overlay.laps.forEach((lp) => {
            const raw = lp.channels[ch];
            if (!raw) return;
            const disp = convertIbtChannelForDisplay(ch, raw.unit, raw.values, units);
            if (disp.unit && !unitsSeen.includes(disp.unit)) unitsSeen.push(disp.unit);
            const discrete = isDiscreteChannel(ch, disp.unit);

            const col = isSingleChMultiLap
              ? slotColors[lp.slot % slotColors.length]
              : semanticChannelColor(
                  ch,
                  fallbackPalette[(pIdx + cIdx) % fallbackPalette.length],
                  isLight
                );
            const lineType = isSingleChMultiLap
              ? "solid"
              : COMPARE_DASHES[lp.slot % COMPARE_DASHES.length];

            seriesItems.push({
              name: `${ch} • L${lp.lap_number}`,
              unit: disp.unit,
              axisKey: disp.unit || "__unitless__",
              color: col,
              lineType,
              width: lp.is_reference ? 2.2 : 1.8,
              step: discrete ? "end" : undefined,
              smooth: discrete ? false : 0.3,
              values: disp.values,
            });

            if (isSingleChMultiLap || lp.is_reference) {
              readoutRows.push({
                key: `${ch}-${lp.session_id}-${lp.lap_number}-${lp.slot}`,
                channelName: ch,
                slot: lp.slot,
                label: isSingleChMultiLap ? `L${lp.lap_number}` : `${ch} (Ref)`,
                color: isSingleChMultiLap ? slotColors[lp.slot % slotColors.length] : col,
                unit: disp.unit,
                values: disp.values,
                isRef: lp.is_reference,
                refValues: !lp.is_reference && refDisp ? refDisp.values : undefined,
              });
            }
          });
        });
      }

      const title =
        panel.title?.trim() || autoPanelTitle({ ...panel, channels: availableChannels });
      specs.push({
        id: panel.id,
        title,
        unitLabel: unitsSeen.join(" / "),
        channels: availableChannels,
        seriesItems,
        readoutRows,
      });
    });

    return specs;
  }, [overlay, panels, units, isLight, isMultiLap, refLap, slotColors, fallbackPalette]);

  const handleCornerSelect = useCallback(
    (cornerNum: number | null, startPct?: number, endPct?: number) => {
      if (cornerNum == null || selectedCornerNum === cornerNum) {
        setSelectedCornerNum(null);
        setZoomRange([0, 100]);
        return;
      }
      setSelectedCornerNum(cornerNum);
      if (startPct != null && endPct != null) {
        const s = Math.max(0, startPct - 2.5);
        const e = Math.min(100, endPct + 2.5);
        setZoomRange([s, e]);
      }
    },
    [selectedCornerNum]
  );

  const handleZoomChange = useCallback((next: [number, number]) => {
    setZoomRange((prev) =>
      Math.abs(prev[0] - next[0]) < 0.05 && Math.abs(prev[1] - next[1]) < 0.05 ? prev : next
    );
  }, []);

  const handleClickIdx = useCallback(
    (idx: number) => {
      if (pinIdx != null && Math.abs(pinIdx - idx) <= 2) {
        onChangePinIdx(null);
      } else {
        onChangePinIdx(idx);
      }
    },
    [pinIdx, onChangePinIdx]
  );

  const activeIdx = cursorIdx ?? pinIdx ?? (totalPts > 0 ? Math.floor(totalPts * 0.15) : null);

  // Pin -> Cursor delta ruler readout
  const rulerSummary = useMemo(() => {
    if (pinIdx == null || cursorIdx == null || !refLap || totalPts === 0) return null;
    const i0 = Math.max(0, Math.min(totalPts - 1, pinIdx));
    const i1 = Math.max(0, Math.min(totalPts - 1, cursorIdx));
    const pctDelta = overlay.lap_dist_pct[i1] - overlay.lap_dist_pct[i0];
    const distDeltaM = overlay.lap_dist_m
      ? overlay.lap_dist_m[i1] - overlay.lap_dist_m[i0]
      : null;
    const timeDelta =
      refLap.elapsed_sec?.length === totalPts
        ? refLap.elapsed_sec[i1] - refLap.elapsed_sec[i0]
        : null;
    let speedDeltaDisp: string | null = null;
    const spdSeries = refLap.channels["Speed"];
    if (spdSeries) {
      const disp = convertIbtChannelForDisplay(
        "Speed",
        spdSeries.unit,
        [spdSeries.values[i0], spdSeries.values[i1]],
        units
      );
      const dv = disp.values[1] - disp.values[0];
      speedDeltaDisp = `${dv >= 0 ? "+" : ""}${dv.toFixed(1)} ${disp.unit}`;
    }
    return {
      pctDelta,
      distDeltaText:
        distDeltaM != null
          ? units === "standard"
            ? `${distDeltaM >= 0 ? "+" : ""}${Math.round(distDeltaM * 3.28084)} ft`
            : `${distDeltaM >= 0 ? "+" : ""}${Math.round(distDeltaM)} m`
          : `${pctDelta >= 0 ? "+" : ""}${pctDelta.toFixed(1)}%`,
      timeDelta,
      speedDeltaDisp,
    };
  }, [pinIdx, cursorIdx, refLap, totalPts, overlay.lap_dist_pct, overlay.lap_dist_m, units]);

  // Zoomed-window channel stats (Min / Avg / Max + Δ vs Ref)
  const zoomedStats = useMemo(() => {
    if (!totalPts || !refLap) return [];
    const startIdx = Math.max(0, Math.min(totalPts - 1, Math.floor((zoomRange[0] / 100) * (totalPts - 1))));
    const endIdx = Math.max(startIdx, Math.min(totalPts - 1, Math.ceil((zoomRange[1] / 100) * (totalPts - 1))));

    const plottedChannels: string[] = [];
    for (const p of panels) {
      for (const ch of p.channels) {
        if (!plottedChannels.includes(ch) && overlay.laps.some((lp) => Boolean(lp.channels[ch]))) {
          plottedChannels.push(ch);
        }
      }
    }

    return plottedChannels.map((ch) => {
      const perLap = overlay.laps.map((lp) => {
        const s = lp.channels[ch];
        if (!s) return null;
        const disp = convertIbtChannelForDisplay(ch, s.unit, s.values.slice(startIdx, endIdx + 1), units);
        const vals = disp.values;
        if (!vals.length) return null;
        let min = Infinity;
        let max = -Infinity;
        let sum = 0;
        for (const v of vals) {
          if (v < min) min = v;
          if (v > max) max = v;
          sum += v;
        }
        return {
          slot: lp.slot,
          lap_number: lp.lap_number,
          is_reference: lp.is_reference,
          unit: disp.unit,
          min,
          avg: sum / vals.length,
          max,
        };
      });
      return { channel: ch, perLap };
    });
  }, [totalPts, refLap, zoomRange, panels, overlay.laps, units]);

  const zoomedMinMaxMap = useMemo(() => {
    const map = new Map<string, { min: number; max: number; unit: string }>();
    for (const item of zoomedStats) {
      for (const lpStat of item.perLap) {
        if (!lpStat) continue;
        map.set(`${item.channel}::${lpStat.slot}`, {
          min: lpStat.min,
          max: lpStat.max,
          unit: lpStat.unit,
        });
      }
    }
    return map;
  }, [zoomedStats]);

  const isZoomed = zoomRange[0] > 0.2 || zoomRange[1] < 99.8;

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: "0.7rem" }}>
      {/* Live Crosshair HUD + Corner Zoom Pills + Track Map Dock */}
      <div className="wb-hud-wrap">
        <div className="wb-hud-main">
          <div className="wb-hud-bar">
            <div className="wb-hud-pos num">
              <Crosshair size={13} style={{ color: "var(--accent-primary)" }} />
              {activeIdx != null && totalPts > 0 ? (
                <>
                  <span>Lap {overlay.lap_dist_pct[activeIdx]?.toFixed(2)}%</span>
                  {overlay.lap_dist_m && (
                    <span className="wb-hud-muted">
                      {units === "standard"
                        ? `${Math.round(overlay.lap_dist_m[activeIdx] * 3.28084)} ft`
                        : `${Math.round(overlay.lap_dist_m[activeIdx])} m`}
                    </span>
                  )}
                  {refLap?.elapsed_sec?.[activeIdx] != null && (
                    <span className="wb-hud-muted">{formatLapTime(refLap.elapsed_sec[activeIdx])}</span>
                  )}
                </>
              ) : (
                <span>Hover any graph to inspect traces • Click to drop delta Pin</span>
              )}
            </div>

            {rulerSummary ? (
              <div className="wb-ruler-pill num">
                <Pin size={12} style={{ color: "#EF4444" }} />
                <span>
                  Pin → Cursor: <strong>{rulerSummary.distDeltaText}</strong>
                  {rulerSummary.timeDelta != null &&
                    ` • ${rulerSummary.timeDelta >= 0 ? "+" : ""}${rulerSummary.timeDelta.toFixed(3)}s`}
                  {rulerSummary.speedDeltaDisp && ` • ${rulerSummary.speedDeltaDisp}`}
                </span>
                <button
                  type="button"
                  className="ibt-icon-btn"
                  title="Clear pinned ruler (Esc)"
                  onClick={() => onChangePinIdx(null)}
                >
                  <PinOff size={12} />
                </button>
              </div>
            ) : (
              <span className="wb-hud-hint">Click any trace to drop a Δ ruler pin</span>
            )}

            <div className="wb-hud-controls">
              <div className="wb-seg-group" role="group" aria-label="Horizontal axis mode">
                <button
                  type="button"
                  className={`wb-seg-btn ${xAxisMode === "distance" ? "active" : ""}`}
                  onClick={() => setXAxisMode("distance")}
                >
                  Distance %
                </button>
                <button
                  type="button"
                  className={`wb-seg-btn ${xAxisMode === "time" ? "active" : ""}`}
                  onClick={() => setXAxisMode("time")}
                >
                  Time (s)
                </button>
              </div>

              {isZoomed && (
                <button
                  type="button"
                  className="btn btn-sm"
                  style={{ fontSize: "0.72rem", padding: "3px 8px", minHeight: "26px" }}
                  onClick={() => {
                    setSelectedCornerNum(null);
                    setZoomRange([0, 100]);
                  }}
                >
                  <RotateCcw size={11} /> Reset Zoom
                </button>
              )}
            </div>
          </div>

          {/* Corner Quick-Zoom Pills */}
          {overlay.corners.length > 0 && (
            <div className="wb-corner-pills">
              <button
                type="button"
                className={`wb-corner-pill ${selectedCornerNum == null && !isZoomed ? "active" : ""}`}
                onClick={() => handleCornerSelect(null)}
              >
                <Maximize2 size={10} /> Full Lap
              </button>
              {overlay.corners.map((c) => (
                <button
                  key={c.corner_number}
                  type="button"
                  className={`wb-corner-pill ${selectedCornerNum === c.corner_number ? "active" : ""}`}
                  title={c.label}
                  onClick={() => handleCornerSelect(c.corner_number, c.start_pct, c.end_pct)}
                >
                  {c.short_label}
                </button>
              ))}
            </div>
          )}
        </div>

        {showTrackMap && overlay.track_map && (
          <TrackMapMini
            trackMap={overlay.track_map}
            distPct={overlay.lap_dist_pct}
            cursorIdx={cursorIdx}
            pinIdx={pinIdx}
            selectedCornerNum={selectedCornerNum}
            onHoverIdx={onChangeCursorIdx}
            onSelectIdx={handleClickIdx}
            onSelectCorner={handleCornerSelect}
          />
        )}
      </div>

      {/* Synchronized Strip Stack */}
      <div className="wb-strip-stack">
        {stripSpecs.map((spec, idx) => (
          <div key={spec.id} className="wb-strip-card">
            <div className="wb-strip-head">
              <div className="wb-strip-title-wrap">
                <span className="wb-strip-title">{spec.title}</span>
                {spec.unitLabel && <span className="wb-strip-unit">{spec.unitLabel}</span>}
              </div>

              <div className="wb-strip-readouts num">
                {spec.readoutRows.map((row) => {
                  const val = activeIdx != null ? row.values[activeIdx] : null;
                  const hasVal = val != null && Number.isFinite(val);
                  const formatted = hasVal
                    ? spec.isDeltaStrip
                      ? `${val > 0 ? "+" : ""}${val.toFixed(3)}s`
                      : formatChannelValue(val, row.unit)
                    : null;
                  const refVal = activeIdx != null ? row.refValues?.[activeIdx] : undefined;
                  const delta =
                    hasVal && refVal != null && Number.isFinite(refVal) ? val - refVal : null;
                  const stats =
                    !spec.isDeltaStrip && row.channelName != null && row.slot != null
                      ? zoomedMinMaxMap.get(`${row.channelName}::${row.slot}`)
                      : undefined;
                  if (!hasVal && !stats) return null;
                  return (
                    <span key={row.key} className="wb-readout-pill">
                      <span className="wb-readout-dot" style={{ background: row.color }} />
                      <span className="wb-readout-name">{row.label}:</span>
                      {formatted != null && <strong className="wb-readout-val">{formatted}</strong>}
                      {delta != null && (
                        <span className="wb-readout-delta">
                          ({delta > 0 ? "+" : ""}
                          {delta.toFixed(row.unit === "in" ? 3 : 2)})
                        </span>
                      )}
                      {stats && (
                        <span
                          className="wb-readout-minmax"
                          title={isZoomed ? "Zoomed window Min / Max" : "Full lap Min / Max"}
                        >
                          Min {formatChannelValue(stats.min, stats.unit)} · Max{" "}
                          {formatChannelValue(stats.max, stats.unit)}
                        </span>
                      )}
                    </span>
                  );
                })}
              </div>
            </div>

            <TraceStripCanvas
              spec={spec}
              xLabels={xLabels}
              isLast={idx === stripSpecs.length - 1}
              connectGroup={connectGroup}
              zoomRange={zoomRange}
              pinIdx={pinIdx}
              theme={theme}
              fontScale={fontScale}
              highContrast={highContrast}
              xAxisMode={xAxisMode}
              onZoomChange={handleZoomChange}
              onHoverIdx={onChangeCursorIdx}
              onClickIdx={handleClickIdx}
            />
          </div>
        ))}
      </div>

      {/* Zoomed-Window Channel Report */}
      {zoomedStats.length > 0 && (
        <details className="eng-details" open={isZoomed}>
          <summary className="eng-summary">
            Channel Statistics ({isZoomed ? `Zoomed ${zoomRange[0].toFixed(0)}%–${zoomRange[1].toFixed(0)}%` : "Full Lap"})
          </summary>
          <div className="eng-details-body" style={{ paddingTop: "0.5rem" }}>
            <div className="table-wrapper">
              <table className="data-table">
                <thead>
                  <tr>
                    <th scope="col">Channel</th>
                    {overlay.laps.map((lp) => (
                      <th key={`${lp.session_id}-${lp.lap_number}-${lp.slot}`} scope="col">
                        <span style={{ display: "inline-flex", alignItems: "center", gap: "5px" }}>
                          <span
                            className="wb-readout-dot"
                            style={{ background: slotColors[lp.slot % slotColors.length] }}
                          />
                          L{lp.lap_number} {lp.is_reference ? "(Ref)" : ""} Min / Avg / Max
                        </span>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {zoomedStats.map((row) => (
                    <tr key={row.channel}>
                      <th scope="row" className="mono">
                        {row.channel}
                      </th>
                      {row.perLap.map((cell, cIdx) => (
                        <td key={cIdx} className="num">
                          {cell
                            ? `${formatChannelValue(cell.min, "")} / ${formatChannelValue(
                                cell.avg,
                                ""
                              )} / ${formatChannelValue(cell.max, cell.unit)}`
                            : "—"}
                        </td>
                      ))}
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
