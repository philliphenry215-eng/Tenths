import * as echarts from "echarts";
import { Compass, Gauge } from "lucide-react";
import { useEffect, useId, useRef } from "react";
import type { ThemeId } from "../App";
import type { MultiLapShockSlot, ShockAnalysisCorner, ShockCornerHistogram } from "../types/api";
import type { UnitSystem } from "../utils/units";
import { LAP_SLOT_COLORS, LAP_SLOT_COLORS_LIGHT, cleanSetupTitle } from "./TelemetryRunsRail";

interface ShockHistogramPanelProps {
  laps: MultiLapShockSlot[];
  loading: boolean;
  units: UnitSystem;
  theme: ThemeId;
  fontScale?: number;
  highContrast?: boolean;
  onOpenInEngineer?: () => void;
}

const CORNER_LAYOUT: ReadonlyArray<{ key: "lf" | "rf" | "lr" | "rr"; title: string }> = [
  { key: "lf", title: "Left Front (LF)" },
  { key: "rf", title: "Right Front (RF)" },
  { key: "lr", title: "Left Rear (LR)" },
  { key: "rr", title: "Right Rear (RR)" },
];

const IN_TO_MM = 25.4;

function statusBadgeMeta(status: string): { label: string; cls: string } {
  switch (status) {
    case "balanced":
      return { label: "Balanced", cls: "badge-green" };
    case "excessive_ls_reb":
      return { label: "LS Rebound Heavy", cls: "badge-red" };
    case "excessive_ls_comp":
      return { label: "LS Bump Heavy", cls: "badge-red" };
    case "excessive_high_speed":
      return { label: "HS Shoulders Heavy", cls: "badge-red" };
    case "slope_mismatch_smooth":
    case "slope_mismatch_bumpy":
      return { label: "Slope Mismatch", cls: "badge-amber" };
    case "aero_tiedown":
      return { label: "Aero Tie-Down", cls: "badge-blue" };
    case "hs_asymmetry":
      return { label: "HS Asymmetry", cls: "badge-amber" };
    default:
      return { label: status.replace(/_/g, " "), cls: "badge-amber" };
  }
}

