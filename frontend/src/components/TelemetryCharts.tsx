import * as echarts from "echarts";
import { ZoomOut } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { ThemeId } from "../App";
import type { CornerImpactItem, SimulateResponse } from "../types/api";
import {
  convertLengthMm,
  convertSpeedMps,
  formatSpeedKph,
  localizeUnitsText,
  type UnitSystem,
} from "../utils/units";

interface TelemetryChartsProps {
  simData: SimulateResponse;
  selectedCorner: CornerImpactItem | null;
  onClearCorner: () => void;
  hasChanges: boolean;
  theme?: ThemeId;
  units: UnitSystem;
  fontScale?: number;
  highContrast?: boolean;
}

function getChartTheme(theme: ThemeId = "S4SGoldBlue", highContrast = false) {
  if (theme === "S4SGoldBlueLight") {
    return {
      accentPrimary: "#D48E0C",
      accentPrimarySoft: "rgba(212, 142, 12, 0.16)",
      accentSecondary: "#195FD7",
      tooltipBg: "#FFFFFF",
      border: highContrast ? "#5E708C" : "#D4DCE8",
      axisLine: highContrast ? "#5E708C" : "#B8C4D8",
      splitLine: highContrast ? "#C5D0E0" : "#E4E9F2",
      textPrimary: highContrast ? "#070B12" : "#101622",
      textMuted: highContrast ? "#2B364A" : "#5F6C80",
      statusGreen: "#12963C",
      statusAmber: "#D77D0F",
      statusRed: "#D72D2D",
      statusPurple: "#8232CD",
      cornerBand: "rgba(95, 108, 128, 0.08)",
      cornerBandSelected: "rgba(212, 142, 12, 0.16)",
      cornerLabelSelected: highContrast ? "#744A00" : "#9A6406",
      speedLine: highContrast ? "#2B364A" : "#5F6C80",
      speedArea: "rgba(95, 108, 128, 0.10)",
    };
  }
  if (theme === "StealthDark") {
    return {
      accentPrimary: "#FFFFFF",
      accentPrimarySoft: "rgba(255, 255, 255, 0.14)",
      accentSecondary: "#6E788A",
      tooltipBg: "#191C24",
      border: highContrast ? "#6F7890" : "#20232D",
      axisLine: highContrast ? "#6F7890" : "#2E3342",
      splitLine: highContrast ? "#343B4D" : "#20232D",
      textPrimary: "#FFFFFF",
      textMuted: highContrast ? "#D2D8E2" : "#828A96",
      statusGreen: "#4BE16E",
      statusAmber: "#FFA532",
      statusRed: "#FF4B4B",
      statusPurple: "#B978FF",
      cornerBand: "rgba(130, 138, 150, 0.07)",
      cornerBandSelected: "rgba(255, 255, 255, 0.14)",
      cornerLabelSelected: "#FFFFFF",
      speedLine: highContrast ? "#D2D8E2" : "#828A96",
      speedArea: "rgba(130, 138, 150, 0.12)",
    };
  }
  return {
    accentPrimary: "#FFD440",
    accentPrimarySoft: "rgba(255, 212, 64, 0.14)",
    accentSecondary: "#2D73DC",
    tooltipBg: "#1A1E28",
    border: highContrast ? "#6B7B9C" : "#202632",
    axisLine: highContrast ? "#6B7B9C" : "#2C3444",
    splitLine: highContrast ? "#323B50" : "#202632",
    textPrimary: highContrast ? "#FFFFFF" : "#ECF0F6",
    textMuted: highContrast ? "#CED6E4" : "#8B93A3",
    statusGreen: "#4BE16E",
    statusAmber: "#FFA532",
    statusRed: "#FF4B4B",
    statusPurple: "#B978FF",
    cornerBand: "rgba(139, 147, 163, 0.06)",
    cornerBandSelected: "rgba(255, 212, 64, 0.16)",
    cornerLabelSelected: "#FFD440",
    speedLine: highContrast ? "#CED6E4" : "#8B93A3",
    speedArea: "rgba(139, 147, 163, 0.12)",
  };
}