function CornerHistogramChart({
  cornerKey,
  cornerTitle,
  laps,
  units,
  theme,
  fontScale = 1,
  highContrast = false,
}: {
  cornerKey: "lf" | "rf" | "lr" | "rr";
  cornerTitle: string;
  laps: MultiLapShockSlot[];
  units: UnitSystem;
  theme: ThemeId;
  fontScale?: number;
  highContrast?: boolean;
}) {
  const chartId = useId();
  const hostRef = useRef<HTMLDivElement | null>(null);
  const instRef = useRef<echarts.ECharts | null>(null);
  const isLight = theme === "S4SGoldBlueLight";
  const slotColors = isLight ? LAP_SLOT_COLORS_LIGHT : LAP_SLOT_COLORS;

  const refSlot = laps[0];
  const refHist: ShockCornerHistogram | undefined = refSlot?.histograms?.corners?.[cornerKey];
  const refCornerAnalysis: ShockAnalysisCorner | undefined = refSlot?.analysis?.corners?.find(
    (c) => c.corner === cornerKey
  );

  useEffect(() => {
    const el = hostRef.current;
    if (!el || !refHist) return;
    const chart = instRef.current ?? echarts.init(el);
    instRef.current = chart;

    const scale = units === "metric" ? IN_TO_MM : 1;
    const unitLbl = units === "metric" ? "mm/s" : "in/s";
    const centers = refHist.bin_centers_in_s.map((v) =>
      units === "metric" ? Math.round(v * scale).toString() : v.toFixed(2)
    );
    const axisColor = isLight ? "#475569" : highContrast ? "#E2E8F0" : "#94A3B8";
    const gridColor = isLight ? "rgba(15,23,42,0.09)" : "rgba(148,163,184,0.12)";
    const textColor = isLight ? "#0F172A" : "#E5E7EB";
    const rebColor = isLight ? "#0284C7" : "#38BDF8";
    const bumpColor = isLight ? "#D97706" : "#F59E0B";

    // MarkLine indices on category axis: bin 8/9 boundary is -1.5 in/s, 14/15 is +1.5 in/s
    const barSeries: echarts.SeriesOption = {
      name: `L${refSlot.lap_number} (Ref)`,
      type: "bar",
      barWidth: "74%",
      data: refHist.pct_by_bin.map((pct, idx) => ({
        value: pct,
        itemStyle: {
          color: refHist.bin_centers_in_s[idx] < 0 ? rebColor : bumpColor,
          opacity: 0.85,
          borderRadius: [2, 2, 0, 0],
        },
      })),
      markLine: {
        silent: true,
        symbol: "none",
        label: {
          color: axisColor,
          fontSize: Math.round(10 * fontScale),
          formatter: "{b}",
        },
        lineStyle: {
          type: "dashed",
          color: isLight ? "#64748B" : "#94A3B8",
          width: 1,
        },
        data: [
          { xAxis: 8, name: units === "metric" ? "-38" : "-1.5" },
          { xAxis: 11, name: "0", lineStyle: { type: "solid", opacity: 0.55 } },
          { xAxis: 15, name: units === "metric" ? "+38" : "+1.5" },
        ],
      },
    };

    const compareLines: echarts.SeriesOption[] = laps.slice(1).map((lapSlot, i) => {
      const h = lapSlot.histograms?.corners?.[cornerKey];
      const col = slotColors[(i + 1) % slotColors.length];
      return {
        name: `L${lapSlot.lap_number} (${cleanSetupTitle(lapSlot.setup_name, lapSlot.file_name || "Run")})`,
        type: "line",
        smooth: 0.2,
        symbol: "none",
        lineStyle: { width: 2, color: col },
        itemStyle: { color: col },
        data: h ? h.pct_by_bin : [],
      };
    });

    chart.setOption(
      {
        animation: false,
        tooltip: {
          trigger: "axis",
          backgroundColor: isLight ? "#FFFFFF" : "#11161E",
          borderColor: isLight ? "#CBD5E1" : "#334155",
          textStyle: { color: textColor, fontSize: Math.round(11 * fontScale) },
          formatter: (params: unknown) => {
            const arr = Array.isArray(params) ? params : [];
            if (!arr.length) return "";
            const idx = (arr[0] as { dataIndex?: number }).dataIndex ?? 0;
            const vCenter = refHist.bin_centers_in_s[idx] * scale;
            const zone =
              refHist.bin_centers_in_s[idx] <= -1.5
                ? "High-Speed Rebound"
                : refHist.bin_centers_in_s[idx] < 0
                ? "Low-Speed Rebound"
                : refHist.bin_centers_in_s[idx] < 1.5
                ? "Low-Speed Bump"
                : "High-Speed Bump";
            const lines = [
              `<strong>${vCenter >= 0 ? "+" : ""}${vCenter.toFixed(units === "metric" ? 0 : 2)} ${unitLbl}</strong> (${zone})`,
            ];
            for (const p of arr as Array<{ seriesName: string; value: number; color: string }>) {
              lines.push(`${p.seriesName}: <strong>${Number(p.value).toFixed(2)}%</strong>`);
            }
            return lines.join("<br/>");
          },
        },
        grid: { left: 38, right: 12, top: 22, bottom: 26 },
        xAxis: {
          type: "category",
          data: centers,
          axisLabel: {
            color: axisColor,
            fontSize: Math.round(9 * fontScale),
            interval: 3,
          },
          axisLine: { lineStyle: { color: gridColor } },
        },
        yAxis: {
          type: "value",
          name: "%",
          nameTextStyle: { color: axisColor, fontSize: Math.round(9 * fontScale) },
          axisLabel: { color: axisColor, fontSize: Math.round(9 * fontScale) },
          splitLine: { lineStyle: { color: gridColor } },
        },
        series: [barSeries, ...compareLines],
      },
      true
    );

    const onResize = () => chart.resize();
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
    };
  }, [refHist, laps, cornerKey, units, isLight, fontScale, highContrast, slotColors, refSlot]);

  useEffect(() => {
    return () => {
      instRef.current?.dispose();
      instRef.current = null;
    };
  }, []);

  if (!refHist) {
    return (
      <div className="shock-corner-card">
        <div className="shock-corner-head">
          <strong>{cornerTitle}</strong>
          <span className="badge badge-neutral">No shock velocity data</span>
        </div>
      </div>
    );
  }

  const badge = refCornerAnalysis
    ? statusBadgeMeta(refCornerAnalysis.status)
    : { label: "Histogram", cls: "badge-neutral" };
  const s = refCornerAnalysis?.settings;
  const clicks = refCornerAnalysis?.suggested_clicks || {};
  const clickEntries = Object.entries(clicks);

  return (
    <div className="shock-corner-card">
      <div className="shock-corner-head">
        <div>
          <strong>{cornerTitle}</strong>
          <div className="shock-direction-note">
            <span>← Rebound (extend)</span>
            <span>Bump (compress) →</span>
          </div>
        </div>
        <span className={`badge ${badge.cls}`}>{badge.label}</span>
      </div>

      <div id={chartId} ref={hostRef} className="shock-chart-host" />

      <div className="shock-pct-bar num">
        <span title="High-Speed Rebound">HS Reb {refHist.hi_reb_pct.toFixed(1)}%</span>
        <span className="shock-ls-reb" title="Low-Speed Rebound">
          LS Reb <strong>{refHist.lo_reb_pct.toFixed(1)}%</strong>
        </span>
        <span className="shock-ls-bump" title="Low-Speed Bump">
          LS Bump <strong>{refHist.lo_bump_pct.toFixed(1)}%</strong>
        </span>
        <span title="High-Speed Bump">HS Bump {refHist.hi_bump_pct.toFixed(1)}%</span>
      </div>

      {s && (
        <div className="shock-settings-row num">
          <span>LS Comp {s.ls_comp ?? "—"}</span>
          <span>LS Reb {s.ls_reb ?? "—"}</span>
          <span>HS Comp {s.hs_comp ?? "—"}</span>
          <span>HS Reb {s.hs_reb ?? "—"}</span>
          {s.hs_comp_slope != null && <span>Slope {s.hs_comp_slope}/{s.hs_reb_slope ?? "—"}</span>}
        </div>
      )}

      {refCornerAnalysis && (
        <div className="shock-finding-box">
          <div>{refCornerAnalysis.finding}</div>
          {clickEntries.length > 0 && (
            <div className="shock-suggest-row num">
              Suggested:{" "}
              {clickEntries
                .map(([k, v]) => `${k.replace(`${cornerKey}_`, "").replace(/_/g, " ").toUpperCase()} -> ${v}`)
                .join(" · ")}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export function ShockHistogramPanel({
  laps,
  loading,
  units,
  theme,
  fontScale = 1,
  highContrast = false,
  onOpenInEngineer,
}: ShockHistogramPanelProps) {
  if (loading && !laps.length) {
    return (
      <section className="card">
        <div style={{ color: "var(--text-muted)", fontSize: "0.88rem" }}>
          Computing 4-corner shock histograms...
        </div>
      </section>
    );
  }

  if (!laps.length || !laps[0]?.histograms) {
    return (
      <section className="card">
        <div className="card-header">
          <h3 className="card-title">
            <Gauge size={17} /> 4-Corner Shock Velocity Histograms
          </h3>
        </div>
        <p style={{ margin: 0, color: "var(--text-muted)", fontSize: "0.88rem" }}>
          Select a clean lap with shock velocity or deflection channels from the left rail to inspect LF, RF, LR, and RR damping histograms.
        </p>
      </section>
    );
  }

  const refLap = laps[0];
  const skewedCount = (refLap.analysis?.corners || []).filter(
    (c) => Object.keys(c.suggested_clicks || {}).length > 0
  ).length;
  const threshLabel = units === "metric" ? "±38 mm/s (±1.5 in/s)" : "±1.5 in/s";

  return (
    <section className="card" style={{ display: "flex", flexDirection: "column", gap: "0.85rem" }}>
      <div className="shock-summary-banner">
        <div>
          <h3 className="card-title" style={{ margin: 0, fontSize: "1.02rem" }}>
            <Gauge size={17} /> 4-Corner Shock Velocity Histograms — Lap {refLap.lap_number}
          </h3>
          <div style={{ fontSize: "0.78rem", color: "var(--text-muted)", marginTop: "0.2rem" }}>
            {refLap.analysis?.surface_label || "Surface"} ({refLap.analysis?.mean_hi_pct ?? "—"}% avg High-Speed) ·{" "}
            LS/HS Split at {threshLabel} · Left = Rebound (extending), Right = Bump (compressing)
          </div>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
          {skewedCount > 0 ? (
            <span className="badge badge-amber">{skewedCount} corner{skewedCount > 1 ? "s" : ""} out of balance</span>
          ) : (
            <span className="badge badge-green">All 4 Corners Balanced</span>
          )}
          {onOpenInEngineer && (
            <button type="button" className="btn btn-sm btn-primary" onClick={onOpenInEngineer}>
              <Compass size={13} /> Fix in Engineer →
            </button>
          )}
        </div>
      </div>

      <div className="shock-grid-2x2">
        {CORNER_LAYOUT.map((c) => (
          <CornerHistogramChart
            key={c.key}
            cornerKey={c.key}
            cornerTitle={c.title}
            laps={laps}
            units={units}
            theme={theme}
            fontScale={fontScale}
            highContrast={highContrast}
          />
        ))}
      </div>
    </section>
  );
}