type ChartMode = "delta" | "overlay";
type RhMode = "rear" | "front" | "all";

function useSyncedChart(option: echarts.EChartsOption, groupId: string) {
  const containerRef = useRef<HTMLDivElement>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const instance = echarts.init(el, undefined, { renderer: "canvas" });
    instance.group = groupId;
    echarts.connect(groupId);
    chartRef.current = instance;

    const ro = new ResizeObserver(() => {
      instance.resize();
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      instance.dispose();
      chartRef.current = null;
    };
  }, [groupId]);

  useEffect(() => {
    chartRef.current?.setOption(option, { notMerge: true });
  }, [option]);

  return containerRef;
}

function diffSeries(simArr: number[], baseArr: number[], units: UnitSystem): number[] {
  return simArr.map((v, i) => convertLengthMm(v - (baseArr[i] ?? 0), units));
}

function convertSeries(arr: number[], units: UnitSystem): number[] {
  return arr.map((v) => convertLengthMm(v, units));
}

export function TelemetryCharts({
  simData,
  selectedCorner,
  onClearCorner,
  hasChanges,
  theme = "S4SGoldBlue",
  units,
  fontScale = 1,
  highContrast = false,
}: TelemetryChartsProps) {
  const lengthUnit = units === "standard" ? "in" : "mm";
  const speedUnit = units === "standard" ? "mph" : "km/h";
  const c = getChartTheme(theme, highContrast);
  const fs = (base: number) => Math.round(base * fontScale * 10) / 10;
  const padScale = Math.max(1, fontScale);
  const [chartMode, setChartMode] = useState<ChartMode>(hasChanges ? "delta" : "overlay");
  const [userPickedMode, setUserPickedMode] = useState(false);
  const [rhMode, setRhMode] = useState<RhMode>("rear");

  useEffect(() => {
    if (!hasChanges) {
      setChartMode("overlay");
      setUserPickedMode(false);
    } else if (!userPickedMode) {
      setChartMode("delta");
    }
  }, [hasChanges, userPickedMode]);

  const { traces, corners } = simData;
  const distLabels = traces.lap_dist_pct.map((p) => `${(p * 100).toFixed(1)}%`);

  const zoomStart = selectedCorner ? selectedCorner.zoom_start_pct : 0;
  const zoomEnd = selectedCorner ? selectedCorner.zoom_end_pct : 100;

  // Build labeled corner markArea bands for Chart 3 & active corner highlight across charts
  const cornerMarkAreaData = corners.map((corner) => {
    const isSel = selectedCorner?.corner_number === corner.corner_number;
    return [
      {
        name: corner.short_label,
        xAxis: `${corner.start_pct.toFixed(1)}%`,
        itemStyle: {
          color: isSel ? c.cornerBandSelected : c.cornerBand,
        },
        label: {
          show: true,
          position: "insideTop",
          color: isSel ? c.cornerLabelSelected : c.textMuted,
          fontSize: fs(10),
        },
      },
      {
        xAxis: `${corner.end_pct.toFixed(1)}%`,
      },
    ];
  });

  // Chart 1: Ride Heights (Delta vs Overlay)
  const rhSeries: echarts.SeriesOption[] = [];
  if (chartMode === "delta") {
    if (rhMode === "rear" || rhMode === "all") {
      rhSeries.push(
        {
          name: "Δ LR Ride Height",
          type: "line",
          showSymbol: false,
          smooth: 0.32,
          smoothMonotone: "x",
          data: diffSeries(traces.lr_rh_sim_mm, traces.lr_rh_base_mm, units),
          lineStyle: { color: c.accentPrimary, width: 2.2, cap: "round", join: "round" },
          areaStyle: { color: c.accentPrimarySoft },
        },
        {
          name: "Δ RR Ride Height",
          type: "line",
          showSymbol: false,
          smooth: 0.32,
          smoothMonotone: "x",
          data: diffSeries(traces.rr_rh_sim_mm, traces.rr_rh_base_mm, units),
          lineStyle: { color: c.statusAmber, width: 2.2, cap: "round", join: "round" },
          markLine: {
            silent: true,
            symbol: "none",
            label: { color: c.textMuted, formatter: `No Change (0 ${lengthUnit})`, position: "insideEndTop" },
            lineStyle: { color: c.textMuted, type: "dashed", width: 1.2 },
            data: [{ yAxis: 0 }],
          },
        }
      );
    }
    if (rhMode === "front" || rhMode === "all") {
      rhSeries.push(
        {
          name: "Δ Front Splitter",
          type: "line",
          showSymbol: false,
          smooth: 0.32,
          smoothMonotone: "x",
          data: diffSeries(traces.cfsr_rh_sim_mm, traces.cfsr_rh_base_mm, units),
          lineStyle: { color: c.accentSecondary, width: 2.2, cap: "round", join: "round" },
          areaStyle: { color: "rgba(45, 115, 220, 0.14)" },
        },
        {
          name: "Δ LF Ride Height",
          type: "line",
          showSymbol: false,
          smooth: 0.32,
          smoothMonotone: "x",
          data: diffSeries(traces.lf_rh_sim_mm, traces.lf_rh_base_mm, units),
          lineStyle: { color: c.statusGreen, width: 1.6, cap: "round", join: "round" },
        }
      );
    }
  } else {
    if (rhMode === "rear" || rhMode === "all") {
      rhSeries.push(
        {
          name: "LR Base",
          type: "line",
          showSymbol: false,
          smooth: 0.32,
          smoothMonotone: "x",
          data: convertSeries(traces.lr_rh_base_mm, units),
          lineStyle: { color: c.accentSecondary, width: 1.5, type: "dashed", cap: "round", join: "round" },
        },
        {
          name: "LR Sim",
          type: "line",
          showSymbol: false,
          smooth: 0.32,
          smoothMonotone: "x",
          data: convertSeries(traces.lr_rh_sim_mm, units),
          lineStyle: { color: c.accentPrimary, width: 2.2, cap: "round", join: "round" },
        },
        {
          name: "RR Base",
          type: "line",
          showSymbol: false,
          smooth: 0.32,
          smoothMonotone: "x",
          data: convertSeries(traces.rr_rh_base_mm, units),
          lineStyle: { color: c.statusPurple, width: 1.5, type: "dashed", cap: "round", join: "round" },
        },
        {
          name: "RR Sim",
          type: "line",
          showSymbol: false,
          smooth: 0.32,
          smoothMonotone: "x",
          data: convertSeries(traces.rr_rh_sim_mm, units),
          lineStyle: { color: c.statusAmber, width: 2.2, cap: "round", join: "round" },
          markLine: {
            silent: true,
            symbol: "none",
            label: { color: c.statusRed, formatter: `Floor 0 ${lengthUnit}`, position: "insideEndTop" },
            lineStyle: { color: c.statusRed, type: "dashed", width: 1.2 },
            data: [{ yAxis: 0 }],
          },
        }
      );
    }
    if (rhMode === "front" || rhMode === "all") {
      rhSeries.push(
        {
          name: "Splitter Base",
          type: "line",
          showSymbol: false,
          smooth: 0.32,
          smoothMonotone: "x",
          data: convertSeries(traces.cfsr_rh_base_mm, units),
          lineStyle: { color: c.accentSecondary, width: 1.6, type: "dashed", cap: "round", join: "round" },
        },
        {
          name: "Splitter Sim",
          type: "line",
          showSymbol: false,
          smooth: 0.32,
          smoothMonotone: "x",
          data: convertSeries(traces.cfsr_rh_sim_mm, units),
          lineStyle: { color: c.accentPrimary, width: 2.4, cap: "round", join: "round" },
          markLine: {
            silent: true,
            symbol: "none",
            label: {
              color: c.statusAmber,
              formatter: units === "standard" ? "Splitter Stall 0.079 in" : "Splitter Stall 2 mm",
              position: "insideEndTop",
            },
            lineStyle: { color: c.statusAmber, type: "dashed", width: 1.1 },
            data: [{ yAxis: convertLengthMm(2, units) }],
          },
        },
        {
          name: "LF Sim",
          type: "line",
          showSymbol: false,
          smooth: 0.32,
          smoothMonotone: "x",
          data: convertSeries(traces.lf_rh_sim_mm, units),
          lineStyle: { color: c.statusGreen, width: 1.5, cap: "round", join: "round" },
        },
        {
          name: "RF Sim",
          type: "line",
          showSymbol: false,
          smooth: 0.32,
          smoothMonotone: "x",
          data: convertSeries(traces.rf_rh_sim_mm, units),
          lineStyle: { color: c.statusPurple, width: 1.5, cap: "round", join: "round" },
        }
      );
    }
  }

  const baseGrid = {
    left: Math.round(56 * padScale),
    right: Math.round(24 * padScale),
    top: Math.round(34 * padScale),
    bottom: Math.round(26 * padScale),
  };

  const rhOption: echarts.EChartsOption = {
    backgroundColor: "transparent",
    animation: false,
    tooltip: {
      trigger: "axis",
      backgroundColor: c.tooltipBg,
      borderColor: c.border,
      textStyle: { color: c.textPrimary, fontSize: fs(12) },
    },
    legend: {
      top: 4,
      textStyle: { color: c.textMuted, fontSize: fs(11) },
    },
    grid: baseGrid,
    dataZoom: [{ type: "inside", start: zoomStart, end: zoomEnd }],
    xAxis: {
      type: "category",
      data: distLabels,
      axisLine: { lineStyle: { color: c.axisLine } },
      axisLabel: { color: c.textMuted, fontSize: fs(10) },
    },
    yAxis: {
      type: "value",
      name: chartMode === "delta" ? `Δ ${lengthUnit} (+Higher)` : lengthUnit,
      nameTextStyle: { color: c.textMuted, fontSize: fs(11) },
      splitLine: { lineStyle: { color: c.splitLine } },
      axisLabel: { color: c.textMuted, fontSize: fs(10) },
    },
    series: rhSeries,
  };

  // Chart 2: Mechanical Balance (Delta vs Overlay)
  const balSeries: echarts.SeriesOption[] =
    chartMode === "delta"
      ? [
          {
            name: "Balance Shift Δ (+Understeer / −Oversteer)",
            type: "line",
            showSymbol: false,
            smooth: 0.32,
            smoothMonotone: "x",
            data: traces.d_us_deg,
            lineStyle: { color: c.accentPrimary, width: 2.3, cap: "round", join: "round" },
            areaStyle: { color: c.accentPrimarySoft },
            markLine: {
              silent: true,
              symbol: "none",
              label: { color: c.textMuted, formatter: "Unchanged (0°)", position: "insideEndTop" },
              lineStyle: { color: c.textMuted, type: "dashed", width: 1.2 },
              data: [{ yAxis: 0 }],
            },
          },
        ]
      : [
          {
            name: "Balance Base",
            type: "line",
            showSymbol: false,
            smooth: 0.32,
            smoothMonotone: "x",
            data: traces.us_base_deg,
            lineStyle: { color: c.accentSecondary, width: 1.6, type: "dashed", cap: "round", join: "round" },
          },
          {
            name: "Balance Sim",
            type: "line",
            showSymbol: false,
            smooth: 0.32,
            smoothMonotone: "x",
            data: traces.us_sim_deg,
            lineStyle: { color: c.accentPrimary, width: 2.2, cap: "round", join: "round" },
            markLine: {
              silent: true,
              symbol: "none",
              label: { color: c.textMuted, formatter: "Neutral 0°", position: "insideEndTop" },
              lineStyle: { color: c.textMuted, type: "dotted", width: 1 },
              data: [{ yAxis: 0 }],
            },
          },
        ];

  const balOption: echarts.EChartsOption = {
    backgroundColor: "transparent",
    animation: false,
    tooltip: {
      trigger: "axis",
      backgroundColor: c.tooltipBg,
      borderColor: c.border,
      textStyle: { color: c.textPrimary, fontSize: fs(12) },
    },
    legend: {
      top: 4,
      textStyle: { color: c.textMuted, fontSize: fs(11) },
    },
    grid: baseGrid,
    dataZoom: [{ type: "inside", start: zoomStart, end: zoomEnd }],
    xAxis: {
      type: "category",
      data: distLabels,
      axisLine: { lineStyle: { color: c.axisLine } },
      axisLabel: { color: c.textMuted, fontSize: fs(10) },
    },
    yAxis: {
      type: "value",
      name: chartMode === "delta" ? "Δ° (+US / −OS)" : "+US / −OS (°)",
      nameTextStyle: { color: c.textMuted, fontSize: fs(11) },
      splitLine: { lineStyle: { color: c.splitLine } },
      axisLabel: { color: c.textMuted, fontSize: fs(10) },
    },
    series: balSeries,
  };

  // Chart 3: Speed & Rake with Corner Map bands
  const speedData = traces.speed_mps.map((v) => convertSpeedMps(v, units));
  const speedRakeSeries: echarts.SeriesOption[] = [
    {
      name: `Speed (${speedUnit})`,
      type: "line",
      showSymbol: false,
      smooth: 0.32,
      smoothMonotone: "x",
      data: speedData,
      lineStyle: { color: c.speedLine, width: 1.5, cap: "round", join: "round" },
      areaStyle: { color: c.speedArea },
      markArea: {
        silent: true,
        data: cornerMarkAreaData as never,
      },
    },
  ];
  if (chartMode === "delta") {
    speedRakeSeries.push({
      name: `Δ Dynamic Rake (${lengthUnit})`,
      type: "line",
      yAxisIndex: 1,
      showSymbol: false,
      smooth: 0.32,
      smoothMonotone: "x",
      data: diffSeries(traces.rake_sim_mm, traces.rake_base_mm, units),
      lineStyle: { color: c.statusGreen, width: 2.1, cap: "round", join: "round" },
    });
  } else {
    speedRakeSeries.push(
      {
        name: "Rake Base",
        type: "line",
        yAxisIndex: 1,
        showSymbol: false,
        smooth: 0.32,
        smoothMonotone: "x",
        data: convertSeries(traces.rake_base_mm, units),
        lineStyle: { color: c.accentSecondary, width: 1.5, type: "dashed", cap: "round", join: "round" },
      },
      {
        name: "Rake Sim",
        type: "line",
        yAxisIndex: 1,
        showSymbol: false,
        smooth: 0.32,
        smoothMonotone: "x",
        data: convertSeries(traces.rake_sim_mm, units),
        lineStyle: { color: c.statusGreen, width: 2, cap: "round", join: "round" },
      }
    );
  }

  const speedRakeOption: echarts.EChartsOption = {
    backgroundColor: "transparent",
    animation: false,
    tooltip: {
      trigger: "axis",
      backgroundColor: c.tooltipBg,
      borderColor: c.border,
      textStyle: { color: c.textPrimary, fontSize: fs(12) },
    },
    legend: {
      top: 4,
      textStyle: { color: c.textMuted, fontSize: fs(11) },
    },
    grid: {
      left: Math.round(56 * padScale),
      right: Math.round(56 * padScale),
      top: Math.round(34 * padScale),
      bottom: Math.round(44 * padScale),
    },
    dataZoom: [
      { type: "inside", start: zoomStart, end: zoomEnd },
      {
        type: "slider",
        height: 16,
        bottom: 4,
        start: zoomStart,
        end: zoomEnd,
        borderColor: c.border,
        fillerColor: c.accentPrimarySoft,
        textStyle: { color: c.textMuted, fontSize: fs(10) },
      },
    ],
    xAxis: {
      type: "category",
      data: distLabels,
      axisLine: { lineStyle: { color: c.axisLine } },
      axisLabel: { color: c.textMuted, fontSize: fs(10) },
    },
    yAxis: [
      {
        type: "value",
        name: speedUnit,
        nameTextStyle: { color: c.textMuted, fontSize: fs(11) },
        splitLine: { lineStyle: { color: c.splitLine } },
        axisLabel: { color: c.textMuted, fontSize: fs(10) },
      },
      {
        type: "value",
        name: chartMode === "delta" ? `Δ Rake (${lengthUnit})` : `Rake (${lengthUnit})`,
        nameTextStyle: { color: c.textMuted, fontSize: fs(11) },
        splitLine: { show: false },
        axisLabel: { color: c.textMuted, fontSize: fs(10) },
      },
    ],
    series: speedRakeSeries,
  };

  const rhRef = useSyncedChart(rhOption, "tenths-sync");
  const balRef = useSyncedChart(balOption, "tenths-sync");
  const spdRef = useSyncedChart(speedRakeOption, "tenths-sync");

  return (
    <section className="charts-section charts-stack" aria-label="Telemetry Traces">
      {/* Chart Toolbar */}
      <div className="card" style={{ padding: "0.7rem 1rem" }}>
        <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", justifyContent: "space-between", gap: "0.65rem" }}>
          <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: "0.6rem" }}>
            <span className="kpi-label">Chart Mode:</span>
            <div className="pill-group" role="group" aria-label="Chart comparison mode">
              <button
                type="button"
                className={`pill-btn ${chartMode === "delta" ? "active" : ""}`}
                onClick={() => {
                  setChartMode("delta");
                  setUserPickedMode(true);
                }}
              >
                Show Change Only (Δ)
              </button>
              <button
                type="button"
                className={`pill-btn ${chartMode === "overlay" ? "active" : ""}`}
                onClick={() => {
                  setChartMode("overlay");
                  setUserPickedMode(true);
                }}
              >
                Overlay (Before vs. After)
              </button>
            </div>
          </div>

          <div className="pill-group" role="group" aria-label="Ride height corner filter">
            <button
              type="button"
              className={`pill-btn ${rhMode === "rear" ? "active" : ""}`}
              onClick={() => setRhMode("rear")}
            >
              Rear (LR / RR)
            </button>
            <button
              type="button"
              className={`pill-btn ${rhMode === "front" ? "active" : ""}`}
              onClick={() => setRhMode("front")}
            >
              Front &amp; Splitter
            </button>
            <button
              type="button"
              className={`pill-btn ${rhMode === "all" ? "active" : ""}`}
              onClick={() => setRhMode("all")}
            >
              All Corners
            </button>
          </div>
        </div>

        {selectedCorner && (
          <div
            className="alert-box alert-amber"
            style={{
              marginTop: "0.6rem",
              display: "flex",
              flexWrap: "wrap",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "0.5rem",
            }}
          >
            <span>
              <strong>Zoomed into {selectedCorner.label}</strong> ({selectedCorner.start_pct.toFixed(1)}%–
              {selectedCorner.end_pct.toFixed(1)}% • min{" "}
              {formatSpeedKph(selectedCorner.min_speed_kph, units)} •{" "}
              {selectedCorner.peak_lat_g.toFixed(1)}G):{" "}
              {localizeUnitsText(selectedCorner.driver_takeaway, units)}
            </span>
            <button type="button" className="btn btn-sm" onClick={onClearCorner}>
              <ZoomOut size={13} /> Reset to Full Lap
            </button>
          </div>
        )}
      </div>

      <div className="card">
        <div className="card-header">
          <h3 className="card-title">
            1.{" "}
            {chartMode === "delta"
              ? `How Ride Heights & Splitter Move (Change Δ ${lengthUnit})`
              : "Dynamic Ride Heights & Splitter Clearance (Before vs. Simulated)"}
          </h3>
        </div>
        <div ref={rhRef} className="chart-box" />
      </div>

      <div className="card">
        <div className="card-header">
          <h3 className="card-title">
            2.{" "}
            {chartMode === "delta"
              ? "Balance Feel Shift (+ More Understeer / − More Oversteer)"
              : "Mechanical Balance (+ Understeer / − Oversteer)"}
          </h3>
          <span style={{ fontSize: "0.75rem", color: "var(--text-muted)" }}>
            Crosshair &amp; corner zoom synced across all 3 graphs
          </span>
        </div>
        <div ref={balRef} className="chart-box-sm" />
      </div>

      <div className="card">
        <div className="card-header">
          <h3 className="card-title">
            3. Track Speed, Corner Map &amp; {chartMode === "delta" ? "Dynamic Rake Δ" : "Dynamic Rake"}
          </h3>
        </div>
        <div ref={spdRef} className="chart-box-sm" />
      </div>
    </section>
  );
}
